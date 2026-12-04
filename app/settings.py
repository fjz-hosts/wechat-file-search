"""本地设置：手动数据目录、扫描偏好。只存本地，不出网。"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from .paths import config_file

_LOCK = threading.RLock()

DEFAULTS: dict[str, Any] = {
    # 用户手动添加的数据目录，优先级最高
    "manual_dirs": [],
    # 自动探测到的目录被用户手动忽略
    "ignored_dirs": [],
    # 是否在启动时自动增量扫描
    "scan_on_start": True,
    # 结果排序默认值
    "default_sort": "mtime_desc",
    # 二期开关：图片解密与 OCR（默认开启，密钥缺失时自动提示）
    "image_decode": True,
    "ocr_enabled": True,
    "auto_enrich": True,
    # 32 位十六进制图片密钥（留空表示自动从微信进程读取）
    "image_key": "",
    # 三期开关（默认关闭，需二次确认）
    "chat_decrypt": False,
}


def _read() -> dict[str, Any]:
    path = config_file()
    data: dict[str, Any] = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except Exception:
            data = {}
    merged = dict(DEFAULTS)
    merged.update({k: v for k, v in data.items() if k in DEFAULTS})
    return merged


def load() -> dict[str, Any]:
    with _LOCK:
        return _read()


def save(patch: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        data = _read()
        for key, value in patch.items():
            if key in DEFAULTS:
                data[key] = value
        path = config_file()
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return data


def manual_dirs() -> list[str]:
    dirs = load().get("manual_dirs") or []
    return [str(d) for d in dirs if isinstance(d, str) and d.strip()]


def add_manual_dir(path: str) -> dict[str, Any]:
    path = str(Path(path))
    data = load()
    dirs = [d for d in data["manual_dirs"] if os.path.normcase(d) != os.path.normcase(path)]
    dirs.insert(0, path)
    return save({"manual_dirs": dirs})


def remove_manual_dir(path: str) -> dict[str, Any]:
    data = load()
    dirs = [d for d in data["manual_dirs"] if os.path.normcase(d) != os.path.normcase(path)]
    return save({"manual_dirs": dirs})
