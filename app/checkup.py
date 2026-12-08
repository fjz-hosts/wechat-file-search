"""索引体检、文件反查与敏感信息扫描。

- 体检：核对索引里的每个文件是否还在磁盘上，标 missing，不删除索引；
- 反查：拖进来一个文件，按「大小 + 前 1MB 指纹 + SHA-256」找它是否收到过、谁发的；
- 敏感扫描：在正文与 OCR 里找身份证号、手机号、银行卡号，只在本机展示。
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any

from . import db, settings

ID_RE = re.compile(r"(?<![0-9A-Za-z])([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])(?![0-9A-Za-z])")
PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)")
BANK_RE = re.compile(r"(?<!\d)(\d{16,19})(?!\d)")


def run_check(platform: str = "", limit: int = 0) -> dict:
    """逐条核对文件是否存在；只改 state 字段。"""
    conn = db.connect()
    try:
        sql = "SELECT id, path FROM files"
        params: list[Any] = []
        if platform:
            sql += " WHERE platform=?"
            params.append(platform)
        if limit:
            sql += " ORDER BY seen_at DESC LIMIT ?"
            params.append(int(limit))
        rows = conn.execute(sql, params).fetchall()
        states: dict[int, str] = {}
        missing = 0
        for row in rows:
            try:
                exists = Path(str(row["path"])).is_file()
            except Exception:
                exists = False
            states[int(row["id"])] = "alive" if exists else "missing"
            if not exists:
                missing += 1
        conn.close()
        changed = db.set_file_states(states)
        return {
            "ok": True,
            "checked": len(states),
            "missing": missing,
            "changed": changed,
            "message": f"检查 {len(states)} 个文件，" + (f"发现 {missing} 个源文件已不在磁盘上" if missing else "全部都在"),
        }
    except Exception as exc:
        conn.close()
        return {"ok": False, "message": f"体检失败：{exc}"}


def summary(platform: str = "") -> dict:
    conn = db.connect()
    try:
        where = " WHERE platform=?" if platform else ""
        params: list[Any] = [platform] if platform else []
        missing = conn.execute("SELECT COUNT(*) AS c FROM files WHERE state='missing'" + (" AND platform=?" if platform else ""), params).fetchone()["c"]
        unocr = conn.execute(
            "SELECT COUNT(*) AS c FROM media m JOIN files f ON f.id=m.file_id "
            "WHERE m.ocr_text='' " + (" AND f.platform=?" if platform else ""),
            params,
        ).fetchone()["c"]
        dupes = conn.execute(
            "SELECT COUNT(*) AS c FROM (SELECT size, hash_head FROM files WHERE size>0 AND hash_head<>''"
            + (" AND platform=?" if platform else "")
            + " GROUP BY size, hash_head HAVING COUNT(*)>1)",
            params,
        ).fetchone()["c"]
        chat_messages = conn.execute(
            "SELECT COUNT(*) AS c FROM chat_msg" + where, params
        ).fetchone()["c"]
        zero = conn.execute(
            "SELECT COUNT(*) AS c FROM files WHERE size=0" + (" AND platform=?" if platform else ""), params
        ).fetchone()["c"]
        return {
            "ok": True,
            "missing": missing,
            "unocr": unocr,
            "dupes": dupes,
            "zero": zero,
            "chat_messages": chat_messages,
            "message": "索引状态正常" if not missing else f"{missing} 个文件已不在磁盘上",
        }
    finally:
        conn.close()


def missing_list(platform: str = "", limit: int = 500) -> dict:
    items = db.missing_files(platform, limit)
    return {"ok": True, "items": items, "count": db.count_missing(platform)}


def clear_missing(ids: list[int]) -> dict:
    """把失效条目从索引里移除（源文件早已不存在，不产生新删除）。"""
    if not ids:
        return {"ok": False, "message": "没有要移除的条目"}
    db.remove_files([int(item) for item in ids])
    return {"ok": True, "removed": len(ids)}


def _head_md5(path: Path, size: int) -> str:
    digest = hashlib.md5()
    with open(path, "rb") as fh:
        remaining = min(size, 1024 * 1024)
        while remaining > 0:
            chunk = fh.read(min(262144, remaining))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def reverse_lookup(path: str, platform: str = "", limit: int = 20) -> dict:
    """给一个本机文件，回答：索引里有没有、在哪个会话、同版本还有几份。"""
    source = Path(str(path or ""))
    if not source.is_file():
        return {"ok": False, "message": "这个文件不存在或不可读"}
    stat = source.stat()
    size = int(stat.st_size)
    try:
        head = _head_md5(source, size)
    except Exception as exc:
        return {"ok": False, "message": f"读取文件失败：{exc}"}
    conn = db.connect()
    try:
        sql = "SELECT * FROM files WHERE size=? AND hash_head=?"
        params: list[Any] = [size, head]
        if platform:
            sql += " AND platform=?"
            params.append(platform)
        rows = conn.execute(sql, params).fetchall()
        if not rows:
            return {
                "ok": True,
                "found": False,
                "message": "索引里没有这个文件（大小 + 前 1MB 指纹都不匹配）",
                "name": source.name,
                "size": size,
            }
        sha = _sha256(source)
        matches = []
        for row in rows:
            item_path = Path(str(row["path"]))
            try:
                same = _sha256(item_path) == sha
            except Exception:
                same = False
            matches.append(
                {
                    "id": int(row["id"]),
                    "name": row["name"],
                    "path": row["path"],
                    "conv": row["conv"] or "",
                    "conv_label": row["conv_label"] or "",
                    "mtime": float(row["mtime"] or 0),
                    "mtime_text": time.strftime("%Y-%m-%d %H:%M", time.localtime(float(row["mtime"] or 0))),
                    "platform": row["platform"],
                    "same_sha": same,
                }
            )
        matches.sort(key=lambda item: (not item["same_sha"], item["mtime"]))
        best = next((item for item in matches if item["same_sha"]), matches[0])
        messages = _messages_for(best["id"])
        label = best["conv_label"] or best["conv"]
        if best["same_sha"]:
            if label:
                note = f"收到过：{label} · {best['mtime_text']}"
            else:
                note = f"索引里有这份文件 · {best['mtime_text']}（当时没有记录会话）"
        else:
            note = f"找到大小和前缀相同的文件，但内容不一致 · {best['mtime_text']}"
        return {
            "ok": True,
            "found": True,
            "name": source.name,
            "size": size,
            "sha256": sha,
            "exact": best["same_sha"],
            "best": best,
            "matches": matches[:limit],
            "messages": messages,
            "message": note,
        }
    finally:
        conn.close()


def _messages_for(file_id: int) -> list[dict]:
    from . import chatindex

    return chatindex.messages_for_file(file_id)


def _mask(value: str) -> str:
    if len(value) <= 7:
        return value[:2] + "*" * max(0, len(value) - 3) + value[-1:]
    return value[:4] + "*" * (len(value) - 7) + value[-3:]


def _hits(text: str) -> list[dict]:
    hits = []
    seen: set[str] = set()
    for kind, regex in (("身份证", ID_RE), ("手机号", PHONE_RE), ("疑似银行卡", BANK_RE)):
        for match in regex.finditer(text or ""):
            value = match.group(1)
            if value in seen:
                continue
            seen.add(value)
            hits.append({"type": kind, "masked": _mask(value)})
            if len(hits) >= 30:
                return hits
    return hits


def sensitive_scan(platform: str = "", limit: int = 3000) -> dict:
    """扫描正文与 OCR 文本；返回命中的文件与脱敏样例，不返回完整号码。"""
    conn = db.connect()
    try:
        sql = (
            "SELECT f.id, f.name, f.path, f.category, f.conv_label, f.mtime, t.body, "
            "COALESCE(m.ocr_text,'') AS ocr FROM files f JOIN texts t ON t.file_id=f.id "
            "LEFT JOIN media m ON m.file_id=f.id WHERE length(t.body)>8"
        )
        params: list[Any] = []
        if platform:
            sql += " AND f.platform=?"
            params.append(platform)
        sql += " ORDER BY f.mtime DESC LIMIT ?"
        params.append(max(1, min(20000, int(limit))))
        rows = conn.execute(sql, params).fetchall()
        items = []
        total_hits = 0
        seen_ids: set[int] = set()
        for row in rows:
            combined = (row["body"] or "") + "\n" + (row["ocr"] or "")
            hits = _hits(combined)
            if not hits:
                continue
            seen_ids.add(int(row["id"]))
            total_hits += len(hits)
            items.append(
                {
                    "id": int(row["id"]),
                    "name": row["name"],
                    "path": row["path"],
                    "category": row["category"],
                    "conv_label": row["conv_label"] or "",
                    "mtime": float(row["mtime"] or 0),
                    "hits": hits,
                }
            )
        # 只有 OCR 文字的图片：正文表里没有记录，单独补一遍
        sql = (
            "SELECT f.id, f.name, f.path, f.category, f.conv_label, f.mtime, m.ocr_text "
            "FROM media m JOIN files f ON f.id=m.file_id WHERE length(m.ocr_text)>8"
        )
        params = []
        if platform:
            sql += " AND f.platform=?"
            params.append(platform)
        sql += " ORDER BY f.mtime DESC LIMIT ?"
        params.append(max(1, min(20000, int(limit))))
        media_count = 0
        for row in conn.execute(sql, params).fetchall():
            media_count += 1
            file_id = int(row["id"])
            if file_id in seen_ids:
                continue
            hits = _hits(row["ocr_text"] or "")
            if not hits:
                continue
            total_hits += len(hits)
            items.append(
                {
                    "id": file_id,
                    "name": row["name"],
                    "path": row["path"],
                    "category": row["category"],
                    "conv_label": row["conv_label"] or "",
                    "mtime": float(row["mtime"] or 0),
                    "hits": hits,
                }
            )
        items.sort(key=lambda item: item["mtime"], reverse=True)
        items = items[:200]
        scanned = len(rows) + media_count
        return {
            "ok": True,
            "scanned": scanned,
            "files": len(items),
            "hits": total_hits,
            "items": items,
            "message": f"扫描 {scanned} 份文档与图片，" + (
                f"{len(items)} 份含敏感信息" if items else "没有发现身份证号 / 手机号 / 银行卡号"
            ),
        }
    finally:
        conn.close()


def tag_sensitive(ids: list[int]) -> dict:
    if not ids:
        return {"ok": False, "message": "没有选中的文件"}
    tagged = 0
    for file_id in ids[:500]:
        item = db.get_file(int(file_id))
        if not item:
            continue
        tags = [tag for tag in str(item.get("tags") or "").split(",") if tag.strip()]
        if "敏感" not in tags:
            tags.append("敏感")
        result = db.set_mark(int(file_id), tags=",".join(tags))
        if result.get("ok"):
            tagged += 1
    return {"ok": True, "tagged": tagged, "message": f"已给 {tagged} 个文件打上「敏感」标签"}
