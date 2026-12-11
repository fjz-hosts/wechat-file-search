"""本地语义检索：bge-small-zh-v1.5（ONNX int8）+ 余弦相似度。

不依赖任何云服务，模型文件放在 `<数据目录>/models/bge-small-zh/`：

    model_quantized.onnx   约 23MB
    tokenizer.json         约 0.4MB

索引存 `vec` 表（float16，512 维，每条约 1KB），检索时整表载入内存做矩阵乘。
1 万条约 20MB、单次查询 10–30ms，不需要 sqlite-vec 之类的外部扩展。

只在模型就绪时启用；没装模型时所有调用返回空结果，检索自动退回关键词。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from . import db, paths, settings

MODEL_NAME = "bge-small-zh-v1.5"
DIM = 512
MAX_CHARS = 600           # 每条文件送入模型的最大字数
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
MIN_SCORE = 0.45          # 低于这个相似度不进结果
TOPK = 80                 # 每次参与合并的语义候选数

_FILES = {
    "model_quantized.onnx": "https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/onnx/model_quantized.onnx",
    "tokenizer.json": "https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/tokenizer.json",
}

_LOCK = threading.RLock()
_SESSION = None
_TOKENIZER = None
_CACHE: dict[str, Any] = {"stamp": "", "ids": None, "mat": None}
_STATE = {
    "running": False,
    "stage": "",
    "done": 0,
    "total": 0,
    "percent": 0,
    "message": "",
    "started_at": 0.0,
    "finished_at": 0.0,
    "error": "",
}
_JOB_LOCK = threading.RLock()


def model_dir() -> Path:
    """模型目录：优先设置里的自定义路径，其次数据目录下的默认位置。"""
    try:
        custom = str(settings.load().get("semantic_dir") or "").strip()
    except Exception:
        custom = ""
    custom = custom or os.environ.get("CHATSEEK_SEMANTIC_DIR", "").strip()
    if custom:
        return Path(custom)
    return paths.home_dir() / "models" / "bge-small-zh"


def ready() -> bool:
    folder = model_dir()
    return all((folder / name).is_file() for name in _FILES)


def _imports():
    import numpy as np  # noqa: F401
    import onnxruntime as ort  # noqa: F401
    from tokenizers import Tokenizer  # noqa: F401

    return np, ort, Tokenizer


def _load():
    """懒加载分词器与 ONNX 会话（首次约 0.3–1 秒）。"""
    global _SESSION, _TOKENIZER
    with _LOCK:
        if _SESSION is not None and _TOKENIZER is not None:
            return _SESSION, _TOKENIZER
        np, ort, Tokenizer = _imports()
        folder = model_dir()
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=256)
        # batch 内动态 padding；否则不同长度的序列拼不成 ndarray
        tokenizer.enable_padding(length=None, pad_id=0, pad_token="[PAD]")
        options = ort.SessionOptions()
        options.log_severity_level = 3
        options.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
        session = ort.InferenceSession(
            str(folder / "model_quantized.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        _SESSION, _TOKENIZER = session, tokenizer
        return session, tokenizer


def embed(texts: Iterable[str], batch: int = 16) -> Any:
    """把文本编码成归一化向量（float32, shape=(n, 512)）。"""
    if not ready():
        return None
    np, _, _ = _imports()
    session, tokenizer = _load()
    inputs = session.get_inputs()
    data = [str(text or "")[:MAX_CHARS] for text in texts]
    chunks = []
    for start in range(0, len(data), batch):
        part = data[start : start + batch]
        if not part:
            continue
        encoded = tokenizer.encode_batch(part)
        feeds = {}
        for item in inputs:
            if item.name == "input_ids":
                feeds[item.name] = np.array([row.ids for row in encoded], dtype=np.int64)
            elif item.name == "attention_mask":
                feeds[item.name] = np.array([row.attention_mask for row in encoded], dtype=np.int64)
            elif item.name == "token_type_ids":
                feeds[item.name] = np.array([row.type_ids for row in encoded], dtype=np.int64)
        hidden = session.run(None, feeds)[0]
        # bge 系列用 CLS 位置做句向量
        vector = hidden[:, 0] if hidden.ndim == 3 else hidden
        chunks.append(vector.astype(np.float32))
    if not chunks:
        return np.zeros((0, DIM), dtype=np.float32)
    matrix = np.vstack(chunks)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


def embed_query(text: str) -> Any:
    np, _, _ = _imports()
    vector = embed([QUERY_INSTRUCTION + str(text or "")])
    return vector[0] if vector is not None and len(vector) else None


# ---------------------------------------------------------------- 索引


def _text_for(row: Any, body: str = "") -> str:
    parts = [str(row["name"] or "")]
    if body:
        parts.append(body)
    return "\n".join(parts)[:MAX_CHARS]


def status() -> dict:
    indexed = 0
    total = 0
    stamp = ""
    try:
        conn = db.connect()
        try:
            indexed = conn.execute("SELECT COUNT(*) AS c FROM vec").fetchone()["c"]
            total = conn.execute("SELECT COUNT(*) AS c FROM files").fetchone()["c"]
            row = conn.execute("SELECT value FROM meta WHERE key='vec_stamp'").fetchone()
            stamp = row["value"] if row else ""
        finally:
            conn.close()
    except Exception:
        # 老库还没建表（首次启动前查询）时按空处理，不抛给界面
        pass
    with _JOB_LOCK:
        job = dict(_STATE)
    configured = bool(settings.load().get("semantic", True))
    return {
        "ok": True,
        "ready": ready(),
        "enabled": configured,
        "model": MODEL_NAME,
        "dir": str(model_dir()),
        "dim": DIM,
        "indexed": int(indexed),
        "total": int(total),
        "stamp": stamp,
        "job": job,
    }


def download() -> dict:
    """下载模型（可重复调用；已存在则跳过）。"""
    folder = model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for name, url in _FILES.items():
        target = folder / name
        if target.is_file() and target.stat().st_size > 0:
            continue
        part = target.with_name(target.name + ".part")
        try:
            with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as fh:
                while True:
                    chunk = response.read(262144)
                    if not chunk:
                        break
                    fh.write(chunk)
            os.replace(part, target)
        except Exception as exc:
            try:
                part.unlink()
            except OSError:
                pass
            return {"ok": False, "message": f"下载 {name} 失败：{exc}"}
    return {"ok": True, "message": "模型已就绪"}


def install() -> dict:
    """一键安装：后台下载模型 → 加载 → 建索引（立即返回，前端轮询状态）。"""
    if ready():
        # 模型已经在了：索引没建全就顺手补上，不重复下载
        info = status()
        job = info.get("job") or {}
        if job.get("running"):
            return {"ok": True, "message": str(job.get("message") or "语义任务进行中")}
        if int(info.get("indexed") or 0) < int(info.get("total") or 0):
            start_build(force=False)
            return {"ok": True, "message": "模型已就绪，正在建立语义索引"}
        return {"ok": True, "message": "模型已经安装，索引也已建好"}
    with _LOCK:
        if _STATE.get("running"):
            return {"ok": False, "message": "已有语义任务在进行"}
        _STATE.update(
            running=True, stage="download", done=0, total=0, percent=0,
            message="正在下载语义模型…", started_at=time.time(), finished_at=0.0, error="",
        )
    threading.Thread(target=_install_job, name="wxs-semantic-install", daemon=True).start()
    return {"ok": True, "message": "开始下载语义模型（约 23 MB）"}


def _install_job() -> None:
    try:
        result = download()
        if not result.get("ok"):
            with _JOB_LOCK:
                _STATE.update(running=False, stage="error", message=result["message"], error=result["message"])
            return
        with _JOB_LOCK:
            _STATE.update(stage="model", percent=5, message="模型已下载，正在加载…")
        _load()
        if not ready():
            with _JOB_LOCK:
                _STATE.update(running=False, stage="error", message="模型加载失败，请重试")
            return
        with _JOB_LOCK:
            _STATE.update(running=False, stage="done", percent=5, message="模型已就绪，正在建立语义索引")
        start_build(force=False)
    except Exception as exc:  # noqa: BLE001
        with _JOB_LOCK:
            _STATE.update(running=False, stage="error", message=f"安装失败：{exc}", error=str(exc))


def start_build(force: bool = False) -> dict:
    with _LOCK:
        if _STATE.get("running") and _STATE.get("stage") == "build":
            return {"ok": False, "message": "语义索引正在建立"}
        if not ready():
            return {"ok": False, "message": "还没有语义模型，请先一键安装"}
    thread = threading.Thread(target=_build, args=(force,), name="wxs-semantic", daemon=True)
    thread.start()
    return {"ok": True, "message": "开始建立语义索引"}


def _build(force: bool = False) -> None:
    conn = db.connect()
    try:
        if force:
            conn.execute("DELETE FROM vec")
            conn.commit()
        rows = conn.execute(
            """SELECT f.id, f.name, f.category, t.body FROM files f
               LEFT JOIN texts t ON t.file_id = f.id
               LEFT JOIN vec v ON v.file_id = f.id
               WHERE v.file_id IS NULL AND f.category IN ('文档','图片','视频','语音','其他')
               ORDER BY f.mtime DESC"""
        ).fetchall()
        total = len(rows)
        with _JOB_LOCK:
            _STATE.update(
                running=True, stage="build", done=0, total=total, percent=10,
                message=f"待编码 {total} 条", started_at=time.time(), finished_at=0.0, error="",
            )
        if not total:
            _finish(conn, 0)
            return
        batch = 16
        done = 0
        for start in range(0, total, batch):
            part = rows[start : start + batch]
            texts = [_text_for(row, str(row["body"] or "")) for row in part]
            vectors = embed(texts)
            if vectors is None:
                raise RuntimeError("模型不可用")
            now = time.time()
            payload = []
            for row, vector in zip(part, vectors):
                payload.append(
                    (
                        int(row["id"]),
                        MODEL_NAME,
                        DIM,
                        vector.astype("float16").tobytes(),
                        now,
                    )
                )
            conn.executemany(
                "INSERT OR REPLACE INTO vec(file_id, model, dim, vec, updated_at) VALUES(?,?,?,?,?)",
                payload,
            )
            conn.commit()
            done += len(part)
            with _JOB_LOCK:
                _STATE.update(
                    done=done,
                    percent=min(99, 10 + int(done * 89 / total)),
                    message=f"已编码 {done} / {total}",
                )
        _finish(conn, done)
    except Exception as exc:
        with _JOB_LOCK:
            _STATE.update(running=False, stage="error", message=f"语义索引失败：{exc}", error=str(exc), finished_at=time.time())
    finally:
        conn.close()


def _finish(conn, done: int) -> None:
    stamp = str(time.time())
    try:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('vec_stamp', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (stamp,),
        )
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('vec_model', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (MODEL_NAME,),
        )
        conn.commit()
    except Exception:
        pass
    with _LOCK:
        _CACHE.update(stamp="", ids=None, mat=None)
    with _JOB_LOCK:
        _STATE.update(running=False, stage="done", percent=100, message=f"语义索引完成：{done} 条", finished_at=time.time())


# ---------------------------------------------------------------- 检索


def _load_vectors(conn) -> tuple[Any, Any, list[int]]:
    np, _, _ = _imports()
    row = conn.execute("SELECT value FROM meta WHERE key='vec_stamp'").fetchone()
    stamp = row["value"] if row else ""
    with _LOCK:
        if _CACHE["mat"] is not None and _CACHE["stamp"] == stamp:
            return _CACHE["ids"], _CACHE["mat"], _CACHE["order"]
    found = conn.execute("SELECT file_id, dim, vec FROM vec").fetchall()
    if not found:
        with _LOCK:
            _CACHE.update(stamp=stamp, ids=np.zeros(0, dtype=np.int64), mat=np.zeros((0, DIM), dtype=np.float32), order=[])
        return _CACHE["ids"], _CACHE["mat"], _CACHE["order"]
    dim = int(found[0]["dim"] or DIM)
    ids = np.array([int(item["file_id"]) for item in found], dtype=np.int64)
    mat = np.frombuffer(b"".join(bytes(item["vec"]) for item in found), dtype=np.float16)
    mat = mat.reshape(-1, dim).astype(np.float32)
    with _LOCK:
        _CACHE.update(stamp=stamp, ids=ids, mat=mat, order=[int(x) for x in ids])
    return ids, mat, _CACHE["order"]


def search(query: str, limit: int = TOPK, platform: str = "", where: str = "", params: list | None = None) -> list[dict]:
    """返回 [{id, score}]，按相似度降序；模型 / 索引不可用时返回空。"""
    if not query or not ready():
        return []
    np, _, _ = _imports()
    conn = db.connect()
    try:
        ids, mat, _ = _load_vectors(conn)
        if not len(ids):
            return []
        vector = embed_query(query)
        if vector is None:
            return []
        scores = mat @ vector
        order = np.argsort(-scores)[: max(limit * 3, limit)]
        candidates = [(int(ids[index]), float(scores[index])) for index in order if float(scores[index]) >= MIN_SCORE]
        if not candidates:
            return []
        # 平台 / 会话 / 类型等过滤放在 SQL 里，避免把别的平台算进来
        clause = "f.id IN (" + ",".join("?" for _ in candidates) + ")"
        sql = f"SELECT f.id FROM files f WHERE {clause}" + (" AND " + where if where else "")
        args = [file_id for file_id, _ in candidates] + list(params or [])
        allowed = {int(row["id"]) for row in conn.execute(sql, args).fetchall()}
        result = [{"id": file_id, "score": score} for file_id, score in candidates if file_id in allowed]
        return result[:limit]
    except Exception:
        return []
    finally:
        conn.close()


def drop(file_ids: list[int]) -> None:
    """文件被移除 / 隔离时同步删向量。"""
    if not file_ids:
        return
    conn = db.connect()
    try:
        marks = ",".join("?" for _ in file_ids)
        conn.execute(f"DELETE FROM vec WHERE file_id IN ({marks})", file_ids)
        conn.commit()
    finally:
        conn.close()


def decode_score(value: float) -> str:
    return f"{value:.2f}"
