"""文档相似度：64 位 simhash + 同名多版本归组。

用途：
- 同一份合同 / 课件被改了几版，字节不同但正文高度相似；
- 「最终版 / 修改版 / v2」这类同名文件，即使正文改得多也能归到一起。
"""
from __future__ import annotations

import difflib
import hashlib
import re
import time
from typing import Any

from . import db

_VERSION_RE = re.compile(
    r"(?:[\s_\-—]*[（(]?\d{1,3}[)）]?$)|(?:[\s_\-—]*(?:副本|复件|copy|final|最终版?|终稿|定稿|修改版?|新版|旧版|v\d+(?:\.\d+)*)$)",
    re.I,
)
_DATE_RE = re.compile(r"(?:19|20)\d{2}[-_.]?(?:0[1-9]|1[0-2])[-_.]?(?:0[1-9]|[12]\d|3[01])")


def _simhash(text: str) -> int:
    from .text import tokens

    vector = [0] * 64
    for token in tokens(text[:120000]):
        # 必须用稳定哈希：Python 内置 hash() 每个进程随机，存下来的指纹重启后就不可比
        value = int.from_bytes(hashlib.blake2b(token.encode("utf-8", "ignore"), digest_size=8).digest(), "big")
        for bit in range(64):
            vector[bit] += 1 if (value >> bit) & 1 else -1
    result = 0
    for bit in range(64):
        if vector[bit] > 0:
            result |= 1 << bit
    return result


def _hamming(left: int, right: int) -> int:
    return bin(left ^ right).count("1")


def _informative(text: str) -> bool:
    """扫描件常只有「扫描全能王 创建」这类重复水印，不能拿来做指纹。"""
    from .text import tokens

    words = tokens(text[:120000])
    if len(words) < 60 or len(text.strip()) < 200:
        return False
    unique = set(words)
    if len(unique) < 40:
        return False
    from collections import Counter

    top = Counter(words).most_common(1)[0][1]
    return top / len(words) <= 0.2


def compute(platform: str = "", limit: int = 5000) -> dict:
    """给还没有指纹（或正文长度变了）的文档补 simhash。"""
    docs = db.docs_for_simhash(platform, limit)
    conn = db.connect()
    computed = 0
    try:
        if db.get_meta("docsim_algo", "") != "2":
            # 旧版用进程随机 hash，指纹不可跨进程比较；升级后整体重算一次
            conn.execute("DELETE FROM docsim")
            conn.commit()
        for doc in docs:
            row = conn.execute("SELECT length, sim FROM docsim WHERE file_id=?", (int(doc["id"]),)).fetchone()
            body = db.get_text(int(doc["id"]))
            if not body:
                continue
            if not _informative(body):
                conn.execute("DELETE FROM docsim WHERE file_id=?", (int(doc["id"]),))
                continue
            if row and int(row["length"] or 0) == len(body):
                continue
            value = _simhash(body)
            conn.execute(
                """INSERT INTO docsim(file_id, sim, length, computed_at) VALUES(?,?,?,?)
                   ON CONFLICT(file_id) DO UPDATE SET sim=excluded.sim, length=excluded.length, computed_at=excluded.computed_at""",
                (int(doc["id"]), f"{value:016x}", len(body), time.time()),
            )
            computed += 1
        conn.commit()
        db.set_meta("docsim_algo", "2")
        total = conn.execute("SELECT COUNT(*) AS c FROM docsim").fetchone()["c"]
        return {"ok": True, "computed": computed, "indexed": total, "message": f"已计算 {computed} 份文档指纹"}
    finally:
        conn.close()


def _load(platform: str = "") -> list[dict]:
    conn = db.connect()
    try:
        sql = (
            "SELECT d.file_id AS id, d.sim, d.length, f.name, f.path, f.size, f.mtime, f.conv_label, f.ext "
            "FROM docsim d JOIN files f ON f.id=d.file_id WHERE f.state<>'missing'"
        )
        params: list[Any] = []
        if platform:
            sql += " AND f.platform=?"
            params.append(platform)
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _norm_name(name: str) -> str:
    stem = str(name or "").rsplit(".", 1)[0].lower()
    stem = _DATE_RE.sub("", stem)
    previous = None
    while previous != stem:
        previous = stem
        stem = _VERSION_RE.sub("", stem).strip(" _-—·")
    return re.sub(r"[\s_\-—·]+", "", stem)


def _group(items: list[dict], key: str) -> list[dict]:
    buckets: dict[str, list[dict]] = {}
    for item in items:
        buckets.setdefault(item[key], []).append(item)
    return [group for group in buckets.values() if len(group) > 1]


_GENERIC_WORDS = re.compile(
    r"(?:成绩单|成绩证明|证明|合同|协议|课件|讲义|报告|表格|模板|名单|汇总|方案|手册|说明|通知|申请表|登记表|文件|文档)$"
)


def _name_core(name: str) -> str:
    core = _norm_name(name)
    previous = None
    while previous != core:
        previous = core
        core = _GENERIC_WORDS.sub("", core)
    core = re.sub(r"^\d{6,}", "", core)  # 学号 / 日期前缀不参与名字相似判断
    return re.sub(r"[\s_\-—·（）()\[\]【】]+", "", core)


def _name_affinity(left: str, right: str) -> bool:
    """正文相似还不够：不同学生的成绩单模板几乎一样，名字必须也有关系。"""
    a, b = _name_core(left), _name_core(right)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.9


def groups(platform: str = "", max_distance: int = 2, limit: int = 120) -> dict:
    items = _load(platform)
    if not items:
        return {
            "ok": True, "indexed": 0, "groups": [], "name_groups": [],
            "message": "还没有文档指纹：先运行「计算文档指纹」",
        }
    values = [int(item["sim"], 16) for item in items]
    # 4 段 16 位分桶：汉明距离 <= 3 时至少有一段完全相同
    buckets: dict[tuple[int, int], list[int]] = {}
    for index, value in enumerate(values):
        for band in range(4):
            key = (band, (value >> (band * 16)) & 0xFFFF)
            buckets.setdefault(key, []).append(index)
    pairs: set[tuple[int, int]] = set()
    for members in buckets.values():
        if len(members) < 2 or len(members) > 400:
            continue
        for left in range(len(members)):
            for right in range(left + 1, len(members)):
                i, j = members[left], members[right]
                pairs.add((min(i, j), max(i, j)))
    union = list(range(len(items)))

    def find(x: int) -> int:
        while union[x] != x:
            union[x] = union[union[x]]
            x = union[x]
        return x

    def join(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            union[rb] = ra

    for i, j in pairs:
        if _hamming(values[i], values[j]) <= max_distance and _name_affinity(items[i]["name"], items[j]["name"]):
            join(i, j)
    clusters: dict[int, list[int]] = {}
    for index in range(len(items)):
        clusters.setdefault(find(index), []).append(index)
    result = []
    for members in clusters.values():
        if len(members) < 2:
            continue
        rows = [items[index] for index in members]
        rows.sort(key=lambda item: float(item["mtime"] or 0))
        result.append(
            {
                "count": len(rows),
                "size": int(rows[0]["size"] or 0),
                "wasted": int(rows[0]["size"] or 0) * (len(rows) - 1),
                "items": [
                    {
                        "id": int(row["id"]),
                        "name": row["name"],
                        "path": row["path"],
                        "size": int(row["size"] or 0),
                        "mtime": float(row["mtime"] or 0),
                        "mtime_text": time.strftime("%Y-%m-%d %H:%M", time.localtime(float(row["mtime"] or 0))),
                        "conv_label": row["conv_label"] or "",
                    }
                    for row in rows
                ],
            }
        )
    result.sort(key=lambda group: group["wasted"], reverse=True)
    # 同名多版本：按去掉版本号后的文件名归组
    name_groups = []
    buckets = {}
    for item in items:
        key = _norm_name(item["name"])
        if key:
            buckets.setdefault(key, []).append(item)
    for key, rows in buckets.items():
        if len(rows) < 2:
            continue
        rows.sort(key=lambda item: float(item["mtime"] or 0))
        name_groups.append(
            {
                "key": key,
                "count": len(rows),
                "items": [
                    {
                        "id": int(row["id"]),
                        "name": row["name"],
                        "path": row["path"],
                        "size": int(row["size"] or 0),
                        "mtime": float(row["mtime"] or 0),
                        "mtime_text": time.strftime("%Y-%m-%d %H:%M", time.localtime(float(row["mtime"] or 0))),
                        "conv_label": row["conv_label"] or "",
                    }
                    for row in rows
                ],
            }
        )
    name_groups.sort(key=lambda group: group["count"], reverse=True)
    return {
        "ok": True,
        "indexed": len(items),
        "groups": result[:limit],
        "name_groups": name_groups[:limit],
        "message": f"已比对 {len(items)} 份文档：{len(result)} 组内容相似，{len(name_groups)} 组同名多版本",
    }
