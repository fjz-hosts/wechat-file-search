"""多设备索引合并：把本机索引导成一份轻量快照，另一台机器导入后能一起搜。

只导出元数据（文件名、大小、时间、会话、分类），不导出正文、不导出图片，
也不包含任何路径以外的隐私内容；导入后只用于「在另一台设备上找到过这个文件」
这类交叉检索，点开时仍以本机文件为准。
"""
from __future__ import annotations

import gzip
import json
import os
import socket
import time
from pathlib import Path

from . import __version__, db, settings

FIELDS = ("path", "platform", "account", "category", "ext", "name", "size", "mtime", "ym", "conv")


def device_name() -> str:
    try:
        host = socket.gethostname() or "本机"
    except Exception:
        host = "本机"
    return f"{host} · {settings.current_platform()}"


def export_snapshot(target: Path, platform: str = "") -> dict:
    """导出一个 .jsonl.gz；target 可以是目录或完整文件名。"""
    platform = platform or settings.current_platform()
    rows = _rows(platform)
    if target.suffix.lower() not in (".gz", ".jsonl"):
        target.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M")
        target = target / f"ChatSeek索引_{platform}_{stamp}.jsonl.gz"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(target, "wt", encoding="utf-8") as handle:
            header = {
                "_type": "chatseek-index",
                "version": __version__,
                "device": device_name(),
                "platform": platform,
                "exported_at": time.time(),
                "count": len(rows),
            }
            handle.write(json.dumps(header, ensure_ascii=False) + "\n")
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as exc:
        return {"ok": False, "message": f"导出失败：{exc}"}
    return {"ok": True, "path": str(target), "count": len(rows), "device": device_name()}


def _rows(platform: str) -> list[dict]:
    conn = db.connect()
    try:
        params = [platform] if platform else []
        where = " WHERE platform = ?" if platform else ""
        found = conn.execute(
            "SELECT path, platform, account, category, ext, name, size, mtime, ym, conv FROM files" + where,
            params,
        ).fetchall()
        return [{key: row[key] for key in FIELDS} for row in found]
    finally:
        conn.close()


def import_snapshot(source: Path) -> dict:
    if not source.is_file():
        return {"ok": False, "message": "快照文件不存在"}
    device = source.stem
    rows: list[dict] = []
    try:
        opener = gzip.open if source.suffix.lower() == ".gz" else open
        with opener(source, "rt", encoding="utf-8") as handle:
            for index, line in enumerate(handle):
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except Exception:
                    continue
                if index == 0 and data.get("_type") == "chatseek-index":
                    device = str(data.get("device") or device)
                    continue
                rows.append(data)
    except Exception as exc:
        return {"ok": False, "message": f"读取失败：{exc}"}
    if not rows:
        return {"ok": False, "message": "这个文件里没有可用的索引记录"}
    count = db.remote_replace(device, rows)
    return {"ok": True, "device": device, "count": count}


def remove_snapshot(device: str) -> dict:
    conn = db.connect()
    try:
        conn.execute("DELETE FROM remote_files WHERE device=?", (device,))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}
