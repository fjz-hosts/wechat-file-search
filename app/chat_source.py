"""聊天记录数据源：统一封装第三方组件（wechatauto）的只读读取。

设计原则：
1. 只读，不修改微信任何数据；
2. 组件缺失或版本不匹配时不影响附件检索主流程；
3. 自动定位当前登录账号，密钥由组件从运行中的微信进程获取。
"""
from __future__ import annotations

import html
import re
import threading
from pathlib import Path
from typing import Any

_lock = threading.Lock()
_db = None
_names: dict[str, str] = {}
_self: dict[str, Any] = {}
_status: dict[str, Any] = {"ok": False, "account": "", "account_name": "", "message": "未初始化"}

DEFAULT_ROOT = Path(r"D:\Program Files\xwechat_files")


def _account_dirs(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    dirs = sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith("wxid_"))
    if not dirs and root.name.startswith("wxid_"):
        return [root]
    return dirs


def _bases(root: str | Path | None = None) -> list[Path]:
    """按「调用方指定 → 自动探测 → 手动添加 → 默认路径」收集候选数据根目录。"""
    if root:
        return [Path(root)]
    bases: list[Path] = []
    try:
        from . import detect

        for item in detect.discover():
            path = item.get("path")
            if path:
                bases.append(Path(path))
    except Exception:
        pass
    try:
        from . import settings

        for path in settings.manual_dirs():
            bases.append(Path(path))
    except Exception:
        pass
    if DEFAULT_ROOT.is_dir():
        bases.append(DEFAULT_ROOT)
    seen: set[str] = set()
    result: list[Path] = []
    for base in bases:
        key = str(base).lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(base)
    return result


def _refresh_names(conn) -> dict[str, str]:
    """读取一次昵称/备注映射，后续复用，避免每个会话都查库。"""
    global _names, _self
    if _names:
        return _names
    try:
        _names = conn.nickname_map() or {}
    except Exception:
        _names = {}
    try:
        _self = conn.get_self_info() or {}
    except Exception:
        _self = {}
    return _names


def _label(username: str, names: dict[str, str]) -> str:
    if not username:
        return "未知会话"
    if username == "brandsessionholder":
        return "公众号"
    return names.get(username) or username


def _preview(row: dict[str, Any]) -> str:
    kind = str(row.get("type") or "")
    content = str(row.get("content") or "")
    if not kind or kind == "文本":
        return content
    if kind in {"图片", "视频", "语音", "表情", "动画表情", "位置", "名片"}:
        return f"[{kind}]"
    match = re.search(r"<title>(.*?)</title>", content, re.S | re.I)
    title = html.unescape(match.group(1)).strip() if match else ""
    if kind == "文件":
        return f"[文件] {title}".strip()
    if kind in {"链接", "分享链接", "视频号", "小程序", "公众号", "引用消息", "合并转发"}:
        return f"[{kind}] {title}".strip()
    if kind == "系统消息":
        return content or "[系统消息]"
    return f"[{kind}]"


def available() -> bool:
    try:
        import wechatauto.db  # noqa: F401
    except Exception:
        return False
    return True


def status() -> dict[str, Any]:
    return dict(_status)


def database():
    """返回已连接的 WeChatDB（图片密钥派生/解密也需要它）；未连接返回 None。"""
    return _db


def connect(root: str | Path | None = None) -> dict[str, Any]:
    """连接当前账号的聊天库；成功后复用连接。"""
    global _db
    with _lock:
        if _db is not None and _status.get("ok"):
            return dict(_status)
        if not available():
            _status.update(ok=False, message="未安装聊天记录解析组件")
            return dict(_status)
        from wechatauto.db import WeChatDB

        bases = _bases(root)
        last_err = "未找到微信账号目录"
        for base in bases:
            accounts = _account_dirs(base)
            if not accounts:
                continue
            for acc in accounts:
                try:
                    _db = WeChatDB(db_dir=str(base), account=acc.name)
                    sessions = _db.get_sessions() or []
                    _names.clear()
                    _refresh_names(_db)
                    self_name = str(_self.get("nick_name") or _self.get("remark") or "")
                    _status.update(
                        ok=True,
                        account=acc.name,
                        account_name=self_name,
                        message=f"已连接，{len(sessions)} 个会话",
                    )
                    return dict(_status)
                except Exception as exc:  # 换下一个账号继续尝试
                    last_err = f"{acc.name}: {exc}"
                    _db = None
        _status.update(ok=False, message=f"{last_err}（已检查 {len(bases)} 个数据目录）")
        return dict(_status)


def reopen(root: str | Path | None = None) -> dict[str, Any]:
    global _db
    with _lock:
        _db = None
        _names.clear()
        _self.clear()
        _status.update(ok=False, message="正在重新连接")
    return connect(root)


def sessions() -> list[dict[str, Any]]:
    conn = _db
    if conn is None:
        return []
    try:
        rows = conn.get_sessions() or []
        names = _refresh_names(conn)
        for row in rows:
            username = str(row.get("username") or "")
            row["name"] = _label(username, names)
            row["is_group"] = "@chatroom" in username
        return rows
    except Exception:
        return []


def messages(session: str, limit: int = 300) -> list[dict[str, Any]]:
    conn = _db
    if conn is None or not session:
        return []
    try:
        try:
            rows = conn.get_messages(session, limit=limit)
        except TypeError:
            rows = conn.get_messages(session)
        rows = list(rows or [])
        names = _refresh_names(conn)
        for row in rows:
            sender = str(row.get("sender_username") or "")
            row["sender_name"] = _label(sender, names)
            row["preview"] = _preview(row)
        # 组件按时间倒序返回，聊天界面需要从旧到新
        rows.reverse()
        return rows
    except Exception:
        return []
