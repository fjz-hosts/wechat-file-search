"""内置 AI 助手的模型 API Key 独立存储。

以前 API Key 跟着 config.json 一起存，而 config.json 会被很多地方整文件重写：
切换平台、保存微信 / QQ 密钥、自动识别图片密钥、升级后写入版本号……只要其中
任何一次读取不完整，Key 就会跟整个文件一起被默认值覆盖，表现就是「更新一次，
AI 助手里的 Key 就没了」。另外便携版 / 预览版 / MCP 自动拉起的后端可能落在
另一个数据目录，Key 写进「另一份 config.json」后同样看起来像丢失。

现在 Key 单独放在 <数据目录>/agent.key：
- 只有「保存 Key / 清除 Key」会写这个文件，不再受 config.json 整文件重写影响；
- 先写 .tmp 再 os.replace，原子替换，不会写出半截文件；
- 首次读取时如果这里为空，会自动迁移 config.json 里的旧 Key，并在其它已知
  数据目录（旧版 WeSeek / 微信附件检索、%LOCALAPPDATA%、程序目录 data）
  里找一次，换版本或换数据目录后不需要用户重新填；
- 用户主动清除后写入 cleared 标记，重启不会再从旧目录「复活」。
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import threading
from ctypes import wintypes as wt
from pathlib import Path
from typing import Any

from . import paths

FILE_NAME = "agent.key"
_LOCK = threading.RLock()

# Windows DPAPI：绑定当前用户，别的账户 / 拷到别的机器都解不开。
# 失败时退回明文（旧格式仍可读），绝不因为“解不开”让用户再丢一次 Key。
CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _protect(plain: bytes) -> str:
    buf = ctypes.create_string_buffer(plain, len(plain))
    blob_in = _DataBlob(len(plain), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DataBlob()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "ChatSeek agent key",
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError("CryptProtectData 失败")
    try:
        raw = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    return base64.b64encode(raw).decode("ascii")


def _unprotect(blob_b64: str) -> str:
    raw = base64.b64decode(blob_b64.encode("ascii"))
    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DataBlob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DataBlob()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out)
    )
    if not ok:
        raise OSError("CryptUnprotectData 失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8", "replace")
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _encrypt(key: str) -> dict[str, Any]:
    if os.name == "nt":
        try:
            return {"version": 2, "dpapi": _protect(key.encode("utf-8")), "cleared": False}
        except Exception:
            pass
    return {"version": 2, "api_key": key, "cleared": False}


def key_file() -> Path:
    return paths.home_dir() / FILE_NAME


def _read_payload(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    if isinstance(raw, str):
        return {"api_key": raw}
    if not isinstance(raw, dict):
        return {}
    if raw.get("dpapi"):
        try:
            raw = dict(raw)
            raw["api_key"] = _unprotect(str(raw["dpapi"]))
        except Exception:
            # 换了账户 / 换了机器：解不开就当没有，文件保留不删
            raw = {**raw, "api_key": "", "error": "dpapi"}
    return raw


def _read_file(path: Path) -> str:
    return str(_read_payload(path).get("api_key") or "").strip()


def cleared() -> bool:
    """用户是否在本次数据目录里主动清除过 Key。"""
    return bool(_read_payload(key_file()).get("cleared"))


def read() -> str:
    with _LOCK:
        if not key_file().exists():
            return ""
        return _read_file(key_file())


def _write_payload(payload: dict[str, Any]) -> None:
    path = key_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    if os.name == "nt":
        # 只是隐藏，不进资源管理器；真正的保护仍然是「只存本机、不出网」
        try:
            import ctypes

            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x2)
        except Exception:
            pass


def write(key: str) -> None:
    key = str(key or "").strip()
    with _LOCK:
        if not key:
            clear()
            return
        _write_payload(_encrypt(key))


def clear() -> None:
    """清除 Key，并留下标记：以后重启不要再从旧目录迁移回来。"""
    with _LOCK:
        try:
            key_file().unlink(missing_ok=True)
        except OSError:
            pass
        try:
            _write_payload({"version": 2, "api_key": "", "cleared": True})
        except OSError:
            pass


def _config_key(path: Path) -> str:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return ""
    agent = raw.get("agent") if isinstance(raw, dict) else None
    if isinstance(agent, dict):
        return str(agent.get("api_key") or "").strip()
    return ""


def _home_candidates() -> list[Path]:
    """历史上可能存过 Key 的数据目录，顺序大致等于「越新越靠前」。"""
    seen: set[str] = set()
    out: list[Path] = []

    def add(base: str | None, name: str) -> None:
        if not base:
            return
        home = Path(base) / name / "data"
        key = os.path.normcase(str(home))
        if key in seen:
            return
        seen.add(key)
        out.append(home)

    appdata = os.environ.get("APPDATA") or ""
    local = os.environ.get("LOCALAPPDATA") or ""
    for name in ("ChatSeek", "WeSeek", "微信附件检索"):
        add(appdata, name)
    for name in ("ChatSeek", "WeSeek", "微信附件检索"):
        add(local, name)
    # 便携版：程序目录 / data
    try:
        portable = paths.app_dir() / "data"
        key = os.path.normcase(str(portable))
        if key not in seen:
            seen.add(key)
            out.append(portable)
    except Exception:
        pass
    return out


def import_legacy() -> str:
    """当前数据目录没有 Key 时，从 config.json 或其它数据目录找一次。

    返回迁移过来的 Key；找不到返回空串。用户主动清除过就不再迁移。
    """
    if cleared():
        return ""
    current = os.path.normcase(str(paths.home_dir()))
    for home in _home_candidates():
        if os.path.normcase(str(home)) == current:
            continue
        key = _read_file(home / FILE_NAME) or _config_key(home / "config.json")
        if key:
            write(key)
            return key
    return ""
