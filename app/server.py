"""本地 HTTP 服务（标准库 http.server）。只绑 127.0.0.1，不出网。"""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import APP_NAME, __version__, chat, chat_source, cleanup, db, detect, enrich, imagecrypt, paths, platforms, qq_keyextract, scanner, settings
from .detect import accounts_of

STATIC_DIR = Path(__file__).resolve().parent / "static"
EXPORT_LOCK = threading.Lock()


def _json_bytes(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")


def _safe_int(value, default=0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _open_path(path: str) -> None:
    if not Path(path).exists():
        raise FileNotFoundError(path)
    os.startfile(path)  # type: ignore[attr-defined]


def _reveal(path: str) -> None:
    if not Path(path).exists():
        raise FileNotFoundError(path)
    subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])


def _unique_target(target: Path, name: str) -> Path:
    candidate = target / name
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for index in range(1, 1000):
        candidate = target / f"{stem}({index}){suffix}"
        if not candidate.exists():
            return candidate
    return target / f"{stem}_{int(time.time())}{suffix}"


class Api:
    def __init__(self) -> None:
        db.init()
        scanner.job()
        conf = settings.load()
        previous = str(conf.get("last_run_version") or "")
        self.previous_version = previous
        self.just_updated = bool(previous and previous != __version__)
        if previous != __version__:
            settings.save({"last_run_version": __version__})

    # ------------------------------------------------------------------ GET
    def health(self) -> dict:
        return {
            "ok": True,
            "name": APP_NAME,
            "version": __version__,
            "platform": settings.current_platform(),
            "platforms": platforms.all_platforms(),
            "just_updated": self.just_updated,
            "previous_version": self.previous_version,
            "home": str(paths.home_dir()),
            "time": time.time(),
        }

    def stats(self) -> dict:
        platform = settings.current_platform()
        data = db.stats(platform)
        data["version"] = __version__
        data["name"] = APP_NAME
        data["platform"] = platform
        data["platforms"] = platforms.all_platforms()
        data["home"] = str(paths.home_dir())
        data["timeline"] = db.timeline(platform)
        data["progress"] = scanner.job().snapshot()
        data["enrich"] = enrich.job().snapshot()
        data["key"] = self.key_status()
        data["just_updated"] = self.just_updated
        data["previous_version"] = self.previous_version
        return data

    def selftest(self) -> dict:
        import shutil
        result: dict[str, object] = {"version": __version__}
        try:
            import Crypto  # noqa: F401
            from Crypto.Cipher import AES  # noqa: F401
            result["crypto"] = True
        except Exception as exc:
            result["crypto"] = f"缺少：{exc}"
        try:
            from PIL import Image  # noqa: F401
            result["pillow"] = True
        except Exception as exc:
            result["pillow"] = f"缺少：{exc}"
        try:
            import pymupdf  # noqa: F401
            result["pymupdf"] = True
        except Exception as exc:
            result["pymupdf"] = f"缺少：{exc}"
        try:
            import asyncio

            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine

            async def _probe():
                return OcrEngine.try_create_from_language(Language("zh-Hans-CN"))

            engine = asyncio.run(_probe())
            result["ocr"] = bool(engine)
        except Exception as exc:
            result["ocr"] = f"不可用：{exc}"
        result["ffmpeg"] = shutil.which("ffmpeg") or "未安装（视频封面改用系统缩略图）"
        try:
            from . import shellthumb

            result["shell_thumb"] = hasattr(shellthumb, "thumbnail")
        except Exception as exc:
            result["shell_thumb"] = f"不可用：{exc}"
        return result

    def roots(self) -> dict:
        platform = settings.current_platform()
        roots = detect.discover(platform)
        indexed = {os.path.normcase(r["root"]): r for r in db.stats(platform)["by_root"]}
        for root in roots:
            stat = indexed.get(os.path.normcase(root["path"])) or {}
            root["indexed"] = stat.get("count", 0)
            root["indexed_size"] = stat.get("size", 0)
        return {
            "roots": roots,
            "manual_dirs": settings.manual_dirs(platform),
            "platform": platform,
            "label": platforms.label(platform),
        }

    def search(self, query: dict) -> dict:
        q = query.get("q", [""])[0]
        category = query.get("category", [""])[0]
        date_from = query.get("from", [""])[0]
        date_to = query.get("to", [""])[0]
        sort = query.get("sort", ["relevance"])[0]
        page = _safe_int(query.get("page", ["1"])[0], 1)
        size = _safe_int(query.get("size", ["30"])[0], 30)
        platform = settings.current_platform()
        result = db.search(q, category, date_from, date_to, sort, page, size, platform)
        result["progress"] = scanner.job().snapshot()
        result["platform"] = platform
        return result

    def file(self, query: dict) -> dict:
        file_id = _safe_int(query.get("id", [""])[0])
        item = db.get_file(file_id)
        if not item:
            return {"ok": False, "message": "文件不存在或索引已更新"}
        item["ok"] = True
        return item

    def duplicates(self) -> dict:
        data = db.duplicates(platform=settings.current_platform())
        data["ok"] = True
        return data

    def dupes_exact(self) -> dict:
        data = cleanup.exact_duplicates(platform=settings.current_platform())
        data["ok"] = True
        return data

    def cleanup_summary(self) -> dict:
        data = cleanup.candidates(platform=settings.current_platform())
        data["ok"] = True
        return data

    def cleanup_dupes(self, body: dict) -> dict:
        actions = body.get("actions") or []
        if not isinstance(actions, list) or not actions:
            return {"ok": False, "message": "没有要清理的分组"}
        return cleanup.cleanup_duplicates(actions)

    def cleanup_zero(self) -> dict:
        data = cleanup.candidates(platform=settings.current_platform())
        return cleanup.cleanup_ids([item["id"] for item in data["zero"]["items"]])

    def cleanup_old(self) -> dict:
        data = cleanup.candidates(platform=settings.current_platform())
        return cleanup.cleanup_ids([item["id"] for item in data["old"]["items"]])

    def cleanup_cache(self) -> dict:
        return cleanup.clear_cache()

    def preview(self, query: dict) -> tuple[bytes, str] | None:
        file_id = _safe_int(query.get("id", [""])[0])
        item = db.get_file(file_id)
        if not item:
            return None
        candidates = [item.get("thumb"), item.get("cover")]
        if item.get("category") == "文档":
            candidates.append(item["path"])
        for candidate in candidates:
            if not candidate:
                continue
            suffix = Path(candidate).suffix.lower()
            if suffix not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}:
                continue
            try:
                data = Path(candidate).read_bytes()
            except Exception:
                continue
            ctype = mimetypes.guess_type(candidate)[0] or "image/jpeg"
            return data, ctype
        return None

    def media_orig(self, query: dict) -> tuple[bytes, str] | None:
        file_id = _safe_int(query.get("id", [""])[0])
        item = db.get_file(file_id)
        if not item or item.get("category") != "图片":
            return None
        cached = enrich.full_path(file_id)
        if not cached.exists():
            key_hex = str(settings.load().get("image_key") or "")
            key = bytes.fromhex(key_hex) if len(key_hex) == 32 else None
            try:
                image, _ = imagecrypt.decode(Path(item["path"]).read_bytes(), key)
                cached.parent.mkdir(parents=True, exist_ok=True)
                cached.write_bytes(image)
            except Exception:
                return None
        return cached.read_bytes(), "image/jpeg"

    def key_status(self) -> dict:
        conf = settings.load()
        key = str(conf.get("image_key") or "")
        not_needed = settings.current_platform() == "qq"
        return {
            "ok": True,
            "has_key": len(key) == 32 or not_needed,
            "not_needed": not_needed,
            "masked": "QQ 图片无需密钥" if not_needed else (f"{key[:4]}…{key[-4:]}" if len(key) == 32 else ""),
            "ocr": bool(conf.get("ocr_enabled")),
        }

    def key_extract(self) -> dict:
        if settings.current_platform() == "qq":
            return {"ok": False, "message": "QQ 的图片是普通格式，不需要解密密钥；切回微信后再提取"}
        # 4.x：先让聊天组件用 cfgDword + wxid 确定性派生，秒级完成，不需要先看图
        quick = imagecrypt.detect_key_via_chat()
        if quick:
            settings.save({"image_key": quick})
            enrich.job().start()
            return {"ok": True, "masked": f"{quick[:4]}…{quick[-4:]}"}
        conn = db.connect()
        try:
            row = conn.execute(
                "SELECT path FROM files WHERE category='图片' AND platform='wechat' ORDER BY mtime DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return {"ok": False, "message": "索引里还没有图片，先扫描一次"}
        try:
            key = imagecrypt.find_image_key(Path(row["path"]), monitor_seconds=75)
        except Exception as exc:
            return {"ok": False, "message": f"读取密钥失败：{exc}"}
        if not key:
            return {
                "ok": False,
                "message": "暂时没找到密钥：微信 4.x 只在真正解码图片时把密钥放进内存。请打开微信 → 点开任意聊天里的两张图片（看到大图）→ 不要关微信 → 回来再点「提取密钥」。",
            }
        settings.save({"image_key": key.hex()})
        enrich.job().start()
        return {"ok": True, "masked": f"{key.hex()[:4]}…{key.hex()[-4:]}"}

    def extract_qq_key(self, body: dict | None = None) -> dict:
        return qq_keyextract.extract_key(
            close_qq=True,
            restart_qq=True,
        )

    def set_key(self, body: dict) -> dict:
        if settings.current_platform() == "qq":
            return {"ok": False, "message": "QQ 图片无需密钥，此设置仅对微信生效"}
        key = str(body.get("key") or "").strip().replace(" ", "")
        if len(key) != 32 or any(c not in "0123456789abcdefABCDEF" for c in key):
            return {"ok": False, "message": "密钥需为 32 位十六进制字符"}
        settings.save({"image_key": key.lower()})
        return {"ok": True, "masked": key[:4] + "…" + key[-2:]}

    def enrich_start(self, body: dict | None = None) -> dict:
        try_key = True if body is None else bool(body.get("try_key", True))
        return enrich.job().start(try_key=try_key)

    def enrich_ocr(self, body: dict | None = None) -> dict:
        """只补 OCR：把处理过但没有文字结果的图片重新识别一遍。"""
        try_key = True if body is None else bool(body.get("try_key", True))
        return enrich.job().start(try_key=try_key, redo_ocr=True)


    # ----------------------------------------------------------------- POST
    def scan_start(self, body: dict) -> dict:
        return scanner.job().start(full=bool(body.get("full")), platform=settings.current_platform())

    def scan_cancel(self) -> dict:
        return scanner.job().cancel()

    def add_root(self, body: dict) -> dict:
        raw = (body.get("path") or "").strip().strip('"')
        if not raw:
            return {"ok": False, "message": "请选择目录"}
        platform = settings.current_platform()
        root = detect.normalize_root(raw, platform)
        if not root:
            hint = platforms.PLATFORMS[platform]["root_hint"]
            return {"ok": False, "message": f"这个目录不是{platforms.label(platform)}数据目录（{hint}）"}
        if not accounts_of(root, platform):
            return {"ok": False, "message": f"目录里没有找到{platforms.label(platform)}账号数据"}
        settings.add_manual_dir(str(root), platform)
        return {"ok": True, "path": str(root), "roots": detect.discover(platform)}

    def remove_root(self, body: dict) -> dict:
        raw = (body.get("path") or "").strip()
        platform = settings.current_platform()
        settings.remove_manual_dir(raw, platform)
        return {"ok": True, "roots": detect.discover(platform)}

    def set_platform(self, body: dict) -> dict:
        platform = settings.set_platform(str(body.get("platform") or ""))
        return {
            "ok": True,
            "platform": platform,
            "label": platforms.label(platform),
            "stats": db.stats(platform),
        }

    def changelog(self) -> dict:
        path = Path(__file__).resolve().parent / "changelog.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            return {"ok": False, "message": f"更新日志读取失败：{exc}", "versions": []}
        data["ok"] = True
        data["current"] = __version__
        data["name"] = APP_NAME
        return data

    def open_file(self, body: dict) -> dict:
        item = db.get_file(_safe_int(body.get("id")))
        if not item:
            return {"ok": False, "message": "文件不存在"}
        try:
            _open_path(item["path"])
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "message": f"打开失败：{exc}"}

    def reveal(self, body: dict) -> dict:
        item = db.get_file(_safe_int(body.get("id")))
        if not item:
            return {"ok": False, "message": "文件不存在"}
        try:
            _reveal(item["path"])
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "message": f"定位失败：{exc}"}

    def copy_path(self, body: dict) -> dict:
        item = db.get_file(_safe_int(body.get("id")))
        if not item:
            return {"ok": False, "message": "文件不存在"}
        return {"ok": True, "path": item["path"]}

    def export(self, body: dict) -> dict:
        ids = body.get("ids") or []
        target = (body.get("target") or "").strip()
        if not ids:
            return {"ok": False, "message": "没有选择文件"}
        if not target:
            return {"ok": False, "message": "没有选择导出目录"}
        folder = Path(target)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            return {"ok": False, "message": f"无法写入导出目录：{exc}"}

        copied = 0
        failed: list[str] = []
        with EXPORT_LOCK:
            for file_id in ids:
                item = db.get_file(_safe_int(file_id))
                if not item:
                    failed.append(f"#{file_id}")
                    continue
                source = Path(item["path"])
                if not source.exists():
                    failed.append(item["name"])
                    continue
                try:
                    destination = _unique_target(folder, item["name"])
                    shutil.copy2(source, destination)
                    copied += 1
                except Exception:
                    failed.append(item["name"])
        return {"ok": True, "copied": copied, "failed": failed, "target": str(folder)}

    def save_settings(self, body: dict) -> dict:
        data = settings.save(body)
        return {"ok": True, "settings": data}

    def rescan_root(self, body: dict) -> dict:
        return scanner.job().start(full=True, platform=settings.current_platform())


class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/" + __version__
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    # ------------------------------------------------------------------ 工具
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, payload, status: int = 200) -> None:
        self._send(status, _json_bytes(payload), "application/json; charset=utf-8")

    def _body(self) -> dict:
        length = _safe_int(self.headers.get("Content-Length"), 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    def _static(self, path: str) -> None:
        relative = path.lstrip("/") or "index.html"
        target = (STATIC_DIR / relative).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            target = STATIC_DIR / "index.html"
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in {"application/javascript", "application/json"}:
            ctype += "; charset=utf-8"
        try:
            data = target.read_bytes()
        except Exception:
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        self._send(200, data, ctype)

    # ------------------------------------------------------------------ 路由
    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        api: Api = self.server.api  # type: ignore[attr-defined]
        try:
            if route == "/api/health":
                return self._json(api.health())
            if route == "/api/stats":
                return self._json(api.stats())
            if route == "/api/selftest":
                return self._json(api.selftest())
            if route == "/api/roots":
                return self._json(api.roots())
            if route == "/api/search":
                return self._json(api.search(query))
            if route == "/api/file":
                return self._json(api.file(query))
            if route == "/api/duplicates":
                return self._json(api.duplicates())
            if route == "/api/dupes/exact":
                return self._json(api.dupes_exact())
            if route == "/api/cleanup/summary":
                return self._json(api.cleanup_summary())
            if route == "/api/progress":
                return self._json(scanner.job().snapshot())
            if route == "/api/enrich/progress":
                return self._json(enrich.job().snapshot())
            if route == "/api/key":
                return self._json(api.key_status())
            if route == "/api/settings":
                return self._json({"settings": settings.load(), "home": str(paths.home_dir()),
                                   "platform": settings.current_platform(),
                                   "platforms": platforms.all_platforms()})
            if route == "/api/changelog":
                return self._json(api.changelog())
            if route == "/api/preview":
                found = api.preview(query)
                if not found:
                    return self._send(404, b"", "image/jpeg")
                data, ctype = found
                return self._send(200, data, ctype)
            if route == "/api/media/orig":
                found = api.media_orig(query)
                if not found:
                    return self._send(404, b"", "image/jpeg")
                data, ctype = found
                return self._send(200, data, ctype)
            if route == "/api/chat/status":
                return self._json(chat.connect())
            if route == "/api/chat/sessions":
                st = chat.connect()
                return self._json({"ok": st.get("ok", False), "account": st.get("account", ""),
                                   "account_name": st.get("account_name", ""),
                                   "platform": st.get("platform", settings.current_platform()),
                                   "encrypted": st.get("encrypted", False),
                                   "hint": st.get("hint", ""),
                                   "message": st.get("message", ""), "sessions": chat.sessions()})
            if route == "/api/chat/messages":
                sid = urllib.parse.parse_qs(parsed.query).get("session", [""])[0]
                return self._json({"ok": True, "session": sid,
                                   "messages": chat.messages(sid, limit=500)})
            if route.startswith("/api/"):
                return self._json({"ok": False, "message": "未知接口"}, 404)
            return self._static(route)
        except Exception as exc:
            detail = traceback.format_exc(limit=4)
            try:
                with open(paths.log_dir() / "server.log", "a", encoding="utf-8") as fh:
                    fh.write(f"{detail}\n")
            except Exception:
                pass
            return self._json({"ok": False, "message": f"服务端错误：{exc}"}, 500)

    def do_POST(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        body = self._body()
        api: Api = self.server.api  # type: ignore[attr-defined]
        handlers = {
            "/api/scan/start": lambda: api.scan_start(body),
            "/api/scan/cancel": api.scan_cancel,
            "/api/roots/add": lambda: api.add_root(body),
            "/api/roots/remove": lambda: api.remove_root(body),
            "/api/open": lambda: api.open_file(body),
            "/api/reveal": lambda: api.reveal(body),
            "/api/copy_path": lambda: api.copy_path(body),
            "/api/export": lambda: api.export(body),
            "/api/settings": lambda: api.save_settings(body),
            "/api/platform": lambda: api.set_platform(body),
            "/api/rescan": lambda: api.rescan_root(body),
            "/api/enrich/start": lambda: api.enrich_start(body),
            "/api/enrich/ocr": lambda: api.enrich_ocr(body),
            "/api/key/extract": api.key_extract,
            "/api/qq/key/extract": lambda: api.extract_qq_key(body),
            "/api/key": lambda: api.set_key(body),
            "/api/cleanup/dupes": lambda: api.cleanup_dupes(body),
            "/api/cleanup/zero": api.cleanup_zero,
            "/api/cleanup/old": api.cleanup_old,
            "/api/cleanup/cache": api.cleanup_cache,
            "/api/shutdown": lambda: {"ok": True},
        }
        handler = handlers.get(route)
        if not handler:
            return self._json({"ok": False, "message": "未知接口"}, 404)
        try:
            result = handler()
            if route == "/api/shutdown":
                self._json(result)
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return None
            return self._json(result)
        except Exception as exc:
            return self._json({"ok": False, "message": f"操作失败：{exc}"}, 500)


def _key_watcher() -> None:
    """后台自动取图片密钥：不点按钮也能拿到。微信查看图片后 20 秒内自动捕获。"""
    import time

    while True:
        time.sleep(60)
        try:
            conf = settings.load()
            if settings.current_platform() != "wechat":
                time.sleep(240)
                continue
            if len(str(conf.get("image_key") or "")) == 32:
                time.sleep(600)
                continue
            quick = imagecrypt.detect_key_via_chat()
            if quick:
                settings.save({"image_key": quick})
                enrich.job().start(try_key=False)
                continue
            conn = db.connect()
            row = conn.execute(
                "SELECT path FROM files WHERE category='图片' AND platform='wechat' ORDER BY mtime DESC LIMIT 1"
            ).fetchone()
            conn.close()
            if not row:
                continue
            key = imagecrypt.find_image_key(Path(row["path"]), monitor_seconds=20)
            if key:
                settings.save({"image_key": key.hex()})
                enrich.job().start(try_key=False)
        except Exception:
            continue


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False


def serve(port: int = 0, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    api = Api()
    httpd = _Server((host, port), Handler)
    httpd.daemon_threads = True
    httpd.api = api  # type: ignore[attr-defined]
    threading.Thread(target=_key_watcher, name="wxs-key-watch", daemon=True).start()
    return httpd
