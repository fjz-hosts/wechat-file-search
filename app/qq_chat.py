"""QQ 聊天记录（只读）：解密 nt_msg.db 并读取会话/消息。

密钥说明：
- QQ NT 的数据库口令只存在 QQ 进程内存里，首次必须在本机 QQ 登录运行时，
  用 QQBackup/qq-win-db-key 这类工具提取一次（会短暂重启 QQ）。
- 提取后把 16 位密钥填到「设置 → QQ 聊天记录」，ChatSeek 只在本机保存。
- 已有密钥后可以离线看历史；要看 QQ 刚收到的新消息，需要 QQ 正在运行，
  并在本页点「重新读取」重新解密。
- 本模块只读，解密产物写系统临时目录，退出/重新读取时覆盖，不改 QQ 数据库。
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from . import detect, platforms, qq_crypto, qq_proto, settings

_cache_meta: dict[str, dict] = {}


def _current_account() -> tuple[Path, str, str] | None:
    """选一个「有内容」的 QQ 账号（避免空账号顶掉真实账号）。"""
    best: tuple[int, Path, str, str] | None = None
    for root in detect.discover("qq"):
        base_root = Path(root["path"])
        for account in root.get("accounts") or []:
            base = base_root / account
            score = 0
            for sub in ("nt_qq/nt_data", "Image", "FileRecv", "Video", "Audio"):
                folder = base / sub
                if not folder.exists():
                    continue
                score += 2
                try:
                    score += min(4, sum(1 for _ in folder.iterdir()))
                except Exception:
                    pass
            db = base / "nt_qq" / "nt_db" / "nt_msg.db"
            try:
                if db.exists():
                    score += min(8, db.stat().st_size // (5 * 1024 * 1024))
            except Exception:
                pass
            if best is None or score > best[0]:
                best = (score, base_root, account, root.get("version", "QQ NT"))
    if not best:
        return None
    _score, base_root, account, version = best
    return base_root, account, version


def _paths() -> tuple[Path, Path, str] | None:
    found = _current_account()
    if not found:
        return None
    root, account, _version = found
    db_dir = root / account / "nt_qq" / "nt_db"
    db = db_dir / "nt_msg.db"
    if not db.exists():
        return None
    return db, db_dir, account


def db_path() -> Path | None:
    found = _paths()
    return found[0] if found else None


def _key() -> str:
    return str(settings.load().get("qq_key") or "").strip()


def _stamp(path: Path) -> dict:
    try:
        stat = path.stat()
        wal = Path(str(path) + "-wal")
        return {
            "size": stat.st_size,
            "mtime": int(stat.st_mtime),
            "wal": int(wal.stat().st_mtime) if wal.exists() else 0,
            "wal_size": wal.stat().st_size if wal.exists() else 0,
        }
    except Exception:
        return {}


def _ensure_plain(db: Path, key: str, name: str) -> Path:
    """按源文件时间戳缓存解密产物，源文件变了就重新解。"""
    out = qq_crypto.cache_dir() / f"{name}_plain.db"
    meta_path = qq_crypto.cache_dir() / f"{name}_meta.json"
    stamp = _stamp(db)
    cached = _cache_meta.get(name)
    if out.exists() and cached == stamp and cached:
        return out
    if out.exists() and meta_path.exists():
        try:
            if json.loads(meta_path.read_text(encoding="utf-8")) == stamp:
                _cache_meta[name] = stamp
                return out
        except Exception:
            pass
    qq_crypto.decrypt_database(db, key, out)
    try:
        meta_path.write_text(json.dumps(stamp, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    _cache_meta[name] = stamp
    return out


def _name_maps(plain: Path, db_dir: Path, key: str, account: str) -> tuple[dict[int, str], dict[int, str], str]:
    friends: dict[int, str] = {}
    groups: dict[int, str] = {}
    self_name = ""
    try:
        conn = sqlite3.connect(f"file:{plain}?mode=ro", uri=True)
        try:
            for qq, remark, nickname in conn.execute(
                "SELECT [40033], [40090], [40093] FROM recent_contact_v3_table"
            ):
                if not qq:
                    continue
                label = str(remark or nickname or "").strip()
                if label and int(qq) not in friends:
                    friends[int(qq)] = label
        finally:
            conn.close()
    except Exception:
        pass
    try:
        group_db = db_dir / "group_info.db"
        if group_db.exists():
            plain_group = _ensure_plain(group_db, key, "group_info")
            conn = sqlite3.connect(f"file:{plain_group}?mode=ro", uri=True)
            try:
                for gq, gname in conn.execute("SELECT [60001], [60007] FROM group_list"):
                    if gq and gname:
                        groups[int(gq)] = str(gname)
            finally:
                conn.close()
    except Exception:
        pass
    try:
        profile_db = db_dir / "profile_info.db"
        if profile_db.exists():
            plain_profile = _ensure_plain(profile_db, key, "profile_info")
            conn = sqlite3.connect(f"file:{plain_profile}?mode=ro", uri=True)
            try:
                row = conn.execute(
                    "SELECT [20002] FROM profile_info_v6 WHERE [1002] = ?", (int(account),)
                ).fetchone()
                if row and row[0]:
                    self_name = str(row[0])
            finally:
                conn.close()
    except Exception:
        pass
    return friends, groups, self_name


def status() -> dict[str, Any]:
    found = _current_account()
    if not found:
        return {
            "ok": False,
            "platform": "qq",
            "encrypted": False,
            "account": "",
            "account_name": "",
            "message": "没有找到 QQ 账号目录，请先在设置里添加 Tencent Files",
            "hint": "",
        }
    _root, account, version = found
    paths = _paths()
    if not paths:
        return {
            "ok": False,
            "platform": "qq",
            "encrypted": False,
            "account": account,
            "account_name": account,
            "message": f"账号 {account} 下没有找到 nt_msg.db（{version}）",
            "hint": "旧版 QQ 的消息库结构不同，本版本先支持附件检索。",
        }
    db, _db_dir, account = paths
    key = _key()
    if not key:
        return {
            "ok": False,
            "platform": "qq",
            "encrypted": True,
            "account": account,
            "account_name": account,
            "message": "尚未填写 QQ 数据库密钥",
            "hint": "首次使用：到「设置 → QQ 聊天记录」点「自动提取」，软件会关闭并重新打开 QQ 读取密钥；如弹出登录窗口请先登录。也可以手动粘贴外部工具提取的 16 位密钥。密钥只存本机；已有密钥后可离线看历史。",
        }
    if not qq_crypto.verify_key(db, key):
        return {
            "ok": False,
            "platform": "qq",
            "encrypted": True,
            "account": account,
            "account_name": account,
            "message": "QQ 数据库密钥无效，或 QQ 版本与密钥不匹配",
            "hint": "请在 QQ 登录运行时重新提取一次密钥；QQ 升级后旧密钥可能失效。附件检索不受影响。",
        }
    try:
        plain = _ensure_plain(db, key, "nt_msg")
        friends, groups, self_name = _name_maps(plain, _db_dir, key, account)
        count = len(sessions()) or _session_count(plain, account)
        return {
            "ok": True,
            "platform": "qq",
            "encrypted": True,
            "account": account,
            "account_name": self_name or account,
            "message": f"已连接，{count} 个会话",
            "hint": "只读；QQ 运行时才会包含刚收到的新消息，关闭 QQ 可看已解密的历史。",
        }
    except Exception as exc:
        return {
            "ok": False,
            "platform": "qq",
            "encrypted": True,
            "account": account,
            "account_name": account,
            "message": f"聊天库解密失败：{exc}",
            "hint": "请确认密钥正确、QQ 未被其他程序占用；附件检索不受影响。",
        }


def _rows(plain: Path, sql: str, args: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(f"file:{plain}?mode=ro", uri=True)
    try:
        return list(conn.execute(sql, args))
    finally:
        conn.close()


def _session_count(plain: Path, account: str) -> int:
    try:
        c2c = _rows(
            plain,
            "SELECT COUNT(DISTINCT CASE WHEN [40030] = ? THEN [40033] ELSE [40030] END) "
            "FROM c2c_msg_table WHERE [40030] IS NOT NULL AND [40033] IS NOT NULL",
            (int(account),),
        )[0][0]
        grp = _rows(plain, "SELECT COUNT(DISTINCT [40027]) FROM group_msg_table")[0][0]
        return int(c2c or 0) + int(grp or 0)
    except Exception:
        return 0


def _preview(kind: str, text: str) -> str:
    text = (text or "").replace("\n", " ").strip()
    return text[:120]


def sessions() -> list[dict[str, Any]]:
    paths = _paths()
    key = _key()
    if not paths or not key:
        return []
    db, db_dir, account = paths
    if not qq_crypto.verify_key(db, key):
        return []
    try:
        plain = _ensure_plain(db, key, "nt_msg")
        friends, groups, self_name = _name_maps(plain, db_dir, key, account)
    except Exception:
        return []

    found: dict[str, dict] = {}
    try:
        rows = _rows(
            plain,
            "SELECT [40030], [40033], [40050], [40093], [40800] FROM c2c_msg_table "
            "WHERE [40800] IS NOT NULL ORDER BY [40050] DESC LIMIT 20000",
        )
        for peer, sender, ts, sname, body in rows:
            other = int(peer) if peer and int(peer) != int(account) else int(sender or 0)
            if not other or other == int(account):
                continue
            key_name = f"c2c:{other}"
            if key_name in found:
                continue
            kind, text = qq_proto.decode_message(body)
            found[key_name] = {
                "username": key_name,
                "name": friends.get(other) or (str(sname).strip() if sname else "") or str(other),
                "is_group": False,
                "last_time": int(ts or 0),
                "summary": _preview(kind, text),
            }
    except Exception:
        pass
    try:
        rows = _rows(
            plain,
            "SELECT [40027], [40050], [40093], [40800] FROM group_msg_table "
            "WHERE [40800] IS NOT NULL ORDER BY [40050] DESC LIMIT 20000",
        )
        for gq, ts, sname, body in rows:
            if not gq:
                continue
            key_name = f"group:{int(gq)}"
            if key_name in found:
                continue
            kind, text = qq_proto.decode_message(body)
            found[key_name] = {
                "username": key_name,
                "name": groups.get(int(gq)) or f"群 {int(gq)}",
                "is_group": True,
                "last_time": int(ts or 0),
                "summary": _preview(kind, text),
            }
    except Exception:
        pass
    return sorted(found.values(), key=lambda x: x["last_time"], reverse=True)


def messages(session: str, limit: int = 300) -> list[dict[str, Any]]:
    paths = _paths()
    key = _key()
    if not paths or not key or not session:
        return []
    db, db_dir, account = paths
    if not qq_crypto.verify_key(db, key):
        return []
    try:
        plain = _ensure_plain(db, key, "nt_msg")
        friends, groups, self_name = _name_maps(plain, db_dir, key, account)
    except Exception:
        return []
    limit = max(1, min(int(limit), 1000))
    prefix, _, raw_id = session.partition(":")
    try:
        if prefix == "group":
            rows = _rows(
                plain,
                "SELECT [40001], [40033], [40093], [40050], [40800] FROM group_msg_table "
                "WHERE [40027] = ? ORDER BY [40050] DESC LIMIT ?",
                (int(raw_id), limit),
            )
        else:
            qq = int(raw_id)
            rows = _rows(
                plain,
                "SELECT [40001], [40033], [40093], [40050], [40800] FROM c2c_msg_table "
                "WHERE ([40030] = ? OR [40033] = ?) ORDER BY [40050] DESC LIMIT ?",
                (qq, qq, limit),
            )
    except Exception:
        return []
    rows.reverse()
    out: list[dict[str, Any]] = []
    for _mid, sender, sname, ts, body in rows:
        kind, text = qq_proto.decode_message(body)
        sender_qq = int(sender or 0)
        if sender_qq == int(account):
            sender_name = "我"
        else:
            sender_name = friends.get(sender_qq) or (str(sname).strip() if sname else "") or str(sender_qq or "")
        out.append(
            {
                "sender_username": str(sender_qq or ""),
                "sender_name": sender_name,
                "create_time": int(ts or 0),
                "type": qq_proto.KIND_LABEL.get(kind, "消息"),
                "preview": _preview(kind, text),
            }
        )
    return out


def label() -> str:
    return platforms.label("qq")
