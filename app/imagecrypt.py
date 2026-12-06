"""微信 4.x 图片解密：V2（AES-128-ECB 前缀 + 明文中段 + 单字节 XOR 尾部）。

V2 结构：
    [6B 签名 07 08 56 32 08 07][4B AES 段长度 LE][4B XOR 段长度 LE][1B 填充]
    [AES-ECB 密文][明文][XOR 密文]

AES 密钥是 16 字节 ASCII（来自 32 位十六进制串），只在微信查看图片时驻留内存；
这里通过 ReadProcessMemory 扫描候选密钥，并用“解密首块后是否为 JPEG/PNG 魔数”校验。
XOR 密钥是账号级单字节，可由尾部 JPEG 结束符 FF D9 反推。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import re
import struct
from pathlib import Path

try:
    from Crypto.Cipher import AES
except Exception:  # pragma: no cover
    AES = None

SIG_V2 = bytes.fromhex("070856320807")
SIG_V1 = bytes.fromhex("070856310807")
V1_KEY = b"cfcd208495d565ef"
MAGICS = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF")
HEX16 = re.compile(rb"[0-9a-fA-F]{16}")

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
READABLE = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}  # RO / RW / WC / EXECUTE_*


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
    ]


def is_v2(data: bytes) -> bool:
    return data[:6] == SIG_V2


def parse_v2(data: bytes) -> tuple[int, int]:
    aes_size, xor_size = struct.unpack("<II", data[6:14])
    return aes_size, xor_size


def xor_key_from_tail(data: bytes) -> int:
    aes_size, xor_size = parse_v2(data)
    if xor_size <= 0:
        return 0
    tail = data[-1]
    return tail ^ 0xD9


def _aes_ok(key: bytes, block: bytes) -> bool:
    if AES is None or len(key) != 16:
        return False
    try:
        return AES.new(key, AES.MODE_ECB).decrypt(block[:16]).startswith(MAGICS)
    except Exception:
        return False


def _candidate_keys(blob: bytes) -> set[bytes]:
    found = set()
    for match in HEX16.finditer(blob):
        token = match.group()
        found.add(token)
        found.add(token.lower())
    # UTF-16LE 里的十六进制串（微信内部常用宽字符）
    for match in re.finditer(rb"(?:[0-9a-fA-F]\x00){16}", blob):
        raw = match.group().decode("utf-16le", "ignore").encode("ascii", "ignore")
        if len(raw) == 16:
            found.add(raw)
            found.add(raw.lower())
    return found


def scan_process_memory(pid: int, sample: bytes, max_bytes: int = 2 * 1024 ** 3, private_only: bool = False) -> bytes | None:
    """在指定进程里找能解开 sample 首块的 16 字节 ASCII 密钥。"""
    if AES is None:
        return None
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        return None
    tested: set[bytes] = set()
    address = 0
    total = 0
    try:
        mbi = MEMORY_BASIC_INFORMATION()
        while address < 0x7FFFFFFFFFFF and total < max_bytes:
            if not kernel32.VirtualQueryEx(handle, ctypes.c_void_p(address), ctypes.byref(mbi), ctypes.sizeof(mbi)):
                break
            base = mbi.BaseAddress or 0
            size = int(mbi.RegionSize or 0)
            readable = (
                mbi.State == MEM_COMMIT
                and not (mbi.Protect & PAGE_GUARD)
                and not (mbi.Protect & PAGE_NOACCESS)
                and (mbi.Protect & 0xFF) in READABLE
                and (not private_only or mbi.Type == 0x20000)
            )
            if readable and 0 < size <= 512 * 1024 * 1024:
                offset = 0
                while offset < size:
                    chunk_size = min(4 * 1024 * 1024, size - offset)
                    buf = ctypes.create_string_buffer(chunk_size)
                    read = ctypes.c_size_t(0)
                    ok = kernel32.ReadProcessMemory(
                        handle, ctypes.c_void_p(base + offset), buf, chunk_size, ctypes.byref(read)
                    )
                    if ok and read.value:
                        blob = buf.raw[: read.value]
                        total += len(blob)
                        for key in _candidate_keys(blob):
                            if key in tested:
                                continue
                            tested.add(key)
                            if _aes_ok(key, sample):
                                return key
                    offset += chunk_size
            address = base + size
    finally:
        kernel32.CloseHandle(handle)
    return None


def find_image_key(sample_dat: Path, process_names=("Weixin.exe", "WeChat.exe"), monitor_seconds: int = 0) -> bytes | None:
    """monitor_seconds > 0 时进入监听模式：反复扫描，直到命中或超时。"""
    data = sample_dat.read_bytes()
    if not is_v2(data):
        return None
    aes_size, _ = parse_v2(data)
    block = data[15 : 15 + min(aes_size, 16)]
    if len(block) < 16:
        return None
    for key in (V1_KEY,):
        if _aes_ok(key, block):
            return key
    # 4.x 优先用聊天组件确定性派生图片密钥（cfgDword + wxid，秒级完成）
    quick = detect_key_via_chat()
    if quick:
        return bytes.fromhex(quick)
    import subprocess
    import time

    deadline = time.time() + max(0, monitor_seconds)
    first = True
    while True:
        for name in process_names:
            try:
                out = subprocess.run(
                    ["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ).stdout or ""
            except Exception:
                continue
            for line in out.splitlines():
                parts = [p.strip('"') for p in line.split('","')]
                if len(parts) >= 2 and parts[0].lower() == name.lower():
                    try:
                        pid = int(parts[1])
                    except ValueError:
                        continue
                    key = scan_process_memory(pid, block, private_only=not first)
                    if key:
                        return key
        first = False
        if time.time() >= deadline:
            return None
        time.sleep(1.5)


def detect_key_via_chat() -> str | None:
    """用聊天组件的 MediaDownloader 派生图片 AES 密钥，返回 32 位十六进制。

    微信 4.x 的密钥可由 cfgDword + wxid 确定性算出，不需要用户先看图片，
    也不需要扫描进程内存；组件缺失时返回 None，由旧逻辑兜底。
    """
    try:
        from . import chat_source

        if not chat_source.connect().get("ok"):
            return None
        database = chat_source.database()
        if database is None:
            return None
        from wechatauto.media import MediaDownloader

        found = MediaDownloader(database).detect_image_key()
        if not found:
            return None
        aes_key, _xor_key = found
        return aes_key.encode("ascii").hex()
    except Exception:
        return None


def decode(data: bytes, aes_key: bytes | None) -> tuple[bytes, str]:
    """返回 (图片字节, 扩展名)。失败抛 ValueError。"""
    if data[:6] in (SIG_V2, SIG_V1):
        aes_size, xor_size = struct.unpack("<II", data[6:14])
        body = data[15:]
        aes_part = body[:aes_size]
        rest = body[aes_size:]
        xor_part = rest[len(rest) - xor_size :] if xor_size else b""
        middle = rest[: len(rest) - xor_size] if xor_size else rest
        if AES is None:
            raise ValueError("缺少 pycryptodome，无法解密")
        key = aes_key or (V1_KEY if data[:6] == SIG_V1 else None)
        if not key:
            raise ValueError("缺少图片解密密钥")
        plain_prefix = AES.new(key, AES.MODE_ECB).decrypt(aes_part)
        # PKCS#7 去填充
        pad = plain_prefix[-1]
        if 1 <= pad <= 16 and plain_prefix.endswith(bytes([pad]) * pad):
            plain_prefix = plain_prefix[:-pad]
        tail = b""
        if xor_part:
            xor_key = xor_part[-1] ^ 0xD9
            tail = bytes(b ^ xor_key for b in xor_part)
        image = plain_prefix + middle + tail
        kind = detect_ext(image)
        return image, kind
    # 普通图片（QQ 的图片、微信未加密的表情/截图等）
    if data.startswith(MAGICS):
        return data, detect_ext(data)
    for key in range(256):
        head = bytes(b ^ key for b in data[:8])
        if head.startswith(MAGICS):
            decoded = bytes(b ^ key for b in data)
            return decoded, detect_ext(decoded)
    raise ValueError("无法识别的图片格式")


def detect_ext(head: bytes) -> str:
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG"):
        return ".png"
    if head.startswith(b"GIF8"):
        return ".gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return ".webp"
    if head.startswith(b"BM"):
        return ".bmp"
    return ".jpg"
