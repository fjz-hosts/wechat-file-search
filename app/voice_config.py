"""语音模型配置：独立文件、独立密钥、升级不丢。

语音配置不写进 config.json。config.json 会被切换平台、保存微信 / QQ 密钥、
升级写版本号等操作整文件重写，历史上出现过「更新一次，配置就没了」。

这里把配置放在 <数据目录>/voice.json，密钥放在 <数据目录>/voice.key：
- 两个文件都在 data 目录，安装器升级时会随 data 一起搬走 / 保留；
- 先写 .tmp 再 os.replace，且保留 .bak，不会写出半截文件；
- 密钥用 Windows DPAPI 加密，只绑定当前用户；
- 旧版如果曾把 asr 写进 config.json，首次读取会自动迁移过来。
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from . import paths

_LOCK = threading.RLock()
FILE_NAME = "voice.json"

PROVIDERS = ("xfyun", "qwen", "openai", "local")

PROVIDER_LABELS = {
    "xfyun": "讯飞语音听写",
    "qwen": "阿里云百炼 Qwen-ASR",
    "openai": "OpenAI 兼容 Whisper",
    "local": "本地 faster-whisper",
}

DEFAULTS: dict[str, Any] = {
    "provider": "xfyun",
    "language": "zh",
    "xfyun": {
        "app_id": "",
        "endpoint": "wss://iat-api.xfyun.cn/v2/iat",
        "domain": "iat",
        "accent": "mandarin",
    },
    "qwen": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen3-asr-flash",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "whisper-1",
    },
    "local": {
        "model_dir": "",
        "device": "cpu",
        "compute_type": "int8",
    },
}


def config_file() -> Path:
    return paths.home_dir() / FILE_NAME


def _backup_file() -> Path:
    return config_file().with_name(config_file().name + ".bak")


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    return raw if isinstance(raw, dict) else None


def _legacy_asr() -> dict[str, Any]:
    """从旧 config.json 里找一次 asr 配置，兼容曾经试过语音配置的版本。"""
    try:
        raw = json.loads((paths.home_dir() / "config.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    asr = raw.get("asr") if isinstance(raw, dict) else None
    return asr if isinstance(asr, dict) else {}


def _merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if key not in out:
            continue
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            for sub_key, sub_value in value.items():
                if sub_key in out[key] and isinstance(sub_value, (str, int, float, bool)):
                    out[key][sub_key] = str(sub_value).strip() if isinstance(sub_value, str) else sub_value
        elif isinstance(value, str):
            out[key] = value.strip()
        elif isinstance(value, (int, float, bool)):
            out[key] = value
    provider = str(out.get("provider") or "").strip().lower()
    out["provider"] = provider if provider in PROVIDERS else "xfyun"
    language = str(out.get("language") or "zh").strip().lower()
    out["language"] = language if language in ("zh", "en", "auto") else "zh"
    return out


def load() -> dict[str, Any]:
    with _LOCK:
        path = config_file()
        data = _read_json(path)
        if data is None:
            data = _read_json(_backup_file())
        if data is None:
            legacy = _legacy_asr()
            if legacy:
                # 旧 asr 里可能混着 api_key / api_secret；先按 DEFAULTS 白名单
                # 清洗，再写 voice.json，绝不让密钥落到非加密文件。
                data = _merge(DEFAULTS, legacy)
                try:
                    _write(data)
                except OSError:
                    pass
        return _merge(DEFAULTS, data or {})


def public_config() -> dict[str, Any]:
    return {
        "ok": True,
        "config": load(),
        "providers": [
            {"id": key, "label": PROVIDER_LABELS[key]}
            for key in PROVIDERS
        ],
        "path": str(config_file()),
    }


def _write(data: dict[str, Any]) -> None:
    path = config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.exists() and _read_json(path) is not None:
            shutil.copy2(path, _backup_file())
    except OSError:
        pass
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def save(patch: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        data = _merge(load(), patch)
        _write(data)
        return data
