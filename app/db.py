"""SQLite 索引：文件元数据 + 正文全文索引（FTS5，中文按单字/二元组切分）。"""
from __future__ import annotations

import datetime as dt
import json
import os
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
    seen_at REAL NOT NULL DEFAULT 0,
    conv TEXT,
    conv_label TEXT,
    state TEXT NOT NULL DEFAULT 'alive'
);

CREATE INDEX IF NOT EXISTS idx_files_category ON files(category);
CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime);
CREATE INDEX IF NOT EXISTS idx_files_size ON files(size);
CREATE INDEX IF NOT EXISTS idx_files_root ON files(root);
CREATE INDEX IF NOT EXISTS idx_files_dup ON files(size, hash_head);
-- 平台/会话索引不能在这里建：老库的 files 表还没有 platform/conv 列，
-- 必须先由 _migrate() 补列，否则启动时报 "no such column: conv"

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

-- 拼音索引：rowid = files.id，只放汉字转出的拼音 token（ascii 分词）
CREATE VIRTUAL TABLE IF NOT EXISTS py_fts USING fts5(
    py,
    tokenize='ascii'
);

-- 压缩包条目：zip 里的文件名也进检索，详情页可展开看清单
CREATE TABLE IF NOT EXISTS archive_entry (
    file_id INTEGER NOT NULL,
    entry TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(file_id, entry)
);
CREATE INDEX IF NOT EXISTS idx_archive_file ON archive_entry(file_id);

-- 收藏 / 标签 / 备注：只存本机，可整体导出成 JSON 同步到别的设备
CREATE TABLE IF NOT EXISTS marks (
    file_id INTEGER PRIMARY KEY,
    fav INTEGER NOT NULL DEFAULT 0,
    tags TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_marks_fav ON marks(fav);

-- 感知哈希：dHash，用于「肉眼一样但体积不同」的相似图识别
CREATE TABLE IF NOT EXISTS phash (
    file_id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL,
    computed_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_phash_hash ON phash(hash);

-- 其它设备导出的索引：只读合并，用来跨设备找文件
CREATE TABLE IF NOT EXISTS remote_files (
    id INTEGER PRIMARY KEY,
    device TEXT NOT NULL,
    path TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT 'wechat',
    account TEXT,
    category TEXT,
    ext TEXT,
    name TEXT,
    size INTEGER NOT NULL DEFAULT 0,
    mtime REAL NOT NULL DEFAULT 0,
    ym TEXT,
    conv TEXT,
    imported_at REAL NOT NULL DEFAULT 0,
    UNIQUE(device, path)
);

-- 清理审计：每次清理一条，可还原
CREATE TABLE IF NOT EXISTS cleanup_log (
    run_id TEXT PRIMARY KEY,
    created REAL NOT NULL,
    reason TEXT,
    count INTEGER NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0,
    items TEXT,
    dir TEXT,
    restorable INTEGER NOT NULL DEFAULT 1,
    restored INTEGER NOT NULL DEFAULT 0
);

-- 聊天消息索引：微信 / QQ 消息入库后可以跨会话全文检索
CREATE TABLE IF NOT EXISTS chat_msg (
    uid TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    session TEXT NOT NULL,
    session_label TEXT NOT NULL DEFAULT '',
    sender TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    has_file INTEGER NOT NULL DEFAULT 0,
    indexed_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_chat_msg_session ON chat_msg(platform, session, ts);
CREATE INDEX IF NOT EXISTS idx_chat_msg_ts ON chat_msg(platform, ts DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS chat_fts USING fts5(
    uid UNINDEXED,
    text,
    tokenize='unicode61'
);

-- 每个会话索引到哪一条，增量更新只补新消息
CREATE TABLE IF NOT EXISTS chat_index_state (
    platform TEXT NOT NULL,
    session TEXT NOT NULL,
    last_ts REAL NOT NULL DEFAULT 0,
    msg_count INTEGER NOT NULL DEFAULT 0,
    indexed_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY(platform, session)
);

-- 文件与消息的关联：详情页显示「谁在哪个会话发的」，聊天里也能点开附件
CREATE TABLE IF NOT EXISTS file_msg (
    file_id INTEGER NOT NULL,
    uid TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1,
    created_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY(file_id, uid)
);
CREATE INDEX IF NOT EXISTS idx_file_msg_uid ON file_msg(uid);

-- 文档正文 simhash：找同一份合同的不同版本
CREATE TABLE IF NOT EXISTS docsim (
    file_id INTEGER PRIMARY KEY,
    sim TEXT NOT NULL,
    length INTEGER NOT NULL DEFAULT 0,
    computed_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_docsim_sim ON docsim(sim);

-- 语义向量：bge-small-zh 的 512 维 float16，只在装了模型时使用
CREATE TABLE IF NOT EXISTS vec (
    file_id INTEGER PRIMARY KEY,
    model TEXT NOT NULL DEFAULT '',
    dim INTEGER NOT NULL DEFAULT 0,
    vec BLOB NOT NULL,
    updated_at REAL NOT NULL DEFAULT 0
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
    """老版本索引库平滑升级：只加列、加索引，不改动已有数据。"""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(files)")}
    additions = {
        "platform": "TEXT NOT NULL DEFAULT 'wechat'",
        "thumb": "TEXT",
        "cover": "TEXT",
        "conv": "TEXT",
        "conv_label": "TEXT",
        "state": "TEXT NOT NULL DEFAULT 'alive'",
        "sender": "TEXT",
    }
    for name, ddl in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE files ADD COLUMN {name} {ddl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_platform ON files(platform)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_pf_mtime ON files(platform, mtime DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_pf_cat_mtime ON files(platform, category, mtime DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_pf_size ON files(platform, size DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_conv ON files(platform, conv)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_name ON files(platform, name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_state ON files(platform, state)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_sender ON files(platform, sender)")


def _write_fts(conn: sqlite3.Connection, file_id: int, name: str, body: str = "", ocr: str = "") -> None:
    """统一维护 file_fts 与 py_fts。

    所有写索引的地方（扫描 / OCR / 语音转写 / 压缩包）都走这里，避免某条路径
    漏掉拼音列或压缩包条目。
    """
    from . import pinyin
    from .text import tokens_text

    entries = ""
    try:
        rows = conn.execute(
            "SELECT entry FROM archive_entry WHERE file_id=? ORDER BY entry LIMIT 600", (int(file_id),)
        ).fetchall()
        entries = "\n".join(str(row["entry"]) for row in rows)
    except sqlite3.OperationalError:
        entries = ""
    combined = "\n".join(part for part in (body or "", ocr or "", entries) if part)

    conn.execute("DELETE FROM file_fts WHERE rowid=?", (int(file_id),))
    conn.execute(
        "INSERT INTO file_fts(rowid, name_txt, body_txt) VALUES(?,?,?)",
        (int(file_id), tokens_text(name or ""), tokens_text(combined[:120000])),
    )

    conn.execute("DELETE FROM py_fts WHERE rowid=?", (int(file_id),))
    if pinyin.available():
        py = pinyin.tokens((name or "") + "\n" + combined)
        # 没有汉字也要落一行占位，回填时才不会把纯英文文件名当成「没处理」
        conn.execute("INSERT INTO py_fts(rowid, py) VALUES(?,?)", (int(file_id), py or "0"))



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
            _write_fts(conn, file_id, row["name"], body["body"] if body else "", ocr_text or "")
        conn.commit()
    finally:
        conn.close()


def set_thumb(file_id: int, thumb: str = "", cover: str = "") -> None:
    """把预生成的缩略图 / 封面路径写回索引，列表页就不用再猜文件在不在。"""
    fields = []
    params: list[Any] = []
    if thumb:
        fields.append("thumb=?")
        params.append(thumb)
    if cover:
        fields.append("cover=?")
        params.append(cover)
    if not fields:
        return
    params.append(file_id)
    conn = connect()
    try:
        conn.execute(f"UPDATE files SET {', '.join(fields)} WHERE id=?", params)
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

LIKE_SCAN_LIMIT = 20000


def _filters(
    q: str,
    category: str,
    date_from: str,
    date_to: str,
    platform: str = "",
    filters: dict | None = None,
    conv: str = "",
    fav_only: bool = False,
) -> tuple[str, list[Any]]:
    where = []
    params: list[Any] = []
    filters = filters or {}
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
    # 高级语法：type: / size: / after: / before: / 会话:
    exts = filters.get("exts") or []
    if exts:
        where.append("f.ext IN (" + ",".join("?" for _ in exts) + ")")
        params.extend(exts)
    size_min = filters.get("size_min")
    if size_min:
        where.append("f.size >= ?")
        params.append(int(size_min))
    size_max = filters.get("size_max")
    if size_max:
        where.append("f.size <= ?")
        params.append(int(size_max))
    mtime_min = filters.get("mtime_min")
    if mtime_min:
        where.append("f.mtime >= ?")
        params.append(float(mtime_min))
    mtime_max = filters.get("mtime_max")
    if mtime_max:
        where.append("f.mtime <= ?")
        params.append(float(mtime_max))
    if conv:
        where.append("(f.conv = ? OR f.conv_label LIKE ?)")
        params.extend([conv, f"%{conv}%"])
    tag = filters.get("tag")
    if tag:
        where.append("f.id IN (SELECT file_id FROM marks WHERE tags LIKE ?)")
        params.append(f"%{tag}%")
    if fav_only:
        where.append("f.id IN (SELECT file_id FROM marks WHERE fav = 1)")
    # 发送者：优先用回写的 sender 列，老数据用「文件-消息」关联兜底
    sender = filters.get("sender")
    if sender:
        where.append(
            "(f.sender LIKE ? OR f.id IN ("
            "SELECT fm.file_id FROM file_msg fm JOIN chat_msg m ON m.uid = fm.uid "
            "WHERE m.sender LIKE ?))"
        )
        params.extend([f"%{sender}%", f"%{sender}%"])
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
    filters: dict | None = None,
    conv: str = "",
    fav_only: bool = False,
    group_conv: bool = False,
    semantic: bool = False,
) -> dict:
    from .text import loose_expr, query_expr

    q = (q or "").strip()
    page = max(1, int(page or 1))
    size = max(1, min(200, int(size or 30)))
    offset = (page - 1) * size
    order = _SORTS.get(sort, "f.mtime DESC")
    where, params = _filters(q, category, date_from, date_to, platform, filters, conv, fav_only)
    semantic_scores: dict[int, float] = {}
    semantic_added = 0

    conn = connect()
    try:
        rows: list[sqlite3.Row] = []
        total = 0
        used = "like"
        match_expr = ""
        if q:
            expr = query_expr(q)
            if expr:
                try:
                    rows, total = _fts_page(conn, expr, where, params, order, sort, size, offset, q)
                    used = "fts"
                    match_expr = expr
                except sqlite3.OperationalError:
                    rows, total = [], 0
                if total == 0:
                    loose = loose_expr(q)
                    try:
                        rows, total = _fts_page(conn, loose, where, params, order, sort, size, offset, q)
                        used = "fts_loose"
                        match_expr = loose
                    except sqlite3.OperationalError:
                        rows, total = [], 0
                if total == 0:
                    rows, total = _like_page(conn, q, where, params, order, size, offset)
                    used = "like"
                    match_expr = ""
                # 精确命中不足一页时，用拼音 / 首字母索引补召回（只对字母查询生效）
                if page == 1 and len(rows) < size:
                    py_rows, py_total, py_expr = _py_page(conn, q, where, params, size)
                    if py_rows:
                        before = len(rows)
                        seen_ids = {int(row["id"]) for row in rows}
                        merged = list(rows)
                        for row in py_rows:
                            if len(merged) >= size:
                                break
                            if int(row["id"]) not in seen_ids:
                                seen_ids.add(int(row["id"]))
                                merged.append(row)
                        if len(merged) > before:
                            rows = merged
                            if before == 0:
                                total = py_total
                                used = "pinyin"
                                match_expr = py_expr
                            else:
                                total = max(total, len(merged))
        else:
            count_sql = "SELECT COUNT(*) AS c FROM files f" + (" WHERE " + where if where else "")
            total = conn.execute(count_sql, params).fetchone()["c"]
            sql = f"SELECT f.* FROM files f {'WHERE ' + where if where else ''} ORDER BY {order} LIMIT ? OFFSET ?"
            rows = conn.execute(sql, [*params, size, offset]).fetchall()

        # 语义补充：只在第一页、有关键词、模型与索引就绪时做。
        # 关键词结果不足一页，或者本来就走的是宽松匹配（单字 OR / LIKE，排序不靠谱）时，
        # 才让语义参与，避免把精确命中的顺序打乱。
        loose_engine = used in ("fts_loose", "like", "none", "")
        if semantic and q and page == 1 and (len(rows) < size or loose_engine):
            try:
                from . import semantic as semantic_mod

                hits = semantic_mod.search(q, platform=platform, where=where, params=params)
            except Exception:
                hits = []
            if hits:
                seen_ids = {int(row["id"]) for row in rows}
                # 宽松匹配（单字 OR / LIKE）排序不可靠：语义分数足够高的直接前置，
                # 让「消防改造」这种描述性查询先看到真正相关的文件；其余一律补在末尾。
                strong_first = loose_engine and any(float(h["score"]) >= 0.55 for h in hits)
                front: list[dict] = []
                back: list[dict] = []
                for hit in hits:
                    score = float(hit["score"])
                    if score < 0.50:  # 太弱的不展示，避免“语义相关”变成噪音
                        continue
                    if hit["id"] in seen_ids:
                        # 已经由关键词命中的，也记下语义分数，结果上标「语义相关」
                        semantic_scores[int(hit["id"])] = score
                        continue
                    if strong_first and score >= 0.55 and len(front) < 10:
                        front.append(hit)
                    elif len(back) < 12:
                        back.append(hit)
                    else:
                        continue
                    seen_ids.add(hit["id"])
                    semantic_scores[int(hit["id"])] = score
                picked = front + back
                if picked:
                    semantic_added = len(picked)
                    marks = ",".join("?" for _ in picked)
                    extra = conn.execute(
                        f"SELECT f.* FROM files f WHERE f.id IN ({marks})",
                        [hit["id"] for hit in picked],
                    ).fetchall()
                    by_id = {int(row["id"]): row for row in extra}
                    head = [by_id[int(hit["id"])] for hit in front if int(hit["id"]) in by_id]
                    tail = [by_id[int(hit["id"])] for hit in back if int(hit["id"]) in by_id]
                    rows = (head + list(rows) + tail)[:size]
                    total = max(total, len(rows))

        items = _rows_to_items(conn, rows, q)
        if semantic_scores:
            for item in items:
                score = semantic_scores.get(item["id"])
                if score is not None:
                    item["semantic_hit"] = True
                    item["semantic_score"] = round(float(score), 3)
        result = {
            "query": q,
            "total": total,
            "page": page,
            "size": size,
            "pages": (total + size - 1) // size,
            "engine": used,
            "items": items,
        }
        if semantic:
            result["semantic"] = {"added": semantic_added, "matched": len(semantic_scores)}
        if conv:
            result["conv"] = conv
        if group_conv:
            result["facets"] = _conv_facets(conn, used, match_expr, where, params, q, total)
        return result
    finally:
        conn.close()


def _conv_facets(conn, used, match_expr, where, params, q, total) -> list[dict]:
    """当前结果集里每个会话各命中多少（用于「按会话聚合」视图）。"""
    if not total:
        return []
    try:
        if used in ("fts", "fts_loose") and match_expr:
            source = "file_fts JOIN files f ON f.id = file_fts.rowid"
            cond = "WHERE file_fts MATCH ?" + (" AND " + where if where else "")
            args: list[Any] = [match_expr, *params]
        elif used == "like":
            like = f"%{q}%"
            body_ids = f"(SELECT file_id FROM texts WHERE body LIKE ? LIMIT {LIKE_SCAN_LIMIT})"
            source = "files f"
            cond = "WHERE (f.name LIKE ? OR f.id IN " + body_ids + ")" + (" AND " + where if where else "")
            args = [like, like, *params]
        elif used == "pinyin" and match_expr:
            source = "py_fts JOIN files f ON f.id = py_fts.rowid"
            cond = "WHERE py_fts MATCH ?" + (" AND " + where if where else "")
            args = [match_expr, *params]
        else:
            source = "files f"
            cond = "WHERE " + where if where else ""
            args = list(params)
        rows = conn.execute(
            f"""SELECT f.conv AS conv, COALESCE(MAX(f.conv_label), MIN(f.conv_label), '') AS label,
                       COUNT(*) AS c, COALESCE(SUM(f.size),0) AS s, MAX(f.mtime) AS last
                FROM {source} {cond}
                GROUP BY f.conv HAVING f.conv <> '' ORDER BY c DESC LIMIT 40""",
            args,
        ).fetchall()
        return [
            {
                "conv": row["conv"],
                "label": row["label"] or f"会话 {str(row['conv'])[:8]}",
                "count": row["c"],
                "size": row["s"],
                "last": row["last"],
            }
            for row in rows
        ]
    except sqlite3.OperationalError:
        return []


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
    """FTS 完全没命中时的兜底：正文子查询限次，避免整表 %q% 把界面拖死。"""
    like = f"%{q}%"
    body_ids = f"(SELECT file_id FROM texts WHERE body LIKE ? LIMIT {LIKE_SCAN_LIMIT})"
    cond = f"(f.name LIKE ? OR f.id IN {body_ids})"
    where_full = "WHERE " + cond + (" AND " + where if where else "")
    args = [like, like, *params]
    total = conn.execute(f"SELECT COUNT(*) AS c FROM files f {where_full}", args).fetchone()["c"]
    sql = (
        f"SELECT f.* FROM files f {where_full} "
        f"ORDER BY CASE WHEN f.name LIKE ? THEN 0 ELSE 1 END, {order} LIMIT ? OFFSET ?"
    )
    rows = conn.execute(sql, [*args, like, size, offset]).fetchall()
    return rows, total


def _py_page(conn, q, where, params, size):
    """拼音 / 首字母兜底：只对字母查询生效，结果排在精确命中之后。"""
    from .pinyin import expr as py_expr
    from .pinyin import fallback_expr

    # 先整词前缀（命中 zhangsan / hetong），整词没结果再按音节切分（yusuanbiao）
    for expression in (py_expr(q), fallback_expr(q)):
        if not expression:
            continue
        rows, total = _py_run(conn, expression, where, params, size)
        if total:
            return rows, total, expression
    return [], 0, ""


def _py_run(conn, expression, where, params, size):
    where_full = "WHERE py_fts MATCH ?" + (" AND " + where if where else "")
    args = [expression, *params]
    try:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM py_fts JOIN files f ON f.id = py_fts.rowid {where_full}",
            args,
        ).fetchone()["c"]
        if not total:
            return [], 0
        rows = conn.execute(
            f"SELECT f.*, bm25(py_fts) AS pyrank FROM py_fts JOIN files f ON f.id = py_fts.rowid "
            f"{where_full} ORDER BY pyrank, f.mtime DESC LIMIT ?",
            [*args, size],
        ).fetchall()
        return rows, total
    except sqlite3.OperationalError:
        return [], 0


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


def _chunks(values: list, size: int = 400):
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _thumb_names() -> set[str]:
    """一次 scandir 拿到缩略图目录里的文件名，避免每条记录都 stat 一次磁盘。"""
    try:
        with os.scandir(home_dir() / "media" / "thumb") as entries:
            return {entry.name.lower() for entry in entries if entry.is_file()}
    except Exception:
        return set()


def _rows_to_items(conn, rows, q: str = "") -> list[dict]:
    """批量组装结果：正文一次查完、缩略图一次列目录，避免每行 2~3 次磁盘调用。"""
    if not rows:
        return []
    ids = [int(row["id"]) for row in rows]
    bodies: dict[int, str] = {}
    favs: dict[int, dict] = {}
    for chunk in _chunks(ids):
        marks = ",".join("?" for _ in chunk)
        try:
            for found in conn.execute(f"SELECT file_id, body FROM texts WHERE file_id IN ({marks})", chunk):
                bodies[int(found["file_id"])] = found["body"]
        except sqlite3.OperationalError:
            pass
        try:
            for found in conn.execute(
                f"SELECT file_id, fav, tags, note FROM marks WHERE file_id IN ({marks})", chunk
            ):
                favs[int(found["file_id"])] = {
                    "fav": bool(found["fav"]),
                    "tags": found["tags"] or "",
                    "note": found["note"] or "",
                }
        except sqlite3.OperationalError:
            pass

    archive_counts: dict[int, int] = {}
    for chunk in _chunks(ids):
        marks = ",".join("?" for _ in chunk)
        try:
            for found in conn.execute(
                f"SELECT file_id, COUNT(*) AS c FROM archive_entry WHERE file_id IN ({marks}) GROUP BY file_id",
                chunk,
            ):
                archive_counts[int(found["file_id"])] = int(found["c"])
        except sqlite3.OperationalError:
            pass

    thumbs = _thumb_names()
    exists_cache: dict[str, bool] = {}

    def exists(path: str) -> bool:
        if path not in exists_cache:
            exists_cache[path] = Path(path).exists()
        return exists_cache[path]

    items = []
    for row in rows:
        keys = row.keys()
        file_id = int(row["id"])
        body = bodies.get(file_id, "")
        path = Path(row["path"])
        category = row["category"]

        cover = str(row["cover"] or "") if "cover" in keys else ""
        if cover and not exists(cover):
            cover = ""
        if not cover and category == "视频":
            name = f"v{file_id}.jpg"
            if name in thumbs:
                cover = str(home_dir() / "media" / "thumb" / name)
            else:
                for suffix in (".jpg", "_thumb.jpg", ".png"):
                    candidate = path.with_suffix(suffix) if suffix.startswith(".") else path.with_name(path.stem + suffix)
                    if exists(str(candidate)):
                        cover = str(candidate)
                        break

        thumb = str(row["thumb"] or "") if "thumb" in keys else ""
        if thumb and not exists(thumb):
            thumb = ""
        if not thumb and category == "图片":
            name = f"{file_id}.jpg"
            if name in thumbs:
                thumb = str(home_dir() / "media" / "thumb" / name)

        mark = favs.get(file_id) or {}
        conv = str(row["conv"] or "") if "conv" in keys else ""
        conv_label = str(row["conv_label"] or "") if "conv_label" in keys else ""
        file_state = str(row["state"] or "alive") if "state" in keys else "alive"
        items.append(
            {
                "id": file_id,
                "name": row["name"],
                "display_name": _display_name(row["name"], category, row["mtime"]),
                "path": row["path"],
                "dir": str(path.parent),
                "ext": row["ext"],
                "category": category,
                "platform": row["platform"] if "platform" in keys else "wechat",
                "size": row["size"],
                "mtime": row["mtime"],
                "mtime_text": dt.datetime.fromtimestamp(row["mtime"]).strftime("%Y-%m-%d %H:%M")
                if row["mtime"]
                else "",
                "account": row["account"],
                "root": row["root"],
                "ym": row["ym"],
                "conv": conv,
                "conv_label": conv_label,
                "sender": str(row["sender"] or "") if "sender" in keys else "",
                "pinyin_hit": "pyrank" in keys,
                "archive_count": archive_counts.get(file_id, 0),
                "state": file_state,
                "alive": file_state != "missing",
                "has_text": bool(row["text_len"]),
                "text_state": row["text_state"],
                "snippet": _snippet(body, q),
                "cover": cover,
                "thumb": thumb,
                "fav": bool(mark.get("fav")),
                "tags": mark.get("tags") or "",
                "note": mark.get("note") or "",
            }
        )
    return items


def _row_to_item(conn, row, q: str = "") -> dict:
    items = _rows_to_items(conn, [row], q)
    return items[0] if items else {}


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
        try:
            rows = conn.execute(
                "SELECT entry, size FROM archive_entry WHERE file_id=? ORDER BY entry LIMIT 500",
                (file_id,),
            ).fetchall()
            item["archive"] = [{"entry": row["entry"], "size": int(row["size"] or 0)} for row in rows]
            item["archive_total"] = conn.execute(
                "SELECT COUNT(*) AS c FROM archive_entry WHERE file_id=?", (file_id,)
            ).fetchone()["c"]
        except sqlite3.OperationalError:
            item["archive"] = []
            item["archive_total"] = 0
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
        missing_count = conn.execute(
            "SELECT COUNT(*) AS c FROM files WHERE state='missing'" + (" AND platform = ?" if platform else ""),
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
            "missing": missing_count,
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
        conn.execute(f"DELETE FROM py_fts WHERE rowid IN ({marks})", ids)
        conn.execute(f"DELETE FROM archive_entry WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM vec WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM file_msg WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM docsim WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM files WHERE id IN ({marks})", ids)
        conn.commit()
    finally:
        conn.close()


def detach_files(ids: list[int]) -> None:
    """文件移入隔离区时只从索引里摘掉，正文 / 缩略图 / 收藏留着，方便还原。"""
    if not ids:
        return
    conn = connect()
    try:
        marks = ",".join("?" for _ in ids)
        conn.execute(f"DELETE FROM file_fts WHERE rowid IN ({marks})", ids)
        conn.execute(f"DELETE FROM py_fts WHERE rowid IN ({marks})", ids)
        conn.execute(f"DELETE FROM archive_entry WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM vec WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM file_msg WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM docsim WHERE file_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM files WHERE id IN ({marks})", ids)
        conn.commit()
    finally:
        conn.close()


FILE_SNAPSHOT_COLUMNS = (
    "root", "account", "platform", "category", "ext", "name", "size", "mtime",
    "ym", "hash_head", "thumb", "cover", "text_state", "text_len", "seen_at",
    "conv", "conv_label",
)


def insert_file_snapshot(snapshot: dict, path: str) -> int | None:
    """还原时把之前记下的元数据写回索引（路径以实际还原位置为准）。"""
    if not isinstance(snapshot, dict) or not path:
        return None
    conn = connect()
    try:
        existing = conn.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE files SET size=?, mtime=?, seen_at=? WHERE id=?",
                (int(snapshot.get("size") or 0), float(snapshot.get("mtime") or 0), time.time(), int(existing["id"])),
            )
            conn.commit()
            return int(existing["id"])
        columns = [name for name in FILE_SNAPSHOT_COLUMNS if snapshot.get(name) is not None]
        values = [snapshot.get(name) for name in columns]
        marks = ",".join("?" for _ in columns)
        cursor = conn.execute(
            f"INSERT INTO files(path{',' + ','.join(columns) if columns else ''}) VALUES(?{',' + marks if columns else ''})",
            [path, *values],
        )
        new_id = int(cursor.lastrowid)
        old_id = int(snapshot.get("id") or 0)
        if old_id and old_id != new_id:
            for table in ("texts", "media", "marks", "phash"):
                try:
                    conn.execute(f"UPDATE {table} SET file_id=? WHERE file_id=?", (new_id, old_id))
                except Exception:
                    continue
        body_row = conn.execute("SELECT body FROM texts WHERE file_id=?", (new_id,)).fetchone()
        body = str(body_row["body"]) if body_row else ""
        _write_fts(conn, new_id, str(snapshot.get("name") or ""), body)
        conn.commit()
        return new_id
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
        return _rows_to_items(conn, rows)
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


# ---------------------------------------------------------------- 清理审计


def cleanup_log_add(run_id: str, reason: str, count: int, size: int, items: list[dict], directory: str, restorable: bool) -> None:
    conn = connect()
    try:
        conn.execute(
            """INSERT OR REPLACE INTO cleanup_log(run_id, created, reason, count, size, items, dir, restorable, restored)
               VALUES(?,?,?,?,?,?,?,?,0)""",
            (run_id, time.time(), reason, count, size, json.dumps(items, ensure_ascii=False), directory, 1 if restorable else 0),
        )
        conn.commit()
    finally:
        conn.close()


def cleanup_log_get(run_id: str) -> dict | None:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM cleanup_log WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def cleanup_log_list(limit: int = 20) -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT run_id, created, reason, count, size, dir, restorable, restored FROM cleanup_log ORDER BY created DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def cleanup_log_save_items(run_id: str, items: list[dict], restored: int) -> None:
    conn = connect()
    try:
        conn.execute(
            "UPDATE cleanup_log SET items=?, restored=? WHERE run_id=?",
            (json.dumps(items, ensure_ascii=False), restored, run_id),
        )
        conn.commit()
    finally:
        conn.close()


def cleanup_log_delete(run_id: str) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM cleanup_log WHERE run_id=?", (run_id,))
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------- 收藏 / 标签


def set_mark(file_id: int, fav: bool | None = None, tags: str | None = None, note: str | None = None) -> dict:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM marks WHERE file_id=?", (file_id,)).fetchone()
        current = {"fav": 0, "tags": "", "note": ""}
        if row:
            current = {"fav": row["fav"], "tags": row["tags"], "note": row["note"]}
        if fav is not None:
            current["fav"] = 1 if fav else 0
        if tags is not None:
            current["tags"] = str(tags)[:200]
        if note is not None:
            current["note"] = str(note)[:1000]
        if not (current["fav"] or current["tags"] or current["note"]):
            conn.execute("DELETE FROM marks WHERE file_id=?", (file_id,))
            conn.commit()
            return {"ok": True, "fav": False, "tags": "", "note": ""}
        conn.execute(
            """INSERT INTO marks(file_id, fav, tags, note, updated_at) VALUES(?,?,?,?,?)
               ON CONFLICT(file_id) DO UPDATE SET fav=excluded.fav, tags=excluded.tags, note=excluded.note, updated_at=excluded.updated_at""",
            (file_id, current["fav"], current["tags"], current["note"], time.time()),
        )
        conn.commit()
        return {"ok": True, "fav": bool(current["fav"]), "tags": current["tags"], "note": current["note"]}
    finally:
        conn.close()


def all_marks() -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT m.file_id, m.fav, m.tags, m.note, m.updated_at, f.name, f.path FROM marks m LEFT JOIN files f ON f.id=m.file_id"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def marks_export() -> list[dict]:
    """跨设备同步用：键是「文件名 + 大小 + 修改时间」，换机器路径不同也能对上。"""
    result = []
    conn = connect()
    try:
        rows = conn.execute(
            """SELECT m.file_id, m.fav, m.tags, m.note, m.updated_at, f.name, f.size, f.mtime, f.platform
               FROM marks m JOIN files f ON f.id=m.file_id"""
        ).fetchall()
        for row in rows:
            result.append(
                {
                    "name": row["name"],
                    "size": row["size"],
                    "mtime": round(float(row["mtime"] or 0), 0),
                    "platform": row["platform"],
                    "fav": bool(row["fav"]),
                    "tags": row["tags"],
                    "note": row["note"],
                }
            )
        return result
    finally:
        conn.close()


def marks_import(entries: list[dict]) -> dict:
    conn = connect()
    try:
        applied = 0
        missing = 0
        for item in entries or []:
            name = str(item.get("name") or "")
            size = int(item.get("size") or 0)
            mtime = float(item.get("mtime") or 0)
            if not name:
                continue
            row = conn.execute(
                "SELECT id FROM files WHERE name=? AND size=? AND abs(mtime-?) < 2 LIMIT 1",
                (name, size, mtime),
            ).fetchone()
            if not row:
                missing += 1
                continue
            file_id = int(row["id"])
            conn.execute(
                """INSERT INTO marks(file_id, fav, tags, note, updated_at) VALUES(?,?,?,?,?)
                   ON CONFLICT(file_id) DO UPDATE SET fav=excluded.fav, tags=excluded.tags, note=excluded.note, updated_at=excluded.updated_at""",
                (file_id, 1 if item.get("fav") else 0, str(item.get("tags") or "")[:200], str(item.get("note") or "")[:1000], time.time()),
            )
            applied += 1
        conn.commit()
        return {"ok": True, "applied": applied, "missing": missing}
    finally:
        conn.close()


# ---------------------------------------------------------------- 感知哈希


def set_phash(file_id: int, value: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO phash(file_id, hash, computed_at) VALUES(?,?,?) ON CONFLICT(file_id) DO UPDATE SET hash=excluded.hash, computed_at=excluded.computed_at",
            (file_id, value, time.time()),
        )
        conn.commit()
    finally:
        conn.close()


def phash_missing(platform: str = "", limit: int = 500) -> list[dict]:
    conn = connect()
    try:
        sql = (
            "SELECT f.id, f.path, f.category FROM files f LEFT JOIN phash p ON p.file_id=f.id "
            "WHERE p.hash IS NULL AND f.size > 0"
        )
        params: list[Any] = []
        if platform:
            sql += " AND f.platform = ?"
            params.append(platform)
        sql += " ORDER BY f.mtime DESC LIMIT ?"
        params.append(limit)
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def phash_all(platform: str = "") -> list[dict]:
    conn = connect()
    try:
        sql = (
            "SELECT p.file_id AS id, p.hash, f.name, f.path, f.size, f.mtime, f.category "
            "FROM phash p JOIN files f ON f.id=p.file_id WHERE p.hash <> ''"
        )
        params: list[Any] = []
        if platform:
            sql += " AND f.platform = ?"
            params.append(platform)
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def phash_one(file_id: int) -> str:
    conn = connect()
    try:
        row = conn.execute("SELECT hash FROM phash WHERE file_id=?", (file_id,)).fetchone()
        return str(row["hash"]) if row else ""
    finally:
        conn.close()


# ---------------------------------------------------------------- 跨设备索引


def remote_replace(device: str, rows: list[dict]) -> int:
    conn = connect()
    try:
        conn.execute("DELETE FROM remote_files WHERE device=?", (device,))
        now = time.time()
        conn.executemany(
            """INSERT OR REPLACE INTO remote_files(device, path, platform, account, category, ext, name, size, mtime, ym, conv, imported_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    device,
                    row.get("path") or "",
                    row.get("platform") or "wechat",
                    row.get("account") or "",
                    row.get("category") or "",
                    row.get("ext") or "",
                    row.get("name") or "",
                    int(row.get("size") or 0),
                    float(row.get("mtime") or 0),
                    row.get("ym") or "",
                    row.get("conv") or "",
                    now,
                )
                for row in rows
            ],
        )
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def remote_search(q: str, limit: int = 20, platform: str = "") -> list[dict]:
    conn = connect()
    try:
        like = f"%{q}%"
        sql = "SELECT * FROM remote_files WHERE (name LIKE ? OR conv LIKE ?)"
        params: list[Any] = [like, like]
        if platform:
            sql += " AND platform = ?"
            params.append(platform)
        sql += " ORDER BY mtime DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def remote_devices(platform: str = "") -> list[dict]:
    conn = connect()
    try:
        sql = "SELECT device, COUNT(*) AS count, MAX(imported_at) AS imported_at FROM remote_files"
        params: list[Any] = []
        if platform:
            sql += " WHERE platform = ?"
            params.append(platform)
        sql += " GROUP BY device"
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------- 空间与统计


def space(platform: str = "") -> dict:
    conn = connect()
    try:
        where = " WHERE platform = ?" if platform else ""
        params: list[Any] = [platform] if platform else []
        largest_rows = conn.execute(
            "SELECT * FROM files" + where + " ORDER BY size DESC LIMIT 50", params
        ).fetchall()
        stale_rows = conn.execute(
            "SELECT * FROM files"
            + (where + " AND" if where else " WHERE")
            + " mtime > 0 AND mtime < ? ORDER BY size DESC LIMIT 30",
            [*params, time.time() - 180 * 86400],
        ).fetchall()
        total = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(size),0) AS s FROM files" + where, params
        ).fetchone()
        by_ext = [
            {"ext": r["ext"] or "无扩展名", "count": r["c"], "size": r["s"]}
            for r in conn.execute(
                "SELECT ext, COUNT(*) AS c, COALESCE(SUM(size),0) AS s FROM files"
                + where
                + " GROUP BY ext ORDER BY s DESC LIMIT 12",
                params,
            )
        ]
        by_cat = [
            {"category": r["category"], "count": r["c"], "size": r["s"]}
            for r in conn.execute(
                "SELECT category, COUNT(*) AS c, COALESCE(SUM(size),0) AS s FROM files"
                + where
                + " GROUP BY category ORDER BY s DESC",
                params,
            )
        ]
        return {
            "ok": True,
            "total": total["c"],
            "total_size": total["s"],
            "largest": _rows_to_items(conn, largest_rows),
            "stale": _rows_to_items(conn, stale_rows),
            "by_ext": by_ext,
            "by_category": by_cat,
        }
    finally:
        conn.close()


def summary(platform: str = "", days: int = 7) -> dict:
    """一段时间内收到什么：数量、体积、分类、会话 Top。"""
    since = time.time() - max(1, days) * 86400
    conn = connect()
    try:
        where = " WHERE mtime >= ?" + (" AND platform = ?" if platform else "")
        params: list[Any] = [since, *([platform] if platform else [])]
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
        by_conv = [
            {"conv": r["conv"], "label": r["label"], "count": r["c"], "size": r["s"]}
            for r in conn.execute(
                "SELECT conv, COALESCE(MAX(conv_label), conv) AS label, COUNT(*) AS c, COALESCE(SUM(size),0) AS s FROM files"
                + where
                + " AND conv <> '' GROUP BY conv ORDER BY c DESC LIMIT 10",
                params,
            )
        ]
        by_day = [
            {"day": r["day"], "count": r["c"], "size": r["s"]}
            for r in conn.execute(
                "SELECT date(mtime,'unixepoch','localtime') AS day, COUNT(*) AS c, COALESCE(SUM(size),0) AS s FROM files"
                + where
                + " GROUP BY day ORDER BY day",
                params,
            )
        ]
        return {
            "ok": True,
            "days": days,
            "since": since,
            "total": total["c"],
            "total_size": total["s"],
            "by_category": by_cat,
            "by_conv": by_conv,
            "by_day": by_day,
        }
    finally:
        conn.close()


def conv_groups(platform: str = "", limit: int = 30) -> list[dict]:
    conn = connect()
    try:
        where = " WHERE conv <> ''" + (" AND platform = ?" if platform else "")
        params: list[Any] = [platform] if platform else []
        rows = conn.execute(
            "SELECT conv, COALESCE(MAX(conv_label), conv) AS label, COUNT(*) AS c, COALESCE(SUM(size),0) AS s, MAX(mtime) AS last "
            "FROM files" + where + " GROUP BY conv ORDER BY last DESC LIMIT ?",
            [*params, limit],
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------- 体检 / 正文 / 文档指纹


def set_file_states(states: dict[int, str]) -> int:
    """批量更新文件状态（alive / missing）；只写变化的行。"""
    if not states:
        return 0
    conn = connect()
    try:
        changed = 0
        for file_id, state in states.items():
            cursor = conn.execute(
                "UPDATE files SET state=? WHERE id=? AND COALESCE(state,'alive')<>?",
                (state, int(file_id), state),
            )
            changed += cursor.rowcount or 0
        conn.commit()
        return changed
    finally:
        conn.close()


def missing_files(platform: str = "", limit: int = 500) -> list[dict]:
    conn = connect()
    try:
        sql = "SELECT * FROM files WHERE state='missing'"
        params: list[Any] = []
        if platform:
            sql += " AND platform = ?"
            params.append(platform)
        sql += " ORDER BY mtime DESC LIMIT ?"
        params.append(limit)
        return _rows_to_items(conn, conn.execute(sql, params).fetchall())
    finally:
        conn.close()


def count_missing(platform: str = "") -> int:
    conn = connect()
    try:
        sql = "SELECT COUNT(*) AS c FROM files WHERE state='missing'"
        params: list[Any] = []
        if platform:
            sql += " AND platform = ?"
            params.append(platform)
        return int(conn.execute(sql, params).fetchone()["c"])
    finally:
        conn.close()


def get_text(file_id: int) -> str:
    conn = connect()
    try:
        row = conn.execute("SELECT body FROM texts WHERE file_id=?", (int(file_id),)).fetchone()
        return str(row["body"]) if row else ""
    finally:
        conn.close()


def upsert_text(file_id: int, body: str, state: str = "ok") -> None:
    """把转写 / 外部识别得到的正文写回索引，并同步 FTS。"""
    body = body or ""
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO texts(file_id, body) VALUES(?,?) ON CONFLICT(file_id) DO UPDATE SET body=excluded.body",
            (int(file_id), body[:60000]),
        )
        conn.execute(
            "UPDATE files SET text_len=?, text_state=? WHERE id=?",
            (len(body[:60000]), state, int(file_id)),
        )
        row = conn.execute("SELECT name FROM files WHERE id=?", (int(file_id),)).fetchone()
        media = conn.execute("SELECT ocr_text FROM media WHERE file_id=?", (int(file_id),)).fetchone()
        if row:
            _write_fts(conn, int(file_id), row["name"], body, (media["ocr_text"] if media else "") or "")
        conn.commit()
    finally:
        conn.close()


def files_by_name(platform: str, name: str, limit: int = 8) -> list[dict]:
    conn = connect()
    try:
        sql = "SELECT * FROM files WHERE name=? AND platform=?"
        params: list[Any] = [name, platform]
        sql += " ORDER BY mtime DESC LIMIT ?"
        params.append(limit)
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def docs_for_simhash(platform: str = "", limit: int = 5000) -> list[dict]:
    conn = connect()
    try:
        sql = (
            "SELECT f.id, f.name, f.path, f.size, f.mtime, f.conv_label, f.ext "
            "FROM files f JOIN texts t ON t.file_id=f.id "
            "WHERE length(t.body) >= 40"
        )
        params: list[Any] = []
        if platform:
            sql += " AND f.platform = ?"
            params.append(platform)
        sql += " ORDER BY f.mtime DESC LIMIT ?"
        params.append(limit)
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()
