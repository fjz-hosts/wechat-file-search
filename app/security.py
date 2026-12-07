"""本地服务的信任边界：随机 token + Origin / Host 校验。

威胁模型很简单：本机 HTTP 服务只绑 127.0.0.1，但**浏览器里的任意网页也能向
127.0.0.1 发请求**。POST + JSON 会触发预检（我们不出 CORS 头，预检失败），
可 GET 型接口（/api/file/raw、/api/preview）不需要预检，恶意页面可以直接
用 <img>/<script> 命中，借此读取文件或探测数据。

因此：
- 每次启动生成一个高熵 token，写在 <数据目录>/api.token（同一台机器的桌面端、
  MCP、CLI 都从这里读）；
- 所有 /api/* 必须带 X-ChatSeek-Token 头、?token= 或同站 cookie 之一；
- 带 Origin 的请求，Origin 必须是本服务自己；
- Sec-Fetch-Site: cross-site 一律拒绝；
- Host 必须是 127.0.0.1 / localhost / [::1]（防 DNS rebinding）。
"""
from __future__ import annotations

import os
import re
import secrets
import threading
import urllib.parse
from http.cookies import SimpleCookie
from pathlib import Path

from . import paths

FILE_NAME = "api.token"
COOKIE_NAME = "wxs_token"
HEADER_NAME = "X-ChatSeek-Token"

_LOCK = threading.RLock()
_TOKEN = ""

_HOST_OK = re.compile(r"^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.I)


def token_file() -> Path:
    return paths.home_dir() / FILE_NAME


def _write(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(value, encoding="utf-8")
    os.replace(tmp, path)
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x2)
        except Exception:
            pass


def read_token(home: str | Path | None = None) -> str:
    """读取已有 token；供 MCP / CLI 等外部进程使用。"""
    path = (Path(home) / FILE_NAME) if home else token_file()
    try:
        value = path.read_text(encoding="utf-8").strip()
    except Exception:
        return ""
    return value


def ensure_token() -> str:
    """启动时调用：有就复用，没有就生成一个。"""
    global _TOKEN
    with _LOCK:
        if _TOKEN:
            return _TOKEN
        value = read_token()
        if len(value) < 16:
            value = secrets.token_urlsafe(32)
            try:
                _write(token_file(), value)
            except OSError:
                pass
        _TOKEN = value
        return value


def current_token() -> str:
    return _TOKEN or ensure_token()


def _same_origin(value: str, host_header: str) -> bool:
    """Origin 是否等于本服务（只比较 scheme + host + port）。"""
    try:
        parsed = urllib.parse.urlparse(value)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    origin_host = (parsed.hostname or "").lower()
    origin_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    host_header = host_header.strip()
    match = re.match(r"^(\[[^\]]+\]|[^:]+)(?::(\d+))?$", host_header)
    if not match:
        return False
    host = match.group(1).strip("[]").lower()
    port = int(match.group(2) or 80)
    if origin_host in ("localhost", "127.0.0.1", "::1") and host in ("localhost", "127.0.0.1", "::1"):
        return origin_port == port
    return False


def authorize(handler) -> bool:
    """校验一个请求是否可信。handler 是 BaseHTTPRequestHandler 实例。"""
    host_header = str(handler.headers.get("Host") or "")
    if host_header and not _HOST_OK.match(host_header):
        # 绑定域名 / 其他主机名访问：典型的 DNS rebinding
        return False

    origin = str(handler.headers.get("Origin") or "")
    if origin and origin != "null" and not _same_origin(origin, host_header):
        return False
    if str(handler.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
        return False

    expected = current_token()
    if not expected:
        return False

    supplied = str(handler.headers.get(HEADER_NAME) or "")
    if supplied and secrets.compare_digest(supplied, expected):
        return True

    parsed = urllib.parse.urlparse(str(getattr(handler, "path", "")))
    query = urllib.parse.parse_qs(parsed.query)
    value = (query.get("token") or [""])[0]
    if value and secrets.compare_digest(value, expected):
        return True

    raw_cookie = str(handler.headers.get("Cookie") or "")
    if raw_cookie:
        try:
            jar = SimpleCookie()
            jar.load(raw_cookie)
            cookie = jar.get(COOKIE_NAME)
            if cookie and secrets.compare_digest(str(cookie.value), expected):
                return True
        except Exception:
            return False
    return False


def cookie_header() -> str:
    """页面加载成功后下发的同站 cookie：之后同源 fetch / <img> 自动携带。"""
    return f"{COOKIE_NAME}={current_token()}; Path=/; SameSite=Strict; Max-Age=86400"
