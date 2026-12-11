"""平台定义：同一套索引与检索，支持微信、QQ、企业微信三种本机数据源。

这里只放与界面/探测共用的元信息，具体目录结构分别在 detect.py（微信）、
qq.py（QQ）和 wecom.py（企业微信）里实现。
"""
from __future__ import annotations

from typing import Any

PLATFORMS: dict[str, dict[str, Any]] = {
    "wechat": {
        "key": "wechat",
        "name": "微信",
        "short": "微信",
        "data_hint": "xwechat_files / WeChat Files",
        "root_hint": "包含 xwechat_files 或 WeChat Files 的目录",
        "dir_help": "按「手动添加 → 微信配置 → 文档目录 → 各盘符」自动探测",
    },
    "qq": {
        "key": "qq",
        "name": "QQ",
        "short": "QQ",
        "data_hint": "Tencent Files",
        "root_hint": "包含 Tencent Files 的目录",
        "dir_help": "按「手动添加 → 文档目录 → 各盘符」自动探测 Tencent Files",
    },
    "wecom": {
        "key": "wecom",
        "name": "企业微信",
        "short": "企微",
        "data_hint": "WXWork",
        "root_hint": "包含 WXWork 的目录（其下按企业 ID 分目录）",
        "dir_help": "按「手动添加 → 文档目录 → 企业微信配置 → 各盘符」自动探测 WXWork",
    },
}

DEFAULT = "wechat"


def normalize(value: Any) -> str:
    key = str(value or "").strip().lower()
    return key if key in PLATFORMS else DEFAULT


def meta(value: Any) -> dict[str, Any]:
    return dict(PLATFORMS[normalize(value)])


def label(value: Any) -> str:
    return PLATFORMS[normalize(value)]["name"]


def all_platforms() -> list[dict[str, Any]]:
    return [dict(item) for item in PLATFORMS.values()]
