"""QQ NT 消息体的最小 protobuf 解码（只取聊天预览需要的文本/类型）。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

IMAGE_EXT = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "heic", "avif"}
VIDEO_EXT = {"mp4", "mov", "mkv", "avi", "webm", "m4v", "wmv"}


@dataclass
class Field:
    number: int
    wire: int
    value: int | None = None
    data: bytes | None = None


def _varint(buf: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    i = offset
    while i < len(buf):
        b = buf[i]
        i += 1
        value |= (b & 0x7F) << shift
        if not b & 0x80:
            return value, i
        shift += 7
        if shift > 63:
            break
    raise ValueError("varint overflow")


def decode_fields(buf: bytes, limit: int = 512) -> list[Field]:
    fields: list[Field] = []
    offset = 0
    while offset < len(buf) and len(fields) < limit:
        tag, offset = _varint(buf, offset)
        number, wire = tag >> 3, tag & 7
        if wire == 0:
            value, offset = _varint(buf, offset)
            fields.append(Field(number, wire, value=value))
        elif wire == 2:
            length, offset = _varint(buf, offset)
            end = offset + length
            if end > len(buf):
                break
            fields.append(Field(number, wire, data=buf[offset:end]))
            offset = end
        elif wire == 5:
            fields.append(Field(number, wire, value=int.from_bytes(buf[offset:offset + 4], "little")))
            offset += 4
        elif wire == 1:
            fields.append(Field(number, wire, value=int.from_bytes(buf[offset:offset + 8], "little")))
            offset += 8
        else:
            break
    return fields


def _text(data: bytes | None) -> str:
    if not data:
        return ""
    try:
        return data.decode("utf-8", "ignore").rstrip("\x00")
    except Exception:
        return ""


def _segment(buf: bytes) -> tuple[str, str]:
    """返回 (类型, 预览文本)。"""
    fields = decode_fields(buf)
    by_id: dict[int, Field] = {}
    for f in fields:
        by_id.setdefault(f.number, f)

    def num(n: int) -> int | None:
        f = by_id.get(n)
        return f.value if f and f.value is not None else None

    def raw(n: int) -> bytes | None:
        f = by_id.get(n)
        return f.data if f else None

    def text(n: int) -> str:
        return _text(raw(n))

    fallback = ""
    for f in fields:
        if f.number == 45815 and f.data:
            fallback = _text(f.data) or fallback

    filename = text(45402)
    ext = text(45419).lstrip(".").lower()
    if not ext and "." in filename:
        ext = filename.rsplit(".", 1)[-1].lower()

    if num(80900) is not None or text(80900):
        return "system", text(80900) or fallback
    if num(47601) or ext in VIDEO_EXT:
        return "video", fallback or (f"[视频] {filename}".strip() if filename else "[视频]")
    if raw(45600) or fallback == "[动画表情]":
        return "sticker", fallback or "[表情]"
    if ext in IMAGE_EXT or (filename and (num(45411) or 0) > 0 and (num(45412) or 0) > 0):
        return "image", fallback or (f"[图片] {filename}".strip() if filename else "[图片]")
    if filename or num(45405):
        return "file", fallback or (f"[文件] {filename}".strip() if filename else "[文件]")
    value = text(45101)
    if value:
        return "text", value
    if fallback:
        return "text", fallback
    return "unknown", ""


def decode_message(blob: bytes | None) -> tuple[str, str]:
    """解出 (类型, 文本)。"""
    if not blob:
        return "unknown", ""
    try:
        fields = decode_fields(blob)
    except Exception:
        return "unknown", ""
    segments: list[tuple[str, str]] = []
    for f in fields:
        if f.number == 40800 and f.data:
            segments.append(_segment(f.data))
    text = "\n".join(t for _k, t in segments if t)
    kinds = {k for k, t in segments if t or k != "unknown"}
    kind = "mixed" if len(kinds) > 1 else (next(iter(kinds)) if kinds else "unknown")
    return kind, text


KIND_LABEL = {
    "text": "文本",
    "image": "图片",
    "video": "视频",
    "file": "文件",
    "sticker": "表情",
    "system": "系统消息",
    "mixed": "混合消息",
    "unknown": "消息",
}
