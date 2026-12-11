"""检索框里的高级语法。

支持（大小写不敏感，中英文均可，顺序随意）：

    type:pdf 合同          → 只看 PDF
    类型:图片 座位表        → 只看图片
    size:>50M 课件         → 大于 50MB
    size:1M-20M 截图
    after:2025-01 报价     → 2025 年 1 月及以后
    before:2025-06-15
    会话:张三 预算          → 同一会话
    ext:docx,xlsx 统计

解析出来的条件交给 db.search，剩下的人类语言仍然走全文索引。
"""
from __future__ import annotations

import datetime as dt
import re

_SIZE_RE = re.compile(r"^(>=|<=|>|<)?\s*(\d+(?:\.\d+)?)\s*(b|k|kb|m|mb|g|gb)?$", re.I)
_RANGE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(b|k|kb|m|mb|g|gb)?\s*[-~]\s*(\d+(?:\.\d+)?)\s*(b|k|kb|m|mb|g|gb)?$", re.I)
_DATE_RE = re.compile(r"^(\d{4})(?:[-/.](\d{1,2}))?(?:[-/.](\d{1,2}))?$")

_UNITS = {"b": 1, "k": 1024, "kb": 1024, "m": 1024**2, "mb": 1024**2, "g": 1024**3, "gb": 1024**3}
_TYPE_CATEGORY = {
    "文档": "文档", "doc": "文档", "word": "文档", "excel": "文档", "ppt": "文档",
    "图片": "图片", "image": "图片", "img": "图片", "photo": "图片",
    "视频": "视频", "video": "视频", "movie": "视频",
    "语音": "语音", "audio": "语音", "voice": "语音",
}
_TYPE_EXT = {
    "pdf": "pdf", "docx": "docx", "doc": "doc", "xlsx": "xlsx", "xls": "xls",
    "pptx": "pptx", "ppt": "ppt", "txt": "txt", "md": "md", "zip": "zip",
    "rar": "rar", "csv": "csv", "json": "json",
}
_KEYS = {
    "type": "type", "类型": "type", "kind": "type",
    "ext": "ext", "扩展名": "ext", "格式": "ext",
    "size": "size", "大小": "size",
    "after": "after", "since": "after", "from": "after", "之后": "after", "起": "after",
    "before": "before", "until": "before", "to": "before", "之前": "before",
    "conv": "conv", "conversation": "conv", "会话": "conv", "聊天": "conv", "群": "conv",
    "tag": "tag", "标签": "tag",
    "sender": "sender", "from_sender": "sender", "人": "sender", "发送者": "sender", "发件人": "sender",
}


def _bytes(value: str, unit: str) -> float:
    scale = _UNITS.get((unit or "b").lower(), 1)
    return float(value) * scale


def _date(value: str, end: bool = False) -> float | None:
    match = _DATE_RE.match(value.strip())
    if not match:
        return None
    year = int(match.group(1))
    month = int(match.group(2) or (12 if end else 1))
    day = int(match.group(3) or (0 if end else 1))
    try:
        if end:
            if match.group(3):
                stamp = dt.datetime(year, month, day)
            elif match.group(2):
                # 只写到月份：包含整月
                stamp = dt.datetime(year, month, 1) + dt.timedelta(days=32)
                stamp = stamp.replace(day=1)
            else:
                stamp = dt.datetime(year + 1, 1, 1)
        else:
            stamp = dt.datetime(year, month, max(1, day))
    except ValueError:
        return None
    return stamp.timestamp()


def parse(query: str) -> dict:
    """返回 {q, category, conv, tag, filters}；解析不了的片段原样留在 q 里。"""
    text_parts: list[str] = []
    filters: dict = {}
    category = ""
    conv = ""
    tag = ""
    for token in (query or "").split():
        if ":" not in token and "：" not in token:
            text_parts.append(token)
            continue
        normalized = token.replace("：", ":")
        raw_key, _, value = normalized.partition(":")
        key = _KEYS.get(raw_key.strip().lower())
        value = value.strip()
        if not key or not value:
            text_parts.append(token)
            continue
        if key == "type":
            lowered = value.lower()
            if lowered in _TYPE_CATEGORY:
                category = _TYPE_CATEGORY[lowered]
            elif lowered in _TYPE_EXT:
                filters.setdefault("exts", []).append(_TYPE_EXT[lowered])
            else:
                text_parts.append(token)
        elif key == "ext":
            exts = [item.strip().lower().lstrip(".") for item in re.split(r"[,，]", value) if item.strip()]
            if exts:
                filters.setdefault("exts", []).extend(exts)
        elif key == "size":
            range_match = _RANGE_RE.match(value)
            if range_match:
                filters["size_min"] = _bytes(range_match.group(1), range_match.group(2) or "b")
                filters["size_max"] = _bytes(range_match.group(3), range_match.group(4) or "b")
            else:
                match = _SIZE_RE.match(value)
                if not match:
                    text_parts.append(token)
                    continue
                amount = _bytes(match.group(2), match.group(3) or "b")
                operator = match.group(1) or ">="
                if operator in (">", ">="):
                    filters["size_min"] = amount
                elif operator in ("<", "<="):
                    filters["size_max"] = amount
        elif key in ("after", "before"):
            stamp = _date(value, end=(key == "before"))
            if stamp is None:
                text_parts.append(token)
                continue
            filters["mtime_min" if key == "after" else "mtime_max"] = stamp
        elif key == "conv":
            conv = value
        elif key == "sender":
            filters["sender"] = value
        elif key == "tag":
            tag = value
    if filters.get("exts"):
        filters["exts"] = list(dict.fromkeys(filters["exts"]))
    return {"q": " ".join(text_parts).strip(), "category": category, "conv": conv, "tag": tag, "filters": filters}
