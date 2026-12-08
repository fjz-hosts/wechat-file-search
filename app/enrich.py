"""图片解密 / 缩略图 / OCR 与视频封面的后台补全任务。

只处理本机文件，不联网。密钥通过读取微信进程内存获得（仅本机、仅自用数据），
也可以在设置里手动填写 32 位十六进制密钥。
"""
from __future__ import annotations

import asyncio
import datetime as dt
import io
import json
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
_OCR_LOCK = threading.RLock()
_OCR_SERVER: dict[str, Any] | None = None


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


def ocr_image(image_path: Path, timeout: float = 15.0) -> str:
    """通过常驻 OCR 子进程识别；单张超时就杀掉子进程跳过，不影响后面的图片。"""
    if _ocr_engine() is None:
        return ""
    with _OCR_LOCK:
        server = _OCR_SERVER
        if server is None or server["process"].poll() is not None:
            server = _start_ocr_server()
        server["seq"] += 1
        rid = f"{os.getpid()}-{server['seq']}-{int(time.time() * 1000)}"
        workdir: Path = server["dir"]
        request = workdir / f"req-{rid}.json"
        response = workdir / f"res-{rid}.json"
        _atomic_write(request, json.dumps({"id": rid, "image": str(image_path)}, ensure_ascii=False))
        deadline = time.time() + timeout
        while time.time() < deadline:
            if response.exists():
                try:
                    text = json.loads(response.read_text(encoding="utf-8")).get("text", "")
                except Exception:
                    text = ""
                response.unlink(missing_ok=True)
                return str(text or "").strip()
            if server["process"].poll() is not None:
                _stop_ocr_server_locked()
                return ""
            time.sleep(0.05)
        request.unlink(missing_ok=True)
        _stop_ocr_server_locked()
        _log(f"OCR 超时，跳过：{image_path}")
        return ""


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _start_ocr_server() -> dict[str, Any]:
    global _OCR_SERVER
    workdir = paths.temp_dir("ocr") / f"srv-{os.getpid()}-{int(time.time() * 1000)}"
    workdir.mkdir(parents=True, exist_ok=True)
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--ocr-worker", "--server", str(workdir)]
    else:
        command = [sys.executable, "-m", "app.ocr_worker", "--server", str(workdir)]
    process = subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    _OCR_SERVER = {"process": process, "dir": workdir, "seq": 0}
    return _OCR_SERVER


def _stop_ocr_server_locked() -> None:
    global _OCR_SERVER
    server = _OCR_SERVER
    _OCR_SERVER = None
    if server is None:
        return
    try:
        server["process"].kill()
        server["process"].wait(timeout=3)
    except Exception:
        pass
    shutil.rmtree(server["dir"], ignore_errors=True)


def stop_ocr_server() -> None:
    with _OCR_LOCK:
        _stop_ocr_server_locked()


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


def _record_thumb(file_id: int) -> None:
    """缩略图落盘后写回索引，并顺手算一次感知哈希（供相似图去重用）。"""
    target = thumb_path(file_id)
    try:
        db.set_thumb(file_id, str(target))
    except Exception:
        pass
    try:
        from . import phash

        value = phash.hash_file(target)
        if value:
            db.set_phash(file_id, value)
    except Exception:
        pass


def _record_cover(file_id: int) -> None:
    target = cover_path(file_id)
    try:
        db.set_thumb(file_id, cover=str(target))
    except Exception:
        pass
    try:
        from . import phash

        value = phash.hash_file(target)
        if value:
            db.set_phash(file_id, value)
    except Exception:
        pass


def process_image(file_id: int, path: Path, aes_key: bytes | None, do_ocr: bool) -> tuple[str, str, int, int]:
    """返回 (状态, OCR 文本, 宽, 高)。"""
    data = path.read_bytes()
    image, _ext = imagecrypt.decode(data, aes_key)
    width, height = _save_jpeg(image, full_path(file_id))
    _save_jpeg(image, thumb_path(file_id), max_width=560)
    _record_thumb(file_id)
    text = ocr_image(full_path(file_id)) if do_ocr else ""
    return "ok", text, width, height


def process_image_bytes(file_id: int, image: bytes, do_ocr: bool) -> tuple[str, str, int, int]:
    """解密后的图片字节直接落盘；媒体组件会返回 JPEG/PNG 等标准格式。"""
    width, height = _save_jpeg(image, full_path(file_id))
    _save_jpeg(image, thumb_path(file_id), max_width=560)
    _record_thumb(file_id)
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


def wxgf_to_jpg(data: bytes) -> bytes:
    """把微信 4.x 的 wxgf（HEVC 裸流）转成 jpg。

    用 PyAV 在进程内解码，不启动 ffmpeg 进程，避免弹出黑色控制台窗口。
    """
    if not data.startswith(b"wxgf"):
        return data
    start = data.find(b"\x00\x00\x00\x01")
    if start < 0:
        return b""
    try:
        import av

        container = av.open(io.BytesIO(data[start:]), format="hevc")
        frame = next(container.decode(video=0))
        image = frame.to_image().convert("RGB")
        out = io.BytesIO()
        image.save(out, "JPEG", quality=90)
        return out.getvalue()
    except Exception:
        return b""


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
            _record_cover(file_id)
            return "ok"
    # 没有 ffmpeg（或抽帧失败）：用 Windows 自带缩略图，任何机器都能出图
    try:
        if _video_cover_by_shell(path, target):
            _record_cover(file_id)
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

    def start(self, try_key: bool = True, redo_ocr: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                return {"ok": False, "message": "正在识别中"}
            self._state = self._idle()
            self._state.update({"running": True, "stage": "prepare", "started_at": time.time(), "message": "准备识别…"})
            self._cancel.clear()
            self._thread = threading.Thread(
                target=self._run,
                args=(try_key, redo_ocr),
                name="wxs-enrich",
                daemon=True,
            )
            self._thread.start()
        return {"ok": True}

    def cancel(self) -> dict[str, Any]:
        self._cancel.set()
        return {"ok": True}

    def _run(self, try_key: bool = True, redo_ocr: bool = False) -> None:
        try:
            conf = settings.load()
            key_hex = str(conf.get("image_key") or "").strip()
            aes_key = bytes.fromhex(key_hex) if len(key_hex) == 32 else None

            conn = db.connect()
            image_rows = conn.execute(
                """SELECT f.id, f.path, f.platform, COALESCE(m.state, '') AS state,
                          COALESCE(m.ocr_text, '') AS ocr_text
                   FROM files f LEFT JOIN media m ON m.file_id=f.id
                   WHERE f.category='图片'"""
            ).fetchall()
            # 旧版可能留下「state=ok 但缩略图已被清理」的记录，不能只看 state；
            # redo_ocr 时把「处理过但没有 OCR 文本」的图片重新捡起来。
            images = [
                row
                for row in image_rows
                if row["state"] not in ("ok", "unsupported")
                or not thumb_path(row["id"]).exists()
                or (redo_ocr and not str(row["ocr_text"] or "").strip())
            ]
            video_rows = conn.execute(
                """SELECT f.id, f.path, f.platform, COALESCE(m.state, '') AS state
                   FROM files f LEFT JOIN media m ON m.file_id=f.id
                   WHERE f.category='视频'"""
            ).fetchall()
            videos = [
                row
                for row in video_rows
                if row["state"] not in ("ok",) or not cover_path(row["id"]).exists()
            ]
            conn.close()

            # 微信图片是加密的 .dat，需要密钥；QQ 图片是普通图片，直接解码
            wechat_images = [r for r in images if (r["platform"] or "wechat") == "wechat"]
            plain_images = [r for r in images if (r["platform"] or "wechat") != "wechat"]

            downloader = _media_downloader() if wechat_images else None
            media_key = None
            if wechat_images and downloader is not None:
                self._patch(stage="key", message="正在获取微信图片密钥…", total=len(wechat_images))
                try:
                    media_key = downloader.detect_image_key()
                except Exception:
                    media_key = None
                if media_key:
                    aes_text, _xor_key = media_key
                    settings.save({"image_key": aes_text.encode("ascii").hex()})
                    self._patch(message="已获取微信图片密钥，开始解密…")
                else:
                    self._patch(
                        need_key=True,
                        message="微信图片需要密钥：请打开微信并查看任意图片，再点「提取密钥」",
                    )
                    self._mark_need_key([r["id"] for r in wechat_images])
            elif wechat_images and aes_key is None and try_key:
                self._patch(stage="key", message="正在从微信进程读取图片密钥…", total=len(wechat_images))
                try:
                    aes_key = imagecrypt.find_image_key(Path(wechat_images[0]["path"]))
                except Exception:
                    aes_key = None
                if aes_key:
                    settings.save({"image_key": aes_key.hex()})
                    self._patch(message="已获取微信图片密钥，开始解密…")
                else:
                    self._patch(
                        need_key=True,
                        message="微信图片需要密钥：请打开微信并查看任意图片，然后点「提取密钥」",
                    )
                    self._mark_need_key([r["id"] for r in wechat_images])
            elif wechat_images and aes_key is None:
                self._patch(need_key=True)
                self._mark_need_key([r["id"] for r in wechat_images])

            total = len(images) + len(videos)
            self._patch(stage="media", total=total, done=0, message=f"共 {total} 个图片/视频待处理")
            do_ocr = bool(conf.get("ocr_enabled", True))
            done = 0
            has_media_key = media_key is not None and downloader is not None
            for row in wechat_images:
                if self._cancel.is_set():
                    break
                if not has_media_key and aes_key is None:
                    break
                file_id, path = row["id"], Path(row["path"])
                try:
                    if has_media_key:
                        image = downloader.decrypt_image(str(path), media_key[0], media_key[1])
                        if image[:4] == b"wxgf":
                            # 微信动画表情容器：转成 jpg，转不了就跳过
                            image = wxgf_to_jpg(image)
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

            for row in plain_images:
                if self._cancel.is_set():
                    break
                file_id, path = row["id"], Path(row["path"])
                try:
                    state, text, width, height = process_image(file_id, path, None, do_ocr)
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
            parts = []
            if plain_images:
                parts.append(f"QQ/普通图片 {len(plain_images)}")
            if wechat_images:
                parts.append(f"微信图片 {0 if need_key else len(wechat_images)}")
            if videos:
                parts.append(f"视频 {len(videos)}")
            message = "识别完成：" + (" · ".join(parts) if parts else "无需处理")
            if do_ocr and not need_key:
                message += f" · OCR {self.snapshot().get('ocr_ok', 0)}"
            if need_key:
                message = "QQ 图片与视频封面已处理；微信图片需要密钥：打开微信查看图片后点「提取密钥」"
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
        finally:
            stop_ocr_server()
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
