"""清理：逐字节校验重复文件，删除前先进隔离区（可一键还原）；附带零字节、
陈旧大文件与缓存清理。"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

from . import db, paths, trash

CHUNK = 4 * 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def exact_duplicates(limit: int = 200, platform: str = "") -> dict:
    """先按大小+前 1MB 分组，再对候选做整文件 SHA-256，只保留完全一致的组。"""
    base = db.duplicates(limit=limit, platform=platform)
    groups = []
    wasted = 0
    for group in base["groups"]:
        by_hash: dict[str, list[dict]] = {}
        for item in group["items"]:
            path = Path(item["path"])
            try:
                if not path.exists() or path.stat().st_size != item["size"]:
                    continue
                digest = sha256_file(path)
            except Exception:
                continue
            by_hash.setdefault(digest, []).append(item)
        for digest, items in by_hash.items():
            if len(items) < 2:
                continue
            groups.append(
                {
                    "sha256": digest,
                    "size": items[0]["size"],
                    "count": len(items),
                    "wasted": items[0]["size"] * (len(items) - 1),
                    "items": items,
                }
            )
            wasted += items[0]["size"] * (len(items) - 1)
    groups.sort(key=lambda g: g["wasted"], reverse=True)
    return {"groups": groups, "group_count": len(groups), "wasted": wasted, "verified": True}


def cleanup_duplicates(actions: list[dict]) -> dict:
    """actions: [{keep: id, remove: [id...]}]，删除前重新逐字节比对。"""
    freed = 0
    deleted = 0
    kept = 0
    failed: list[str] = []
    skipped: list[str] = []
    pending: list[dict] = []
    for action in actions:
        keep_id = int(action.get("keep") or 0)
        remove_ids = [int(x) for x in (action.get("remove") or [])]
        keeper = db.get_file(keep_id)
        if not keeper or not Path(keeper["path"]).exists():
            skipped.append(f"保留文件不存在：{keep_id}")
            continue
        try:
            keep_hash = sha256_file(Path(keeper["path"]))
        except Exception as exc:
            skipped.append(f"读取失败：{exc}")
            continue
        targets: list[dict] = []
        for file_id in remove_ids:
            row = db.get_file(file_id)
            if not row or file_id == keep_id:
                continue
            path = Path(row["path"])
            if not path.exists():
                db.remove_files([file_id])
                continue
            try:
                if path.stat().st_size != keeper["size"] or sha256_file(path) != keep_hash:
                    skipped.append(f"内容不一致，已跳过：{row['name']}")
                    continue
            except Exception:
                skipped.append(f"读取失败，已跳过：{row['name']}")
                continue
            targets.append(row)
        if targets:
            kept += 1
            pending.extend(targets)

    if pending:
        result = trash.quarantine(pending, reason="重复文件")
        deleted = int(result.get("deleted") or 0)
        freed = int(result.get("freed") or 0)
        failed.extend(result.get("failed") or [])
    return {
        "ok": True,
        "deleted": deleted,
        "groups": kept,
        "freed": freed,
        "failed": failed,
        "skipped": skipped,
    }


def candidates(platform: str = "") -> dict:
    now = time.time()
    zero = [r for r in db.files_where("size = 0", limit=500, platform=platform)]
    old = [
        r
        for r in db.files_where(
            f"size >= {300 * 1024 * 1024} AND mtime > 0 AND mtime < {now - 365 * 86400}",
            limit=200,
            platform=platform,
        )
    ]
    return {
        "zero": {"count": len(zero), "size": 0, "items": zero},
        "old": {
            "count": len(old),
            "size": sum(r["size"] for r in old),
            "items": old,
        },
        "cache": cache_size(),
    }


def cache_size() -> int:
    total = 0
    for sub in ("media/thumb", "media/full", "cache"):
        root = paths.home_dir() / sub
        if not root.exists():
            continue
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                try:
                    total += (Path(dirpath) / name).stat().st_size
                except Exception:
                    pass
    return total


def clear_cache() -> dict:
    freed = 0
    removed = 0
    for sub in ("media/thumb", "media/full", "cache"):
        root = paths.home_dir() / sub
        if not root.exists():
            continue
        for dirpath, _dirs, files in os.walk(root, topdown=False):
            for name in files:
                target = Path(dirpath) / name
                try:
                    size = target.stat().st_size
                    target.unlink()
                    freed += size
                    removed += 1
                except Exception:
                    pass
    return {"ok": True, "removed": removed, "freed": freed}


def cleanup_ids(ids: list[int], reason: str = "清理") -> dict:
    rows = []
    for file_id in ids:
        row = db.get_file(int(file_id))
        if row:
            rows.append(row)
    if not rows:
        return {"ok": True, "deleted": 0, "freed": 0, "failed": [], "restorable": True}
    return trash.quarantine(rows, reason=reason)
