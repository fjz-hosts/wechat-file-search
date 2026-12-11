"""可移植的运行目录解析。

原则：所有本地数据（索引、缓存、配置、日志、发件箱、解密临时文件）都放在
**安装目录**下的 data 文件夹里，不再默认写系统盘 C:。

- 安装版：<安装目录>\\data（例如 D:\\ChatSeek\\data），升级、重装都不会丢；
- 源码运行：仓库根目录\\data；
- 只有安装目录不可写（例如装进 Program Files 且没有管理员权限）时，
  才退回 %LOCALAPPDATA%\\ChatSeek\\data，并在日志里说明原因。

旧版本把数据放在 %APPDATA%\\ChatSeek\\data：首次启动会自动搬到安装目录，
搬完删除旧目录，避免继续占用 C 盘。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_DIR_NAME = "ChatSeek"
LEGACY_NAMES = ("ChatSeek", "WeSeek", "微信附件检索")


def app_dir() -> Path:
    """程序所在目录：打包后是 exe 目录，开发时是仓库根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def install_dir() -> Path:
    """安装根目录。

    打包后后端在 <安装目录>\\resources\\backend\\ChatSeek.exe，往上退两级才是
    用户选定的安装目录；其他布局（单文件 exe）就按 exe 所在目录算。
    """
    if not getattr(sys, "frozen", False):
        return app_dir()
    exe = Path(sys.executable).resolve()
    parent = exe.parent
    if parent.name.lower() == "backend" and parent.parent.name.lower() == "resources":
        return parent.parent.parent
    return parent


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


def _looks_used(path: Path) -> bool:
    """目录里已经有索引或配置，说明这是用户真正在用的一份数据。"""
    try:
        return (path / "index.db").is_file() or (path / "config.json").is_file()
    except OSError:
        return False


def legacy_homes() -> list[Path]:
    """旧版本可能写过的数据目录，按优先级排列。"""
    out: list[Path] = []
    roaming = os.environ.get("APPDATA") or ""
    local = os.environ.get("LOCALAPPDATA") or ""
    if roaming:
        for name in LEGACY_NAMES:
            out.append(Path(roaming) / name / "data")
    if local:
        for name in LEGACY_NAMES:
            out.append(Path(local) / name / "data")
    seen: set[str] = set()
    unique: list[Path] = []
    for item in out:
        key = os.path.normcase(str(item))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _fallback_home() -> Path:
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
    return Path(local) / APP_DIR_NAME / "data"


def _restore_sibling_data(target: Path) -> None:
    """安装器升级时会把 data 暂存到 <安装目录>-data，启动时合并回来。"""
    base = install_dir()
    for candidate in (base.parent / f"{base.name}-data", base.parent / f"{base.name}-data-legacy"):
        try:
            if not candidate.is_dir():
                continue
            if not target.exists():
                try:
                    candidate.rename(target)
                    continue
                except OSError:
                    pass
            target.mkdir(parents=True, exist_ok=True)
            _move_into(candidate, target)
            try:
                candidate.rmdir()
            except OSError:
                pass
        except Exception:
            continue


def _move_into(source: Path, target: Path) -> list[str]:
    """把 source 里的内容搬到 target；同名项不覆盖，失败项保留在原地。"""
    failed: list[str] = []
    try:
        entries = list(source.iterdir())
    except OSError:
        return failed
    for entry in entries:
        destination = target / entry.name
        if destination.exists():
            continue
        try:
            shutil.move(str(entry), str(destination))
        except Exception:
            failed.append(entry.name)
    return failed


def migrate_legacy_home(target: Path) -> Path | None:
    """第一次在新位置启动时，把旧目录的数据搬过来。

    返回搬过来的旧目录；没有可搬的数据时返回 None。搬空的旧目录会被删除，
    这样 C 盘不再留一份副本。
    """
    if _looks_used(target):
        marker = target / ".home-migrated"
        if marker.is_file():
            return None
    for legacy in legacy_homes():
        try:
            if not legacy.is_dir() or not _looks_used(legacy):
                continue
            if os.path.normcase(str(legacy)) == os.path.normcase(str(target)):
                continue
            target.mkdir(parents=True, exist_ok=True)
            _move_into(legacy, target)
            try:
                legacy.rmdir()
            except OSError:
                # 还有文件被占用就留着，下次启动再搬
                pass
            try:
                (target / ".home-migrated").write_text(str(legacy), encoding="utf-8")
            except OSError:
                pass
            return legacy
        except Exception:
            continue
    return None


_HOME: Path | None = None


def home_dir() -> Path:
    """业务数据根目录（索引 / 缓存 / 配置 / 日志 / 发件箱）。"""
    global _HOME
    if _HOME is not None:
        return _HOME

    override = os.environ.get("WXS_HOME", "").strip() or os.environ.get("CHATSEEK_DATA", "").strip()
    if override:
        target = Path(override)
        target.mkdir(parents=True, exist_ok=True)
        _HOME = target
        return target

    preferred = install_dir() / "data"
    _restore_sibling_data(preferred)
    if _writable(preferred):
        migrate_legacy_home(preferred)
        _HOME = preferred
        return preferred

    fallback = _fallback_home()
    if _writable(fallback):
        migrate_legacy_home(fallback)
        _HOME = fallback
        return fallback
    raise RuntimeError("找不到可写的本地数据目录")


def index_db() -> Path:
    return home_dir() / "index.db"


def cache_dir() -> Path:
    path = home_dir() / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def temp_dir(name: str = "") -> Path:
    """解密 / OCR 等临时产物：跟着数据目录走，不落系统盘的 TEMP。"""
    path = home_dir() / "temp" / name if name else home_dir() / "temp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_file() -> Path:
    return home_dir() / "config.json"


def log_dir() -> Path:
    path = home_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def outbox_dir() -> Path:
    path = home_dir() / "outbox"
    path.mkdir(parents=True, exist_ok=True)
    return path
