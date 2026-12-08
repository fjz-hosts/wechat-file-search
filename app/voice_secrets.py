"""语音 API 密钥独立存储：DPAPI + 原子写 + .bak。

和 agent.key 的思路一致：绝不把 API Key / Secret 写进 config.json，
避免切换平台、写版本号等整文件重写把密钥覆盖掉。

文件：<数据目录>/voice.key
结构：
{
  "version": 2,
  "dpapi": "<base64>",          # Windows 当前用户可解
  "cleared": false              # 用户主动清除后，不再从旧配置复活
}
"""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from . import paths
from .credentials import _protect, _unprotect

_LOCK = threading.RLock()
FILE_NAME = "voice.key"
SECRET_FIELDS = {
    "xfyun": ("api_key", "api_secret"),
    "qwen": ("api_key",),
    "openai": ("api_key",),
}


def key_file() -> Path:
    return paths.home_dir() / FILE_NAME


def _backup_file() -> Path:
    return key_file().with_name(key_file().name + ".bak")


def _read_payload(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    if raw.get("dpapi"):
        try:
            secrets = json.loads(_unprotect(str(raw["dpapi"])))
            if isinstance(secrets, dict):
                return {**raw, "secrets": secrets}
        except Exception:
            return {**raw, "secrets": {}, "error": "dpapi"}
    secrets = raw.get("secrets")
    return {**raw, "secrets": secrets if isinstance(secrets, dict) else {}}


def _empty() -> dict[str, dict[str, str]]:
    return {provider: {field: "" for field in fields} for provider, fields in SECRET_FIELDS.items()}


def read() -> dict[str, dict[str, str]]:
    with _LOCK:
        payload = _read_payload(key_file()) if key_file().exists() else {}
        if not payload:
            payload = _read_payload(_backup_file()) if _backup_file().exists() else {}
        values = _empty()
        if payload.get("cleared"):
            return values
        secrets = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else {}
        for provider, fields in SECRET_FIELDS.items():
            source = secrets.get(provider) if isinstance(secrets.get(provider), dict) else {}
            for field in fields:
                values[provider][field] = str(source.get(field) or "").strip()
        if not any(values[p][f] for p in values for f in values[p]):
            legacy = _legacy_secrets()
            if legacy:
                _write_payload(legacy)
                for provider, fields in SECRET_FIELDS.items():
                    source = legacy.get(provider) or {}
                    for field in fields:
                        values[provider][field] = str(source.get(field) or "").strip()
        return values


def _legacy_secrets() -> dict[str, dict[str, str]]:
    """旧版本如果曾把 asr 密钥写进 config.json，迁移一次。"""
    try:
        raw = json.loads((paths.home_dir() / "config.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    asr = raw.get("asr") if isinstance(raw, dict) else None
    if not isinstance(asr, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for provider, fields in SECRET_FIELDS.items():
        source = asr.get(provider) if isinstance(asr.get(provider), dict) else asr
        for field in fields:
            value = str(source.get(field) or "").strip()
            if value:
                out.setdefault(provider, {})[field] = value
    return out


def _write_payload(secrets: dict[str, dict[str, str]]) -> None:
    path = key_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.exists():
            shutil.copy2(path, _backup_file())
    except OSError:
        pass
    plain = json.dumps(secrets, ensure_ascii=False).encode("utf-8")
    try:
        payload: dict[str, Any] = {"version": 2, "dpapi": _protect(plain), "cleared": False}
    except Exception:
        payload = {"version": 2, "secrets": secrets, "cleared": False}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x2)
        except Exception:
            pass


def write(patch: dict[str, Any]) -> dict[str, dict[str, str]]:
    """合并写入；空字符串表示删除该字段。"""
    with _LOCK:
        values = read()
        for provider, fields in SECRET_FIELDS.items():
            source = patch.get(provider) if isinstance(patch.get(provider), dict) else {}
            for field in fields:
                if field in source:
                    values[provider][field] = str(source.get(field) or "").strip()
        _write_payload(values)
        return values


def clear() -> None:
    with _LOCK:
        try:
            key_file().unlink(missing_ok=True)
        except OSError:
            pass
        try:
            payload = {"version": 2, "secrets": {}, "cleared": True}
            tmp = key_file().with_name(key_file().name + ".tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp, key_file())
        except OSError:
            pass


def presence() -> dict[str, dict[str, bool]]:
    values = read()
    return {
        provider: {field: bool(values[provider][field]) for field in fields}
        for provider, fields in SECRET_FIELDS.items()
    }
