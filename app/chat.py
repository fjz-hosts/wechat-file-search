"""聊天记录统一入口：按当前平台分派到微信 / QQ 适配层。"""
from __future__ import annotations

from typing import Any

from . import chat_source, qq_chat, settings


def _platform() -> str:
    return settings.current_platform()


def available() -> bool:
    return chat_source.available() if _platform() == "wechat" else False


def connect() -> dict[str, Any]:
    if _platform() == "qq":
        return qq_chat.status()
    return chat_source.connect()


def reopen() -> dict[str, Any]:
    if _platform() == "qq":
        return qq_chat.status()
    return chat_source.reopen()


def status() -> dict[str, Any]:
    if _platform() == "qq":
        return qq_chat.status()
    data = chat_source.status()
    data["platform"] = "wechat"
    return data


def sessions() -> list[dict[str, Any]]:
    return qq_chat.sessions() if _platform() == "qq" else chat_source.sessions()


def messages(session: str, limit: int = 300) -> list[dict[str, Any]]:
    if _platform() == "qq":
        return qq_chat.messages(session, limit)
    return chat_source.messages(session, limit)


def database():
    return chat_source.database() if _platform() == "wechat" else None


def platform() -> str:
    return _platform()


__all__ = [
    "available",
    "connect",
    "reopen",
    "status",
    "sessions",
    "messages",
    "database",
    "platform",
]
