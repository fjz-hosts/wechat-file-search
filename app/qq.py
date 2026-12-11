"""QQ 本机数据目录探测与附件枚举（QQ NT / 旧版 QQ）。

只读：不打开、不修改、不移动任何 QQ 文件。

QQ NT 典型结构（9.9+）：
    Tencent Files\\<QQ号>\\nt_qq\\nt_data\\Pic\\2026-11\\Ori\\*.jpg
    Tencent Files\\<QQ号>\\nt_qq\\nt_data\\Ptt\\2026-11\\Ori\\*.amr
    Tencent Files\\<QQ号>\\nt_qq\\nt_data\\Video\\2026-11\\*.mp4
    Tencent Files\\<QQ号>\\nt_qq\\nt_data\\File\\...          （收到的文档）
    Tencent Files\\<QQ号>\\FileRecv\\...                       （旧版/手机文件）

旧版 QQ 典型结构：
    Tencent Files\\<QQ号>\\Image\\C2C\\*.jpg
    Tencent Files\\<QQ号>\\Image\\Group2\\*.jpg
    Tencent Files\\<QQ号>\\FileRecv\\...
    Tencent Files\\<QQ号>\\Audio\\...
"""
from __future__ import annotations

import os
import re
import string
from pathlib import Path
from typing import Iterable

ROOT_NAME = "Tencent Files"

_SKIP_DIRS = {
    "avatar",
    "qzone",
    "wmpf",
    "emoji",
    "log",
    "log-cache",
    "mmkv",
    "msf",
    "onlinestatus",
    "unitedconfig",
    "ams",
    "flashfransfer",
    "privilegeicon",
    "nt_temp",
    "nt_db",
    "thumbtemp",
    "oritemp",
    "appwebcache",
    "cloudres",
    "ads",
    "expressionrecommend",
    "groupcollection",
    "mycollection",
    "offlinepackage",
    "qq",
    "qqguild",
    "recommendface",
    "selcreategrouphead",
    "vasscupdate",
    "thumb",  # 只作为视频封面来源，不单独入库
    ".thumb",
    ".tmp",
    "file_assistant",
}

_DOC_EXT = {
    ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".pdf",
    ".wps", ".et", ".dps",
    ".txt", ".md", ".html", ".htm", ".py", ".csv", ".json", ".log", ".rtf",
    ".zip", ".rar", ".7z", ".tar", ".gz",
}
_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic"}
_VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v"}
_AUDIO_EXT = {".amr", ".silk", ".mp3", ".wav", ".m4a", ".aac", ".ogg"}


def _norm(path: str | Path) -> str:
    try:
        return os.path.normcase(os.path.normpath(str(path)))
    except Exception:
        return str(path)


def normalize_root(path: str | Path) -> Path | None:
    """把用户选的任意层级路径归一成 Tencent Files 根目录。"""
    try:
        p = Path(str(path)).expanduser()
        if not p.exists():
            return None
        p = p.resolve()
    except Exception:
        return None
    if p.name.lower() == ROOT_NAME.lower():
        return p
    # 选中的是账号目录（数字）或 nt_qq
    if p.name.lower() == "nt_qq":
        parent = p.parent
        return parent.parent if parent.parent.name.lower() == ROOT_NAME.lower() else None
    if p.name.isdigit() and (p / "nt_qq").is_dir():
        return p.parent
    # 选中的是文档目录等上层
    for base in (p, *list(p.parents)[:4]):
        for name in (ROOT_NAME, "Tencent Files"):
            candidate = base / name
            if candidate.is_dir():
                return candidate
    # 选中的是更深层，往上找
    for parent in list(p.parents)[:5]:
        if parent.name.lower() == ROOT_NAME.lower():
            return parent
    return None


def accounts_of(root: Path) -> list[str]:
    result: list[str] = []
    try:
        for entry in os.scandir(root):
            if not entry.is_dir(follow_symlinks=False):
                continue
            name = entry.name
            if not name.isdigit():
                continue
            try:
                children = {c.name.lower() for c in os.scandir(entry.path) if c.is_dir()}
                files = {c.name.lower() for c in os.scandir(entry.path) if c.is_file()}
            except Exception:
                continue
            if {"nt_qq", "filerecv", "image", "audio", "video"} & children or "msg3.0.db" in files:
                result.append(name)
    except Exception:
        pass
    return result


def version_of(account_dir: Path) -> str:
    return "QQ NT" if (account_dir / "nt_qq").is_dir() else "QQ 旧版"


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
    # 公共文档目录（部分机器把 QQ 数据放在这里）
    public = os.environ.get("PUBLIC") or r"C:\Users\Public"
    candidate = Path(public) / "Documents"
    if candidate.is_dir():
        dirs.append(candidate)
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
            "version": version_of(root / accounts[0]),
            "accounts": accounts,
            "source": source,
            "manual": key in manual_keys,
            "note": note,
            "platform": "qq",
        }

    for item in manual or []:
        push(item, "手动添加")

    for docs in _documents_dirs():
        push(docs / ROOT_NAME, "文档目录")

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


def _category(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in _IMAGE_EXT:
        return "图片"
    if ext in _VIDEO_EXT:
        return "视频"
    if ext in _AUDIO_EXT:
        return "语音"
    if ext in _DOC_EXT:
        return "文档"
    return None


def _cover_for_video(path: Path) -> str:
    """QQ 视频封面通常在 <YYYY-MM>\\Thumb\\<哈希>_0.png（与 Ori 同级）。"""
    for parent in (path.parent, path.parent.parent):
        thumb_dir = parent / "Thumb"
        for name in (f"{path.stem}_0.png", f"{path.stem}_0.jpg", f"{path.stem}.png", f"{path.stem}.jpg"):
            candidate = thumb_dir / name
            if candidate.is_file():
                return str(candidate)
    return ""


def _meta(path: Path, root: Path, account: str, category: str, rel_parts: tuple[str, ...]) -> dict:
    try:
        stat = path.stat()
        size = stat.st_size
        mtime = stat.st_mtime
    except Exception:
        size = 0
        mtime = 0
    meta = {
        "path": str(path),
        "root": str(root),
        "account": account,
        "platform": "qq",
        "category": category,
        "ext": path.suffix.lower().lstrip("."),
        "name": path.name,
        "size": size,
        "mtime": mtime,
        "ym": _ym_of(rel_parts),
        "thumb": "",
        "cover": "",
    }
    if category == "视频":
        meta["cover"] = _cover_for_video(path)
    return meta


def _walk_tree(base: Path, root: Path, account: str) -> Iterable[dict]:
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS]
        current = Path(dirpath)
        try:
            rel_parts = current.relative_to(root / account).parts
        except Exception:
            rel_parts = current.parts
        for filename in filenames:
            if filename.startswith("."):
                continue
            if filename.lower() in {"resume.dat", "migration_switch"}:
                continue
            path = current / filename
            category = _category(path)
            if not category:
                continue
            yield _meta(path, root, account, category, rel_parts)


def iter_files(root: Path, account: str, version: str) -> Iterable[dict]:
    """遍历一个 QQ 账号下值得入库的文件。"""
    base = root / account
    nt_data = base / "nt_qq" / "nt_data"

    if nt_data.is_dir():
        # QQ NT：图片 / 语音 / 视频 / 文件
        for folder in ("Pic", "Ptt", "Video", "File", "dataline"):
            target = nt_data / folder
            if target.is_dir():
                yield from _walk_tree(target, root, account)

    # 旧版目录与手机接收文件（两种版本都可能有）
    for folder in ("Image", "FileRecv", "Video", "Audio"):
        target = base / folder
        if target.is_dir():
            yield from _walk_tree(target, root, account)
