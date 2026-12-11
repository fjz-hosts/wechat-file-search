"""聊天记录索引：消息入库、跨会话检索、上下文、附件关联与导出。

设计原则：
- 只读：消息来自 chat 模块（微信组件 / QQ 解密库），本模块只写自己的索引表；
- 增量：每个会话记录 last_ts，之后只补新消息；
- 可关：设置里关掉聊天索引后，只保留已有索引，不再后台写入；
- 导出不碰原库，产物写到用户选定目录。
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import html
import io
import os
import re
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Iterable

from . import chat, db, platforms, settings

MAX_MESSAGE_CHARS = 4000          # 单条消息入库上限
MAX_TEXT_STORE = 60000            # 导出时单条最多带多少字
DEFAULT_PER_SESSION = 300
DEFAULT_SESSION_LIMIT = 120

_FILE_RE = re.compile(
    r"([^\s\\/:*?\"<>|\r\n]{2,80}\.(?:docx?|xlsx?|pptx?|pdf|txt|csv|md|zip|rar|7z|"
    r"mp4|mov|avi|mkv|m4v|wmv|jpg|jpeg|png|gif|webp|bmp|heic|amr|silk|mp3|wav|m4a|aac))",
    re.I,
)
_KIND_CATEGORY = {
    "图片": "图片", "image": "图片",
    "视频": "视频", "video": "视频",
    "语音": "语音", "audio": "语音", "voice": "语音",
    "文件": "文档", "file": "文档",
}
_INDEX_LOCK = threading.Lock()


# ---------------------------------------------------------------- 基础工具


def _uid(platform: str, session: str, ts: float, sender: str, kind: str, text: str) -> str:
    raw = f"{platform}|{session}|{int(ts or 0)}|{sender}|{kind}|{text[:200]}"
    return hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:20]


def _df(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _ts_text(ts: float) -> str:
    try:
        return dt.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def _range(date_from: str, date_to: str) -> tuple[float, float]:
    lo = 0.0
    hi = time.time() + 86400 * 365
    try:
        if date_from:
            lo = dt.datetime.strptime(date_from, "%Y-%m-%d").timestamp()
        if date_to:
            hi = (dt.datetime.strptime(date_to, "%Y-%m-%d") + dt.timedelta(days=1)).timestamp()
    except ValueError:
        return 0.0, hi
    return lo, hi


def _safe_part(text: str) -> str:
    value = "".join("_" if ch in '<>:"/\\|?*\r\n\t' else ch for ch in str(text or "")).strip(" .")
    return value[:60] or "未命名"


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(1, 1000):
        candidate = path.with_name(f"{path.stem}({index}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem}_{int(time.time())}{path.suffix}")


def _fts_expr(q: str) -> str:
    from .text import query_expr

    return query_expr(q)


# ---------------------------------------------------------------- 索引任务


class IndexJob:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "running": False,
            "platform": "",
            "indexed": 0,
            "scanned": 0,
            "sessions": 0,
            "total_sessions": 0,
            "session": "",
            "message": "",
            "started": 0,
            "finished": 0,
            "skipped": 0,
            "linked": 0,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self._state)
        try:
            conn = db.connect()
            try:
                for platform in ("wechat", "qq"):
                    data[f"messages_{platform}"] = int(
                        conn.execute("SELECT COUNT(*) AS c FROM chat_msg WHERE platform=?", (platform,)).fetchone()["c"]
                    )
            finally:
                conn.close()
        except Exception:
            pass
        return data

    def start(self, force: bool = False, per_session: int = DEFAULT_PER_SESSION, limit_sessions: int = DEFAULT_SESSION_LIMIT) -> dict:
        with self._lock:
            if self._state["running"]:
                return {"ok": True, "running": True, "message": "正在建立聊天索引，请稍候", **self.snapshot()}
            platform = settings.current_platform()
            self._state.update(
                running=True, platform=platform, indexed=0, scanned=0, sessions=0,
                total_sessions=0, session="", message="正在读取会话…", started=time.time(),
                finished=0, skipped=0, linked=0,
            )
        threading.Thread(
            target=self._run,
            args=(platform, bool(force), max(20, min(500, int(per_session or DEFAULT_PER_SESSION))), max(1, min(500, int(limit_sessions or DEFAULT_SESSION_LIMIT)))),
            name="chat-index",
            daemon=True,
        ).start()
        return {"ok": True, "running": True, "message": "已开始建立聊天索引", **self.snapshot()}

    def _set(self, **fields) -> None:
        with self._lock:
            self._state.update(fields)

    def _bump(self, field: str, amount: int = 1) -> None:
        with self._lock:
            self._state[field] = int(self._state.get(field, 0)) + amount

    def _run(self, platform: str, force: bool, per_session: int, limit_sessions: int) -> None:
        indexed = 0
        try:
            with _INDEX_LOCK:
                status = chat.connect()
                if not status.get("ok"):
                    self._set(message=f"聊天库未连接：{status.get('message') or ''}")
                    return
                sessions = list(chat.sessions() or [])
                sessions.sort(key=lambda item: float(item.get("last_time") or 0), reverse=True)
                if limit_sessions:
                    sessions = sessions[:limit_sessions]
                self._set(total_sessions=len(sessions), message=f"准备索引 {len(sessions)} 个会话")
                labels = {str(item.get("username") or ""): str(item.get("name") or "") for item in sessions}
                for index, session in enumerate(sessions, 1):
                    key = str(session.get("username") or "")
                    if not key or key == "brandsessionholder":
                        continue
                    last_time = float(session.get("last_time") or 0)
                    self._set(session=labels.get(key) or key, sessions=index)
                    if not force and _already_indexed(platform, key, last_time):
                        self._bump("skipped")
                        continue
                    rows = chat.messages(key, limit=per_session)
                    if not rows:
                        continue
                    added, linked = _store_messages(platform, key, labels.get(key) or key, rows)
                    indexed += added
                    self._bump("indexed", added)
                    self._bump("scanned", len(rows))
                    self._bump("linked", linked)
                    _save_state(platform, key, last_time, len(rows))
                self._set(message=f"完成：新增 {indexed} 条消息")
        except Exception as exc:
            self._set(message=f"建立索引失败：{exc}")
        finally:
            self._set(running=False, finished=time.time(), session="")


_JOB: IndexJob | None = None


def job() -> IndexJob:
    global _JOB
    if _JOB is None:
        _JOB = IndexJob()
    return _JOB


def _already_indexed(platform: str, session: str, last_time: float) -> bool:
    if last_time <= 0:
        return False
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT last_ts FROM chat_index_state WHERE platform=? AND session=?", (platform, session)
        ).fetchone()
        return bool(row and float(row["last_ts"]) >= last_time - 1)
    finally:
        conn.close()


def _save_state(platform: str, session: str, last_time: float, count: int) -> None:
    conn = db.connect()
    try:
        conn.execute(
            """INSERT INTO chat_index_state(platform, session, last_ts, msg_count, indexed_at) VALUES(?,?,?,?,?)
               ON CONFLICT(platform, session) DO UPDATE SET
                 last_ts=MAX(last_ts, excluded.last_ts),
                 msg_count=msg_count + excluded.msg_count,
                 indexed_at=excluded.indexed_at""",
            (platform, session, float(last_time or 0), int(count or 0), time.time()),
        )
        conn.commit()
    finally:
        conn.close()


def _message_text(row: dict) -> tuple[str, str, float, str]:
    kind = str(row.get("type") or row.get("kind") or "消息")
    ts = float(row.get("create_time") or row.get("time") or 0)
    text = str(row.get("preview") or row.get("content") or row.get("text") or "")
    sender = str(row.get("sender_name") or row.get("sender") or row.get("talker") or "")
    if kind in ("文本", "text"):
        raw = str(row.get("content") or text)
        if raw and "<" not in raw[:2]:
            text = raw
    return _df(text)[:MAX_MESSAGE_CHARS], kind, ts, sender


def _store_messages(platform: str, session: str, label: str, rows: Iterable[dict]) -> tuple[int, int]:
    conn = db.connect()
    added = 0
    linked = 0
    try:
        from .text import tokens_text

        for row in rows:
            text, kind, ts, sender = _message_text(row)
            if not text and not kind:
                continue
            uid = _uid(platform, session, ts, sender, kind, text)
            cursor = conn.execute(
                """INSERT OR IGNORE INTO chat_msg(uid, platform, session, session_label, sender, ts, kind, text, has_file, indexed_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (uid, platform, session, label, sender, ts, kind, text, _looks_like_file(kind, text), time.time()),
            )
            if cursor.rowcount:
                added += 1
                conn.execute("DELETE FROM chat_fts WHERE uid=?", (uid,))
                conn.execute("INSERT INTO chat_fts(uid, text) VALUES(?,?)", (uid, tokens_text(text)))
            linked += _link_message(conn, platform, session, uid, kind, text, ts)
        conn.commit()
    finally:
        conn.close()
    return added, linked


def _looks_like_file(kind: str, text: str) -> bool:
    if kind in _KIND_CATEGORY:
        return True
    return bool(_FILE_RE.search(text or ""))


def _stamp_sender(conn, file_id: int, uid: str = "", sender: str = "") -> None:
    """把发送者回写到 files.sender，只在为空时写，避免多个来源互相覆盖。"""
    try:
        if not sender and uid:
            row = conn.execute("SELECT sender FROM chat_msg WHERE uid=?", (uid,)).fetchone()
            sender = str(row["sender"] or "") if row else ""
        if sender:
            conn.execute(
                "UPDATE files SET sender=? WHERE id=? AND (sender IS NULL OR sender='')",
                (str(sender)[:60], int(file_id)),
            )
    except Exception:
        pass


def _link_message(conn, platform: str, session: str, uid: str, kind: str, text: str, ts: float) -> int:
    """把消息里提到的文件名对到索引文件；图片/视频/语音再按「会话 + 时间」兜底。"""
    linked = 0
    names = {match.group(1) for match in _FILE_RE.finditer(text or "")}
    for name in list(names)[:5]:
        rows = conn.execute(
            "SELECT id, conv FROM files WHERE platform=? AND name=? LIMIT 8", (platform, name)
        ).fetchall()
        if not rows:
            continue
        same = next((row for row in rows if str(row["conv"] or "") == session), None)
        if same is not None:
            chosen = same
            confidence = 1.0
        else:
            # 同名的另一份文件可能属于别的会话；只有对方没有记录会话时才敢弱关联
            unknown = next((row for row in rows if not str(row["conv"] or "")), None)
            if unknown is None:
                continue
            chosen = unknown
            confidence = 0.7
        cursor = conn.execute(
            "INSERT OR IGNORE INTO file_msg(file_id, uid, confidence, created_at) VALUES(?,?,?,?)",
            (int(chosen["id"]), uid, confidence, time.time()),
        )
        if cursor.rowcount:
            _stamp_sender(conn, int(chosen["id"]), uid)
        linked += cursor.rowcount or 0
    if linked:
        return linked
    category = _KIND_CATEGORY.get(kind) or _KIND_CATEGORY.get(kind.lower())
    if not category or not ts:
        return 0
    rows = conn.execute(
        """SELECT id, conv, mtime FROM files
           WHERE platform=? AND category=? AND abs(mtime-?) <= 180
           ORDER BY abs(mtime-?) LIMIT 3""",
        (platform, category, ts, ts),
    ).fetchall()
    for row in rows:
        if row["conv"] and str(row["conv"]) != session:
            continue
        cursor = conn.execute(
            "INSERT OR IGNORE INTO file_msg(file_id, uid, confidence, created_at) VALUES(?,?,?,?)",
            (int(row["id"]), uid, 0.5, time.time()),
        )
        if cursor.rowcount:
            _stamp_sender(conn, int(row["id"]), uid)
        linked += cursor.rowcount or 0
    return linked


def link_missing_files(platform: str, limit: int = 2000) -> int:
    """扫描后补关联：新入库文件按「会话 + 时间窗」找已有消息。"""
    conn = db.connect()
    linked = 0
    try:
        rows = conn.execute(
            """SELECT f.id, f.category, f.mtime, f.conv FROM files f
               LEFT JOIN file_msg m ON m.file_id=f.id
               WHERE f.platform=? AND m.file_id IS NULL AND f.conv <> '' AND f.mtime > 0
               ORDER BY f.mtime DESC LIMIT ?""",
            (platform, limit),
        ).fetchall()
        for row in rows:
            kind = {"图片": "图片", "视频": "视频", "语音": "语音", "文档": "文件"}.get(str(row["category"]))
            if not kind:
                continue
            msg = conn.execute(
                """SELECT uid, sender FROM chat_msg WHERE platform=? AND session=? AND kind=?
                   AND abs(ts-?) <= 180 ORDER BY abs(ts-?) LIMIT 1""",
                (platform, row["conv"], kind, float(row["mtime"]), float(row["mtime"])),
            ).fetchone()
            if not msg:
                continue
            cursor = conn.execute(
                "INSERT OR IGNORE INTO file_msg(file_id, uid, confidence, created_at) VALUES(?,?,?,?)",
                (int(row["id"]), msg["uid"], 0.5, time.time()),
            )
            if cursor.rowcount:
                _stamp_sender(conn, int(row["id"]), sender=str(msg["sender"] or ""))
            linked += cursor.rowcount or 0
        conn.commit()
    finally:
        conn.close()
    return linked


# ---------------------------------------------------------------- 检索


def _where(platform: str, session: str, lo: float, hi: float, has_file: bool, sender: str = "") -> tuple[str, list[Any]]:
    where = ["m.platform = ?"]
    params: list[Any] = [platform]
    if session:
        where.append("(m.session = ? OR m.session_label LIKE ?)")
        params.extend([session, f"%{session}%"])
    if lo:
        where.append("m.ts >= ?")
        params.append(lo)
    if hi:
        where.append("m.ts <= ?")
        params.append(hi)
    if has_file:
        where.append("m.has_file = 1")
    if sender:
        where.append("m.sender LIKE ?")
        params.append(f"%{sender}%")
    return " AND ".join(where), params


def search(
    q: str,
    platform: str,
    session: str = "",
    date_from: str = "",
    date_to: str = "",
    has_file: bool = False,
    sender: str = "",
    page: int = 1,
    size: int = 30,
) -> dict:
    q = (q or "").strip()
    page = max(1, int(page or 1))
    size = max(1, min(100, int(size or 30)))
    offset = (page - 1) * size
    lo, hi = _range(date_from, date_to)
    where, params = _where(platform, session, lo, hi, has_file, sender)
    conn = db.connect()
    try:
        rows: list[Any] = []
        total = 0
        engine = "like"
        if q:
            expr = _fts_expr(q)
            if expr:
                try:
                    base = (
                        "FROM chat_fts JOIN chat_msg m ON m.uid = chat_fts.uid "
                        f"WHERE chat_fts MATCH ? AND {where}"
                    )
                    args = [expr, *params]
                    total = conn.execute(f"SELECT COUNT(*) AS c {base}", args).fetchone()["c"]
                    rows = conn.execute(
                        f"SELECT m.* {base} ORDER BY m.ts DESC LIMIT ? OFFSET ?", [*args, size, offset]
                    ).fetchall()
                    engine = "fts"
                except Exception:
                    rows, total = [], 0
            if not total:
                like = f"%{q}%"
                cond = f"m.text LIKE ? AND {where}"
                args = [like, *params]
                total = conn.execute(f"SELECT COUNT(*) AS c FROM chat_msg m WHERE {cond}", args).fetchone()["c"]
                rows = conn.execute(
                    f"SELECT m.* FROM chat_msg m WHERE {cond} ORDER BY m.ts DESC LIMIT ? OFFSET ?",
                    [*args, size, offset],
                ).fetchall()
                engine = "like"
        else:
            total = conn.execute(f"SELECT COUNT(*) AS c FROM chat_msg m WHERE {where}", params).fetchone()["c"]
            rows = conn.execute(
                f"SELECT m.* FROM chat_msg m WHERE {where} ORDER BY m.ts DESC LIMIT ? OFFSET ?",
                [*params, size, offset],
            ).fetchall()
        items = [_item(conn, row, q) for row in rows]
        facets = _facets(conn, where, params)
        return {
            "ok": True,
            "query": q,
            "total": total,
            "page": page,
            "size": size,
            "pages": (total + size - 1) // size if size else 0,
            "engine": engine,
            "items": items,
            "facets": facets,
            "platform": platform,
        }
    finally:
        conn.close()


def _item(conn, row, q: str = "") -> dict:
    text = str(row["text"] or "")
    files = [
        {"id": int(found["id"]), "name": found["name"], "category": found["category"]}
        for found in conn.execute(
            "SELECT f.id, f.name, f.category FROM file_msg m JOIN files f ON f.id=m.file_id WHERE m.uid=?",
            (row["uid"],),
        ).fetchall()
    ]
    return {
        "uid": row["uid"],
        "platform": row["platform"],
        "session": row["session"],
        "session_label": row["session_label"] or row["session"],
        "sender": row["sender"] or "",
        "ts": float(row["ts"] or 0),
        "ts_text": _ts_text(row["ts"]),
        "kind": row["kind"] or "",
        "text": text[:MAX_TEXT_STORE],
        "has_file": bool(row["has_file"]),
        "files": files,
    }


def _facets(conn, where: str, params: list[Any]) -> list[dict]:
    try:
        rows = conn.execute(
            f"""SELECT m.session, COALESCE(MAX(m.session_label), m.session) AS label, COUNT(*) AS c, MAX(m.ts) AS last
                FROM chat_msg m WHERE {where} GROUP BY m.session ORDER BY c DESC LIMIT 30""",
            params,
        ).fetchall()
        return [
            {"session": row["session"], "label": row["label"], "count": row["c"], "last": row["last"]}
            for row in rows
        ]
    except Exception:
        return []


def context(uid: str, before: int = 10, after: int = 10) -> dict:
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM chat_msg WHERE uid=?", (uid,)).fetchone()
        if not row:
            return {"ok": False, "message": "消息不在索引里，先建立或更新聊天索引"}
        before = max(1, min(50, int(before)))
        after = max(1, min(50, int(after)))
        prev_rows = conn.execute(
            "SELECT * FROM chat_msg WHERE platform=? AND session=? AND ts<=? ORDER BY ts DESC LIMIT ?",
            (row["platform"], row["session"], row["ts"], before + 1),
        ).fetchall()
        next_rows = conn.execute(
            "SELECT * FROM chat_msg WHERE platform=? AND session=? AND ts>? ORDER BY ts ASC LIMIT ?",
            (row["platform"], row["session"], row["ts"], after),
        ).fetchall()
        ordered = list(reversed(prev_rows)) + list(next_rows)
        return {
            "ok": True,
            "session": row["session"],
            "session_label": row["session_label"],
            "focus": uid,
            "messages": [_item(conn, item) for item in ordered],
        }
    finally:
        conn.close()


def decorate_messages(platform: str, session: str, rows: list[dict]) -> list[dict]:
    """给实时读取的消息补 uid 与附件，前端才能高亮和点开文件。"""
    if not rows:
        return rows
    conn = db.connect()
    try:
        for row in rows:
            text, kind, ts, sender = _message_text(row)
            uid = _uid(platform, session, ts, sender, kind, text)
            row["uid"] = uid
            row["files"] = [
                {"id": int(found["id"]), "name": found["name"], "category": found["category"]}
                for found in conn.execute(
                    "SELECT f.id, f.name, f.category FROM file_msg m JOIN files f ON f.id=m.file_id WHERE m.uid=?",
                    (uid,),
                ).fetchall()
            ]
    finally:
        conn.close()
    return rows


def messages_for_file(file_id: int) -> list[dict]:
    conn = db.connect()
    try:
        rows = conn.execute(
            """SELECT m.*, fm.confidence AS link_confidence
               FROM file_msg fm JOIN chat_msg m ON m.uid=fm.uid
               WHERE fm.file_id=? ORDER BY m.ts DESC LIMIT 20""",
            (int(file_id),),
        ).fetchall()
        items = []
        for row in rows:
            item = _item(conn, row)
            confidence = float(row["link_confidence"] or 0)
            item["confidence"] = confidence
            item["candidate"] = confidence < 0.9
            items.append(item)
        return items
    finally:
        conn.close()


def candidate_messages_for_file(file: dict, window: int = 600) -> list[dict]:
    """没有显式关联时，按会话 + 时间窗给「可能的来源消息」。"""
    conv = str(file.get("conv") or "")
    ts = float(file.get("mtime") or 0)
    if not conv or not ts:
        return []
    conn = db.connect()
    try:
        rows = conn.execute(
            """SELECT * FROM chat_msg WHERE platform=? AND session=? AND abs(ts-?) <= ?
               ORDER BY abs(ts-?) LIMIT 5""",
            (str(file.get("platform") or ""), conv, ts, float(window), ts),
        ).fetchall()
        return [{**_item(conn, row), "candidate": True} for row in rows]
    finally:
        conn.close()


def stats(platform: str = "") -> dict:
    conn = db.connect()
    try:
        where = " WHERE platform=?" if platform else ""
        params = [platform] if platform else []
        total = conn.execute("SELECT COUNT(*) AS c FROM chat_msg" + where, params).fetchone()["c"]
        sessions = conn.execute(
            "SELECT COUNT(DISTINCT session) AS c FROM chat_msg" + where, params
        ).fetchone()["c"]
        last = conn.execute("SELECT MAX(ts) AS t FROM chat_msg" + where, params).fetchone()["t"]
        rows = conn.execute(
            "SELECT platform, COUNT(*) AS c FROM chat_msg GROUP BY platform"
        ).fetchall()
        return {
            "messages": total,
            "sessions": sessions,
            "last": float(last or 0),
            "last_text": _ts_text(last or 0),
            "by_platform": {row["platform"]: row["c"] for row in rows},
        }
    finally:
        conn.close()


# ---------------------------------------------------------------- 导出


def export(
    platform: str,
    sessions: list[str],
    date_from: str,
    date_to: str,
    target: str,
    fmt: str = "html",
    zip_it: bool = False,
    include_attachments: bool = True,
) -> dict:
    raw_target = str(target or "").strip()
    if not raw_target:
        return {"ok": False, "message": "请选择导出位置"}
    target_path = Path(raw_target)
    try:
        target_path.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return {"ok": False, "message": f"无法写入导出目录：{exc}"}
    lo, hi = _range(date_from, date_to)
    conn = db.connect()
    try:
        where = ["platform = ?", "ts >= ?", "ts <= ?"]
        params: list[Any] = [platform, lo, hi]
        sessions = [item for item in (sessions or []) if item]
        if sessions:
            where.append("session IN (" + ",".join("?" for _ in sessions) + ")")
            params.extend(sessions)
        rows = conn.execute(
            "SELECT * FROM chat_msg WHERE " + " AND ".join(where) + " ORDER BY session, ts",
            params,
        ).fetchall()
        if not rows:
            return {"ok": False, "message": "这段时间没有可导出的消息"}
        grouped: dict[str, dict] = {}
        for row in rows:
            grouped.setdefault(row["session"], {"label": row["session_label"] or row["session"], "rows": []})["rows"].append(row)
        written: list[Path] = []
        attachments = 0
        attachment_rows: list[dict] = []
        work = target_path
        if zip_it:
            work = target_path / f"_chatseek_chat_{int(time.time())}"
            work.mkdir(parents=True, exist_ok=True)
        for session, group in grouped.items():
            label = _safe_part(group["label"])
            if fmt == "md":
                path = _unique(work / f"{label}.md")
                path.write_text(_markdown(group["label"], group["rows"]), encoding="utf-8")
            elif fmt == "txt":
                path = _unique(work / f"{label}.txt")
                path.write_text(_plain(group["label"], group["rows"]), encoding="utf-8")
            else:
                path = _unique(work / f"{label}.html")
                path.write_text(_html(group["label"], group["rows"]), encoding="utf-8")
            written.append(path)
            if include_attachments:
                attachments += _export_attachments(conn, session, group["rows"], work, attachment_rows)
        if attachment_rows:
            _write_manifest(work / "附件清单.csv", attachment_rows)
        if zip_it:
            archive = _unique(target_path / f"ChatSeek聊天导出_{time.strftime('%Y%m%d-%H%M')}.zip")
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
                for item in work.rglob("*"):
                    if item.is_file():
                        zf.write(item, item.relative_to(work))
            shutil.rmtree(work, ignore_errors=True)
            return {
                "ok": True, "target": str(archive), "zip": True,
                "sessions": len(grouped), "messages": len(rows), "attachments": attachments,
            }
        return {
            "ok": True, "target": str(target_path), "sessions": len(grouped),
            "messages": len(rows), "attachments": attachments,
            "files": [str(item) for item in written],
        }
    finally:
        conn.close()


def _plain(label: str, rows: Iterable[Any]) -> str:
    lines = [f"{label}", "=" * 40, ""]
    for row in rows:
        lines.append(f"[{_ts_text(row['ts'])}] {row['sender']}：{row['text']}")
    return "\n".join(lines)


def _markdown(label: str, rows: Iterable[Any]) -> str:
    lines = [f"# {label}", ""]
    for row in rows:
        lines.append(f"- **{_ts_text(row['ts'])} · {row['sender']}**：{row['text']}")
    return "\n".join(lines)


def _html(label: str, rows: Iterable[Any]) -> str:
    body = []
    for row in rows:
        body.append(
            '<div class="msg"><div class="meta">%s · %s</div><div class="text">%s</div></div>'
            % (html.escape(_ts_text(row["ts"])), html.escape(str(row["sender"])), html.escape(str(row["text"])))
        )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>{html.escape(label)}</title>
<style>
body{{font:14px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;max-width:860px;margin:32px auto;padding:0 18px;color:#1f2d26}}
h1{{font-size:20px;border-bottom:1px solid #e3ebe6;padding-bottom:10px}}
.msg{{padding:8px 0;border-bottom:1px dashed #eef3f0}}
.meta{{font-size:12px;color:#7b8b83;margin-bottom:3px}}
.text{{white-space:pre-wrap;word-break:break-word}}
</style>
<h1>{html.escape(label)}</h1>
{''.join(body)}
</html>"""


def _export_attachments(conn, session: str, rows: list[Any], work: Path, manifest: list[dict]) -> int:
    folder = work / "附件"
    folder.mkdir(parents=True, exist_ok=True)
    count = 0
    seen: set[int] = set()
    for row in rows:
        for found in conn.execute(
            "SELECT f.* FROM file_msg m JOIN files f ON f.id=m.file_id WHERE m.uid=?", (row["uid"],)
        ).fetchall():
            file_id = int(found["id"])
            if file_id in seen:
                continue
            seen.add(file_id)
            path = Path(str(found["path"] or ""))
            name = _safe_part(found["name"] or path.name)
            destination = _unique(folder / name)
            try:
                if found["category"] == "图片" and path.suffix.lower() == ".dat":
                    stamp = time.strftime("%Y%m%d_%H%M", time.localtime(float(found["mtime"] or 0)))
                    destination = _unique(folder / f"图片_{stamp}_{file_id}.jpg")
                    destination = _copy_wechat_image(path, destination, int(found["mtime"] or 0), file_id)
                elif path.is_file():
                    shutil.copy2(path, destination)
                else:
                    continue
            except Exception:
                continue
            count += 1
            manifest.append(
                {
                    "file": str(destination.relative_to(work)),
                    "name": found["name"],
                    "category": found["category"],
                    "time": _ts_text(found["mtime"]),
                    "conv": found["conv_label"] or found["conv"] or "",
                    "message_time": _ts_text(row["ts"]),
                    "sender": row["sender"],
                }
            )
    return count


def _copy_wechat_image(source: Path, destination: Path, mtime: float, file_id: int) -> Path:
    from . import imagecrypt

    key_hex = str(settings.load().get("image_key") or "")
    key = bytes.fromhex(key_hex) if len(key_hex) == 32 else None
    data, _ = imagecrypt.decode(source.read_bytes(), key)
    destination.write_bytes(data)
    return destination


def _write_manifest(path: Path, rows: list[dict]) -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["附件", "原文件名", "类型", "收到时间", "会话", "消息时间", "发送人"])
    for row in rows:
        writer.writerow([row["file"], row["name"], row["category"], row["time"], row["conv"], row["message_time"], row["sender"]])
    path.write_bytes(("\ufeff" + buffer.getvalue()).encode("utf-8"))
