"""微信 4.x 本地数据库：从进程内存取 SQLCipher 密钥，只读解密到临时目录，再抽取消息。

不修改微信原始数据；密钥只在内存中使用，可缓存到本机设置。
"""
from __future__ import annotations

import ctypes
import hashlib
import re
import subprocess
from pathlib import Path

try:
    from Crypto.Cipher import AES
except Exception:  # pragma: no cover
    AES = None

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
READABLE = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}
MEM_PRIVATE = 0x20000
PAGE_SIZE = 4096
KEY_PATTERN = re.compile(rb"x'([0-9a-fA-F]{64})([0-9a-fA-F]{32})'")
HEX64 = re.compile(rb"[0-9a-fA-F]{64}")


class _MBI(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", ctypes.c_ulong),
        ("RegionSize", ctypes.c_size_t),
        ("State", ctypes.c_ulong),
        ("Protect", ctypes.c_ulong),
        ("Type", ctypes.c_ulong),
    ]


def _pids(names=("Weixin.exe", "WeChat.exe")) -> list[int]:
    result = []
    for name in names:
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout or ""
        except Exception:
            continue
        for line in out.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() == name.lower():
                try:
                    result.append(int(parts[1]))
                except ValueError:
                    pass
    return result


def _iter_memory(pid: int, chunk: int = 4 * 1024 * 1024):
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        return
    mbi = _MBI()
    address = 0
    try:
        while address < 0x7FFFFFFFFFFF:
            if not k32.VirtualQueryEx(handle, ctypes.c_void_p(address), ctypes.byref(mbi), ctypes.sizeof(mbi)):
                break
            base, size = mbi.BaseAddress or 0, int(mbi.RegionSize or 0)
            ok = (
                mbi.State == MEM_COMMIT
                and mbi.Type == MEM_PRIVATE
                and not (mbi.Protect & PAGE_GUARD)
                and not (mbi.Protect & PAGE_NOACCESS)
                and (mbi.Protect & 0xFF) in READABLE
            )
            if ok and 0 < size <= 512 * 1024 * 1024:
                off = 0
                while off < size:
                    n = min(chunk, size - off)
                    buf = ctypes.create_string_buffer(n)
                    read = ctypes.c_size_t(0)
                    if k32.ReadProcessMemory(handle, ctypes.c_void_p(base + off), buf, n, ctypes.byref(read)) and read.value:
                        yield buf.raw[: read.value]
                    off += n
            address = base + size
    finally:
        k32.CloseHandle(handle)


def _derive(raw_key: bytes, salt: bytes) -> tuple[bytes, bytes]:
    key = hashlib.pbkdf2_hmac("sha512", raw_key, salt, 256000, 32)
    mac = hashlib.pbkdf2_hmac("sha512", key, salt, 2, 32)
    return key, mac


def page1_ok(db_path: Path, raw_key_hex: str) -> bool:
    try:
        with db_path.open("rb") as fh:
            page = fh.read(PAGE_SIZE)
    except Exception:
        return False
    if len(page) < PAGE_SIZE or not raw_key_hex:
        return False
    salt = page[:16]
    key, _mac = _derive(bytes.fromhex(raw_key_hex[:64]), salt)
    iv = page[-48:-32]
    try:
        plain = AES.new(key, AES.MODE_CBC, iv).decrypt(page[16:-48])
    except Exception:
        return False
    return plain.startswith(b"SQLite format 3\x00")


def find_keys(db_paths: list[Path]) -> dict[str, str]:
    """扫描微信进程内存里的 x'<64hex key><32hex salt>' 配置，按数据库逐个校验。"""
    if AES is None:
        return {}
    found: dict[str, str] = {}
    candidates: set[tuple[str, str]] = set()
    loose: set[str] = set()
    cipher = b"com.Tencent.WCDB.Config.Cipher"
    for pid in _pids():
        for blob in _iter_memory(pid):
            for match in KEY_PATTERN.finditer(blob):
                candidates.add((match.group(1).decode(), match.group(2).decode()))
            # 只在 Cipher 配置对象附近找裸密钥，避免海量误报拖慢校验
            for hit in re.finditer(re.escape(cipher), blob):
                window = blob[max(0, hit.start() - 4096) : hit.start() + 4096]
                for match in HEX64.finditer(window):
                    loose.add(match.group().decode())
    for db in db_paths:
        try:
            with db.open("rb") as fh:
                salt = fh.read(16).hex()
        except Exception:
            continue
        for key_hex, salt_hex in candidates:
            if salt_hex.lower() == salt and page1_ok(db, key_hex):
                found[str(db)] = key_hex
                break
        if str(db) in found:
            continue
        # 有些版本内存里只有裸的 64 位十六进制密钥
        for key_hex in loose:
            if page1_ok(db, key_hex):
                found[str(db)] = key_hex
                break
    return found


def decrypt_db(db_path: Path, key_hex: str, out_path: Path) -> bool:
    if AES is None:
        return False
    raw = bytes.fromhex(key_hex[:64])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with db_path.open("rb") as src, out_path.open("wb") as dst:
            first = True
            while True:
                page = src.read(PAGE_SIZE)
                if not page:
                    break
                if len(page) < PAGE_SIZE:
                    dst.write(page)
                    break
                salt = page[:16]
                key, _mac = _derive(raw, salt)
                iv = page[-48:-32]
                body = page[16:-48] if first else page[:-48]
                plain = AES.new(key, AES.MODE_CBC, iv).decrypt(body)
                dst.write((salt if first else b"") + plain)
                first = False
        return True
    except Exception:
        return False


TEXT_COLUMNS = ("messagecontent", "content", "msgcontent", "strcontent", "text", "msg")


def dump_messages(plain_db: Path, limit: int = 200000) -> list[dict]:
    """从解密后的库里找消息表，尽量按列名猜出 会话/时间/内容。"""
    import sqlite3

    rows_out: list[dict] = []
    conn = sqlite3.connect(str(plain_db))
    conn.row_factory = sqlite3.Row
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            if not table.lower().startswith("msg"):
                continue
            cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
            text_col = next((c for c in cols if c.lower() in TEXT_COLUMNS), None)
            if not text_col:
                continue
            time_col = next((c for c in cols if c.lower() in ("createtime", "create_time", "timestamp", "time")), None)
            talker_col = next((c for c in cols if c.lower() in ("talkerid", "talker", "sessionid", "username", "strtalker")), None)
            sql = f'SELECT rowid AS rid, "{text_col}" AS body' + (f', "{time_col}" AS ts' if time_col else "") + (f', "{talker_col}" AS talker' if talker_col else "") + f' FROM "{table}" LIMIT {limit}'
            try:
                for row in conn.execute(sql):
                    body = row["body"]
                    if isinstance(body, bytes):
                        body = body.decode("utf-8", "ignore")
                    body = (body or "").strip()
                    if not body:
                        continue
                    rows_out.append(
                        {
                            "table": table,
                            "talker": str(row["talker"] or "") if talker_col else "",
                            "ts": float(row["ts"] or 0) if time_col else 0.0,
                            "body": body[:4000],
                        }
                    )
            except Exception:
                continue
    finally:
        conn.close()
    return rows_out
