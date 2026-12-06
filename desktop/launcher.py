"""ChatSeek · 后端启动器（PyInstaller 入口）。

桌面端由 Electron 拉起：WXS_EMBEDDED=1、WXS_PORT=<端口>，
启动完成后打印 WXS_READY，随后由 Electron 加载 http://127.0.0.1:<端口>。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 打包为 windowed 时 stdout/stderr 为 None，日志会因此报错
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# OCR 子进程模式：由 app.enrich 启动，处理完直接退出，不启动 HTTP 服务
if "--ocr-worker" in sys.argv:
    from app.ocr_worker import main as ocr_main

    raise SystemExit(ocr_main(sys.argv[1:]))

from app.main import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
