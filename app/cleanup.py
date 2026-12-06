"""清理：逐字节校验重复文件，删除走系统回收站；附带零字节、陈旧大文件与缓存清理。"""
from __future__ import annotations

import ctypes
import hashlib
import os
import time
from ctypes import wintypes as wt
from pathlib import Path

from . import db, paths

CHUNK = 4 * 1024 * 1024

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


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _recycle(paths_to_delete: list[str]) -> tuple[int, list[str]]:
    """移到回收站。返回 (成功数, 失败路径)。"""
    ok, failed = 0, []
    existing = [p for p in paths_to_delete if Path(p).exists()]
    for path in paths_to_delete:
        if not Path(path).exists():
            failed.append(path)
    for i in range(0, len(existing), 32):
        batch = existing[i : i + 32]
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
        targets: list[tuple[int, str]] = []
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
            targets.append((file_id, str(path)))
        if not targets:
            continue
        ok_count, bad = _recycle([p for _, p in targets])
        good_ids = [fid for fid, p in targets if p not in bad]
        if good_ids:
            db.remove_files(good_ids)
            deleted += len(good_ids)
            kept += 1
            freed += keeper["size"] * len(good_ids)
        failed.extend(bad)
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


def cleanup_ids(ids: list[int]) -> dict:
    rows = []
    for file_id in ids:
        row = db.get_file(int(file_id))
        if row:
            rows.append(row)
    ok, failed = _recycle([r["path"] for r in rows])
    good = [r["id"] for r in rows if r["path"] not in failed]
    if good:
        db.remove_files(good)
    freed = sum(r["size"] for r in rows if r["path"] not in failed)
    return {"ok": True, "deleted": len(good), "freed": freed, "failed": failed}
