"""SQLite 索引：文件元数据 + 正文全文索引（FTS5，中文按单字/二元组切分）。"""
from __future__ import annotations

import datetime as dt
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

from .paths import home_dir, index_db

_HASH_NAME = re.compile(r"^[0-9a-f]{32}", re.I)


def _display_name(name: str, category: str, mtime: float) -> str:
    """微信里图片/视频多为哈希文件名，界面上换成可读名字。"""
    if not _HASH_NAME.match(name):
        return name
    stamp = dt.datetime.fromtimestamp(mtime).strftime("%m-%d %H:%M") if mtime else ""
    if category == "图片":
        return f"图片 · {stamp}" if stamp else "图片"
    if category == "视频":
        return f"视频 · {stamp}" if stamp else "视频"
    if category == "语音":
        return f"语音 · {stamp}" if stamp else "语音"
    return name

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    root TEXT NOT NULL,
    account TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT 'wechat',
    category TEXT NOT NULL,
    ext TEXT,
    name TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    mtime REAL NOT NULL DEFAULT 0,
    ym TEXT,
    hash_head TEXT,
    thumb TEXT,
    cover TEXT,
    text_state TEXT NOT NULL DEFAULT 'none',
    text_len INTEGER NOT NULL DEFAULT 0,
    seen_at REAL NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_files_category ON files(category);
CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime);
CREATE INDEX IF NOT EXISTS idx_files_size ON files(size);
CREATE INDEX IF NOT EXISTS idx_files_root ON files(root);
CREATE INDEX IF NOT EXISTS idx_files_dup ON files(size, hash_head);

CREATE TABLE IF NOT EXISTS texts (
    file_id INTEGER PRIMARY KEY,
    body TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media (
    file_id INTEGER PRIMARY KEY,
    state TEXT NOT NULL DEFAULT 'pending',
    ocr_text TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0
);

CREATE VIRTUAL TABLE IF NOT EXISTS file_fts USING fts5(
    name_txt,
    body_txt,
    tokenize='unicode61'
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(index_db(), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """老版本索引库平滑升级：补平台列、封面列，不改动已有数据。"""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(files)")}
    additions = {
        "platform": "TEXT NOT NULL DEFAULT 'wechat'",
        "thumb": "TEXT",
        "cover": "TEXT",
    }
    for name, ddl in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE files ADD COLUMN {name} {ddl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_platform ON files(platform)")


def get_meta(key: str, default: str = "") -> str:
    conn = connect()
    try:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default
    finally:
        conn.close()


def set_media(file_id: int, state: str, ocr_text: str, width: int = 0, height: int = 0) -> None:
    conn = connect()
    try:
        conn.execute(
            """INSERT INTO media(file_id, state, ocr_text, width, height, updated_at) VALUES(?,?,?,?,?,?)
               ON CONFLICT(file_id) DO UPDATE SET state=excluded.state, ocr_text=excluded.ocr_text,
               width=excluded.width, height=excluded.height, updated_at=excluded.updated_at""",
            (file_id, state, (ocr_text or "")[:40000], width, height, time.time()),
        )
        row = conn.execute("SELECT name FROM files WHERE id=?", (file_id,)).fetchone()
        body = conn.execute("SELECT body FROM texts WHERE file_id=?", (file_id,)).fetchone()
        if row:
            from .text import tokens_text

            combined = (body["body"] if body else "") + "\n" + (ocr_text or "")
            conn.execute("DELETE FROM file_fts WHERE rowid=?", (file_id,))
            conn.execute(
                "INSERT INTO file_fts(rowid, name_txt, body_txt) VALUES(?,?,?)",
                (file_id, tokens_text(row["name"]), tokens_text(combined[:120000])),
            )
        conn.commit()
    finally:
        conn.close()


def media_info(file_id: int) -> dict:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM media WHERE file_id=?", (file_id,)).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


def set_meta(key: str, value: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        conn.commit()
    finally:
        conn.close()


def _range_ts(date_from: str, date_to: str) -> tuple[float, float] | None:
    try:
        start = dt.datetime.strptime(date_from, "%Y-%m-%d") if date_from else None
        end = dt.datetime.strptime(date_to, "%Y-%m-%d") if date_to else None
    except ValueError:
        return None
    lo = start.timestamp() if start else 0
    hi = (end + dt.timedelta(days=1)).timestamp() if end else time.time() + 86400 * 365
    return lo, hi


_SORTS = {
    "mtime_desc": "f.mtime DESC",
    "mtime_asc": "f.mtime ASC",
    "size_desc": "f.size DESC",
    "size_asc": "f.size ASC",
}


def _filters(q: str, category: str, date_from: str, date_to: str, platform: str = "") -> tuple[str, list[Any]]:
    where = []
    params: list[Any] = []
    if platform:
        where.append("f.platform = ?")
        params.append(platform)
    if category and category != "全部":
        where.append("f.category = ?")
        params.append(category)
    rng = _range_ts(date_from, date_to)
    if rng:
        where.append("f.mtime >= ? AND f.mtime <= ?")
        params.extend(rng)
    return (" AND ".join(where), params)


def search(
    q: str,
    category: str = "",
    date_from: str = "",
    date_to: str = "",
    sort: str = "relevance",
    page: int = 1,
    size: int = 30,
    platform: str = "",
) -> dict:
    from .text import loose_expr, query_expr

    q = (q or "").strip()
    page = max(1, int(page or 1))
    size = max(1, min(100, int(size or 30)))
    offset = (page - 1) * size
    order = _SORTS.get(sort, "f.mtime DESC")
    where, params = _filters(q, category, date_from, date_to, platform)

    conn = connect()
    try:
        rows: list[sqlite3.Row] = []
        total = 0
        used = "like"
        if q:
            expr = query_expr(q)
            if expr:
                try:
                    rows, total = _fts_page(conn, expr, where, params, order, sort, size, offset, q)
                    used = "fts"
                except sqlite3.OperationalError:
                    rows, total = [], 0
                if total == 0:
                    loose = loose_expr(q)
                    try:
                        rows, total = _fts_page(conn, loose, where, params, order, sort, size, offset, q)
                        used = "fts_loose"
                    except sqlite3.OperationalError:
                        rows, total = [], 0
                if total == 0:
                    rows, total = _like_page(conn, q, where, params, order, size, offset)
                    used = "like"
        else:
            count_sql = "SELECT COUNT(*) AS c FROM files f" + (" WHERE " + where if where else "")
            total = conn.execute(count_sql, params).fetchone()["c"]
            sql = f"SELECT f.* FROM files f {'WHERE ' + where if where else ''} ORDER BY {order} LIMIT ? OFFSET ?"
            rows = conn.execute(sql, [*params, size, offset]).fetchall()

        items = [_row_to_item(conn, row, q) for row in rows]
        return {
            "query": q,
            "total": total,
            "page": page,
            "size": size,
            "pages": (total + size - 1) // size,
            "engine": used,
            "items": items,
        }
    finally:
        conn.close()


def _fts_page(conn, expr, where, params, order, sort, size, offset, raw_q):
    where_full = ("WHERE file_fts MATCH ?" + (" AND " + where if where else ""))
    args = [expr, *params]
    total = conn.execute(
        f"SELECT COUNT(*) AS c FROM file_fts JOIN files f ON f.id = file_fts.rowid {where_full}",
        args,
    ).fetchone()["c"]
    if not total:
        return [], 0
    name_boost = "CASE WHEN f.name LIKE ? THEN 0 ELSE 1 END"
    if sort in _SORTS:
        order_sql = f"{order}, rank"
    else:
        order_sql = f"{name_boost} ASC, rank ASC, f.mtime DESC"
        args = [*args, f"%{raw_q}%"]
    sql = (
        f"SELECT f.*, bm25(file_fts, 4.0, 1.0) AS rank "
        f"FROM file_fts JOIN files f ON f.id = file_fts.rowid "
        f"{where_full} ORDER BY {order_sql} LIMIT ? OFFSET ?"
    )
    rows = conn.execute(sql, [*args, size, offset]).fetchall()
    return rows, total


def _like_page(conn, q, where, params, order, size, offset):
    like = f"%{q}%"
    where_full = ("WHERE (f.name LIKE ? OR t.body LIKE ?)" + (" AND " + where if where else ""))
    args = [like, like, *params]
    total = conn.execute(
        f"SELECT COUNT(*) AS c FROM files f LEFT JOIN texts t ON t.file_id=f.id {where_full}", args
    ).fetchone()["c"]
    sql = (
        f"SELECT f.* FROM files f LEFT JOIN texts t ON t.file_id=f.id {where_full} "
        f"ORDER BY CASE WHEN f.name LIKE ? THEN 0 ELSE 1 END, {order} LIMIT ? OFFSET ?"
    )
    rows = conn.execute(sql, [*args, like, size, offset]).fetchall()
    return rows, total


def _snippet(body: str, q: str, width: int = 60) -> str:
    if not body:
        return ""
    terms = [t for t in (q or "").replace("\n", " ").split() if t]
    if not terms:
        terms = [q] if q else []
    pos = -1
    hit = ""
    for term in terms:
        idx = body.lower().find(term.lower())
        if idx >= 0 and (pos < 0 or idx < pos):
            pos = idx
            hit = term
    if pos < 0:
        return body[: width * 2].replace("\n", " ").strip()
    start = max(0, pos - width)
    end = min(len(body), pos + len(hit) + width)
    text = body[start:end].replace("\n", " ")
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(body) else ""
    return f"{prefix}{text}{suffix}"


def _row_to_item(conn, row, q: str = "") -> dict:
    body = ""
    try:
        found = conn.execute("SELECT body FROM texts WHERE file_id=?", (row["id"],)).fetchone()
        body = found["body"] if found else ""
    except Exception:
        body = ""
    path = Path(row["path"])
    cover = str(row["cover"] or "") if "cover" in row.keys() else ""
    if cover and not Path(cover).exists():
        cover = ""
    if not cover and row["category"] == "视频":
        cached = home_dir() / "media" / "thumb" / f"v{row['id']}.jpg"
        if cached.exists():
            cover = str(cached)
        else:
            for suffix in (".jpg", "_thumb.jpg", ".png"):
                candidate = path.with_suffix(suffix) if suffix.startswith(".") else path.with_name(path.stem + suffix)
                if candidate.exists():
                    cover = str(candidate)
                    break
    thumb = str(row["thumb"] or "") if "thumb" in row.keys() else ""
    if thumb and not Path(thumb).exists():
        thumb = ""
    if not thumb and row["category"] == "图片":
        cached = home_dir() / "media" / "thumb" / f"{row['id']}.jpg"
        if cached.exists():
            thumb = str(cached)
    return {
        "id": row["id"],
        "name": row["name"],
        "display_name": _display_name(row["name"], row["category"], row["mtime"]),
        "path": row["path"],
        "dir": str(path.parent),
        "ext": row["ext"],
        "category": row["category"],
        "platform": row["platform"] if "platform" in row.keys() else "wechat",
        "size": row["size"],
        "mtime": row["mtime"],
        "mtime_text": dt.datetime.fromtimestamp(row["mtime"]).strftime("%Y-%m-%d %H:%M") if row["mtime"] else "",
        "account": row["account"],
        "root": row["root"],
        "ym": row["ym"],
        "has_text": bool(row["text_len"]),
        "text_state": row["text_state"],
        "snippet": _snippet(body, q),
        "cover": cover,
        "thumb": thumb,
    }


def get_file(file_id: int) -> dict | None:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
        if not row:
            return None
        item = _row_to_item(conn, row)
        body = conn.execute("SELECT body FROM texts WHERE file_id=?", (file_id,)).fetchone()
        item["body"] = body["body"] if body else ""
        media = conn.execute("SELECT * FROM media WHERE file_id=?", (file_id,)).fetchone()
        if media:
            item["ocr_text"] = media["ocr_text"]
            item["media_state"] = media["state"]
            item["width"] = media["width"]
            item["height"] = media["height"]
        return item
    finally:
        conn.close()


def snippet_for(item: dict, q: str) -> str:
    conn = connect()
    try:
        row = conn.execute("SELECT body FROM texts WHERE file_id=?", (item["id"],)).fetchone()
        body = row["body"] if row else ""
        return _snippet(body, q)
    finally:
        conn.close()


def stats(platform: str = "") -> dict:
    conn = connect()
    where = " WHERE platform = ?" if platform else ""
    params = [platform] if platform else []
    try:
        total = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(size),0) AS s FROM files" + where, params
        ).fetchone()
        by_cat = [
            {"category": r["category"], "count": r["c"], "size": r["s"]}
            for r in conn.execute(
                "SELECT category, COUNT(*) AS c, COALESCE(SUM(size),0) AS s FROM files"
                + where
                + " GROUP BY category ORDER BY c DESC",
                params,
            )
        ]
        by_account = [
            {"account": r["account"], "count": r["c"], "size": r["s"]}
            for r in conn.execute(
                "SELECT account, COUNT(*) AS c, COALESCE(SUM(size),0) AS s FROM files"
                + where
                + " GROUP BY account ORDER BY c DESC",
                params,
            )
        ]
        by_root = [
            {"root": r["root"], "count": r["c"], "size": r["s"]}
            for r in conn.execute(
                "SELECT root, COUNT(*) AS c, COALESCE(SUM(size),0) AS s FROM files"
                + where
                + " GROUP BY root ORDER BY c DESC",
                params,
            )
        ]
        text_count = conn.execute(
            "SELECT COUNT(*) AS c FROM files WHERE text_len > 0" + (" AND platform = ?" if platform else ""),
            params,
        ).fetchone()["c"]
        ocr_count = conn.execute(
            "SELECT COUNT(*) AS c FROM media m JOIN files f ON f.id=m.file_id WHERE m.ocr_text <> ''"
            + (" AND f.platform = ?" if platform else ""),
            params,
        ).fetchone()["c"]
        image_done = conn.execute(
            "SELECT COUNT(*) AS c FROM media m JOIN files f ON f.id=m.file_id WHERE m.state IN ('ok','fail')"
            + (" AND f.platform = ?" if platform else ""),
            params,
        ).fetchone()["c"]
        last_scan = conn.execute("SELECT value FROM meta WHERE key=?", (f"last_scan:{platform}" if platform else "last_scan",)).fetchone()
        last_scan_text = conn.execute(
            "SELECT value FROM meta WHERE key=?", (f"last_scan_text:{platform}" if platform else "last_scan_text",)
        ).fetchone()
        if platform == "wechat" and not last_scan:
            last_scan = conn.execute("SELECT value FROM meta WHERE key='last_scan'").fetchone()
        if platform == "wechat" and not last_scan_text:
            last_scan_text = conn.execute("SELECT value FROM meta WHERE key='last_scan_text'").fetchone()
        return {
            "platform": platform,
            "total": total["c"],
            "total_size": total["s"],
            "by_category": by_cat,
            "by_account": by_account,
            "by_root": by_root,
            "text_indexed": text_count,
            "ocr_indexed": ocr_count,
            "media_done": image_done,
            "last_scan": float(last_scan["value"]) if last_scan else 0,
            "last_scan_text": last_scan_text["value"] if last_scan_text else "",
        }
    finally:
        conn.close()


def remove_files(ids: list[int]) -> None:
    if not ids:
        return
    conn = connect()
    try:
        marks = ",".join("?" for _ in ids)
        conn.execute(f"DELETE FROM texts WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM media WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM file_fts WHERE rowid IN ({marks})", ids)
        conn.execute(f"DELETE FROM files WHERE id IN ({marks})", ids)
        conn.commit()
    finally:
        conn.close()


def files_where(where: str, limit: int = 200, platform: str = "") -> list[dict]:
    conn = connect()
    try:
        clause = where + (" AND platform = ?" if platform else "")
        params: list[Any] = [platform] if platform else []
        rows = conn.execute(
            f"SELECT * FROM files WHERE {clause} ORDER BY size DESC LIMIT ?", [*params, limit]
        ).fetchall()
        return [_row_to_item(conn, r) for r in rows]
    finally:
        conn.close()


def duplicates(limit: int = 200, platform: str = "") -> dict:
    conn = connect()
    try:
        platform_sql = " AND platform = ?" if platform else ""
        params: list[Any] = [platform] if platform else []
        groups = conn.execute(
            f"""
            SELECT size, hash_head, COUNT(*) AS c
            FROM files
            WHERE size > 0 AND hash_head IS NOT NULL AND hash_head <> ''{platform_sql}
            GROUP BY size, hash_head
            HAVING COUNT(*) > 1
            ORDER BY (COUNT(*) - 1) * size DESC
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
        result = []
        for group in groups:
            members = conn.execute(
                "SELECT * FROM files WHERE size=? AND hash_head=?" + platform_sql + " ORDER BY mtime ASC",
                [group["size"], group["hash_head"], *params],
            ).fetchall()
            items = []
            for row in members:
                items.append(
                    {
                        "id": row["id"],
                        "name": row["name"],
                        "display_name": _display_name(row["name"], row["category"], row["mtime"]),
                        "path": row["path"],
                        "dir": str(Path(row["path"]).parent),
                        "mtime": row["mtime"],
                        "mtime_text": dt.datetime.fromtimestamp(row["mtime"]).strftime("%Y-%m-%d %H:%M")
                        if row["mtime"]
                        else "",
                        "size": row["size"],
                        "category": row["category"],
                    }
                )
            result.append(
                {
                    "size": group["size"],
                    "count": group["c"],
                    "wasted": group["size"] * (group["c"] - 1),
                    "items": items,
                }
            )
        wasted = sum(g["wasted"] for g in result)
        return {"groups": result, "group_count": len(result), "wasted": wasted}
    finally:
        conn.close()


def timeline(platform: str = "") -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT substr(ym, 1, 7) AS ym, COUNT(*) AS c, COALESCE(SUM(size),0) AS s
            FROM files WHERE ym <> ''""" + (" AND platform = ?" if platform else "") + """
            GROUP BY ym ORDER BY ym DESC LIMIT 12
            """,
            [platform] if platform else [],
        ).fetchall()
        return [{"ym": r["ym"], "count": r["c"], "size": r["s"]} for r in rows]
    finally:
        conn.close()


def all_files() -> Iterable[sqlite3.Row]:
    conn = connect()
    try:
        yield from conn.execute("SELECT id, path, size, mtime FROM files").fetchall()
    finally:
        conn.close()
