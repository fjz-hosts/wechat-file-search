"""扫描入库：后台线程建索引，可断点续跑、可取消、不阻塞界面。"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from . import db, detect, platforms, settings
from .text import MAX_ANY_BYTES, archive_entries, extract

_WRITE_LOCK = threading.RLock()


def _head_hash(path: str, size: int) -> str:
    """size + 前 1MB 的 MD5，用来识别重复文件（同一文件换目录也认得）。"""
    digest = hashlib.md5()
    try:
        with open(path, "rb") as fh:
            remaining = min(size, 1024 * 1024)
            while remaining > 0:
                chunk = fh.read(min(262144, remaining))
                if not chunk:
                    break
                digest.update(chunk)
                remaining -= len(chunk)
    except Exception:
        return ""
    return digest.hexdigest()


class ScanJob:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._state: dict[str, Any] = self._idle()

    @staticmethod
    def _idle() -> dict[str, Any]:
        return {
            "running": False,
            "stage": "idle",
            "platform": "",
            "total": 0,
            "done": 0,
            "current": "",
            "started_at": 0,
            "finished_at": 0,
            "added": 0,
            "updated": 0,
            "removed": 0,
            "text_ok": 0,
            "text_skipped": 0,
            "errors": [],
            "message": "",
            "percent": 0,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self._state)
            data["errors"] = list(self._state["errors"])[-6:]
            total = data.get("total") or 0
            done = data.get("done") or 0
            if data["stage"] == "index" and total:
                data["percent"] = min(99, int(done * 100 / total))
            elif data["stage"] == "done":
                data["percent"] = 100
            else:
                data["percent"] = 0
            return data

    def _patch(self, **kwargs) -> None:
        with self._lock:
            self._state.update(kwargs)

    def _error(self, message: str) -> None:
        with self._lock:
            errors = self._state["errors"]
            errors.append(message)
            if len(errors) > 40:
                del errors[:-40]

    def start(self, full: bool = False, platform: str | None = None) -> dict[str, Any]:
        platform_key = platforms.normalize(platform or settings.current_platform())
        with self._lock:
            if self._state["running"]:
                return {"ok": False, "message": "扫描已在进行中"}
            self._state = self._idle()
            self._state.update(
                {
                    "running": True,
                    "stage": "prepare",
                    "platform": platform_key,
                    "started_at": time.time(),
                    "message": f"正在探测{platforms.label(platform_key)}数据目录…",
                }
            )
            self._cancel.clear()
            self._thread = threading.Thread(
                target=self._run, args=(full, platform_key), name="wxs-scan", daemon=True
            )
            self._thread.start()
        return {"ok": True}

    def cancel(self) -> dict[str, Any]:
        self._cancel.set()
        with self._lock:
            if self._state["running"]:
                self._state["message"] = "正在停止…"
        return {"ok": True}

    # ------------------------------------------------------------- 主流程
    def _run(self, full: bool, platform_key: str) -> None:
        conn = db.connect()
        try:
            roots = detect.discover(platform_key)
            if not roots:
                self._patch(
                    running=False,
                    stage="error",
                    message=f"没有找到{platforms.label(platform_key)}数据目录，可在设置里手动添加",
                    finished_at=time.time(),
                )
                return

            self._patch(
                stage="enumerate",
                message=f"正在枚举 {len(roots)} 个{platforms.label(platform_key)}数据目录…",
            )
            entries: list[dict] = []
            for root in roots:
                if self._cancel.is_set():
                    break
                root_path = Path(root["path"])
                for account in root["accounts"]:
                    try:
                        for meta in detect.iter_files(root_path, account, root["version"], platform_key):
                            entries.append(meta)
                            if len(entries) % 400 == 0:
                                self._patch(current=str(Path(meta["path"]).parent), total=len(entries))
                    except Exception as exc:
                        self._error(f"枚举失败 {root_path}\\{account}：{exc}")
                        continue

            if self._cancel.is_set():
                self._patch(running=False, stage="cancelled", message="已取消", finished_at=time.time())
                return

            total = len(entries)
            self._patch(stage="index", total=total, done=0, message=f"共 {total} 个文件，开始建立索引")
            self._labels = self._conv_labels(platform_key)
            scanned_roots = {os.path.normcase(r["path"]) for r in roots}
            seen: set[str] = set()

            for index, meta in enumerate(entries, 1):
                if self._cancel.is_set():
                    self._patch(running=False, stage="cancelled", message="已取消", finished_at=time.time())
                    return
                try:
                    self._index_one(conn, meta, seen, full, platform_key)
                except Exception as exc:
                    self._error(f"{meta['name']}：{exc}")
                if index % 25 == 0 or index == total:
                    self._patch(
                        done=index,
                        current=meta["path"],
                        percent=min(99, int(index * 100 / total)) if total else 0,
                    )
                    if index % 200 == 0:
                        conn.commit()

            conn.commit()
            self._prune(conn, scanned_roots, seen, platform_key)

            now = time.time()
            text = dt.datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M")
            db.set_meta(f"last_scan:{platform_key}", str(now))
            db.set_meta(f"last_scan_text:{platform_key}", text)
            if platform_key == "wechat":
                db.set_meta("last_scan", str(now))
                db.set_meta("last_scan_text", text)
            with self._lock:
                summary = f"索引完成：新增 {self._state['added']} · 更新 {self._state['updated']} · 移除 {self._state['removed']}"
            self._patch(running=False, stage="done", done=total, percent=100, message=summary, finished_at=now)
            try:
                from . import chatindex

                chatindex.link_missing_files(platform_key)
            except Exception:
                pass
            try:
                if settings.load().get("auto_enrich", True):
                    from . import enrich

                    enrich.job().start(try_key=False)
            except Exception:
                pass
        except Exception as exc:
            self._error(f"扫描失败：{exc}")
            with self._lock:
                detail = traceback.format_exc(limit=3)
            self._patch(running=False, stage="error", message=f"扫描失败：{exc}", finished_at=time.time())
            _log(detail)
        finally:
            conn.close()

    def _conv_labels(self, platform_key: str) -> dict[str, str]:
        """会话目录哈希 → 可读名字。聊天库可用时映射一次并缓存 12 小时。"""
        if platform_key != "wechat":
            return {}
        cache_key = "conv_labels:wechat"
        cached = ""
        try:
            cached = db.get_meta(cache_key, "")
        except Exception:
            cached = ""
        if cached:
            try:
                data = json.loads(cached)
                stamp = float(data.get("ts") or 0)
                if time.time() - stamp < 12 * 3600 and isinstance(data.get("map"), dict):
                    return {str(k): str(v) for k, v in data["map"].items()}
            except Exception:
                pass
        labels: dict[str, str] = {}
        try:
            from . import chat

            if chat.connect().get("ok"):
                for session in chat.sessions() or []:
                    username = str(session.get("username") or "").strip()
                    if not username:
                        continue
                    name = str(session.get("name") or username)
                    labels[hashlib.md5(username.encode("utf-8")).hexdigest()] = name
        except Exception:
            labels = {}
        if labels:
            try:
                db.set_meta(cache_key, json.dumps({"ts": time.time(), "map": labels}, ensure_ascii=False))
            except Exception:
                pass
        return labels

    def _index_one(self, conn, meta: dict, seen: set[str], full: bool, platform_key: str) -> None:
        path = meta["path"]
        key = os.path.normcase(path)
        seen.add(key)

        row = conn.execute(
            "SELECT id, size, mtime, text_state, hash_head FROM files WHERE path=?", (path,)
        ).fetchone()
        unchanged = (
            row is not None
            and not full
            and int(row["size"]) == int(meta["size"])
            and abs(float(row["mtime"]) - float(meta["mtime"])) < 1.0
        )
        if unchanged:
            return

        size = int(meta["size"])
        hash_head = ""
        if 0 < size <= MAX_ANY_BYTES:
            hash_head = _head_hash(path, size)

        body = ""
        state = "none"
        if meta["category"] == "文档":
            body, state = extract(path, size)

        # 压缩包内文件名：只读目录，不解压，失败不影响入库
        entries: list[dict] = []
        if Path(path).suffix.lower() in {".zip"}:
            entries = archive_entries(path)

        conv = str(meta.get("conv") or "")
        labels = getattr(self, "_labels", None) or {}
        conv_label = labels.get(conv, "") if conv else ""

        with _WRITE_LOCK:
            if row is None:
                cur = conn.execute(
                    """INSERT INTO files(path, root, account, platform, category, ext, name, size, mtime, ym, hash_head, thumb, cover, text_state, text_len, seen_at, conv, conv_label)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        path,
                        meta["root"],
                        meta["account"],
                        platform_key,
                        meta["category"],
                        meta["ext"],
                        meta["name"],
                        size,
                        meta["mtime"],
                        meta["ym"],
                        hash_head,
                        meta.get("thumb") or "",
                        meta.get("cover") or "",
                        state,
                        len(body),
                        time.time(),
                        conv,
                        conv_label,
                    ),
                )
                file_id = cur.lastrowid
                self._bump("added")
            else:
                file_id = row["id"]
                conn.execute(
                    """UPDATE files SET root=?, account=?, platform=?, category=?, ext=?, name=?, size=?, mtime=?, ym=?,
                       hash_head=?, thumb=?, cover=?, text_state=?, text_len=?, seen_at=?, conv=?, conv_label=? WHERE id=?""",
                    (
                        meta["root"],
                        meta["account"],
                        platform_key,
                        meta["category"],
                        meta["ext"],
                        meta["name"],
                        size,
                        meta["mtime"],
                        meta["ym"],
                        hash_head or row["hash_head"] or "",
                        meta.get("thumb") or "",
                        meta.get("cover") or "",
                        state,
                        len(body),
                        time.time(),
                        conv,
                        conv_label,
                        file_id,
                    ),
                )
                self._bump("updated")

            conn.execute("DELETE FROM texts WHERE file_id=?", (file_id,))
            if body:
                conn.execute(
                    "INSERT INTO texts(file_id, body) VALUES(?,?)", (file_id, body[:60000])
                )
            conn.execute("DELETE FROM archive_entry WHERE file_id=?", (file_id,))
            # 内容变了，旧向量作废，等语义索引重建时补
            conn.execute("DELETE FROM vec WHERE file_id=?", (file_id,))
            if entries:
                conn.executemany(
                    "INSERT OR IGNORE INTO archive_entry(file_id, entry, size) VALUES(?,?,?)",
                    [(file_id, entry["entry"], entry["size"]) for entry in entries],
                )
            db._write_fts(conn, file_id, meta["name"], body)

        if body and state in {"ok", "partial", "conv"}:
            self._bump("text_ok")
        elif meta["category"] == "文档":
            self._bump("text_skipped")

    def _bump(self, field: str, amount: int = 1) -> None:
        with self._lock:
            self._state[field] = int(self._state.get(field, 0)) + amount

    def _prune(self, conn, scanned_roots: set[str], seen: set[str], platform_key: str = "wechat") -> None:
        rows = conn.execute(
            "SELECT id, path, root FROM files WHERE platform=?", (platform_key,)
        ).fetchall()
        remove_ids = []
        for row in rows:
            if os.path.normcase(row["root"]) not in scanned_roots:
                continue
            if os.path.normcase(row["path"]) not in seen:
                remove_ids.append(row["id"])
        for file_id in remove_ids:
            conn.execute("DELETE FROM files WHERE id=?", (file_id,))
            conn.execute("DELETE FROM texts WHERE file_id=?", (file_id,))
            conn.execute("DELETE FROM file_fts WHERE rowid=?", (file_id,))
            conn.execute("DELETE FROM py_fts WHERE rowid=?", (file_id,))
            conn.execute("DELETE FROM archive_entry WHERE file_id=?", (file_id,))
            conn.execute("DELETE FROM vec WHERE file_id=?", (file_id,))
        if remove_ids:
            conn.commit()
            with self._lock:
                self._state["removed"] = len(remove_ids)
            _log(f"清理失效索引 {len(remove_ids)} 条")


_JOB: ScanJob | None = None


def job() -> ScanJob:
    global _JOB
    if _JOB is None:
        _JOB = ScanJob()
    return _JOB


def _log(message: str) -> None:
    try:
        from .paths import log_dir

        with open(log_dir() / "scan.log", "a", encoding="utf-8") as fh:
            fh.write(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {message}\n")
    except Exception:
        pass

