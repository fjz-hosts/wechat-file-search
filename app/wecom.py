"""企业微信（WXWork）本机缓存探测与附件枚举。

只读：不打开、不修改、不移动任何企业微信文件，也不读企业通讯录。

典型结构（桌面版 3.x / 4.x）：
    <用户目录>\\Documents\\WXWork\\<corpid>\\Cache\\File\\2026-11\\报表.xlsx
    <用户目录>\\Documents\\WXWork\\<corpid>\\Cache\\Image\\2026-11\\<hash>.jpg
    <用户目录>\\Documents\\WXWork\\<corpid>\\Cache\\Video\\2026-11\\<hash>.mp4
    <用户目录>\\Documents\\WXWork\\<corpid>\\Data\\...（SQLCipher 聊天库，本期不读）

一个 WXWork 根目录下按 <corpid> 分多家企业，所以「账号」就是企业 ID。
缓存里的图片是否加密随版本不同，未解密时只保留元数据，不承诺预览。
"""
from __future__ import annotations

import os
import re
import string
from pathlib import Path
from typing import Iterable

ROOT_NAME = "WXWork"
VERSION = "WeCom"

# 只扫这几个缓存目录：文件、图片、视频、语音
CACHE_DIRS = ("File", "Image", "Video", "Voice", "Audio")

_SKIP_DIRS = {
    "emotion",
    "emotions",
    "emoji",
    "avatar",
    "avatars",
    "thumb",
    "thumbs",
    "thumbtemp",
    "temp",
    "tmp",
    ".tmp",
    "log",
    "logs",
    "crashpad",
}

_DOC_EXT = {
    ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".pdf",
    ".wps", ".et", ".dps",
    ".txt", ".md", ".html", ".htm", ".py", ".csv", ".json", ".log", ".rtf",
    ".zip", ".rar", ".7z", ".tar", ".gz",
}
_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".dat"}
_VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v"}
_AUDIO_EXT = {".silk", ".amr", ".mp3", ".wav", ".m4a", ".aac", ".ogg"}


def _norm(path: str | Path) -> str:
    try:
        return os.path.normcase(os.path.normpath(str(path)))
    except Exception:
        return str(path)


def normalize_root(path: str | Path) -> Path | None:
    """把用户选的任意层级路径归一成 WXWork 根目录。"""
    try:
        p = Path(str(path)).expanduser()
        if not p.exists():
            return None
        p = p.resolve()
    except Exception:
        return None
    if p.name.lower() == ROOT_NAME.lower():
        return p
    # 选中的是某家企业目录或更深
    for parent in list(p.parents)[:4]:
        if parent.name.lower() == ROOT_NAME.lower():
            return parent
    # 选中的是文档目录等上层
    for base in (p, *list(p.parents)[:3]):
        candidate = base / ROOT_NAME
        if candidate.is_dir():
            return candidate
    # 目录被改名过（例如 D:\\企微数据）：只要结构对就当根目录
    if accounts_of(p):
        return p
    return None


def accounts_of(root: Path) -> list[str]:
    """根目录下的企业目录（corpid）。"""
    result: list[str] = []
    try:
        for entry in os.scandir(root):
            if not entry.is_dir(follow_symlinks=False):
                continue
            name = entry.name
            if name.lower() in {"all users", "backup", "temp", "config", "log", "logs"}:
                continue
            try:
                children = {c.name.lower() for c in os.scandir(entry.path) if c.is_dir()}
            except Exception:
                continue
            if {"cache", "data", "config", "global"} & children:
                result.append(name)
    except Exception:
        pass
    return result


def version_of(root: Path) -> str:
    return VERSION


def is_valid_root(root: Path) -> bool:
    return bool(accounts_of(root))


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
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            dirs.append(Path(buf.value))
    except Exception:
        pass
    public = os.environ.get("PUBLIC") or r"C:\Users\Public"
    candidate = Path(public) / "Documents"
    if candidate.is_dir():
        dirs.append(candidate)
    return dirs


def _appdata_dirs() -> list[Path]:
    """企业微信有些版本把缓存放在 APPDATA 下。"""
    dirs: list[Path] = []
    for env in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if not base:
            continue
        for sub in (Path(base) / "Tencent" / ROOT_NAME, Path(base) / ROOT_NAME):
            if sub.is_dir():
                dirs.append(sub)
    return dirs


def _drives() -> list[str]:
    found = []
    for letter in string.ascii_uppercase:
        drive = f"{letter}:\\"
        if os.path.exists(drive):
            found.append(drive)
    return found


def discover(manual: list[str] | None = None) -> list[dict]:
    seen: dict[str, dict] = {}
    manual_keys = {_norm(p) for p in (manual or [])}

    def push(raw_path: str | Path, source: str, note: str = "") -> None:
        root = normalize_root(raw_path)
        if not root:
            return
        key = _norm(root)
        if key in seen:
            if source == "手动添加":
                seen[key]["source"] = source
            return
        accounts = accounts_of(root)
        if not accounts:
            return
        seen[key] = {
            "path": str(root),
            "version": VERSION,
            "accounts": accounts,
            "source": source,
            "manual": key in manual_keys,
            "note": note,
            "platform": "wecom",
        }

    for item in manual or []:
        push(item, "手动添加")

    for docs in _documents_dirs():
        push(docs / ROOT_NAME, "文档目录")

    for base in _appdata_dirs():
        push(base, "企业微信配置")

    for drive in _drives():
        push(Path(drive) / ROOT_NAME, "磁盘扫描")

    roots = list(seen.values())
    roots.sort(key=lambda item: (not item["manual"], item["path"].lower()))
    return roots


def _ym_of(parts: tuple[str, ...]) -> str:
    for part in parts:
        if re.fullmatch(r"\d{4}-\d{2}", part):
            return part
    return ""


def classify(path: Path, parts: tuple[str, ...]) -> str | None:
    """按缓存目录语义 + 扩展名判定类别；返回 None 表示不入库。"""
    ext = path.suffix.lower()
    lowered = [part.lower() for part in parts]
    name = path.name.lower()
    if ext in {".db", ".db-wal", ".db-shm", ".wal", ".shm", ".ini", ".mmkv", ".log"}:
        return None
    if name.endswith("_thumb.jpg") or name.endswith(".thumb"):
        return None
    if "image" in lowered:
        return "图片" if ext in _IMAGE_EXT else None
    if "video" in lowered:
        return "视频" if ext in _VIDEO_EXT else None
    if "voice" in lowered or "audio" in lowered:
        return "语音" if ext in _AUDIO_EXT else None
    if ext in _DOC_EXT:
        return "文档"
    if ext in _IMAGE_EXT:
        return "图片"
    if ext in _VIDEO_EXT:
        return "视频"
    if ext in _AUDIO_EXT:
        return "语音"
    return None


def _meta(path: Path, root: Path, account: str, category: str, parts: tuple[str, ...], size: int, mtime: float) -> dict:
    return {
        "path": str(path),
        "root": str(root),
        "account": account,
        "platform": "wecom",
        "category": category,
        "ext": path.suffix.lower().lstrip("."),
        "name": path.name,
        "size": size,
        "mtime": mtime,
        "ym": _ym_of(parts),
        "conv": "",
        "thumb": "",
        "cover": "",
    }


def _walk(top: Path, base: Path, root: Path, account: str) -> Iterable[dict]:
    stack: list[Path] = [top]
    while stack:
        current = stack.pop()
        try:
            iterator = os.scandir(current)
        except OSError:
            continue
        with iterator as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() not in _SKIP_DIRS:
                            stack.append(Path(entry.path))
                        continue
                except OSError:
                    continue
                path = Path(entry.path)
                try:
                    parts = path.relative_to(base).parts
                except Exception:
                    parts = path.parts
                category = classify(path, parts)
                if not category:
                    continue
                try:
                    stat = entry.stat()
                    size, mtime = stat.st_size, stat.st_mtime
                except OSError:
                    size, mtime = 0, 0
                yield _meta(path, root, account, category, parts, size, mtime)


def iter_files(root: Path, account: str, version: str = VERSION) -> Iterable[dict]:
    """遍历一家企业下值得入库的缓存文件（只读）。"""
    base = root / account
    cache = base / "Cache"
    if not cache.is_dir():
        return
    for folder in CACHE_DIRS:
        target = cache / folder
        if target.is_dir():
            yield from _walk(target, base, root, account)
