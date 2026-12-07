"""后台常驻索引：微信来了新文件，不用手动点「扫描」。

两种机制叠加，哪个能用用哪个：
1. ReadDirectoryChangesW 监听每个数据根目录（只读句柄，不会锁住微信文件），
   有变化就 15 秒防抖后跑一次增量扫描；
2. 兜底轮询：即使监听失败（权限、网络盘），也会在空闲时按
   scan_interval_min（默认 30 分钟）做一次增量扫描。

增量扫描本身很便宜：没变的文件在 scanner 里按 size+mtime 直接跳过。
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes as wt
from pathlib import Path
from typing import Any

from . import detect, enrich, scanner, settings

FILE_LIST_DIRECTORY = 0x0001
FILE_SHARE_READ = 0x0001
FILE_SHARE_WRITE = 0x0002
FILE_SHARE_DELETE = 0x0004
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_NOTIFY_CHANGE_FILE_NAME = 0x0001
FILE_NOTIFY_CHANGE_DIR_NAME = 0x0002
FILE_NOTIFY_CHANGE_SIZE = 0x0008
FILE_NOTIFY_CHANGE_LAST_WRITE = 0x0010
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _Watcher:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._dirty = threading.Event()
        self._threads: list[threading.Thread] = []
        self._handles: list[tuple[str, int]] = []
        self._debounce_thread: threading.Thread | None = None
        self._running = False
        self._last_scan = 0.0
        self._events = 0
        self._state: dict[str, Any] = {"watching": [], "events": 0, "last_scan": 0, "mode": "off"}

    # ---------------------------------------------------------------- 状态
    def snapshot(self) -> dict:
        data = dict(self._state)
        data["running"] = self._running
        data["events"] = self._events
        data["last_scan"] = self._last_scan
        return data

    def stop(self) -> None:
        self._stop.set()
        for _path, handle in list(self._handles):
            try:
                ctypes.windll.kernel32.CancelIoEx(handle, None)
            except Exception:
                pass
            try:
                ctypes.windll.kernel32.CloseHandle(handle)
            except Exception:
                pass
        self._handles.clear()
        self._running = False
        self._state["mode"] = "off"

    # ---------------------------------------------------------------- 启动
    def start(self, interval_min: int = 30) -> dict:
        if self._running:
            return {"ok": True, "message": "已经在后台索引"}
        self._stop.clear()
        self._running = True
        platform = settings.current_platform()
        roots = _roots(platform)
        watched: list[str] = []
        for root in roots:
            path = str(root.get("path") or "")
            if path and self._watch(path, watched):
                continue
        self._state["watching"] = watched
        self._state["mode"] = "watch" if watched else "poll"
        self._threads = []
        for path, handle in list(self._handles):
            thread = threading.Thread(target=self._read_loop, args=(path, handle), daemon=True)
            self._threads.append(thread)
            thread.start()
        self._debounce_thread = threading.Thread(target=self._debounce_loop, args=(interval_min,), daemon=True)
        self._debounce_thread.start()
        return {"ok": True, "mode": self._state["mode"], "watching": watched}

    def _watch(self, path: str, watched: list[str]) -> bool:
        if os.name != "nt" or not Path(path).is_dir():
            return False
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.CreateFileW(
                ctypes.c_wchar_p(path),
                FILE_LIST_DIRECTORY,
                FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                None,
                OPEN_EXISTING,
                FILE_FLAG_BACKUP_SEMANTICS,
                None,
            )
            if handle in (None, INVALID_HANDLE_VALUE, 0xFFFFFFFF):
                return False
            self._handles.append((path, handle))
            watched.append(path)
            return True
        except Exception:
            return False

    def _read_loop(self, path: str, handle: int) -> None:
        buffer = ctypes.create_string_buffer(64 * 1024)
        returned = wt.DWORD(0)
        flags = (
            FILE_NOTIFY_CHANGE_FILE_NAME
            | FILE_NOTIFY_CHANGE_DIR_NAME
            | FILE_NOTIFY_CHANGE_SIZE
            | FILE_NOTIFY_CHANGE_LAST_WRITE
        )
        while not self._stop.is_set():
            try:
                ok = ctypes.windll.kernel32.ReadDirectoryChangesW(
                    handle, buffer, len(buffer), True, flags, ctypes.byref(returned), None, None
                )
            except Exception:
                break
            if not ok:
                break
            if returned.value:
                self._events += 1
                self._dirty.set()
                # 微信一次同步会刷出几百个事件，合并成一次扫描
                self._state["last_event"] = time.time()

    def _debounce_loop(self, interval_min: int) -> None:
        last_signal = 0.0
        interval = max(5, int(interval_min)) * 60
        last_periodic = time.time()
        while not self._stop.wait(5):
            now = time.time()
            if self._dirty.is_set():
                if now - last_signal < 15:
                    continue
                last_signal = now
                self._dirty.clear()
                self._scan()
                last_periodic = now
                continue
            # 兜底：即使没有任何事件（监听不可用 / 网络盘），也定时补一次增量
            if now - last_periodic >= interval:
                last_periodic = now
                self._scan()

    def _scan(self) -> None:
        if scanner.job().snapshot().get("running") or enrich.job().snapshot().get("running"):
            self._dirty.set()
            return
        try:
            scanner.job().start(full=False, platform=settings.current_platform())
            self._last_scan = time.time()
            self._state["last_scan"] = self._last_scan
        except Exception:
            pass


def _roots(platform: str) -> list[dict]:
    try:
        found = detect.discover(platform)
    except Exception:
        return []
    result = []
    for item in found:
        path = str(item.get("path") or "")
        if path and Path(path).is_dir():
            result.append(item)
    return result


_WATCHER = _Watcher()


def watcher() -> _Watcher:
    return _WATCHER


def start_if_enabled() -> dict:
    try:
        conf = settings.load()
    except Exception:
        conf = {}
    if not conf.get("auto_index", True):
        return {"ok": False, "message": "后台索引已关闭"}
    try:
        return _WATCHER.start(int(conf.get("scan_interval_min") or 30))
    except Exception as exc:
        return {"ok": False, "message": str(exc)}
