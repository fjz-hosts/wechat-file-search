"""微信数据目录自动探测。

优先级：
1. 设置里手动添加的目录
2. 微信客户端配置里记录的存储路径（4.x: %APPDATA%\\Tencent\\xwechat\\config\\*.ini，
   3.x: %APPDATA%\\Tencent\\WeChat\\All Users\\config\\config.data）
3. 系统文档目录下的 xwechat_files / WeChat Files
4. 各盘符根目录下的 xwechat_files / WeChat Files

不写死任何本机路径。识别出的根目录同时兼容：
  4.x  <root>\\xwechat_files\\<wxid>\\msg\\...
  3.x  <root>\\WeChat Files\\<wxid>\\FileStorage\\...
"""
from __future__ import annotations

import os
import re
import string
from pathlib import Path
from typing import Iterable

from . import platforms, qq, settings, wecom

ROOT_NAMES = ("xwechat_files", "WeChat Files")
_XWECHAT_CONFIG = Path(os.environ.get("APPDATA", "")) / "Tencent" / "xwechat" / "config"
_WECHAT_CONFIG = Path(os.environ.get("APPDATA", "")) / "Tencent" / "WeChat" / "All Users" / "config"


def _norm(path: str | Path) -> str:
    try:
        return os.path.normcase(os.path.normpath(str(path)))
    except Exception:
        return str(path)


def _looks_like_path(line: str) -> bool:
    line = line.strip().strip('"')
    return bool(re.match(r"^[A-Za-z]:[\\/]", line)) or line.startswith("\\\\")


def _from_config_files() -> list[str]:
    """读取微信自己记录的存储路径。"""
    bases: list[str] = []
    # 4.x：config 目录下的 ini 常常只有一行“D:\\Program Files”这样的存储根
    try:
        if _XWECHAT_CONFIG.is_dir():
            for ini in _XWECHAT_CONFIG.glob("*.ini"):
                try:
                    for line in ini.read_text(encoding="utf-8", errors="ignore").splitlines():
                        if _looks_like_path(line):
                            bases.append(line.strip().strip('"'))
                except Exception:
                    continue
    except Exception:
        pass

    # 3.x：config.data 里 FileSavePath=...
    try:
        data_file = _WECHAT_CONFIG / "config.data"
        if data_file.exists():
            text = data_file.read_text(encoding="utf-8", errors="ignore")
            for line in text.splitlines():
                if "=" not in line:
                    continue
                key, _, value = line.partition("=")
                if key.strip().lower() in {"filesavepath", "filesavepath2", "filesavepathnew"} and _looks_like_path(value):
                    bases.append(value.strip().strip('"'))
    except Exception:
        pass
    return bases


def _drives() -> list[str]:
    found = []
    for letter in string.ascii_uppercase:
        drive = f"{letter}:\\"
        if os.path.exists(drive):
            found.append(drive)
    return found


def _documents_dirs() -> list[Path]:
    dirs: list[Path] = []
    home = Path.home()
    for name in ("Documents", "文档"):
        candidate = home / name
        if candidate.is_dir():
            dirs.append(candidate)
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(260)
        # CSIDL_PERSONAL = 5
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            dirs.append(Path(buf.value))
    except Exception:
        pass
    return dirs


def normalize_root(path: str | Path, platform: str = "wechat") -> Path | None:
    """把用户选的任意层级路径归一成真正的数据根目录。"""
    key = platforms.normalize(platform)
    if key == "qq":
        return qq.normalize_root(path)
    if key == "wecom":
        return wecom.normalize_root(path)
    try:
        p = Path(str(path)).expanduser()
        if not p.exists():
            return None
        p = p.resolve()
    except Exception:
        return None
    if p.name in ROOT_NAMES:
        return p
    # 选中的是“存储根”（如 D:\\Program Files），下面挂着 xwechat_files
    for name in ROOT_NAMES:
        candidate = p / name
        if candidate.is_dir():
            return candidate
    # 选中的是账号目录或更深，往上找
    for parent in list(p.parents)[:4]:
        if parent.name in ROOT_NAMES:
            return parent
    return None


def _version_of(root: Path) -> str:
    if root.name == "xwechat_files":
        return "4.x"
    if root.name == "WeChat Files":
        return "3.x"
    return "未知"


def accounts_of(root: Path, platform: str = "wechat") -> list[str]:
    """根目录下的账号目录。"""
    key = platforms.normalize(platform)
    if key == "qq":
        return qq.accounts_of(root)
    if key == "wecom":
        return wecom.accounts_of(root)
    result = []
    try:
        for entry in os.scandir(root):
            if not entry.is_dir(follow_symlinks=False):
                continue
            name = entry.name
            if name.lower() in {"all_users", "backup", "applet", "temp"}:
                continue
            try:
                children = {c.name for c in os.scandir(entry.path) if c.is_dir()}
            except Exception:
                children = set()
            if {"msg", "db_storage", "FileStorage"} & children:
                result.append(name)
    except Exception:
        pass
    return result


def is_valid_root(root: Path, platform: str = "wechat") -> bool:
    return bool(accounts_of(root, platform))


def discover(platform: str | None = None) -> list[dict]:
    """返回探测到的数据根目录列表（含来源说明）。"""
    key = platforms.normalize(platform or settings.current_platform())
    platform_key = key
    manual = {_norm(p) for p in settings.manual_dirs(key)}
    if key == "qq":
        return qq.discover(settings.manual_dirs(key))
    if key == "wecom":
        return wecom.discover(settings.manual_dirs(key))

    seen: dict[str, dict] = {}

    def push(raw_path: str | Path, source: str, note: str = "") -> None:
        root = normalize_root(raw_path, platform_key)
        if not root:
            return
        root_key = _norm(root)
        if root_key in seen:
            if source == "手动添加":
                seen[root_key]["source"] = source
            return
        accounts = accounts_of(root, platform_key)
        if not accounts:
            return
        seen[root_key] = {
            "path": str(root),
            "version": _version_of(root),
            "accounts": accounts,
            "source": source,
            "manual": root_key in manual,
            "note": note,
            "platform": platform_key,
        }

    # 1. 手动添加（最高优先级）
    for item in settings.manual_dirs(platform_key):
        push(item, "手动添加")

    # 2. 微信配置里记录的路径
    for base in _from_config_files():
        push(base, "微信配置")

    # 3. 系统文档目录
    for docs in _documents_dirs():
        for name in ROOT_NAMES:
            push(docs / name, "文档目录")

    # 4. 各盘符根目录
    for drive in _drives():
        for name in ROOT_NAMES:
            push(Path(drive) / name, "磁盘扫描")

    roots = list(seen.values())
    roots.sort(key=lambda item: (not item["manual"], item["path"].lower()))
    return roots


def iter_files(root: Path, account: str, version: str, platform: str = "wechat") -> Iterable[dict]:
    """遍历一个账号下值得入库的文件，返回分类与元数据。

    只读：不打开、不修改任何微信 / QQ 文件。
    """
    if platforms.normalize(platform) == "qq":
        yield from qq.iter_files(root, account, version)
        return
    if platforms.normalize(platform) == "wecom":
        yield from wecom.iter_files(root, account, version)
        return
    base = root / account
    if version == "4.x":
        yield from _walk_4x(base, root, account)
    else:
        yield from _walk_3x(base, root, account)


_SKIP_DIRS = {
    "cache",
    "temp",
    "db_storage",
    "apm_record",
    "resource",
    "config",
    "business",
    "migrate",
    "head_imgs",
    "sqlite",
    "login",
    "all_users",
    "backup",
    "thumb",
    "thumbs",
    "crc",
}

_DOC_EXT = {
    ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".pdf",
    ".wps", ".et", ".dps",
    ".txt", ".md", ".html", ".htm", ".py", ".csv", ".json", ".log", ".rtf",
}
_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".dat"}
_VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v"}
_AUDIO_EXT = {".silk", ".amr", ".mp3", ".wav", ".m4a", ".aac", ".ogg"}


def classify(path: Path, rel_parts: tuple[str, ...]) -> str | None:
    """按目录语义 + 扩展名判定类别；返回 None 表示不入库。"""
    name = path.name
    ext = path.suffix.lower()
    parts_lower = [p.lower() for p in rel_parts]

    if ext in {".db", ".db-wal", ".db-shm", ".wal", ".shm", ".crc", ".material", ".ini", ".mmkv"}:
        return None
    if ext in {".thumb", ".db-journal"}:
        return None
    if name.lower().endswith("_thumb.jpg") or name.lower().endswith("_raw.mp4"):
        return None

    # 4.x
    if "msg" in parts_lower:
        if "file" in parts_lower:
            if ext in _DOC_EXT:
                return "文档"
            return None
        if "video" in parts_lower:
            if ext in _VIDEO_EXT:
                return "视频"
            return None
        if "attach" in parts_lower:
            if ext == ".dat":
                if "_t.dat" in name.lower():
                    return None
                if "rec" in parts_lower:
                    return "语音"
                return "图片"
            if ext in _IMAGE_EXT:
                return "图片"
            return None

    # 3.x
    if "filestorage" in parts_lower:
        if "video" in parts_lower and ext in _VIDEO_EXT:
            return "视频"
        if "image" in parts_lower and ext in _IMAGE_EXT:
            return "图片"
        if "file" in parts_lower and ext in _DOC_EXT:
            return "文档"
        if "voice" in parts_lower and ext in _AUDIO_EXT:
            return "语音"
        return None

    if ext in _DOC_EXT:
        return "文档"
    return None


def _ym_of(rel_parts: tuple[str, ...]) -> str:
    for part in rel_parts:
        if re.fullmatch(r"\d{4}-\d{2}", part):
            return part
    return ""


_HEX32 = re.compile(r"^[0-9a-f]{32}$", re.I)


def _conv_of(rel_parts: tuple[str, ...]) -> str:
    """4.x 的 msg/attach/<32 位 md5>/… 就是会话目录，md5 是会话 id 的 md5。

    这里只取哈希；具体叫「张三」还是「项目群」由 scanner 用聊天库映射。
    """
    lowered = [part.lower() for part in rel_parts]
    if "attach" not in lowered:
        return ""
    index = lowered.index("attach")
    if index + 1 < len(rel_parts) and _HEX32.match(rel_parts[index + 1]):
        return rel_parts[index + 1].lower()
    return ""


def _walk_4x(base: Path, root: Path, account: str):
    yield from _walk(base, "msg", root, account)


def _walk_3x(base: Path, root: Path, account: str):
    yield from _walk(base, "FileStorage", root, account)


def _walk(base: Path, start: str, root: Path, account: str):
    """scandir 遍历：Windows 下 DirEntry 自带大小/时间，不用对每个文件再 stat 一次。

    这一层是扫描耗时的大头，10 万文件时能省掉 10 万次系统调用。
    """
    top = base / start
    if not top.is_dir():
        return
    stack: list[tuple[Path, tuple[str, ...]]] = [(top, (start,))]
    while stack:
        current, rel_parts = stack.pop()
        try:
            iterator = os.scandir(current)
        except OSError:
            continue
        with iterator as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() not in _SKIP_DIRS:
                            stack.append((Path(entry.path), rel_parts + (entry.name,)))
                        continue
                except OSError:
                    continue
                path = Path(entry.path)
                category = classify(path, rel_parts)
                if not category:
                    continue
                try:
                    stat = entry.stat()
                    size, mtime = stat.st_size, stat.st_mtime
                except OSError:
                    size, mtime = 0, 0
                yield _meta_fast(path, root, account, category, rel_parts, size, mtime)


def _meta_fast(
    path: Path, root: Path, account: str, category: str, rel_parts: tuple[str, ...], size: int, mtime: float
) -> dict:
    return {
        "path": str(path),
        "root": str(root),
        "account": account,
        "platform": "wechat",
        "category": category,
        "ext": path.suffix.lower().lstrip("."),
        "name": path.name,
        "size": size,
        "mtime": mtime,
        "ym": _ym_of(rel_parts),
        "conv": _conv_of(rel_parts),
        "thumb": "",
        "cover": "",
    }


def _meta(path: Path, root: Path, account: str, category: str, rel_parts: tuple[str, ...]) -> dict:
    try:
        stat = path.stat()
        size = stat.st_size
        mtime = stat.st_mtime
    except Exception:
        size = 0
        mtime = 0
    return {
        "path": str(path),
        "root": str(root),
        "account": account,
        "platform": "wechat",
        "category": category,
        "ext": path.suffix.lower().lstrip("."),
        "name": path.name,
        "size": size,
        "mtime": mtime,
        "ym": _ym_of(rel_parts),
        "conv": _conv_of(rel_parts),
        "thumb": "",
        "cover": "",
    }
