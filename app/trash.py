"""可撤销的清理：文件先进「隔离区」，而不是直接消失。

为什么要改：以前清理走系统回收站，空间立刻回收，但应用里没有清理记录，
用户想反悔只能自己去回收站翻。现在：
- 同一块盘的文件直接 move 到 <数据目录>/trash/<run_id>/，秒级完成、可原样还原；
- 跨盘的文件仍然走系统回收站（复制几个 GB 的视频不现实），记录里标注「需从
  回收站还原」；
- 每次清理写一条 cleanup_log（谁、什么时候、删了哪些、多大、能不能还原），
  界面上可以逐条还原或彻底删除；
- 隔离区只保留最近 20 次 / 30 天，避免自己变成新的空间黑洞。
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import time
import uuid
from ctypes import wintypes as wt
from pathlib import Path
from typing import Any, Iterable

from . import db, paths

KEEP_RUNS = 20
KEEP_DAYS = 30

FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("wFunc", wt.UINT),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", wt.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


def recycle(paths_to_delete: list[str]) -> tuple[int, list[str]]:
    """移到系统回收站。返回 (成功数, 失败路径)。"""
    ok, failed = 0, []
    existing = [p for p in paths_to_delete if Path(p).exists()]
    for path in paths_to_delete:
        if not Path(path).exists():
            failed.append(path)
    for index in range(0, len(existing), 32):
        batch = existing[index : index + 32]
        joined = "\0".join(batch) + "\0\0"
        op = _SHFILEOPSTRUCTW()
        op.wFunc = FO_DELETE
        op.pFrom = joined
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        try:
            code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        except Exception:
            code = -1
        if code == 0 and not op.fAnyOperationsAborted:
            ok += len(batch)
        else:
            failed.extend(batch)
    return ok, failed


def root() -> Path:
    path = paths.home_dir() / "trash"
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_dir(run_id: str) -> Path:
    return root() / run_id


def _same_volume(left: Path, right: Path) -> bool:
    try:
        return os.path.splitdrive(str(left))[0].lower() == os.path.splitdrive(str(right))[0].lower()
    except Exception:
        return False


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(1, 1000):
        candidate = path.with_name(f"{path.stem}({index}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem}_{int(time.time())}{path.suffix}")


def quarantine(rows: Iterable[dict], reason: str = "清理") -> dict:
    """把一批文件移入隔离区（跨盘退回收站）。返回 ok / failed / run。"""
    rows = [row for row in rows if row and row.get("path")]
    if not rows:
        return {"ok": True, "deleted": 0, "freed": 0, "failed": [], "run": None}

    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    target_root = run_dir(run_id)
    items: list[dict] = []
    failed: list[str] = []
    moved = 0
    freed = 0
    restorable = True

    for index, row in enumerate(rows, 1):
        source = Path(str(row["path"]))
        entry = {
            "file_id": row.get("id"),
            "name": row.get("name") or source.name,
            "original": str(source),
            "size": int(row.get("size") or 0),
            "category": row.get("category") or "",
            "action": "",
            "stored": "",
            "meta": {name: row.get(name) for name in db.FILE_SNAPSHOT_COLUMNS},
        }
        if not source.exists():
            entry["action"] = "missing"
            items.append(entry)
            failed.append(str(source))
            continue
        try:
            target_root.mkdir(parents=True, exist_ok=True)
            if _same_volume(source, paths.home_dir()):
                destination = target_root / f"{index:05d}_{source.name}"
                shutil.move(str(source), str(destination))
                entry["action"] = "quarantine"
                entry["stored"] = str(destination)
                moved += 1
                freed += entry["size"]
            else:
                # 跨盘：move 等于复制+删除，大文件代价太高，改为进回收站
                ok_count, bad = recycle([str(source)])
                if ok_count:
                    entry["action"] = "recycle"
                    moved += 1
                    freed += entry["size"]
                    restorable = False
                else:
                    entry["action"] = "failed"
                    failed.append(str(source))
        except Exception:
            entry["action"] = "failed"
            failed.append(str(source))
        items.append(entry)

    if moved:
        manifest = {
            "run_id": run_id,
            "created": time.time(),
            "reason": reason,
            "count": moved,
            "size": freed,
            "items": items,
        }
        try:
            (target_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        db.cleanup_log_add(run_id, reason, moved, freed, items, str(target_root), restorable)

    good_ids = [int(item["file_id"]) for item in items if item["action"] in ("quarantine", "recycle") and item.get("file_id")]
    if good_ids:
        db.detach_files(good_ids)
    prune()
    return {
        "ok": True,
        "deleted": moved,
        "freed": freed,
        "failed": failed,
        "run": run_id if moved else None,
        "restorable": restorable,
    }


def list_runs(limit: int = 20) -> list[dict]:
    return db.cleanup_log_list(limit)


def get_run(run_id: str) -> dict | None:
    row = db.cleanup_log_get(run_id)
    if not row:
        return None
    try:
        row["items"] = json.loads(row.get("items") or "[]")
    except Exception:
        row["items"] = []
    return row


def restore(run_id: str, file_ids: list[int] | None = None) -> dict:
    """把隔离区里的文件放回原位。返回还原成功的路径，供上层触发重新索引。"""
    run = get_run(run_id)
    if not run:
        return {"ok": False, "message": "没有找到这条清理记录"}
    wanted = set(int(x) for x in (file_ids or []))
    restored: list[str] = []
    skipped: list[str] = []
    changed = False
    for item in run["items"]:
        if not isinstance(item, dict) or item.get("action") != "quarantine":
            continue
        if wanted and int(item.get("file_id") or 0) not in wanted:
            continue
        stored = Path(str(item.get("stored") or ""))
        if not stored.is_file():
            skipped.append(f"{item.get('name')}：隔离区里的文件已经不在了")
            continue
        original = Path(str(item.get("original") or ""))
        try:
            original.parent.mkdir(parents=True, exist_ok=True)
            destination = _unique(original)
            shutil.move(str(stored), str(destination))
            restored.append(str(destination))
            item["action"] = "restored"
            item["stored"] = ""
            meta = item.get("meta")
            if isinstance(meta, dict):
                try:
                    db.insert_file_snapshot({**meta, "id": item.get("file_id")}, str(destination))
                except Exception:
                    pass
            changed = True
        except Exception as exc:
            skipped.append(f"{item.get('name')}：{exc}")

    if changed:
        remaining = sum(1 for item in run["items"] if isinstance(item, dict) and item.get("action") == "quarantine")
        db.cleanup_log_save_items(run_id, run["items"], int(run.get("restored") or 0) + len(restored))
        try:
            target = run_dir(run_id) / "manifest.json"
            if target.is_file():
                target.write_text(
                    json.dumps({**run, "items": run["items"]}, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            if not remaining:
                shutil.rmtree(run_dir(run_id), ignore_errors=True)
        except OSError:
            pass
    return {"ok": True, "restored": restored, "skipped": skipped}


def purge(run_id: str) -> dict:
    """彻底删除一次清理留下的隔离文件，空间真正回收。"""
    run = get_run(run_id)
    if not run:
        return {"ok": False, "message": "没有找到这条清理记录"}
    freed = 0
    directory = run_dir(run_id)
    if directory.is_dir():
        for path in directory.rglob("*"):
            try:
                if path.is_file():
                    freed += path.stat().st_size
            except OSError:
                pass
        shutil.rmtree(directory, ignore_errors=True)
    db.cleanup_log_delete(run_id)
    return {"ok": True, "freed": freed}


def prune(keep: int = KEEP_RUNS, days: int = KEEP_DAYS) -> None:
    """隔离区不能无限长大：只留最近若干次 / 若干天。"""
    try:
        rows = db.cleanup_log_list(limit=200)
    except Exception:
        return
    deadline = time.time() - days * 86400
    for index, row in enumerate(rows):
        too_many = index >= keep
        too_old = float(row.get("created") or 0) < deadline
        if not (too_many or too_old):
            continue
        try:
            shutil.rmtree(run_dir(str(row["run_id"])), ignore_errors=True)
            db.cleanup_log_delete(str(row["run_id"]))
        except Exception:
            continue
