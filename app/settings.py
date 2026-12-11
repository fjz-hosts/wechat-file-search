"""本地设置：当前平台、手动数据目录、扫描偏好。只存本地，不出网。"""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from . import platforms
from .paths import config_file

_LOCK = threading.RLock()

DEFAULTS: dict[str, Any] = {
    # 当前查看的平台：wechat / qq / wecom
    "platform": "wechat",
    # 微信：用户手动添加的数据目录，优先级最高
    "manual_dirs": [],
    # QQ：用户手动添加的 Tencent Files 目录
    "manual_dirs_qq": [],
    # 企业微信：用户手动添加的 WXWork 目录
    "manual_dirs_wecom": [],
    # 自动探测到的目录被用户手动忽略
    "ignored_dirs": [],
    # 是否在启动时自动增量扫描
    "scan_on_start": True,
    # 后台常驻索引：微信有新图片 / 新文件时自动补进索引
    "auto_index": True,
    # 结果排序默认值
    "default_sort": "mtime_desc",
    # 语义检索：本地 bge-small-zh 向量召回，模型未安装时自动跳过
    "semantic": True,
    # 语义模型目录（留空 = data/models/bge-small-zh）
    "semantic_dir": "",
    # 二期开关：图片解密与 OCR（默认开启，密钥缺失时自动提示）
    "image_decode": True,
    "ocr_enabled": True,
    "auto_enrich": True,
    # 32 位十六进制图片密钥（仅微信使用，留空表示自动从微信进程读取）
    "image_key": "",
    # QQ NT 数据库口令（16 位，首次用 QQBackup 工具提取；只存本机）
    "qq_key": "",
    # 三期开关（默认关闭，需二次确认）
    "chat_decrypt": False,
    # 上次运行的版本号：用于升级后展示「本次更新内容」
    "last_run_version": "",
    # 内置 AI 助手：OpenAI 兼容接口配置（只存本机，不上传）
    "agent": {
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "api_key": "",
        "temperature": 0.3,
        "max_steps": 8,
    },
}


def _read_json(path: Path) -> dict[str, Any] | None:
    """读一个配置文件；不存在、损坏、类型不对都返回 None。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    return raw if isinstance(raw, dict) else None


def _backup_file() -> Path:
    return config_file().with_name(config_file().name + ".bak")


def _read() -> dict[str, Any]:
    path = config_file()
    data = _read_json(path)
    if data is None and path.exists():
        # 文件损坏 / 被占用：优先用上一次成功保存的快照，绝不用默认值直接覆盖
        data = _read_json(_backup_file())
    if data is None:
        data = {}
    # 深拷贝默认值：调用方原地修改不会污染 DEFAULTS，也不再共享嵌套的 agent 字典
    merged: dict[str, Any] = json.loads(json.dumps(DEFAULTS))
    for key, value in data.items():
        if key not in DEFAULTS:
            continue
        if isinstance(value, dict) and isinstance(DEFAULTS.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def load() -> dict[str, Any]:
    with _LOCK:
        return _read()


def save(patch: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        data = _read()
        for key, value in patch.items():
            if key in DEFAULTS:
                if isinstance(value, dict) and isinstance(data.get(key), dict):
                    data[key] = {**data[key], **value}
                else:
                    data[key] = value
        path = config_file()
        # 覆盖前留一份可读的上一版，文件损坏时能自愈
        try:
            if path.exists() and _read_json(path) is not None:
                backup = _backup_file()
                shutil.copy2(path, backup)
        except OSError:
            pass
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return data


def current_platform() -> str:
    return platforms.normalize(load().get("platform"))


def set_platform(value: str) -> str:
    key = platforms.normalize(value)
    save({"platform": key})
    return key


_DIRS_KEYS = {
    "wechat": "manual_dirs",
    "qq": "manual_dirs_qq",
    "wecom": "manual_dirs_wecom",
}


def _dirs_key(platform: str | None = None) -> str:
    key = platforms.normalize(platform or current_platform())
    return _DIRS_KEYS.get(key, "manual_dirs")


def manual_dirs(platform: str | None = None) -> list[str]:
    dirs = load().get(_dirs_key(platform)) or []
    return [str(d) for d in dirs if isinstance(d, str) and d.strip()]


def add_manual_dir(path: str, platform: str | None = None) -> dict[str, Any]:
    path = str(Path(path))
    key = _dirs_key(platform)
    data = load()
    dirs = [d for d in data[key] if os.path.normcase(d) != os.path.normcase(path)]
    dirs.insert(0, path)
    return save({key: dirs})


def remove_manual_dir(path: str, platform: str | None = None) -> dict[str, Any]:
    key = _dirs_key(platform)
    data = load()
    dirs = [d for d in data[key] if os.path.normcase(d) != os.path.normcase(path)]
    return save({key: dirs})
