"""独立 OCR 子进程：避免某些图片让 Windows OCR 卡死时拖住整个识别任务。

用法：
    python -m app.ocr_worker <image> <out.txt>
    WeSeek.exe --ocr-worker <image> <out.txt>
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    args = [item for item in argv if item != "--ocr-worker"]
    if len(args) < 2:
        return 2
    image, out = Path(args[0]), Path(args[1])
    text = ""
    try:
        from .enrich import _ocr_async

        text = asyncio.run(_ocr_async(str(image))) or ""
    except Exception:
        text = ""
    try:
        out.write_text(text, encoding="utf-8")
    except Exception:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
