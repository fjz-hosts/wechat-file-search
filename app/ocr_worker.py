"""独立 OCR 子进程：避免某些图片让 Windows OCR 卡死时拖住整个识别任务。

两种用法：
    ChatSeek.exe --ocr-worker <image> <out.txt>      单张（调试用）
    ChatSeek.exe --ocr-worker --server <工作目录>     常驻服务，父进程用 req/res 文件通信

常驻模式只启动一次 PyInstaller 进程，避免每张图片都重新加载一遍程序。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path


def _ocr(path: str) -> str:
    try:
        from .enrich import _ocr_async

        return asyncio.run(_ocr_async(str(path))) or ""
    except Exception:
        return ""


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def serve(workdir: Path) -> int:
    workdir.mkdir(parents=True, exist_ok=True)
    while True:
        requests = sorted(workdir.glob("req-*.json"))
        if not requests:
            time.sleep(0.05)
            continue
        request = requests[0]
        try:
            payload = json.loads(request.read_text(encoding="utf-8"))
        except Exception:
            request.unlink(missing_ok=True)
            continue
        text = _ocr(str(payload.get("image") or ""))
        rid = str(payload.get("id") or "")
        if rid:
            try:
                _atomic_write(workdir / f"res-{rid}.json", json.dumps({"text": text}, ensure_ascii=False))
            except Exception:
                pass
        request.unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    args = [item for item in argv if item != "--ocr-worker"]
    if args[:1] == ["--server"]:
        if len(args) < 2:
            return 2
        return serve(Path(args[1]))
    if len(args) < 2:
        return 2
    image, out = Path(args[0]), Path(args[1])
    try:
        out.write_text(_ocr(str(image)), encoding="utf-8")
    except Exception:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
