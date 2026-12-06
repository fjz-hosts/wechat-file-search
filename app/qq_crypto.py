"""QQ NT 数据库（SQLCipher）只读解密。

实现依据公开的 NTQQ 格式研究，并用本机 QQ 9.9.29 的 nt_msg.db 做过逐页校验：
  file = [1024 字节 NTQQ 头][salt 16B][page 1][page 2]...
  page1 = [16B salt][密文 4032B][16B IV][32B tag]
  pageN = [密文 4048B][16B IV][32B tag]
  key   = PBKDF2-HMAC-SHA512(passphrase, salt, 4000, 32)
  data  = AES-256-CBC，IV 在每页尾部

只解密到临时文件，绝不写回 QQ 的数据库；WAL 只读取已提交的帧。
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

try:
    from Crypto.Cipher import AES
except Exception:  # pragma: no cover
    AES = None

NTQQ_HEADER_SIZE = 1024
DEFAULT_PAGE_SIZE = 4096
TAIL_SIZE = 48
KDF_ITER = 4000
SQLITE_MAGIC = b"SQLite format 3\x00"


class QQDecryptError(Exception):
    pass


def _read_at(path: Path, offset: int, length: int) -> bytes:
    with path.open("rb") as fh:
        fh.seek(offset)
        return fh.read(length)


def parse_header(path: str | Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise QQDecryptError("数据库不存在")
    buf = _read_at(path, 0, NTQQ_HEADER_SIZE)
    if len(buf) < NTQQ_HEADER_SIZE:
        raise QQDecryptError("文件太小，不是 NTQQ 数据库")
    if buf[:15] != b"SQLite header 3":
        raise QQDecryptError("不是 NTQQ 数据库（头部标识不匹配）")
    page_size = int.from_bytes(buf[18:20], "big")
    if page_size < 512 or page_size & (page_size - 1):
        page_size = DEFAULT_PAGE_SIZE
    return {"page_size": page_size, "format_version": "unknown"}


def read_salt(path: str | Path) -> bytes:
    salt = _read_at(Path(path), NTQQ_HEADER_SIZE, 16)
    if len(salt) != 16:
        raise QQDecryptError("缺少 salt")
    return salt


def derive_key(passphrase: str, salt: bytes) -> bytes:
    import hashlib

    return hashlib.pbkdf2_hmac("sha512", passphrase.encode("utf-8"), salt, KDF_ITER, 32)


def _decrypt_page(encrypted: bytes, key: bytes, pgno: int, page_size: int = DEFAULT_PAGE_SIZE) -> bytes:
    if len(encrypted) != page_size:
        raise QQDecryptError(f"页 {pgno} 长度异常")
    ct_start = 16 if pgno == 1 else 0
    ct_end = page_size - TAIL_SIZE
    iv = encrypted[ct_end:ct_end + 16]
    cipher = AES.new(key, AES.MODE_CBC, iv)
    plain = cipher.decrypt(encrypted[ct_start:ct_end])
    page = bytearray(page_size)
    page[ct_start:ct_end] = plain
    if pgno == 1:
        page[:16] = SQLITE_MAGIC
    return bytes(page)


def verify_key(path: str | Path, passphrase: str) -> bool:
    if AES is None or not passphrase:
        return False
    try:
        path = Path(path)
        header = parse_header(path)
        page_size = header["page_size"]
        key = derive_key(passphrase, read_salt(path))
        encrypted = _read_at(path, NTQQ_HEADER_SIZE, page_size)
        page = _decrypt_page(encrypted, key, 1, page_size)
        if int.from_bytes(page[16:18], "big") != page_size:
            return False
        page_type = page[100]
        freeblock = int.from_bytes(page[101:103], "big")
        cells = int.from_bytes(page[103:105], "big")
        if page_type not in (2, 5, 10, 13):
            return False
        if freeblock and not (100 <= freeblock < page_size):
            return False
        return cells <= page_size // 4
    except Exception:
        return False


def _wal_checksum(data: bytes, s0: int, s1: int, big: bool) -> tuple[int, int]:
    order = "big" if big else "little"
    for i in range(0, len(data) - 7, 8):
        a = int.from_bytes(data[i:i + 4], order)
        b = int.from_bytes(data[i + 4:i + 8], order)
        s0 = (s0 + a + s1) & 0xFFFFFFFF
        s1 = (s1 + b + s0) & 0xFFFFFFFF
    return s0, s1


def _read_wal(path: Path, page_size: int) -> tuple[dict[int, bytes], int | None]:
    wal = Path(str(path) + "-wal")
    if not wal.exists():
        return {}, None
    raw = wal.read_bytes()
    frame_size = 24 + page_size
    if len(raw) < 32 + frame_size:
        return {}, None
    if int.from_bytes(raw[8:12], "big") != page_size:
        return {}, None
    big = bool(int.from_bytes(raw[0:4], "big") & 1)
    salt1 = int.from_bytes(raw[16:20], "big")
    salt2 = int.from_bytes(raw[20:24], "big")
    s0, s1 = _wal_checksum(raw[:24], 0, 0, big)
    frames: list[tuple[int, int, bytes]] = []
    count = (len(raw) - 32) // frame_size
    for i in range(count):
        off = 32 + i * frame_size
        head = raw[off:off + 24]
        if int.from_bytes(head[8:12], "big") != salt1 or int.from_bytes(head[12:16], "big") != salt2:
            break
        s0, s1 = _wal_checksum(head[:8], s0, s1, big)
        s0, s1 = _wal_checksum(raw[off + 24:off + 24 + page_size], s0, s1, big)
        if s0 != int.from_bytes(head[16:20], "big") or s1 != int.from_bytes(head[20:24], "big"):
            break
        frames.append(
            (
                int.from_bytes(head[0:4], "big"),
                int.from_bytes(head[4:8], "big"),
                raw[off + 24:off + 24 + page_size],
            )
        )
    last_commit = -1
    for i, (_pgno, db_size, _page) in enumerate(frames):
        if db_size:
            last_commit = i
    if last_commit < 0:
        return {}, None
    committed = frames[:last_commit + 1]
    return {pgno: page for pgno, _size, page in committed}, committed[-1][1]


def page_count(path: str | Path, page_size: int = DEFAULT_PAGE_SIZE) -> int:
    size = Path(path).stat().st_size
    if size < NTQQ_HEADER_SIZE + page_size:
        return 0
    return (size - NTQQ_HEADER_SIZE) // page_size


def decrypt_database(path: str | Path, passphrase: str, out_path: str | Path, wal: bool = True) -> dict:
    """把 NTQQ 数据库解密成普通 SQLite 文件，返回页数/耗时等。"""
    if AES is None:
        raise QQDecryptError("缺少 AES 组件（pycryptodome）")
    path = Path(path)
    out_path = Path(out_path)
    header = parse_header(path)
    page_size = header["page_size"]
    total = page_count(path, page_size)
    if total <= 0:
        raise QQDecryptError("数据库没有可解密的数据页")
    key = derive_key(passphrase, read_salt(path))
    wal_pages, wal_size = _read_wal(path, page_size) if wal else ({}, None)
    effective_total = max(wal_size or 0, total)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    started = __import__("time").time()
    padded = 0
    with path.open("rb") as src, tmp.open("wb") as dst:
        for offset in range(0, effective_total, 128):
            batch = min(128, effective_total - offset)
            for i in range(batch):
                pgno = offset + i + 1
                encrypted = wal_pages.get(pgno)
                if encrypted is None and pgno <= total:
                    src.seek(NTQQ_HEADER_SIZE + (pgno - 1) * page_size)
                    encrypted = src.read(page_size)
                if encrypted is None or len(encrypted) != page_size:
                    dst.write(b"\x00" * page_size)
                    padded += 1
                    continue
                dst.write(_decrypt_page(encrypted, key, pgno, page_size))
    os.replace(tmp, out_path)
    return {
        "pages": effective_total,
        "wal_pages": len(wal_pages),
        "bytes": effective_total * page_size,
        "duration_ms": int((__import__("time").time() - started) * 1000),
        "padded": padded,
        "page_size": page_size,
    }


def quick_check(path: str | Path) -> str:
    import sqlite3

    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return str(conn.execute("PRAGMA quick_check").fetchone()[0])
    finally:
        conn.close()


def cache_dir() -> Path:
    base = Path(tempfile.gettempdir()) / "ChatSeekQQ"
    base.mkdir(parents=True, exist_ok=True)
    return base


def clear_cache() -> None:
    shutil.rmtree(cache_dir(), ignore_errors=True)
