"""图片解密 / 缩略图 / OCR 与视频封面的后台补全任务。

只处理本机文件，不联网。密钥通过读取微信进程内存获得（仅本机、仅自用数据），
也可以在设置里手动填写 32 位十六进制密钥。
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from . import db, imagecrypt, paths, settings

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

_LOCK = threading.RLock()
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _media_root() -> Path:
    root = paths.home_dir() / "media"
    (root / "thumb").mkdir(parents=True, exist_ok=True)
    (root / "full").mkdir(parents=True, exist_ok=True)
    return root


def thumb_path(file_id: int) -> Path:
    return _media_root() / "thumb" / f"{file_id}.jpg"


def full_path(file_id: int) -> Path:
    return _media_root() / "full" / f"{file_id}.jpg"


def cover_path(file_id: int) -> Path:
    return _media_root() / "thumb" / f"v{file_id}.jpg"


# --------------------------------------------------------------------- OCR
_OCR_ENGINE = None
_OCR_FAILED = False


def _ocr_engine():
    global _OCR_ENGINE, _OCR_FAILED
    if _OCR_ENGINE is not None or _OCR_FAILED:
        return _OCR_ENGINE
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        _OCR_ENGINE = OcrEngine.try_create_from_language(Language("zh-Hans"))
        if _OCR_ENGINE is None:
            _OCR_ENGINE = OcrEngine.try_create_from_user_profile_languages()
    except Exception:
        _OCR_FAILED = True
        _OCR_ENGINE = None
    return _OCR_ENGINE


async def _ocr_async(image_path: str) -> str:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage import FileAccessMode, StorageFile

    engine = _ocr_engine()
    if engine is None:
        return ""
    file = await StorageFile.get_file_from_path_async(image_path)
    stream = await file.open_async(FileAccessMode.READ)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    result = await engine.recognize_async(bitmap)
    text = result.text or ""
    # Windows OCR 会给每个汉字加空格，这里去掉中日韩字符之间的空白
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    return text.strip()


def ocr_image(image_path: Path, timeout: float = 10.0) -> str:
    """在独立子进程里做 OCR：个别图片会让 Windows OCR 卡死，超时就杀掉跳过。"""
    if _ocr_engine() is None:
        return ""
    fd, out_name = tempfile.mkstemp(prefix="weseek-ocr-", suffix=".txt")
    os.close(fd)
    try:
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--ocr-worker", str(image_path), out_name]
        else:
            command = [sys.executable, "-m", "app.ocr_worker", str(image_path), out_name]
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=3)
            except Exception:
                pass
            _log(f"OCR 超时，跳过：{image_path}")
            return ""
        if process.returncode != 0:
            return ""
        return Path(out_name).read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        return ""
    finally:
        try:
            os.remove(out_name)
        except OSError:
            pass


# ------------------------------------------------------------------ 图片处理
def _save_jpeg(data: bytes, target: Path, max_width: int = 0) -> tuple[int, int]:
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(__import__("io").BytesIO(data)) as img:
        img = img.convert("RGB")
        width, height = img.size
        if max_width and width > max_width:
            ratio = max_width / width
            img = img.resize((max_width, max(1, int(height * ratio))), Image.LANCZOS)
        img.save(target, "JPEG", quality=86, optimize=True)
        return width, height


def process_image(file_id: int, path: Path, aes_key: bytes | None, do_ocr: bool) -> tuple[str, str, int, int]:
    """返回 (状态, OCR 文本, 宽, 高)。"""
    data = path.read_bytes()
    image, _ext = imagecrypt.decode(data, aes_key)
    width, height = _save_jpeg(image, full_path(file_id))
    _save_jpeg(image, thumb_path(file_id), max_width=560)
    text = ocr_image(full_path(file_id)) if do_ocr else ""
    return "ok", text, width, height


def process_image_bytes(file_id: int, image: bytes, do_ocr: bool) -> tuple[str, str, int, int]:
    """解密后的图片字节直接落盘；媒体组件会返回 JPEG/PNG 等标准格式。"""
    width, height = _save_jpeg(image, full_path(file_id))
    _save_jpeg(image, thumb_path(file_id), max_width=560)
    text = ocr_image(full_path(file_id)) if do_ocr else ""
    return "ok", text, width, height


def _media_downloader():
    """聊天组件可用时，用它的图片密钥派生与解密（4.x 实测最稳）。"""
    try:
        from . import chat_source

        if not chat_source.connect().get("ok"):
            return None
        database = chat_source.database()
        if database is None:
            return None
        from wechatauto.media import MediaDownloader

        saved = str(settings.load().get("image_key") or "")
        manual = None
        if len(saved) == 32:
            try:
                manual = bytes.fromhex(saved).decode("ascii")
            except Exception:
                manual = None
        return MediaDownloader(database, image_key=manual or None)
    except Exception:
        return None


def _find_ffmpeg() -> str:
    """只找用户机器上可能存在的 ffmpeg，找不到也能用系统缩略图兜底。"""
    found = shutil.which("ffmpeg")
    if found:
        return found
    exe_dir = paths.app_dir()
    for candidate in (exe_dir / "ffmpeg.exe", exe_dir / "vendor" / "ffmpeg" / "ffmpeg.exe"):
        if candidate.exists():
            return str(candidate)
    bundled = Path(getattr(__import__("sys"), "_MEIPASS", "")) / "vendor" / "ffmpeg" / "ffmpeg.exe"
    if bundled.exists():
        return str(bundled)
    return ""


def _video_cover_by_shell(path: Path, target: Path) -> bool:
    from . import shellthumb

    image = shellthumb.thumbnail(path, 640)
    if image is None:
        return False
    image.thumbnail((560, 560))
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "JPEG", quality=86, optimize=True)
    return target.exists() and target.stat().st_size > 0


def process_video(file_id: int, path: Path) -> str:
    target = cover_path(file_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = _find_ffmpeg()
    if ffmpeg:
        try:
            subprocess.run(
                [ffmpeg, "-y", "-ss", "1", "-i", str(path), "-frames:v", "1", "-vf", "scale=560:-2", str(target)],
                capture_output=True,
                timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass
        if target.exists() and target.stat().st_size > 0:
            return "ok"
    # 没有 ffmpeg（或抽帧失败）：用 Windows 自带缩略图，任何机器都能出图
    try:
        if _video_cover_by_shell(path, target):
            return "ok"
    except Exception:
        pass
    return "no_cover"


# -------------------------------------------------------------------- 任务
class EnrichJob:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._state = self._idle()

    @staticmethod
    def _idle() -> dict[str, Any]:
        return {
            "running": False,
            "stage": "idle",
            "total": 0,
            "done": 0,
            "message": "",
            "need_key": False,
            "ocr_ok": 0,
            "failed": 0,
            "started_at": 0,
            "finished_at": 0,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _patch(self, **patch) -> None:
        with self._lock:
            self._state.update(patch)

    def start(self, try_key: bool = True) -> dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                return {"ok": False, "message": "正在识别中"}
            self._state = self._idle()
            self._state.update({"running": True, "stage": "prepare", "started_at": time.time(), "message": "准备识别…"})
            self._cancel.clear()
            self._thread = threading.Thread(target=self._run, args=(try_key,), name="wxs-enrich", daemon=True)
            self._thread.start()
        return {"ok": True}

    def cancel(self) -> dict[str, Any]:
        self._cancel.set()
        return {"ok": True}

    def _run(self, try_key: bool = True) -> None:
        try:
            conf = settings.load()
            key_hex = str(conf.get("image_key") or "").strip()
            aes_key = bytes.fromhex(key_hex) if len(key_hex) == 32 else None

            conn = db.connect()
            image_rows = conn.execute(
                """SELECT f.id, f.path, COALESCE(m.state, '') AS state
                   FROM files f LEFT JOIN media m ON m.file_id=f.id
                   WHERE f.category='图片'"""
            ).fetchall()
            # 旧版可能留下「state=ok 但缩略图已被清理」的记录，不能只看 state
            images = [
                row
                for row in image_rows
                if row["state"] not in ("ok", "unsupported") or not thumb_path(row["id"]).exists()
            ]
            video_rows = conn.execute(
                """SELECT f.id, f.path, COALESCE(m.state, '') AS state
                   FROM files f LEFT JOIN media m ON m.file_id=f.id
                   WHERE f.category='视频'"""
            ).fetchall()
            videos = [
                row
                for row in video_rows
                if row["state"] not in ("ok",) or not cover_path(row["id"]).exists()
            ]
            conn.close()

            downloader = _media_downloader() if images else None
            media_key = None
            if images and downloader is not None:
                self._patch(stage="key", message="正在获取图片密钥…", total=len(images))
                try:
                    media_key = downloader.detect_image_key()
                except Exception:
                    media_key = None
                if media_key:
                    aes_text, _xor_key = media_key
                    settings.save({"image_key": aes_text.encode("ascii").hex()})
                    self._patch(message="已获取图片密钥，开始解密…")
                else:
                    self._patch(
                        need_key=True,
                        message="需要图片密钥：请打开微信并查看任意图片，再点「提取密钥」",
                    )
                    self._mark_need_key([r["id"] for r in images])
            elif images and aes_key is None and try_key:
                self._patch(stage="key", message="正在从微信进程读取图片密钥…", total=len(images))
                try:
                    aes_key = imagecrypt.find_image_key(Path(images[0]["path"]))
                except Exception:
                    aes_key = None
                if aes_key:
                    settings.save({"image_key": aes_key.hex()})
                    self._patch(message="已获取图片密钥，开始解密…")
                else:
                    self._patch(
                        need_key=True,
                        message="需要图片密钥：请打开微信并查看任意两张图片，然后点“提取密钥”",
                    )
                    self._mark_need_key([r["id"] for r in images])
            elif images and aes_key is None:
                self._patch(need_key=True)
                self._mark_need_key([r["id"] for r in images])

            total = len(images) + len(videos)
            self._patch(stage="media", total=total, done=0, message=f"共 {total} 个图片/视频待处理")
            do_ocr = bool(conf.get("ocr_enabled", True))
            done = 0
            has_media_key = media_key is not None and downloader is not None
            for row in images:
                if self._cancel.is_set():
                    break
                if not has_media_key and aes_key is None:
                    break
                file_id, path = row["id"], Path(row["path"])
                try:
                    if has_media_key:
                        image = downloader.decrypt_image(str(path), media_key[0], media_key[1])
                        if image[:4] == b"wxgf":
                            # 微信动画表情容器：组件自带 ffmpeg 时转成 jpg，转不了就跳过
                            try:
                                image = downloader._wxgf_to_jpg(image) or b""
                            except Exception:
                                image = b""
                            if not image:
                                db.set_media(file_id, "unsupported", "", 0, 0)
                                done += 1
                                self._patch(done=done, message=f"正在识别图片 {done}/{total}")
                                continue
                        state, text, width, height = process_image_bytes(file_id, image, do_ocr)
                    else:
                        state, text, width, height = process_image(file_id, path, aes_key, do_ocr)
                    db.set_media(file_id, state, text, width, height)
                    if text:
                        self._patch(ocr_ok=int(self.snapshot().get("ocr_ok", 0)) + 1)
                except Exception as exc:
                    db.set_media(file_id, "fail", "", 0, 0)
                    self._patch(failed=int(self.snapshot().get("failed", 0)) + 1)
                    _log(f"图片 {path.name}: {exc}")
                done += 1
                self._patch(done=done, message=f"正在识别图片 {done}/{total}")
            for row in videos:
                if self._cancel.is_set():
                    break
                file_id, path = row["id"], Path(row["path"])
                state = process_video(file_id, path)
                db.set_media(file_id, state, "", 0, 0)
                done += 1
                self._patch(done=done, message=f"正在提取视频封面 {done}/{total}")

            db.set_meta("last_enrich", str(time.time()))
            need_key = bool(self.snapshot().get("need_key"))
            message = f"识别完成：图片 {0 if need_key else len(images)} · 视频 {len(videos)}" + (f" · OCR {self.snapshot().get('ocr_ok', 0)}" if do_ocr and not need_key else "")
            if need_key:
                message = "视频封面已处理；图片需要密钥：打开微信查看两张图片后点「提取密钥」"
            self._patch(
                running=False,
                stage="done",
                done=done,
                finished_at=time.time(),
                message=message,
            )
        except Exception as exc:
            _log(traceback.format_exc(limit=4))
            self._patch(running=False, stage="error", message=f"识别失败：{exc}", finished_at=time.time())

    def _mark_need_key(self, ids: list[int]) -> None:
        for file_id in ids:
            db.set_media(file_id, "need_key", "", 0, 0)


_JOB: EnrichJob | None = None


def job() -> EnrichJob:
    global _JOB
    if _JOB is None:
        _JOB = EnrichJob()
    return _JOB


def _log(message: str) -> None:
    try:
        with open(paths.log_dir() / "media.log", "a", encoding="utf-8") as fh:
            fh.write(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {message}\n")
    except Exception:
        pass
