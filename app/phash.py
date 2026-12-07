"""感知哈希（dHash）：找出「肉眼一样、体积不同」的相似图片。

微信里同一张图经常被转发、压缩、再存一次，字节完全不同，但画面几乎一致。
现有的重复判定用的是「大小 + 前 1MB MD5」，这类图一个都抓不到。

实现上只用 Pillow（已经是运行期依赖）+ 标准库：
- 缩到 9×8 灰度，比较相邻像素的明暗，得到 64 位指纹；
- 用 BK-tree 在 64 位空间里做汉明距离近邻查询，避免 O(n²) 比较；
- 距离阈值默认 6，能在「明显不同」和「压缩噪声」之间取得平衡。
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Iterable

from . import db

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

SIZE = 8
MAX_DISTANCE = 6


def hash_bytes(data: bytes) -> str:
    if Image is None or not data:
        return ""
    try:
        with Image.open(io.BytesIO(data)) as image:
            image = image.convert("L").resize((SIZE + 1, SIZE), Image.LANCZOS)
            pixels = list(image.getdata())
    except Exception:
        return ""
    if len(pixels) < (SIZE + 1) * SIZE:
        return ""
    value = 0
    for row in range(SIZE):
        base = row * (SIZE + 1)
        for col in range(SIZE):
            value = (value << 1) | (1 if pixels[base + col] > pixels[base + col + 1] else 0)
    return f"{value:016x}"


def hash_file(path: str | Path) -> str:
    try:
        with open(path, "rb") as handle:
            return hash_bytes(handle.read(4 * 1024 * 1024))
    except Exception:
        return ""


def _distance(left: int, right: int) -> int:
    return bin(left ^ right).count("1")


class _Node:
    __slots__ = ("value", "children")

    def __init__(self, value: int) -> None:
        self.value = value
        self.children: dict[int, "_Node"] = {}


def _insert(root: _Node, value: int) -> None:
    node = root
    while True:
        distance = _distance(node.value, value)
        if distance == 0:
            return
        child = node.children.get(distance)
        if child is None:
            node.children[distance] = _Node(value)
            return
        node = child


def _query(node: _Node, value: int, radius: int, found: list[int]) -> None:
    distance = _distance(node.value, value)
    if distance <= radius:
        found.append(node.value)
    low = max(0, distance - radius)
    high = distance + radius
    for key, child in node.children.items():
        if low <= key <= high:
            _query(child, value, radius, found)


def similar_groups(platform: str = "", max_distance: int = MAX_DISTANCE, limit: int = 100) -> dict:
    rows = db.phash_all(platform)
    if not rows:
        return {"ok": True, "groups": [], "group_count": 0, "wasted": 0, "indexed": 0, "ready": bool(Image)}

    by_hash: dict[int, list[dict]] = {}
    for row in rows:
        try:
            value = int(str(row["hash"]), 16)
        except ValueError:
            continue
        by_hash.setdefault(value, []).append(row)

    root = _Node(next(iter(by_hash)))
    for value in by_hash:
        _insert(root, value)

    parent: dict[int, int] = {value: value for value in by_hash}

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: int, right: int) -> None:
        a, b = find(left), find(right)
        if a != b:
            parent[b] = a

    for value in by_hash:
        found: list[int] = []
        _query(root, value, max_distance, found)
        for other in found:
            if other != value:
                union(value, other)

    clusters: dict[int, list[dict]] = {}
    for value, members in by_hash.items():
        clusters.setdefault(find(value), []).extend(members)

    groups = []
    wasted = 0
    for members in clusters.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda item: (item["mtime"] or 0))
        size = int(members[0]["size"] or 0)
        groups.append(
            {
                "size": size,
                "count": len(members),
                "wasted": size * (len(members) - 1),
                "items": [
                    {
                        "id": item["id"],
                        "name": item["name"],
                        "display_name": item["name"],
                        "path": item["path"],
                        "dir": str(Path(item["path"]).parent),
                        "size": item["size"],
                        "mtime": item["mtime"],
                        "mtime_text": _time_text(item["mtime"]),
                        "category": item["category"],
                        "hash": item["hash"],
                    }
                    for item in members
                ],
            }
        )
        wasted += size * (len(members) - 1)

    groups.sort(key=lambda group: group["wasted"], reverse=True)
    return {
        "ok": True,
        "groups": groups[:limit],
        "group_count": len(groups),
        "wasted": wasted,
        "indexed": len(rows),
        "ready": True,
    }


def similar_to(file_id: int, max_distance: int = 10, limit: int = 60) -> dict:
    """以图搜图：给定索引里的 id，找画面相近的文件。"""
    base = db.phash_one(file_id)
    if not base:
        from . import enrich

        source = enrich.thumb_path(file_id)
        if not source.is_file():
            source = enrich.full_path(file_id)
        value = hash_file(source) if source.is_file() else ""
        if value:
            db.set_phash(file_id, value)
            base = value
    if not base:
        return {"ok": False, "message": "还没有这张图的指纹：先在设置里运行一次「识别图片与视频」"}

    rows = db.phash_all()
    target = int(base, 16)
    hits = []
    for row in rows:
        if int(row["id"]) == int(file_id):
            continue
        try:
            distance = _distance(target, int(str(row["hash"]), 16))
        except ValueError:
            continue
        if distance <= max_distance:
            hits.append((distance, row))
    hits.sort(key=lambda item: item[0])
    return {
        "ok": True,
        "distance_max": max_distance,
        "items": [
            {
                "id": row["id"],
                "name": row["name"],
                "path": row["path"],
                "size": row["size"],
                "mtime": row["mtime"],
                "mtime_text": _time_text(row["mtime"]),
                "category": row["category"],
                "distance": distance,
            }
            for distance, row in hits[:limit]
        ],
    }


def compute_missing(platform: str = "", limit: int = 500) -> dict:
    """给已经解密过、但还没有指纹的图片/视频补一次指纹。"""
    from . import enrich

    done = 0
    skipped = 0
    for row in db.phash_missing(platform=platform, limit=limit):
        file_id = int(row["id"])
        sources: Iterable[Path]
        if row.get("category") == "视频":
            sources = (enrich.cover_path(file_id),)
        else:
            sources = (enrich.thumb_path(file_id), enrich.full_path(file_id))
        value = ""
        for source in sources:
            if source.is_file():
                value = hash_file(source)
                if value:
                    break
        if value:
            db.set_phash(file_id, value)
            done += 1
        else:
            skipped += 1
    return {"ok": True, "hashed": done, "skipped": skipped}


def _time_text(value) -> str:
    try:
        import datetime as dt

        stamp = float(value or 0)
        return dt.datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M") if stamp else ""
    except Exception:
        return ""
