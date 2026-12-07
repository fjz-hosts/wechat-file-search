"""可移植的运行目录解析。

程序目录整体拷到任何位置都能直接用：索引、缓存、配置默认放在
“程序目录 / data” 下；程序目录不可写（例如装在只读目录）时自动退到
%LOCALAPPDATA%\\ChatSeek\\data。删掉 data 目录不会丢失任何原始数据。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "ChatSeek"


def app_dir() -> Path:
    """程序所在目录：打包后是 exe 目录，开发时是仓库根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


_HOME: Path | None = None


def _looks_used(path: Path) -> bool:
    """目录里已经有索引或配置，说明这是用户真正在用的一份数据。"""
    return (path / "index.db").is_file() or (path / "config.json").is_file()


def home_dir() -> Path:
    """业务数据根目录（索引 / 缓存 / 配置 / 日志）。"""
    global _HOME
    if _HOME is not None:
        return _HOME

    override = os.environ.get("WXS_HOME", "").strip()
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))

    local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
    roaming = os.environ.get("APPDATA") or ""
    # 桌面版把数据放在 %APPDATA%\ChatSeek\data。被 MCP / 命令行直接拉起、没有
    # WXS_HOME 时也要能认到同一份数据，否则会出现「换了个入口，Key 和索引都不见了」
    desktop_home = Path(roaming) / APP_DIR_NAME / "data" if roaming else None

    if getattr(sys, "frozen", False):
        if desktop_home is not None and _looks_used(desktop_home):
            candidates.append(desktop_home)
        candidates.append(app_dir() / "data")
    else:
        candidates.append(app_dir() / "data")
        if desktop_home is not None and _looks_used(desktop_home):
            candidates.append(desktop_home)
    candidates.append(Path(local) / APP_DIR_NAME / "data")

    for candidate in candidates:
        if _writable(candidate):
            _HOME = candidate
            return candidate
    raise RuntimeError("找不到可写的本地数据目录")


def index_db() -> Path:
    return home_dir() / "index.db"


def cache_dir() -> Path:
    path = home_dir() / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_file() -> Path:
    return home_dir() / "config.json"


def log_dir() -> Path:
    path = home_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path
