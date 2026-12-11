"""聊天记录统一入口：按当前平台分派到微信 / QQ 适配层。"""
from __future__ import annotations

from typing import Any

from . import chat_source, qq_chat, settings

# 企业微信本期只做附件：桌面版聊天库是 SQLCipher，密钥与合规风险都高，不读
_WECOM_NOTICE: dict[str, Any] = {
    "ok": False,
    "platform": "wecom",
    "encrypted": False,
    "account": "",
    "account_name": "",
    "message": "企业微信本期只做附件索引，不读聊天库",
    "hint": "桌面版聊天记录是加密库，本期不解析；文件、图片、视频与语音的检索不受影响。",
}


def _platform() -> str:
    return settings.current_platform()


def available() -> bool:
    return chat_source.available() if _platform() == "wechat" else False


def connect() -> dict[str, Any]:
    if _platform() == "wecom":
        return dict(_WECOM_NOTICE)
    if _platform() == "qq":
        return qq_chat.status()
    return chat_source.connect()


def reopen() -> dict[str, Any]:
    if _platform() == "wecom":
        return dict(_WECOM_NOTICE)
    if _platform() == "qq":
        return qq_chat.status()
    return chat_source.reopen()


def status() -> dict[str, Any]:
    if _platform() == "wecom":
        return dict(_WECOM_NOTICE)
    if _platform() == "qq":
        return qq_chat.status()
    data = chat_source.status()
    data["platform"] = "wechat"
    return data


def sessions() -> list[dict[str, Any]]:
    if _platform() == "wecom":
        return []
    return qq_chat.sessions() if _platform() == "qq" else chat_source.sessions()


def messages(session: str, limit: int = 300) -> list[dict[str, Any]]:
    if _platform() == "wecom":
        return []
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
