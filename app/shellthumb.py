"""用 Windows 资源管理器缩略图接口取视频首帧，作为没有 ffmpeg 时的兜底。

不依赖任何第三方程序；系统自带的 MP4/H.264 解码即可出图。
HEVC 等格式若系统未装解码器会失败，此时回落到 ffmpeg（如果用户机器上有）。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from pathlib import Path

_ole32 = ctypes.windll.ole32
_shell32 = ctypes.windll.shell32
_gdi32 = ctypes.windll.gdi32
_user32 = ctypes.windll.user32

SIIGBF_BIGGERSIZEOK = 0x00000001
SIIGBF_THUMBNAILONLY = 0x00000008


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


_IID_IShellItemImageFactory = _GUID(
    0xBCC18B79, 0xBA16, 0x442F, (ctypes.c_ubyte * 8)(0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B)
)


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class _BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", ctypes.c_long),
        ("bmWidth", ctypes.c_long),
        ("bmHeight", ctypes.c_long),
        ("bmWidthBytes", ctypes.c_long),
        ("bmPlanes", wt.WORD),
        ("bmBitsPixel", wt.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


def thumbnail(path: str | Path, size: int = 640):
    """返回 PIL.Image，失败返回 None。"""
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        _ole32.CoInitialize(None)
    except Exception:
        pass
    item = ctypes.c_void_p()
    try:
        hr = _shell32.SHCreateItemFromParsingName(
            ctypes.c_wchar_p(str(path)), None, ctypes.byref(_IID_IShellItemImageFactory), ctypes.byref(item)
        )
        if hr != 0 or not item:
            return None
        vtbl = ctypes.cast(item, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
        get_image = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_SIZE), ctypes.c_uint, ctypes.POINTER(wt.HBITMAP)
        )(vtbl[3])
        hbmp = wt.HBITMAP()
        try:
            hr = get_image(
                item, ctypes.byref(_SIZE(size, size)), SIIGBF_BIGGERSIZEOK | SIIGBF_THUMBNAILONLY, ctypes.byref(hbmp)
            )
            if hr != 0 or not hbmp:
                return None
            bm = _BITMAP()
            _gdi32.GetObjectW(hbmp, ctypes.sizeof(bm), ctypes.byref(bm))
            width, height = bm.bmWidth, abs(bm.bmHeight)
            if width <= 0 or height <= 0:
                return None
            header = _BITMAPINFOHEADER()
            header.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            header.biWidth = width
            header.biHeight = -height
            header.biPlanes = 1
            header.biBitCount = 32
            header.biCompression = 0
            buf = (ctypes.c_ubyte * (width * height * 4))()
            hdc = _user32.GetDC(None)
            try:
                _gdi32.GetDIBits(hdc, hbmp, 0, height, buf, ctypes.byref(header), 0)
            finally:
                _user32.ReleaseDC(None, hdc)
            image = Image.frombuffer("RGBA", (width, height), bytes(buf), "raw", "BGRA", 0, 1).convert("RGB")
            return image
        finally:
            if hbmp:
                _gdi32.DeleteObject(hbmp)
            release(item)
    except Exception:
        return None
