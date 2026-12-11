"""拼音索引回填（后台线程）。

老库升级后，已有文件还没有 py_fts 记录；这里分批补上，不阻塞启动。
新扫描的文件在 scanner 里已同步写入，不在回填范围内。
1 万条约 2–3 分钟，按批提交，进程退出随时打断，下次启动继续。
"""
from __future__ import annotations

import threading
import time

from . import db, pinyin

BATCH = 300

_STATE = {
    "running": False,
    "done": 0,
    "total": 0,
    "started_at": 0.0,
    "finished_at": 0.0,
    "message": "",
    "available": False,
}
_LOCK = threading.Lock()
_STARTED = False


def status() -> dict:
    with _LOCK:
        data = dict(_STATE)
    data["available"] = pinyin.available()
    return data


def start() -> dict:
    global _STARTED
    with _LOCK:
        if _STARTED:
            return dict(_STATE)
        _STARTED = True
        _STATE["available"] = pinyin.available()
        if not pinyin.available():
            _STATE["message"] = "未安装 pypinyin，拼音检索不可用"
            return dict(_STATE)
        _STATE.update(running=True, started_at=time.time(), message="准备回填拼音索引…")
    threading.Thread(target=_run, name="wxs-pinyin", daemon=True).start()
    return status()


def _run() -> None:
    conn = db.connect()
    try:
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM files f LEFT JOIN py_fts p ON p.rowid = f.id WHERE p.rowid IS NULL"
        ).fetchone()["c"]
        with _LOCK:
            _STATE["total"] = int(total)
        if not total:
            with _LOCK:
                _STATE.update(running=False, finished_at=time.time(), message="拼音索引已是最新")
            return
        done = 0
        while True:
            rows = conn.execute(
                """SELECT f.id, f.name FROM files f LEFT JOIN py_fts p ON p.rowid = f.id
                   WHERE p.rowid IS NULL ORDER BY f.id LIMIT ?""",
                (BATCH,),
            ).fetchall()
            if not rows:
                break
            before = int(conn.execute("SELECT COUNT(*) AS c FROM py_fts").fetchone()["c"])
            for row in rows:
                body = conn.execute(
                    "SELECT body FROM texts WHERE file_id=?", (int(row["id"]),)
                ).fetchone()
                _fill(conn, int(row["id"]), str(row["name"] or ""), str(body["body"]) if body else "")
                done += 1
            conn.commit()
            after = int(conn.execute("SELECT COUNT(*) AS c FROM py_fts").fetchone()["c"])
            if after <= before:
                # 没有任何写入说明表状态异常，停手，避免死循环
                break
            with _LOCK:
                _STATE.update(done=done, message=f"已回填 {done} / {total}")
            time.sleep(0.01)
        db.set_meta("py_index_version", "1")
        db.set_meta("py_index_at", str(time.time()))
        with _LOCK:
            _STATE.update(running=False, finished_at=time.time(), message=f"拼音索引完成：{done} 条")
    except Exception as exc:
        with _LOCK:
            _STATE.update(running=False, finished_at=time.time(), message=f"拼音回填中断：{exc}")
    finally:
        conn.close()


def _fill(conn, file_id: int, name: str, body: str) -> None:
    """只补 py_fts，不动已有的 file_fts，避免重复分词。"""
    entries = ""
    try:
        rows = conn.execute(
            "SELECT entry FROM archive_entry WHERE file_id=? LIMIT 600", (file_id,)
        ).fetchall()
        entries = "\n".join(str(row["entry"]) for row in rows)
    except Exception:
        entries = ""
    value = pinyin.tokens(f"{name}\n{(body or '')[: pinyin.BODY_LIMIT]}\n{entries[:4000]}")
    conn.execute("DELETE FROM py_fts WHERE rowid=?", (file_id,))
    # 没有汉字（纯英文 / 数字文件名）也要落一行占位，否则 LEFT JOIN 会一直把它当没处理
    conn.execute("INSERT INTO py_fts(rowid, py) VALUES(?,?)", (file_id, value or "0"))
