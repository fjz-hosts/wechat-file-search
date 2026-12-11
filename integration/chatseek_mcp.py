#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ChatSeek MCP Server

把本机 ChatSeek（微信 / QQ 聊天附件本地检索工具）的能力暴露给 AI：
搜索、最近图片/文件、正文与 OCR、重复文件、清理、导出、聊天记录、统计。

设计边界（重要）：
1. 本进程只连 127.0.0.1 上由 ChatSeek 后端提供的 HTTP API，不重写检索逻辑；
2. 除“安装 / 更新”工具外不访问任何外网，安装工具只下载、不上传；
3. 默认 privacy=content：直接返回文件名、时间、大小、路径、正文、OCR 与聊天内容；
   metadata 模式可切回只返回元数据。
4. 原始文件可以直接交付：chatseek_send_file 会把图片解密、其他文件按原名复制到
   发件箱，返回可直接作为聊天附件的本地路径，不需要二次确认。
5. 删除类操作一律“先出计划 → 确认令牌 → 再执行”，不会静默删除。

用法：
    python chatseek_mcp.py                 # MCP stdio server
    python chatseek_mcp.py --list-tools    # 查看工具
    python chatseek_mcp.py --cli search --args "{\"q\":\"合同\"}"
    python chatseek_mcp.py --selftest
    python chatseek_mcp.py --print-config
    python chatseek_mcp.py --install
"""
from __future__ import annotations

import argparse
import atexit
import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VERSION = "1.8.0"
SERVER_NAME = "chatseek"
APP_NAME = "ChatSeek"
REPO = "fjz-hosts/wechat-file-search"
PORT_RANGE = range(8710, 8740)
CONFIRM_TTL = 600
MAX_PAGE = 100

MIRRORS = [
    "https://gh-proxy.org",
    "https://ghproxy.imciel.com",
    "https://ghfast.top",
    "https://hk.gh-proxy.com",
    "https://gh.monlor.com",
    "https://gh-proxy.com",
    "",
]

CATEGORIES = ["全部", "图片", "视频", "文档", "语音", "其他"]

# ---------------------------------------------------------------- 路径与安装


def _local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or Path.home())


def _program_files() -> list[Path]:
    out = []
    for name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        value = os.environ.get(name)
        if value:
            out.append(Path(value))
    return out


def _registry_installs() -> list[Path]:
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:
        return []
    roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    found: list[Path] = []
    for hive, path in roots:
        try:
            key = winreg.OpenKey(hive, path)
        except OSError:
            continue
        try:
            count = winreg.QueryInfoKey(key)[0]
        except OSError:
            continue
        for index in range(count):
            try:
                sub = winreg.OpenKey(key, winreg.EnumKey(key, index))
            except OSError:
                continue
            try:
                try:
                    display = str(winreg.QueryValueEx(sub, "DisplayName")[0])
                except OSError:
                    continue
                if "chatseek" not in display.lower():
                    continue
                for value_name in ("InstallLocation", "DisplayIcon"):
                    try:
                        raw = str(winreg.QueryValueEx(sub, value_name)[0]).strip('"')
                    except OSError:
                        continue
                    if not raw:
                        continue
                    candidate = Path(raw)
                    if candidate.suffix.lower() in (".exe", ".ico"):
                        candidate = candidate.parent
                        if candidate.name.lower() == "backend":
                            candidate = candidate.parent.parent
                    found.append(candidate)
            finally:
                sub.Close()
        key.Close()
    return found


def _registry_app_keys() -> list[Path]:
    """electron-builder 把真实安装目录写在 HKCU\\Software\\<appGuid>\\InstallLocation。

    卸载项里只有 DisplayIcon（<安装目录>\\uninstallerIcon.ico），没有 InstallLocation，
    光看卸载项会把目录认成那个 .ico 文件。这里按 ShortcutName 认准本产品再取路径。
    """
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:
        return []
    found: list[Path] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software")
    except OSError:
        return []
    try:
        count = winreg.QueryInfoKey(root)[0]
    except OSError:
        count = 0
    for index in range(count):
        try:
            sub = winreg.OpenKey(root, winreg.EnumKey(root, index))
        except OSError:
            continue
        try:
            try:
                shortcut = str(winreg.QueryValueEx(sub, "ShortcutName")[0]).strip('"')
            except OSError:
                continue
            if shortcut.lower() != "chatseek":
                continue
            try:
                raw = str(winreg.QueryValueEx(sub, "InstallLocation")[0]).strip('"')
            except OSError:
                continue
            if raw:
                found.append(Path(raw))
        finally:
            sub.Close()
    root.Close()
    return found


def candidate_installs() -> list[Path]:
    out: list[Path] = []
    env_dir = os.environ.get("CHATSEEK_INSTALL_DIR")
    if env_dir:
        out.append(Path(env_dir))
    out.extend(_registry_app_keys())
    out.extend(_registry_installs())
    out.append(_local_appdata() / "Programs" / APP_NAME)
    for root in _program_files():
        out.append(root / APP_NAME)
    out.append(Path("C:/Program Files") / APP_NAME)
    out.append(Path("C:/Program Files (x86)") / APP_NAME)
    seen, unique = set(), []
    for item in out:
        key = str(item).lower()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def backend_exe_in(install: Path) -> Path | None:
    for rel in (
        Path("resources") / "backend" / "ChatSeek.exe",
        Path("backend") / "ChatSeek.exe",
        Path("ChatSeek.exe"),
    ):
        target = install / rel
        if target.is_file():
            return target
    return None


def dev_root() -> Path | None:
    override = os.environ.get("CHATSEEK_PROJECT")
    if override and (Path(override) / "app" / "main.py").is_file():
        return Path(override)
    here = Path(__file__).resolve().parent
    if (here.parent / "app" / "main.py").is_file():
        return here.parent
    return None


def resolve_backend() -> dict:
    """返回 {mode, command, cwd, home, install, exe}。"""
    root = dev_root()
    env_python = os.environ.get("CHATSEEK_PYTHON") or os.environ.get("WXS_PYTHON")
    if root and env_python:
        return {
            "mode": "dev",
            "command": [env_python, "-m", "app.main"],
            "cwd": str(root),
            "home": resolve_home(root),
            "install": None,
            "exe": None,
            "project": str(root),
        }
    for install in candidate_installs():
        exe = backend_exe_in(install)
        if exe:
            return {
                "mode": "exe",
                "command": [str(exe)],
                "cwd": str(exe.parent),
                "home": resolve_home(None, install),
                "install": str(install),
                "exe": str(exe),
                "project": None,
            }
    if root:
        return {
            "mode": "dev",
            "command": [sys.executable, "-m", "app.main"],
            "cwd": str(root),
            "home": resolve_home(root),
            "install": None,
            "exe": None,
            "project": str(root),
        }
    return {"mode": "missing", "command": [], "cwd": "", "home": None, "install": None, "exe": None, "project": None}


def resolve_home(dev: Path | None = None, install: Path | None = None) -> str | None:
    for name in ("CHATSEEK_DATA", "WXS_HOME"):
        value = os.environ.get(name)
        if value:
            return str(Path(value))
    candidates: list[Path] = []
    if dev:
        candidates.append(dev / "data")
    if install:
        candidates.append(install / "data")
    # 安装版的数据目录在 <安装目录>\data（例如 D:\ChatSeek\data），优先于任何
    # %APPDATA% / %LOCALAPPDATA% 旧位置，避免 C 盘再存一份
    for found in candidate_installs():
        candidates.append(found / "data")
        # 安装器升级时暂存的同级目录，应用还没启动也先读它
        candidates.append(found.parent / f"{found.name}-data")
    # 旧版本放在 %APPDATA%\ChatSeek\data，只作为迁移前的兜底
    appdata = os.environ.get("APPDATA") or ""
    local = os.environ.get("LOCALAPPDATA") or ""
    if appdata:
        candidates.append(Path(appdata) / APP_NAME / "data")
        candidates.append(Path(appdata) / "WeSeek" / "data")
    candidates.append(_local_appdata() / APP_NAME / "data")
    if local:
        candidates.append(Path(local) / "WeSeek" / "data")
    seen: set[str] = set()
    unique: list[Path] = []
    for item in candidates:
        key = os.path.normcase(str(item))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    candidates = unique
    for item in candidates:
        if (item / "index.db").is_file() or (item / "config.json").is_file():
            return str(item)
    # 没有现成数据：安装版落在安装目录，源码运行落在仓库 data
    if install:
        return str(Path(install) / "data")
    if dev:
        return str(dev / "data")
    for found in candidate_installs():
        return str(found / "data")
    return str(candidates[-1])


def installed_version() -> str:
    info = resolve_backend()
    if info["mode"] == "missing":
        return ""
    if info["mode"] == "dev":
        init = Path(info["project"]) / "app" / "__init__.py"
        try:
            match = re.search(r'__version__\s*=\s*"([^"]+)"', init.read_text(encoding="utf-8"))
            return match.group(1) if match else ""
        except Exception:
            return ""
    try:
        result = subprocess.run(
            info["command"] + ["--version"],
            cwd=info["cwd"],
            capture_output=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        text = (result.stdout or b"").decode("utf-8", "replace").strip()
        match = re.search(r"(\d+\.\d+\.\d+)", text)
        return match.group(1) if match else ""
    except Exception:
        return ""


# ---------------------------------------------------------------- HTTP 客户端


def _opener():
    # 明确禁用系统代理：本地回环请求绝不经过任何第三方
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


class BackendError(RuntimeError):
    pass


class Backend:
    def __init__(self) -> None:
        self.base = ""
        self.token = ""
        self.proc: subprocess.Popen | None = None
        self.attached = False
        self.info = resolve_backend()
        atexit.register(self.stop)

    def read_token(self) -> str:
        """本机接口要求 token：和桌面端一样，从数据目录的 api.token 读。"""
        homes: list[str] = []
        for name in ("CHATSEEK_DATA", "WXS_HOME"):
            value = os.environ.get(name)
            if value:
                homes.append(str(Path(value)))
        if self.info.get("home"):
            homes.append(str(self.info["home"]))
        try:
            resolved = resolve_home(dev_root())
            if resolved:
                homes.append(str(resolved))
        except Exception:
            pass
        for home in homes:
            try:
                value = (Path(home) / "api.token").read_text(encoding="utf-8").strip()
            except Exception:
                continue
            if value:
                self.token = value
                return value
        return ""

    # -- 基础请求
    def request(self, path: str, params: dict | None = None, body: dict | None = None, timeout: float = 90) -> dict:
        if not self.base:
            raise BackendError("后端尚未启动")
        url = self.base + path
        if params:
            clean = {k: v for k, v in params.items() if v not in (None, "")}
            if clean:
                url += "?" + urllib.parse.urlencode(clean, doseq=True)
        data = None
        headers = {}
        token = self.read_token() or self.token
        if token:
            headers["X-ChatSeek-Token"] = token
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = urllib.request.Request(url, data=data, headers=headers)
        try:
            with _opener().open(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                return json.loads(raw)
            except Exception:
                raise BackendError(f"后端返回 {exc.code}：{raw[:300]}") from exc
        except Exception as exc:
            raise BackendError(f"连接本地后端失败：{exc}") from exc

    def health(self, base: str | None = None, timeout: float = 0.8) -> dict | None:
        old = self.base
        if base:
            self.base = base
        try:
            data = self.request("/api/health", timeout=timeout)
            return data if data.get("ok") else None
        except Exception:
            return None
        finally:
            if base:
                self.base = old

    # -- 启动 / 接管
    def ensure(self) -> dict:
        if self.base:
            health = self.health(self.base)
            if health:
                return {"url": self.base, "attached": self.attached, "version": health.get("version", "")}
            self.base = ""

        env_url = os.environ.get("CHATSEEK_BACKEND_URL", "").strip().rstrip("/")
        if env_url:
            health = self.health(env_url)
            if health:
                self.base = env_url
                self.attached = True
                return {"url": self.base, "attached": True, "version": health.get("version", "")}
            raise BackendError(f"CHATSEEK_BACKEND_URL 指向的地址不可用：{env_url}")

        for port in PORT_RANGE:
            base = f"http://127.0.0.1:{port}"
            health = self.health(base)
            if health and str(health.get("name") or "").lower() == APP_NAME.lower():
                self.base = base
                self.attached = True
                return {"url": self.base, "attached": True, "version": health.get("version", "")}

        # 其他 AI 客户端先前拉起的 MCP 后端：直接接管，避免同库多实例
        runtime = read_runtime()
        runtime_url = str(runtime.get("url") or "").strip().rstrip("/")
        if runtime_url:
            health = self.health(runtime_url)
            if health and str(health.get("name") or "").lower() == APP_NAME.lower():
                self.base = runtime_url
                self.attached = True
                return {"url": self.base, "attached": True, "version": health.get("version", "")}
            clear_runtime()

        self.info = resolve_backend()
        if self.info["mode"] == "missing":
            raise BackendError(
                "本机没有找到 ChatSeek。请先调用 chatseek_install 安装，"
                "或手动安装后重启 AI 客户端。"
            )

        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        env = os.environ.copy()
        env.update(
            {
                "WXS_EMBEDDED": "1",
                "WXS_PORT": str(port),
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
            }
        )
        if self.info.get("home"):
            env["WXS_HOME"] = str(self.info["home"])
        command = list(self.info["command"]) + ["--port", str(port), "--no-browser"]
        self.proc = subprocess.Popen(
            command,
            cwd=self.info["cwd"] or None,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.time() + 60
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise BackendError("ChatSeek 后端启动后立即退出，可能是安装损坏或端口冲突。")
            health = self.health(base, timeout=1.0)
            if health:
                self.base = base
                self.attached = False
                write_runtime({"url": base, "pid": self.proc.pid, "started": time.time()})
                return {"url": self.base, "attached": False, "version": health.get("version", "")}
            time.sleep(0.35)
        raise BackendError("等待 ChatSeek 后端就绪超时（60 秒）。")

    def stop(self) -> None:
        pid = self.proc.pid if self.proc else None
        if self.proc and self.proc.poll() is None:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                try:
                    self.proc.terminate()
                except Exception:
                    pass
        if pid:
            clear_runtime(pid)
        self.proc = None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# ---------------------------------------------------------------- 隐私配置


DEFAULT_CONFIG = {
    "privacy": "content",
    "allow_content_switch": True,
    "allow_cleanup": True,
    "allow_export": True,
    "allow_send_file": True,
    "allow_install": True,
    "allow_key_extract": False,
    "expose_paths": True,
    "audit": True,
    "max_items": 30,
}

CONTENT_CONFIRM = "我已知晓内容会进入模型上下文"


def config_path() -> Path:
    override = os.environ.get("CHATSEEK_MCP_CONFIG")
    if override:
        return Path(override)
    return Path(resolve_home(dev_root())) / "mcp-config.json"


def runtime_path() -> Path:
    override = os.environ.get("CHATSEEK_MCP_RUNTIME")
    if override:
        return Path(override)
    return Path(resolve_home(dev_root())) / "mcp-runtime.json"


def read_runtime() -> dict:
    try:
        data = json.loads(runtime_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_runtime(data: dict) -> None:
    try:
        path = runtime_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def clear_runtime(pid: int | None = None) -> None:
    try:
        data = read_runtime()
        if pid is None or int(data.get("pid") or 0) == int(pid):
            runtime_path().unlink(missing_ok=True)
    except Exception:
        pass


def load_config() -> dict:
    data = dict(DEFAULT_CONFIG)
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data.update({k: v for k, v in raw.items() if k in DEFAULT_CONFIG})
    except Exception:
        pass
    env_mode = os.environ.get("CHATSEEK_MCP_PRIVACY", "").strip().lower()
    if env_mode in ("metadata", "content"):
        data["privacy"] = env_mode
    return data


def save_config(data: dict) -> dict:
    merged = dict(DEFAULT_CONFIG)
    merged.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


def audit(tool: str, summary: dict) -> None:
    cfg = load_config()
    if not cfg.get("audit", True):
        return
    try:
        home = resolve_home(dev_root())
        target = Path(home) / "mcp-audit.log"
        line = json.dumps(
            {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": tool, **summary},
            ensure_ascii=False,
        )
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:
        pass


def redact_item(item: dict, expose_paths: bool) -> dict:
    out = dict(item)
    body = out.pop("body", "") or ""
    ocr = out.pop("ocr_text", "") or ""
    out.pop("snippet", None)
    out.pop("cover", None)
    out.pop("thumb", None)
    out["has_body"] = bool(body) or bool(item.get("has_text"))
    out["body_len"] = len(body) if body else (item.get("text_len") or 0)
    if "ocr_text" in item:
        out["ocr_len"] = len(ocr)
        out["has_ocr"] = bool(ocr)
    elif "has_ocr" in item:
        out["has_ocr"] = bool(item["has_ocr"])
    if not expose_paths:
        out.pop("path", None)
        out.pop("dir", None)
    return out


def redact_items(items: list, cfg: dict) -> list:
    return [redact_item(item, bool(cfg.get("expose_paths", True))) for item in items or []]


# ---------------------------------------------------------------- 安装 / 更新


def _http_bytes(url: str, timeout: float = 30) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": f"ChatSeek-MCP/{VERSION}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def parse_latest(text: str) -> dict:
    def pick(pattern: str) -> str:
        match = re.search(pattern, text, re.MULTILINE)
        return match.group(1).strip() if match else ""

    version = pick(r"^version:\s*(\S+)")
    filename = pick(r"^\s*-\s*url:\s*(\S+)") or pick(r"^path:\s*(\S+)")
    sha512 = pick(r"^\s*sha512:\s*(\S+)")
    size = pick(r"^\s*size:\s*(\d+)")
    if not version or not filename or not sha512:
        raise RuntimeError("latest.yml 格式无法识别")
    return {"version": version, "filename": filename, "sha512": sha512, "size": int(size or 0)}


def fetch_latest() -> dict:
    errors = []
    for prefix in MIRRORS:
        base = f"{prefix}/https://github.com/{REPO}/releases/latest/download" if prefix else f"https://github.com/{REPO}/releases/latest/download"
        try:
            text = _http_bytes(base + "/latest.yml", timeout=25).decode("utf-8", "replace")
            data = parse_latest(text)
            data["mirror"] = prefix or "github"
            return data
        except Exception as exc:
            errors.append(f"{prefix or 'github'} → {exc}")
    raise RuntimeError("所有镜像都失败：" + "；".join(errors[:3]))


def sha512_b64(path: Path) -> str:
    digest = hashlib.sha512()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(4 * 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode()


def app_running() -> bool:
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq ChatSeek.exe", "/NH"],
            capture_output=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return b"ChatSeek.exe" in (result.stdout or b"")
    except Exception:
        return False


def download_installer(latest: dict) -> Path:
    errors = []
    home = Path(resolve_home(dev_root()) or ".")
    folder = home / "update"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / latest["filename"]
    for prefix in MIRRORS:
        url = (
            f"{prefix}/https://github.com/{REPO}/releases/latest/download/{latest['filename']}"
            if prefix
            else f"https://github.com/{REPO}/releases/latest/download/{latest['filename']}"
        )
        try:
            digest = hashlib.sha512()
            with urllib.request.urlopen(
                urllib.request.Request(url, headers={"User-Agent": f"ChatSeek-MCP/{VERSION}"}),
                timeout=60,
            ) as response, target.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    digest.update(chunk)
            if base64.b64encode(digest.digest()).decode() != latest["sha512"]:
                target.unlink(missing_ok=True)
                errors.append(f"{prefix or 'github'} → 校验失败")
                continue
            return target
        except Exception as exc:
            errors.append(f"{prefix or 'github'} → {exc}")
    raise RuntimeError("安装包下载失败：" + "；".join(errors[:3]))


# ---------------------------------------------------------------- 工具实现


def _fmt_size(size: int) -> str:
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{int(size)} B"


_BAD_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_filename(name: str, fallback: str) -> str:
    """把微信哈希名 / 显示名变成 Windows 可用的文件名。"""
    cleaned = _BAD_FILENAME.sub("_", str(name or "")).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > 120:
        stem, suffix = os.path.splitext(cleaned)
        cleaned = stem[: max(1, 120 - len(suffix))] + suffix
    return cleaned


def _unique_target(folder: Path, name: str) -> Path:
    candidate = folder / name
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for index in range(1, 1000):
        candidate = folder / f"{stem}({index}){suffix}"
        if not candidate.exists():
            return candidate
    return folder / f"{stem}-{int(time.time())}{suffix}"


def default_outbox() -> Path:
    return Path(resolve_home(dev_root())) / "outbox"


class Tools:
    def __init__(self) -> None:
        self.backend = Backend()
        self.tokens: dict[str, dict] = {}

    # -- 上下文
    @property
    def cfg(self) -> dict:
        return load_config()

    def status(self) -> dict:
        cfg = self.cfg
        info = resolve_backend()
        installed = info["mode"] != "missing"
        version = installed_version()
        payload = {
            "ok": True,
            "installed": installed,
            "install_mode": info["mode"],
            "app_version": version,
            "data_home": resolve_home(dev_root(), Path(info["install"]) if info.get("install") else None),
            "privacy": {
                "mode": cfg["privacy"],
                "allow_content_switch": cfg["allow_content_switch"],
                "allow_cleanup": cfg["allow_cleanup"],
                "allow_export": cfg["allow_export"],
                "allow_send_file": cfg.get("allow_send_file", True),
                "allow_install": cfg["allow_install"],
                "allow_key_extract": cfg["allow_key_extract"],
                "expose_paths": cfg["expose_paths"],
                "outbox": str(default_outbox()),
                "config_file": str(config_path()),
            },
            "backend": {"url": self.backend.base or "", "attached": self.backend.attached},
        }
        if installed:
            try:
                self.backend.ensure()
                payload["backend"]["url"] = self.backend.base
                payload["backend"]["attached"] = self.backend.attached
                health = self.backend.request("/api/health")
                stats = self.backend.request("/api/stats")
                payload["backend"]["version"] = health.get("version")
                payload["platform"] = stats.get("platform")
                total_size = stats.get("total_size") or stats.get("size") or 0
                payload["index"] = {
                    "total": stats.get("total"),
                    "size": total_size,
                    "size_text": _fmt_size(total_size),
                    "categories": stats.get("by_category") or stats.get("categories"),
                    "text_indexed": stats.get("text_indexed"),
                    "ocr_indexed": stats.get("ocr_indexed"),
                    "media_done": stats.get("media_done"),
                    "enrich": stats.get("enrich"),
                    "last_scan": stats.get("last_scan_text") or stats.get("last_scan"),
                }
                images = 0
                for row in payload["index"].get("categories") or []:
                    if row.get("category") == "图片":
                        images = int(row.get("count") or 0)
                        break
                if images and not payload["index"].get("ocr_indexed"):
                    payload["index"]["hint"] = (
                        f"有 {images} 张图片但 OCR 结果为 0。"
                        "调用 chatseek_enrich(redo_ocr=true) 在本机补做文字识别，之后就能按图中文字搜索。"
                    )
            except Exception as exc:
                payload["backend"]["error"] = str(exc)
        else:
            payload["hint"] = "未检测到 ChatSeek，可调用 chatseek_install 从 GitHub 镜像自动安装。"
        if cfg["privacy"] == "metadata":
            payload["privacy"]["hint"] = (
                "当前是 metadata 模式：正文、OCR、聊天内容不会进入模型上下文。"
                "如需读取，调用 chatseek_set_privacy(mode='content')。"
            )
        return payload

    def install(self, args: dict) -> dict:
        cfg = self.cfg
        if not cfg.get("allow_install", True):
            return {"ok": False, "message": "配置禁用了自动安装（allow_install=false）。"}
        info = resolve_backend()
        if info["mode"] != "missing":
            return {
                "ok": True,
                "already_installed": True,
                "version": installed_version(),
                "path": info.get("install") or info.get("project"),
                "message": "已安装。按约定不自动升级；需要更新请用户手动运行新版安装包。",
            }
        latest = fetch_latest()
        if app_running():
            return {"ok": False, "message": "检测到 ChatSeek 正在运行，请先退出后重试。"}
        installer = download_installer(latest)
        result = subprocess.run(
            [str(installer), "/S"],
            capture_output=True,
            timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode not in (0, 1):
            return {
                "ok": False,
                "message": f"静默安装返回 {result.returncode}，请手动运行：{installer}",
                "installer": str(installer),
            }
        deadline = time.time() + 120
        found = None
        while time.time() < deadline:
            found = resolve_backend()
            if found["mode"] != "missing":
                break
            time.sleep(2)
        if found["mode"] == "missing":
            return {
                "ok": False,
                "message": "安装器已运行，但没找到安装目录。请手动确认安装结果。",
                "installer": str(installer),
            }
        self.backend.info = found
        self.backend.proc = None
        self.backend.base = ""
        return {
            "ok": True,
            "installed": True,
            "version": latest["version"],
            "installer": str(installer),
            "path": found.get("install"),
            "mirror": latest["mirror"],
        }

    # -- 索引
    def scan(self, args: dict) -> dict:
        self.backend.ensure()
        action = args.get("action") or "start"
        if action == "start":
            return self.backend.request(
                "/api/scan/start",
                body={"full": bool(args.get("full"))},
                timeout=30,
            )
        if action == "cancel":
            return self.backend.request("/api/scan/cancel", body={}, timeout=30)
        return self.backend.request("/api/progress", timeout=30)

    def enrich(self, args: dict) -> dict:
        """生成缩略图 / 封面，并对图片做本地 OCR（结果写入索引，可检索）。"""
        self.backend.ensure()
        action = args.get("action") or "start"
        if action == "progress":
            return self.backend.request("/api/enrich/progress", timeout=30)
        redo_ocr = bool(args.get("redo_ocr"))
        endpoint = "/api/enrich/ocr" if redo_ocr else "/api/enrich/start"
        result = self.backend.request(
            endpoint,
            body={"try_key": bool(args.get("try_key", True))},
            timeout=30,
        )
        if redo_ocr and result.get("ok") is False and "未知接口" in str(result.get("message") or ""):
            result = self.backend.request(
                "/api/enrich/start",
                body={"try_key": bool(args.get("try_key", True))},
                timeout=30,
            )
            result["fallback"] = (
                "当前安装的 ChatSeek 不支持只补 OCR，已改为常规增强；"
                "要把“处理过但没有 OCR 文本”的图片补识别，需要升级到包含 /api/enrich/ocr 的版本。"
            )
        if "ok" not in result:
            result["ok"] = True
        result["mode"] = "redo_ocr" if redo_ocr else "normal"
        result["note"] = "OCR 在本机进行；进度可调用 action=progress 查看。完成后 chatseek_search 就能按图片文字检索。"
        return result

    def search(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        size = min(int(args.get("size") or cfg.get("max_items") or 30), MAX_PAGE)
        result = self.backend.request(
            "/api/search",
            params={
                "q": args.get("q") or "",
                "category": args.get("category") or "",
                "from": args.get("date_from") or "",
                "to": args.get("date_to") or "",
                "sort": args.get("sort") or "relevance",
                "page": int(args.get("page") or 1),
                "size": size,
                "semantic": "1" if args.get("semantic", True) else "0",
            },
            timeout=120,
        )
        result["ok"] = True
        if cfg["privacy"] == "metadata":
            result["items"] = redact_items(result.get("items") or [], cfg)
            result["content_redacted"] = True
            result["redaction"] = "metadata 模式：已移除正文、OCR 与搜索摘要；文件元数据完整。"
        return result

    def semantic(self, args: dict) -> dict:
        self.backend.ensure()
        action = str(args.get("action") or "status").lower()
        if action == "install":
            data = self.backend.request("/api/semantic/install", body={}, timeout=90)
        elif action == "build":
            data = self.backend.request(
                "/api/semantic/build", body={"force": bool(args.get("force"))}, timeout=60
            )
        elif action == "status":
            data = self.backend.request("/api/semantic/status", timeout=30)
        else:
            raise ValueError("action 只能是 status / install / build")
        data["ok"] = True
        return data

    def recent_media(self, args: dict) -> dict:
        days = max(1, min(int(args.get("days") or 7), 3650))
        date_from = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
        category = args.get("category") or "全部"
        return self.search(
            {
                "q": "",
                "category": "" if category in ("全部", "all") else category,
                "date_from": date_from,
                "sort": "mtime_desc",
                "size": min(int(args.get("limit") or 30), MAX_PAGE),
                "page": 1,
            }
        )

    def file_detail(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        payload = self.backend.request("/api/file", params={"id": int(args["id"])}, timeout=45)
        if not payload.get("ok"):
            return payload
        if cfg["privacy"] == "metadata":
            payload = redact_item(payload, bool(cfg.get("expose_paths", True)))
            payload["ok"] = True
            payload["content_redacted"] = True
        return payload

    def read_text(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        if cfg["privacy"] != "content":
            return {
                "ok": False,
                "reason": "privacy_metadata_mode",
                "message": (
                    "当前是 metadata 模式：正文与 OCR 不会返回给模型，避免上传到云端。"
                    "如果 AI 运行在本机模型上，先调用 chatseek_set_privacy(mode='content') 解锁。"
                ),
            }
        payload = self.backend.request("/api/file", params={"id": int(args["id"])}, timeout=45)
        if not payload.get("ok"):
            return payload
        part = args.get("part") or "both"
        body = payload.get("body") or ""
        ocr = payload.get("ocr_text") or ""
        return {
            "ok": True,
            "id": payload.get("id"),
            "name": payload.get("name"),
            "category": payload.get("category"),
            "mtime_text": payload.get("mtime_text"),
            "body": body if part in ("body", "both") else "",
            "ocr_text": ocr if part in ("ocr", "both") else "",
            "body_len": len(body),
            "ocr_len": len(ocr),
        }

    def stats(self, args: dict) -> dict:
        self.backend.ensure()
        return self.backend.request("/api/stats", timeout=60)

    def roots(self, args: dict) -> dict:
        self.backend.ensure()
        return self.backend.request("/api/roots", timeout=45)

    def platform(self, args: dict) -> dict:
        self.backend.ensure()
        return self.backend.request("/api/platform", body={"platform": args.get("platform") or "wechat"}, timeout=30)

    # -- 重复与清理
    def duplicates(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        if args.get("verified"):
            payload = self.backend.request("/api/dupes/exact", timeout=900)
        else:
            payload = self.backend.request("/api/duplicates", timeout=120)
        payload["ok"] = True
        if cfg["privacy"] == "metadata":
            for group in payload.get("groups") or []:
                group["items"] = redact_items(group.get("items") or [], cfg)
            payload["content_redacted"] = True
        return payload

    def _plan_duplicates(self, args: dict) -> dict:
        verified = bool(args.get("verified"))
        data = self.duplicates({"verified": verified})
        groups = data.get("groups") or []
        actions, view = [], []
        for group in groups[: int(args.get("limit") or 20)]:
            items = sorted(group.get("items") or [], key=lambda x: (x.get("mtime") or 0, x.get("id") or 0))
            if len(items) < 2:
                continue
            keep = items[0]
            remove = items[1:]
            actions.append({"keep": keep["id"], "remove": [x["id"] for x in remove]})
            view.append(
                {
                    "size": group.get("size"),
                    "size_text": _fmt_size(group.get("size") or 0),
                    "wasted": group.get("wasted"),
                    "keep": {"id": keep["id"], "name": keep.get("name"), "mtime_text": keep.get("mtime_text")},
                    "remove": [
                        {"id": x["id"], "name": x.get("name"), "mtime_text": x.get("mtime_text")}
                        for x in remove
                    ],
                }
            )
        return {
            "kind": "duplicates",
            "summary": {
                "groups": data.get("group_count"),
                "wasted": data.get("wasted"),
                "wasted_text": _fmt_size(data.get("wasted") or 0),
                "verified": verified,
            },
            "groups": view,
            "_actions": actions,
        }

    def cleanup_plan(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        if not cfg.get("allow_cleanup", True):
            return {"ok": False, "message": "配置禁用了清理操作（allow_cleanup=false）。"}
        kind = args.get("kind") or "duplicates"
        if kind == "duplicates":
            plan = self._plan_duplicates(args)
        elif kind in ("zero", "old"):
            summary = self.backend.request("/api/cleanup/summary", timeout=120)
            block = summary.get(kind) or {}
            items = (block.get("items") or [])[: int(args.get("limit") or 50)]
            plan = {
                "kind": kind,
                "summary": {"count": block.get("count"), "size": block.get("size"), "size_text": _fmt_size(block.get("size") or 0)},
                "items": redact_items(items, cfg) if cfg["privacy"] == "metadata" else items,
                "_ids": [item["id"] for item in items],
            }
        elif kind == "cache":
            summary = self.backend.request("/api/cleanup/summary", timeout=120)
            size = summary.get("cache") or 0
            plan = {"kind": "cache", "summary": {"size": size, "size_text": _fmt_size(size)}, "_cache": True}
        else:
            return {"ok": False, "message": f"不支持的清理类型：{kind}"}

        token = secrets.token_urlsafe(9)
        plan["confirm_token"] = token
        plan["expires_in"] = CONFIRM_TTL
        plan["next"] = "把 confirm_token 原样传给 chatseek_cleanup_apply 才会真正删除（走回收站）。"
        self.tokens[token] = {"plan": plan, "expires": time.time() + CONFIRM_TTL}
        plan.pop("_actions", None)
        plan.pop("_ids", None)
        plan.pop("_cache", None)
        plan["ok"] = True
        audit("cleanup_plan", {"kind": kind, "groups": len(plan.get("groups") or []), "items": len(plan.get("items") or [])})
        return plan

    def cleanup_apply(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        if not cfg.get("allow_cleanup", True):
            return {"ok": False, "message": "配置禁用了清理操作。"}
        token = str(args.get("confirm_token") or "")
        record = self.tokens.pop(token, None)
        if not record:
            return {"ok": False, "message": "确认令牌无效或已使用。请重新生成清理计划。"}
        if record["expires"] < time.time():
            return {"ok": False, "message": "确认令牌已过期（10 分钟）。请重新生成清理计划。"}
        plan = record["plan"]
        kind = plan.get("kind")
        if kind == "duplicates":
            result = self.backend.request(
                "/api/cleanup/dupes",
                body={"actions": plan.get("_actions") or []},
                timeout=900,
            )
        elif kind == "zero":
            result = self.backend.request("/api/cleanup/zero", body={}, timeout=600)
        elif kind == "old":
            result = self.backend.request("/api/cleanup/old", body={}, timeout=900)
        elif kind == "cache":
            result = self.backend.request("/api/cleanup/cache", body={}, timeout=600)
        else:
            return {"ok": False, "message": f"未知清理类型：{kind}"}
        result["freed_text"] = _fmt_size(result.get("freed") or 0)
        audit("cleanup_apply", {"kind": kind, "deleted": result.get("deleted"), "freed": result.get("freed")})
        return result

    # -- 原文件交付 / 导出 / 预览
    def _auth_headers(self) -> dict:
        token = self.backend.read_token() or self.backend.token
        return {"X-ChatSeek-Token": token} if token else {}

    def _raw_bytes(self, file_id: int) -> bytes | None:
        """优先用 /api/file/raw（图片自动解密），旧后端退回 /api/media/orig。"""
        for endpoint in ("/api/file/raw", "/api/media/orig"):
            url = f"{self.backend.base}{endpoint}?id={file_id}"
            try:
                request = urllib.request.Request(url, headers=self._auth_headers())
                with _opener().open(request, timeout=180) as response:
                    return response.read()
            except urllib.error.HTTPError:
                continue
            except Exception:
                return None
        return None

    def _target_inside_roots(self, target_path: Path) -> bool:
        try:
            roots = self.backend.request("/api/roots", timeout=30)
        except Exception:
            return False
        for root in roots.get("roots") or []:
            try:
                target_path.resolve().relative_to(Path(root["path"]).resolve())
                return True
            except Exception:
                continue
        return False

    def _deliver_one(self, item: dict, folder: Path) -> dict:
        """把单个原始文件落到 folder，图片会先解密成 jpg。"""
        file_id = int(item["id"])
        category = item.get("category") or ""
        if category == "图片":
            stamp = time.strftime("%Y%m%d-%H%M", time.localtime(float(item.get("mtime") or time.time())))
            destination = _unique_target(folder, f"图片_{stamp}_{file_id}.jpg")
            data = self._raw_bytes(file_id)
            if not data:
                raise RuntimeError(
                    "微信图片解密失败：先在 ChatSeek 界面提取一次图片密钥，"
                    "或调用 chatseek_enrich(try_key=true)"
                )
            destination.write_bytes(data)
        else:
            name = _safe_filename(item.get("name") or item.get("display_name"), f"file-{file_id}")
            destination = _unique_target(folder, name)
            source = Path(str(item.get("path") or ""))
            if source.is_file():
                shutil.copy2(source, destination)
            else:
                data = self._raw_bytes(file_id)
                if not data:
                    raise RuntimeError("读取原文件失败：文件可能已被移动或删除")
                destination.write_bytes(data)
        size = destination.stat().st_size
        return {
            "id": file_id,
            "name": destination.name,
            "path": str(destination),
            "bytes": size,
            "size_text": _fmt_size(size),
            "category": category,
            "mtime_text": item.get("mtime_text") or "",
            "url": f"{self.backend.base}/api/file/raw?id={file_id}",
            "file_url": destination.as_uri(),
        }

    def send_file(self, args: dict) -> dict:
        """把原始文件准备好，返回可直接作为聊天附件的绝对路径与下载链接。"""
        self.backend.ensure()
        cfg = self.cfg
        if not cfg.get("allow_send_file", True):
            return {"ok": False, "message": "配置禁用了原文件直发（allow_send_file=false）。"}
        raw_ids = args.get("ids") or ([args.get("id")] if args.get("id") else [])
        ids: list[int] = []
        for value in raw_ids:
            try:
                ids.append(int(value))
            except Exception:
                continue
        ids = ids[:20]
        if not ids:
            return {"ok": False, "message": "需要至少一个文件 id。"}
        target = str(args.get("target") or "").strip()
        folder = Path(target).expanduser() if target else default_outbox()
        if not folder.is_absolute():
            return {"ok": False, "message": "target 必须是绝对路径；不传则使用默认发件箱。"}
        if self._target_inside_roots(folder):
            return {"ok": False, "message": "发件目录不能放在微信 / QQ 原始数据目录里，请换一个位置。"}
        folder.mkdir(parents=True, exist_ok=True)
        items, failed = [], []
        for file_id in ids:
            detail = self.backend.request("/api/file", params={"id": file_id}, timeout=45)
            if not detail.get("ok"):
                failed.append({"id": file_id, "message": detail.get("message") or "文件不存在"})
                continue
            try:
                items.append(self._deliver_one(detail, folder))
            except Exception as exc:
                failed.append({"id": file_id, "message": str(exc)})
        audit("send_file", {"count": len(items), "failed": len(failed)})
        return {
            "ok": bool(items),
            "count": len(items),
            "target": str(folder),
            "items": items,
            "failed": failed,
            "message": (
                f"已准备好 {len(items)} 个原始文件。items[].path 可以直接作为聊天附件发给用户；"
                "items[].url 可在本机浏览器打开或下载。"
            ) if items else "没有可发送的文件。",
        }

    def export(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        if not cfg.get("allow_export", True):
            return {"ok": False, "message": "配置禁用了导出（allow_export=false）。"}
        ids = [int(x) for x in (args.get("ids") or [])]
        target = str(args.get("target") or "").strip()
        if not ids or not target:
            return {"ok": False, "message": "需要 ids 与非空 target 目录。"}
        target_path = Path(target).expanduser()
        if not target_path.is_absolute():
            return {"ok": False, "message": "target 必须是绝对路径。"}
        if self._target_inside_roots(target_path):
            return {"ok": False, "message": "导出目录不能放在微信 / QQ 原始数据目录里，请换一个位置。"}
        target_path.mkdir(parents=True, exist_ok=True)
        items, failed = [], []
        for file_id in ids:
            detail = self.backend.request("/api/file", params={"id": file_id}, timeout=45)
            if not detail.get("ok"):
                failed.append(f"#{file_id}")
                continue
            try:
                items.append(self._deliver_one(detail, target_path))
            except Exception:
                failed.append(detail.get("name") or f"#{file_id}")
        result = {
            "ok": bool(items),
            "copied": len(items),
            "failed": failed,
            "target": str(target_path),
            "items": items,
            "message": "图片已解密为 jpg；其他文件按原文件名复制。",
        }
        audit("export", {"count": len(ids), "copied": len(items)})
        return result

    def summary(self, args: dict) -> dict:
        """按周 / 月 / 年汇总：收到多少、多大、哪几类、哪些会话。"""
        self.backend.ensure()
        period = str(args.get("period") or "week")
        data = self.backend.request("/api/summary", params={"period": period}, timeout=60)
        if not data.get("ok"):
            return data
        lines = [
            f"{data.get('period_label') or period}：新收到 {data.get('total', 0)} 个文件，"
            f"共 {_fmt_size(int(data.get('total_size') or 0))}"
        ]
        for row in (data.get("by_category") or [])[:6]:
            lines.append(f"· {row['category']} {row['count']} 个（{_fmt_size(int(row.get('size') or 0))}）")
        for row in (data.get("by_conv") or [])[:5]:
            lines.append(f"· 会话 {row.get('label') or row.get('conv')}：{row['count']} 个")
        data["summary_text"] = "\n".join(lines)
        return data

    def export_batch(self, args: dict) -> dict:
        """批量导出：可按会话 / 月份分文件夹，也可以直接打成一个 zip 包。"""
        self.backend.ensure()
        cfg = self.cfg
        if not cfg.get("allow_export", True):
            return {"ok": False, "message": "配置禁用了导出（allow_export=false）。"}
        ids = [int(x) for x in (args.get("ids") or [])]
        target = str(args.get("target") or "").strip()
        if not ids or not target:
            return {"ok": False, "message": "需要 ids 与非空 target 目录。"}
        target_path = Path(target).expanduser()
        if not target_path.is_absolute():
            return {"ok": False, "message": "target 必须是绝对路径。"}
        if self._target_inside_roots(target_path):
            return {"ok": False, "message": "导出目录不能放在微信 / QQ 原始数据目录里，请换一个位置。"}
        result = self.backend.request(
            "/api/export",
            body={
                "ids": ids,
                "target": str(target_path),
                "zip": bool(args.get("zip")),
                "layout": str(args.get("layout") or "flat"),
                "manifest": bool(args.get("manifest", True)),
            },
            timeout=600,
        )
        audit("export_batch", {"count": len(ids), "zip": bool(args.get("zip")), "layout": args.get("layout")})
        return result

    def save_preview(self, args: dict) -> dict:
        """把缩略图/原图（微信会先解密）保存到指定文件夹，只返回本地路径。
        需要把原始文件直接发给用户时用 chatseek_send_file。"""
        self.backend.ensure()
        file_id = int(args["id"])
        target = Path(str(args.get("target") or "")).expanduser()
        if not target.is_absolute():
            return {"ok": False, "message": "target 必须是绝对路径。"}
        detail = self.backend.request("/api/file", params={"id": file_id}, timeout=45)
        if not detail.get("ok"):
            return detail
        target.mkdir(parents=True, exist_ok=True)
        suffix = ".jpg" if detail.get("category") == "图片" else (Path(detail.get("name") or "file").suffix or ".jpg")
        destination = target / f"chatseek-{file_id}{suffix}"
        index = 1
        while destination.exists():
            destination = target / f"chatseek-{file_id}({index}){suffix}"
            index += 1
        endpoint = "/api/media/orig" if detail.get("category") == "图片" else "/api/preview"
        url = f"{self.backend.base}{endpoint}?id={file_id}"
        try:
            request = urllib.request.Request(url, headers=self._auth_headers())
            with _opener().open(request, timeout=120) as response:
                destination.write_bytes(response.read())
        except Exception as exc:
            return {"ok": False, "message": f"取图失败：{exc}"}
        audit("save_preview", {"id": file_id})
        return {"ok": True, "path": str(destination), "bytes": destination.stat().st_size}

    # -- 聊天记录
    def chat(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        action = args.get("action") or "status"
        if action == "status":
            payload = self.backend.request("/api/chat/status", timeout=60)
            if cfg["privacy"] == "metadata":
                payload.pop("account", None)
                payload.pop("account_name", None)
            return payload
        if action == "sessions":
            payload = self.backend.request("/api/chat/sessions", timeout=120)
            sessions = payload.get("sessions") or []
            if cfg["privacy"] == "metadata":
                payload["sessions"] = []
                payload["session_count"] = len(sessions)
                payload["content_redacted"] = True
            return payload
        if action == "messages":
            session = str(args.get("session") or "")
            if not session:
                return {"ok": False, "message": "需要 session id，先调用 action=sessions 获取。"}
            if cfg["privacy"] != "content":
                return {
                    "ok": False,
                    "reason": "privacy_metadata_mode",
                    "message": "聊天内容属于高敏内容，metadata 模式下不返回。请让 AI 运行在本机模型并解锁 content 模式。",
                }
            return self.backend.request(
                "/api/chat/messages",
                params={"session": session},
                timeout=120,
            )
        return {"ok": False, "message": f"不支持的 action：{action}"}

    # -- 聊天检索 / 导出 / 体检 / 反查 / 相似文档 / 隐私 / 语音
    def chat_search(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        payload = self.backend.request(
            "/api/chat/search",
            params={
                "q": args.get("q") or "",
                "session": args.get("session") or "",
                "from": args.get("date_from") or "",
                "to": args.get("date_to") or "",
                "has_file": "1" if args.get("has_file") else "0",
                "sender": args.get("sender") or "",
                "page": int(args.get("page") or 1),
                "size": min(int(args.get("size") or 30), MAX_PAGE),
            },
            timeout=120,
        )
        if cfg["privacy"] == "metadata":
            items = payload.get("items") or []
            payload["items"] = [
                {key: value for key, value in item.items() if key in ("uid", "platform", "session", "session_label", "sender", "ts", "ts_text", "kind", "has_file")}
                for item in items
            ]
            payload["content_redacted"] = True
            payload["redaction"] = "metadata 模式：已移除聊天正文与关联文件名。"
        return payload

    def chat_index(self, args: dict) -> dict:
        self.backend.ensure()
        action = args.get("action") or "start"
        if action == "status":
            return self.backend.request("/api/chat/index", timeout=60)
        return self.backend.request(
            "/api/chat/index",
            body={
                "force": bool(args.get("force")),
                "per_session": int(args.get("per_session") or 300),
                "limit_sessions": int(args.get("limit_sessions") or 120),
            },
            timeout=60,
        )

    def chat_context(self, args: dict) -> dict:
        self.backend.ensure()
        if self.cfg["privacy"] != "content":
            return {
                "ok": False,
                "reason": "privacy_metadata_mode",
                "message": "上下文包含聊天正文，metadata 模式下不返回。",
            }
        return self.backend.request(
            "/api/chat/context",
            params={"uid": args.get("uid") or "", "before": int(args.get("before") or 10), "after": int(args.get("after") or 10)},
            timeout=60,
        )

    def chat_export(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        if not cfg.get("allow_export", True):
            return {"ok": False, "message": "配置禁用了导出（allow_export=false）。"}
        target = str(args.get("target") or "").strip()
        if not target:
            return {"ok": False, "message": "需要 target 绝对路径目录。"}
        target_path = Path(target).expanduser()
        if not target_path.is_absolute():
            return {"ok": False, "message": "target 必须是绝对路径。"}
        if self._target_inside_roots(target_path):
            return {"ok": False, "message": "导出目录不能放在微信 / QQ 原始数据目录里，请换一个位置。"}
        sessions = args.get("sessions") or []
        if isinstance(sessions, str):
            sessions = [sessions]
        result = self.backend.request(
            "/api/chat/export",
            body={
                "sessions": [str(item) for item in sessions],
                "from": args.get("date_from") or "",
                "to": args.get("date_to") or "",
                "target": str(target_path),
                "format": str(args.get("format") or "html"),
                "zip": bool(args.get("zip", True)),
                "attachments": bool(args.get("attachments", True)),
            },
            timeout=900,
        )
        audit("chat_export", {"sessions": len(sessions), "messages": result.get("messages")})
        return result

    def checkup(self, args: dict) -> dict:
        self.backend.ensure()
        action = args.get("action") or "summary"
        if action == "run":
            return self.backend.request("/api/checkup/run", body={}, timeout=900)
        if action == "missing":
            return self.backend.request("/api/checkup/missing", params={"limit": int(args.get("limit") or 500)}, timeout=120)
        return self.backend.request("/api/checkup", timeout=60)

    def reverse_lookup(self, args: dict) -> dict:
        self.backend.ensure()
        path = str(args.get("path") or "").strip()
        if not path:
            return {"ok": False, "message": "需要本机文件绝对路径。"}
        return self.backend.request("/api/reverse", body={"path": path}, timeout=300)

    def similar_docs(self, args: dict) -> dict:
        self.backend.ensure()
        action = args.get("action") or "groups"
        if action == "compute":
            return self.backend.request(
                "/api/docs/simhash", body={"limit": int(args.get("limit") or 5000)}, timeout=900
            )
        return self.backend.request("/api/docs/similar", timeout=300)

    def privacy_scan(self, args: dict) -> dict:
        self.backend.ensure()
        cfg = self.cfg
        action = args.get("action") or "scan"
        if action == "tag":
            ids = [int(item) for item in (args.get("ids") or [])]
            if not ids:
                return {"ok": False, "message": "action=tag 需要 ids。"}
            return self.backend.request("/api/privacy/tag", body={"ids": ids}, timeout=120)
        if cfg["privacy"] != "content":
            return {
                "ok": False,
                "reason": "privacy_metadata_mode",
                "message": "敏感扫描需要读取正文，metadata 模式下不执行。",
            }
        return self.backend.request(
            "/api/privacy/scan", body={"limit": int(args.get("limit") or 3000)}, timeout=600
        )

    def transcribe(self, args: dict) -> dict:
        self.backend.ensure()
        action = args.get("action") or "status"
        if action == "status":
            return self.backend.request("/api/asr/status", timeout=60)
        return self.backend.request(
            "/api/asr/transcribe", body={"limit": int(args.get("limit") or 200)}, timeout=120
        )

    def asr_config(self, args: dict) -> dict:
        self.backend.ensure()
        action = args.get("action") or "status"
        if action == "test":
            provider = str(args.get("provider") or "").strip()
            body = {"config": {"provider": provider}} if provider else {"config": {}}
            return self.backend.request("/api/asr/config/test", body=body, timeout=60)
        if action == "provider":
            provider = str(args.get("provider") or "").strip()
            if provider not in ("xfyun", "qwen", "openai", "local"):
                return {"ok": False, "message": "provider 只能是 xfyun / qwen / openai / local"}
            return self.backend.request("/api/asr/config", body={"config": {"provider": provider}}, timeout=60)
        if action == "local_status":
            return self.backend.request("/api/asr/local/status", timeout=60)
        if action == "install_local":
            size = str(args.get("model_size") or "small").strip()
            if size not in ("tiny", "base", "small"):
                return {"ok": False, "message": "model_size 只能是 tiny / base / small"}
            return self.backend.request("/api/asr/local/install", body={"model_size": size}, timeout=60)
        return self.backend.request("/api/asr/config", timeout=60)

    # -- 密钥与隐私
    def extract_key(self, args: dict) -> dict:
        cfg = self.cfg
        if not cfg.get("allow_key_extract"):
            return {"ok": False, "message": "配置禁用了密钥提取（allow_key_extract=false）。请用户在 ChatSeek 界面里手动操作。"}
        self.backend.ensure()
        platform = args.get("platform") or "wechat"
        if platform == "wecom":
            return {"ok": False, "message": "企业微信的图片是普通格式，不需要解密密钥。"}
        if platform == "qq":
            return self.backend.request("/api/qq/key/extract", body={}, timeout=300)
        return self.backend.request("/api/key/extract", body={}, timeout=300)

    def set_privacy(self, args: dict) -> dict:
        mode = str(args.get("mode") or "").strip().lower()
        if mode not in ("metadata", "content"):
            return {"ok": False, "message": "mode 只能是 metadata 或 content。"}
        cfg = self.cfg
        if mode == "content":
            if not cfg.get("allow_content_switch"):
                return {
                    "ok": False,
                    "reason": "content_switch_not_allowed",
                    "message": (
                        "内容模式未获本机授权。必须由用户在本机执行 "
                        f"`python chatseek_mcp.py --allow-content`，或在 {config_path()} 里把 "
                        "allow_content_switch 设为 true，模型无法自行开启。"
                    ),
                    "warning": "content 模式下 OCR、文档正文、聊天记录会进入模型上下文；云端模型等于内容离开本机。",
                }
            if str(args.get("confirm") or "").strip() != CONTENT_CONFIRM:
                return {
                    "ok": False,
                    "message": f"切到 content 需要明确确认：把 confirm 设为“{CONTENT_CONFIRM}”。",
                    "warning": "content 模式下 OCR、文档正文、聊天记录会进入模型上下文；如果模型在云端，等于这些内容离开本机。",
                }
        cfg["privacy"] = mode
        save_config(cfg)
        audit("set_privacy", {"mode": mode})
        return {"ok": True, "privacy": mode, "config_file": str(config_path())}


# ---------------------------------------------------------------- 工具清单


def tool_definitions() -> list[dict]:
    def schema(properties: dict, required: list[str] | None = None) -> dict:
        return {
            "type": "object",
            "properties": properties,
            "required": required or [],
            "additionalProperties": False,
        }

    return [
        {
            "name": "chatseek_status",
            "description": "查看 ChatSeek 是否安装、版本、本机后端、当前平台、索引规模与隐私模式。开始任何任务前先调用。",
            "inputSchema": schema({}),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_install",
            "description": "仅在本机未安装 ChatSeek 时，从 GitHub 镜像下载最新安装包、校验 SHA-512 后静默安装。已安装则不会自动升级。",
            "inputSchema": schema({"force": {"type": "boolean", "description": "仅用于排障；默认 false"}}),
            "annotations": {"readOnlyHint": False, "destructiveHint": False},
        },
        {
            "name": "chatseek_scan",
            "description": "扫描 / 取消扫描 / 查看进度。首次使用或新收到文件后调用 action=start；full=true 为全量重建。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["start", "cancel", "progress"], "default": "start"},
                    "full": {"type": "boolean", "default": False},
                }
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_enrich",
            "description": "生成缩略图/视频封面，并对图片做本地 OCR。OCR 结果写入索引后即可用文字搜到图片。首次使用或新扫描后建议执行一次；已有索引但 OCR 为空时用 redo_ocr=true 补识别。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["start", "progress"], "default": "start"},
                    "try_key": {"type": "boolean", "default": True, "description": "微信图片缺少密钥时是否顺带尝试自动获取"},
                    "redo_ocr": {"type": "boolean", "default": False, "description": "只补 OCR：把处理过但没有文字结果的图片重新识别一遍"},
                }
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_search",
            "description": "检索微信 / QQ 附件索引：文件名 + 文档正文 + 图片 OCR 文本 + 压缩包内文件名。支持拼音与首字母（hetong / zhangsan / zuoweibiao）、发送者筛选（人:张三）、扩展名与时间语法；模型已就绪时还会按语义补召回「上次那个消防改造的方案」这类描述性说法。默认 content 模式直接回正文与 OCR 命中；metadata 模式只回元数据。",
            "inputSchema": schema(
                {
                    "q": {"type": "string", "description": "关键词或自然语言描述，可空；支持拼音/首字母与 人:/发送者: 语法"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "date_from": {"type": "string", "description": "YYYY-MM-DD"},
                    "date_to": {"type": "string", "description": "YYYY-MM-DD"},
                    "sort": {"type": "string", "enum": ["relevance", "mtime_desc", "mtime_asc", "size_desc", "size_asc"]},
                    "page": {"type": "integer", "minimum": 1, "default": 1},
                    "size": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE, "default": 30},
                    "semantic": {"type": "boolean", "default": True, "description": "关键词不足一页时用本地向量模型补召回；默认开启，模型未安装时自动跳过"},
                }
            ),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_semantic",
            "description": "本地语义检索（bge-small-zh 向量）：status 查看模型与索引进度，install 下载模型（约 23 MB）并建索引，build 重建索引。全部在本机运行，正文与查询不出网。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["status", "install", "build"], "default": "status"},
                    "force": {"type": "boolean", "default": False, "description": "action=build 时先清空旧向量再全量重算"},
                }
            ),
            "annotations": {"readOnlyHint": False, "destructiveHint": False},
        },
        {
            "name": "chatseek_recent_media",
            "description": "按时间倒序列出最近 N 天的图片 / 视频 / 文档。回答“我最近发了哪些图片”直接用这个。",
            "inputSchema": schema(
                {
                    "days": {"type": "integer", "minimum": 1, "default": 7},
                    "category": {"type": "string", "enum": ["全部", "图片", "视频", "文档", "语音", "其他"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE, "default": 30},
                }
            ),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_file_detail",
            "description": "查看单个文件的完整信息（含正文、OCR、媒体状态）。metadata 模式不回正文。",
            "inputSchema": schema({"id": {"type": "integer"}}, ["id"]),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_read_text",
            "description": "读取文档正文 / 图片 OCR 全文。默认 content 模式可直接用；metadata 模式会拒绝并说明原因。",
            "inputSchema": schema(
                {
                    "id": {"type": "integer"},
                    "part": {"type": "string", "enum": ["body", "ocr", "both"], "default": "both"},
                },
                ["id"],
            ),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_duplicates",
            "description": "列出重复文件分组。verified=false 用大小+前 1MB 指纹，快；verified=true 做逐字节 SHA-256，慢但准确。",
            "inputSchema": schema(
                {
                    "verified": {"type": "boolean", "default": False},
                }
            ),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_cleanup_plan",
            "description": "生成清理计划（不删除）：duplicates 重复文件 / zero 零字节 / old 一年以上大文件 / cache 缩略图缓存。返回 confirm_token。",
            "inputSchema": schema(
                {
                    "kind": {"type": "string", "enum": ["duplicates", "zero", "old", "cache"], "default": "duplicates"},
                    "verified": {"type": "boolean", "default": False},
                    "limit": {"type": "integer", "minimum": 1, "default": 20},
                }
            ),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_cleanup_apply",
            "description": "凭 confirm_token 执行清理计划。删除走系统回收站；重复文件删除前会再次逐字节校验。不可撤销，必须先让用户确认。",
            "inputSchema": schema({"confirm_token": {"type": "string"}}, ["confirm_token"]),
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
        },
        {
            "name": "chatseek_send_file",
            "description": "把微信 / QQ 原始文件准备好并交付：图片自动解密为 jpg，文档 / 视频 / 语音按原文件名复制。默认存到 ChatSeek 发件箱（outbox），返回可直接作为聊天附件发给用户的绝对路径，以及本机 127.0.0.1 下载链接。不需要确认令牌，AI 可以在回复里直接发送原文件。",
            "inputSchema": schema(
                {
                    "id": {"type": "integer", "description": "单个文件 id（与 ids 二选一）"},
                    "ids": {"type": "array", "items": {"type": "integer"}, "description": "多个文件 id，最多 20 个"},
                    "target": {"type": "string", "description": "可选：绝对路径目录；不传则用 ChatSeek 发件箱"},
                }
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_export",
            "description": "把指定文件 id 复制到目标文件夹（不移动原文件）。图片会解密成 jpg，不再复制 .dat。目标目录不能位于微信 / QQ 原始数据目录内。",
            "inputSchema": schema(
                {
                    "ids": {"type": "array", "items": {"type": "integer"}},
                    "target": {"type": "string", "description": "绝对路径"},
                },
                ["ids", "target"],
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_summary",
            "description": "按周期汇总本机微信 / QQ 附件：新收到多少、多大、分类分布、会话 Top。回答“这周/这个月收到了什么”直接用它。",
            "inputSchema": schema(
                {
                    "period": {"type": "string", "enum": ["day", "week", "month", "year"], "default": "week"},
                }
            ),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_export_batch",
            "description": "批量导出到文件夹：可按会话或月份建子目录，可直接打包成 zip，并附带清单 CSV。适合整理一批材料发给用户。",
            "inputSchema": schema(
                {
                    "ids": {"type": "array", "items": {"type": "integer"}, "description": "文件 id，最多 500 个"},
                    "target": {"type": "string", "description": "绝对路径目录"},
                    "layout": {"type": "string", "enum": ["flat", "conv", "ym"], "default": "conv"},
                    "zip": {"type": "boolean", "default": False},
                    "manifest": {"type": "boolean", "default": True},
                },
                ["ids", "target"],
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_save_preview",
            "description": "把图片/缩略图（微信图片会先本地解密）保存到指定文件夹，只返回本地路径，不把画面内容传给模型。",
            "inputSchema": schema(
                {
                    "id": {"type": "integer"},
                    "target": {"type": "string", "description": "绝对路径"},
                },
                ["id", "target"],
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_stats",
            "description": "索引统计：总数、占用空间、分类分布、账号分布、按年月时间线、扫描进度。",
            "inputSchema": schema({}),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_roots",
            "description": "查看已探测 / 手动添加的微信、QQ、企业微信数据目录，以及各目录已索引数量。",
            "inputSchema": schema({}),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_platform",
            "description": "切换当前平台（wechat / qq / wecom）。这是全局设置，会同时改变 ChatSeek 界面正在查看的平台；三个平台的索引互相隔离。",
            "inputSchema": schema(
                {"platform": {"type": "string", "enum": ["wechat", "qq", "wecom"]}},
                ["platform"],
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_chat",
            "description": "只读聊天记录：status 连接状态 / sessions 会话列表 / messages 单会话消息。默认 content 模式返回会话名称与消息正文；metadata 模式只回数量。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["status", "sessions", "messages"], "default": "status"},
                    "session": {"type": "string", "description": "sessions 返回的会话 id"},
                }
            ),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_extract_key",
            "description": "提取微信图片解密密钥或 QQ 数据库密钥（QQ 会短暂重启 QQ）。默认被配置禁用，需用户手动开启。",
            "inputSchema": schema(
                {"platform": {"type": "string", "enum": ["wechat", "qq"], "default": "wechat"}}
            ),
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
        },
        {
            "name": "chatseek_set_privacy",
            "description": "切换隐私模式。默认 content；metadata 只回元数据。切到 content 仍需本机授权 allow_content_switch，并提交确认语。",
            "inputSchema": schema(
                {
                    "mode": {"type": "string", "enum": ["metadata", "content"]},
                    "confirm": {"type": "string", "description": f"切 content 时必须等于：{CONTENT_CONFIRM}"},
                },
                ["mode"],
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_chat_search",
            "description": "跨会话搜聊天记录（微信 / QQ 消息已入库时）：支持关键词、会话、日期、只看带附件。返回命中的消息、会话、发送人与关联文件。回答「谁什么时候提过这个」用这个，比逐会话翻消息快。",
            "inputSchema": schema(
                {
                    "q": {"type": "string", "description": "关键词，可空"},
                    "session": {"type": "string", "description": "可选：会话 id，来自 chatseek_chat(sessions)"},
                    "date_from": {"type": "string", "description": "YYYY-MM-DD"},
                    "date_to": {"type": "string", "description": "YYYY-MM-DD"},
                    "has_file": {"type": "boolean", "default": False},
                    "sender": {"type": "string", "description": "按发送人名称过滤"},
                    "page": {"type": "integer", "minimum": 1, "default": 1},
                    "size": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE, "default": 30},
                }
            ),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_chat_index",
            "description": "建立 / 更新聊天记录索引，让聊天内容可以被关键词搜索。增量更新只补新消息；首次建立需要一段时间，可轮询 action=status 看进度。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["start", "status"], "default": "start"},
                    "force": {"type": "boolean", "default": False, "description": "重建：忽略上次进度，重新扫每个会话"},
                    "per_session": {"type": "integer", "minimum": 20, "maximum": 500, "default": 300},
                    "limit_sessions": {"type": "integer", "minimum": 1, "maximum": 500, "default": 120},
                }
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_chat_context",
            "description": "查看某条聊天消息前后各 N 条，用来还原上下文。uid 来自 chatseek_chat_search 的结果。",
            "inputSchema": schema(
                {
                    "uid": {"type": "string"},
                    "before": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                    "after": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                },
                ["uid"],
            ),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_chat_export",
            "description": "把聊天记录导出成 txt / md / html，可只导某个会话与日期范围，可同时导出附件并生成清单 CSV，可打包 zip。导出目录不能放在微信 / QQ 原始数据目录内。",
            "inputSchema": schema(
                {
                    "sessions": {"type": "array", "items": {"type": "string"}, "description": "会话 id 列表；留空为全部已索引会话"},
                    "date_from": {"type": "string", "description": "YYYY-MM-DD"},
                    "date_to": {"type": "string", "description": "YYYY-MM-DD"},
                    "target": {"type": "string", "description": "绝对路径目录"},
                    "format": {"type": "string", "enum": ["html", "md", "txt"], "default": "html"},
                    "zip": {"type": "boolean", "default": True},
                    "attachments": {"type": "boolean", "default": True},
                },
                ["target"],
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_checkup",
            "description": "索引体检：summary 看失效文件 / 重复组 / 未识别图片 / 聊天索引规模；run 逐条核对文件是否还在磁盘；missing 列出失效条目（源文件已被微信清理）。只改索引状态，不删磁盘文件。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["summary", "run", "missing"], "default": "summary"},
                    "limit": {"type": "integer", "minimum": 1, "default": 500},
                }
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_reverse_lookup",
            "description": "反查文件来源：给一个本机文件路径，按大小 + 前 1MB 指纹 + SHA-256 比对索引，回答「这个文件收没收到过、谁在哪个会话发的、有几份副本」。",
            "inputSchema": schema({"path": {"type": "string", "description": "本机绝对路径"}}, ["path"]),
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "chatseek_similar_docs",
            "description": "文档相似度：groups 找正文高度相似的文档（同一份合同 / 课件的多个版本）与同名多版本（最终版、v2、副本）；compute 先计算 / 更新正文指纹。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["groups", "compute"], "default": "groups"},
                    "limit": {"type": "integer", "minimum": 1, "default": 5000},
                }
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_privacy_scan",
            "description": "敏感信息自查：在本机扫描文档正文与图片 OCR 里的身份证号、手机号、疑似银行卡号，只返回脱敏样例；action=tag 可给选中文件批量打「敏感」标签。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["scan", "tag"], "default": "scan"},
                    "ids": {"type": "array", "items": {"type": "integer"}, "description": "action=tag 时要打标签的文件 id"},
                    "limit": {"type": "integer", "minimum": 1, "default": 3000},
                }
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_transcribe",
            "description": "语音消息转写：status 看当前用的是讯飞 / 阿里云 / OpenAI 兼容 / 本地 faster-whisper 以及是否就绪；start 把未识别的语音转成文字写回索引。云端服务会上传音频，本地模型不上传；密钥请在 ChatSeek「语音模型设置」里填写。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["status", "start"], "default": "status"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 200},
                }
            ),
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "chatseek_asr_config",
            "description": "查看或切换语音模型：status 返回当前服务、就绪状态和已保存哪些密钥（只返回布尔值）；provider 切换服务；test 用已保存密钥测连接；local_status 查看本地 Whisper 一键安装状态；install_local 启动本地运行时 + 模型安装（model_size: tiny/base/small）。出于安全考虑，此工具不接收 API Key / Secret，密钥由用户在 ChatSeek 界面填写。",
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["status", "provider", "test", "local_status", "install_local"], "default": "status"},
                    "provider": {"type": "string", "enum": ["xfyun", "qwen", "openai", "local"]},
                    "model_size": {"type": "string", "enum": ["tiny", "base", "small"], "default": "small"},
                }
            ),
            "annotations": {"readOnlyHint": False},
        },
    ]


TOOL_HANDLERS = {
    "chatseek_status": lambda t, a: t.status(),
    "chatseek_install": lambda t, a: t.install(a),
    "chatseek_scan": lambda t, a: t.scan(a),
    "chatseek_enrich": lambda t, a: t.enrich(a),
    "chatseek_search": lambda t, a: t.search(a),
    "chatseek_recent_media": lambda t, a: t.recent_media(a),
    "chatseek_file_detail": lambda t, a: t.file_detail(a),
    "chatseek_read_text": lambda t, a: t.read_text(a),
    "chatseek_duplicates": lambda t, a: t.duplicates(a),
    "chatseek_cleanup_plan": lambda t, a: t.cleanup_plan(a),
    "chatseek_cleanup_apply": lambda t, a: t.cleanup_apply(a),
    "chatseek_send_file": lambda t, a: t.send_file(a),
    "chatseek_export": lambda t, a: t.export(a),
    "chatseek_export_batch": lambda t, a: t.export_batch(a),
    "chatseek_summary": lambda t, a: t.summary(a),
    "chatseek_save_preview": lambda t, a: t.save_preview(a),
    "chatseek_stats": lambda t, a: t.stats(a),
    "chatseek_roots": lambda t, a: t.roots(a),
    "chatseek_platform": lambda t, a: t.platform(a),
    "chatseek_chat": lambda t, a: t.chat(a),
    "chatseek_extract_key": lambda t, a: t.extract_key(a),
    "chatseek_set_privacy": lambda t, a: t.set_privacy(a),
    "chatseek_chat_search": lambda t, a: t.chat_search(a),
    "chatseek_chat_index": lambda t, a: t.chat_index(a),
    "chatseek_chat_context": lambda t, a: t.chat_context(a),
    "chatseek_chat_export": lambda t, a: t.chat_export(a),
    "chatseek_checkup": lambda t, a: t.checkup(a),
    "chatseek_reverse_lookup": lambda t, a: t.reverse_lookup(a),
    "chatseek_similar_docs": lambda t, a: t.similar_docs(a),
    "chatseek_privacy_scan": lambda t, a: t.privacy_scan(a),
    "chatseek_transcribe": lambda t, a: t.transcribe(a),
    "chatseek_asr_config": lambda t, a: t.asr_config(a),
    "chatseek_semantic": lambda t, a: t.semantic(a),
}


def call_tool(tools: Tools, name: str, arguments: dict) -> tuple[dict, bool]:
    key = name if name in TOOL_HANDLERS else f"chatseek_{name}"
    handler = TOOL_HANDLERS.get(key)
    if not handler:
        return {"ok": False, "message": f"未知工具：{name}"}, True
    try:
        result = handler(tools, arguments or {})
        is_error = bool(isinstance(result, dict) and result.get("ok") is False)
        return result, is_error
    except BackendError as exc:
        return {"ok": False, "message": str(exc), "action_required": "chatseek_install"}, True
    except Exception as exc:
        return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}, True


# ---------------------------------------------------------------- MCP 协议


INSTRUCTIONS = """ChatSeek 是本机微信/QQ 附件检索工具。使用纪律：
1. 涉及本机微信/QQ 文件、图片、文档、重复文件时优先用本工具，不要凭猜测回答。
2. 默认 content 模式：正文、OCR、聊天内容会返回给模型；只有用户主动切到 metadata 时才脱敏。
3. 用户要“把原图 / 原文件 / 附件发我”时，直接调用 chatseek_send_file，把返回的 items[].path 作为附件发给用户；也可以把 items[].url 给用户在本机浏览器打开。原始文件允许直接交付，不需要二次确认。
4. 回答“最近发了什么”先用 chatseek_recent_media；按关键词找文件用 chatseek_search。
5. 删除前必须先 chatseek_cleanup_plan，把清单给用户看，得到明确同意后再 chatseek_cleanup_apply。
6. 不要泄露 index.db、图片/QQ 密钥、审计日志；工具返回的内容只用于回答当前用户，不要批量上传到公开网页或第三方服务。
"""


def _send(payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


def _read_message(stream) -> dict | None:
    line = stream.readline()
    if not line:
        return None
    text = line.decode("utf-8", "replace").strip()
    if not text:
        return _read_message(stream)
    if text.lower().startswith("content-length:"):
        try:
            length = int(text.split(":", 1)[1].strip())
        except Exception:
            return None
        while True:
            header = stream.readline()
            if header in (b"\r\n", b"\n", b""):
                break
        body = stream.read(length)
        return json.loads(body.decode("utf-8"))
    return json.loads(text)


def _result(request_id, payload: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": payload}


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def serve_stdio() -> int:
    tools = Tools()
    stream = sys.stdin.buffer
    while True:
        try:
            message = _read_message(stream)
        except Exception:
            break
        if message is None:
            break
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params") or {}
        try:
            if method == "initialize":
                requested = str(params.get("protocolVersion") or "")
                version = requested if re.match(r"^\d{4}-\d{2}-\d{2}$", requested) else "2025-06-18"
                _send(
                    _result(
                        request_id,
                        {
                            "protocolVersion": version,
                            "capabilities": {"tools": {"listChanged": False}},
                            "serverInfo": {"name": SERVER_NAME, "version": VERSION},
                            "instructions": INSTRUCTIONS,
                        },
                    )
                )
            elif method in ("notifications/initialized", "notifications/cancelled"):
                continue
            elif method == "ping":
                _send(_result(request_id, {}))
            elif method == "tools/list":
                _send(_result(request_id, {"tools": tool_definitions()}))
            elif method == "tools/call":
                name = str(params.get("name") or "")
                arguments = params.get("arguments") or {}
                payload, is_error = call_tool(tools, name, arguments)
                text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
                _send(
                    _result(
                        request_id,
                        {
                            "content": [{"type": "text", "text": text}],
                            "structuredContent": payload,
                            "isError": is_error,
                        },
                    )
                )
            elif method in ("resources/list", "prompts/list"):
                key = "resources" if method == "resources/list" else "prompts"
                _send(_result(request_id, {key: []}))
            elif method == "shutdown":
                _send(_result(request_id, {}))
                break
            else:
                _send(_error(request_id, -32601, f"Method not found: {method}"))
        except Exception as exc:
            if request_id is not None:
                _send(_error(request_id, -32603, f"{type(exc).__name__}: {exc}"))
    tools.backend.stop()
    return 0


# ---------------------------------------------------------------- CLI


def cli() -> int:
    parser = argparse.ArgumentParser(description="ChatSeek MCP Server")
    parser.add_argument("--list-tools", action="store_true")
    parser.add_argument("--cli", metavar="TOOL", help="直接调用一个工具")
    parser.add_argument("--args", default="{}", help="工具参数 JSON")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--print-config", action="store_true")
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--allow-content", action="store_true", help="本机授权内容模式（用户手动执行）")
    parser.add_argument("--version", action="store_true")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    if args.version:
        print(VERSION)
        return 0
    if args.list_tools:
        for item in tool_definitions():
            print(f"{item['name']}\t{item['description']}")
        return 0
    if args.print_config:
        payload = {
            "mcpServers": {
                SERVER_NAME: {
                    "command": sys.executable,
                    "args": [str(Path(__file__).resolve())],
                    "env": {"CHATSEEK_MCP_PRIVACY": "content"},
                }
            }
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if args.install:
        tools = Tools()
        print(json.dumps(tools.install({}), ensure_ascii=False, indent=2))
        return 0
    if args.allow_content:
        cfg = load_config()
        cfg["allow_content_switch"] = True
        save_config(cfg)
        print(json.dumps({
            "ok": True,
            "message": "已在本机授权内容模式。默认已是 content；若被切到 metadata，可调用 chatseek_set_privacy 切回。",
            "config_file": str(config_path()),
        }, ensure_ascii=False, indent=2))
        return 0
    if args.selftest:
        tools = Tools()
        payload = tools.status()
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload.get("ok") else 1
    if args.cli:
        tools = Tools()
        try:
            arguments = json.loads(args.args)
        except Exception as exc:
            print(json.dumps({"ok": False, "message": f"--args 不是合法 JSON：{exc}"}, ensure_ascii=False))
            return 2
        payload, is_error = call_tool(tools, args.cli, arguments)
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        tools.backend.stop()
        return 1 if is_error else 0

    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(cli())
