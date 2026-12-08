"""本地 faster-whisper 一键安装与独立运行时。

安装目录固定在 <数据目录>/local-whisper，不写 C 盘，也不依赖用户自己装 Python：

  local-whisper/
    runtime/                 embedded Python 3.11 + faster-whisper
    models/faster-whisper-small/
    downloads/               安装缓存
    transcribe_worker.py     独立转写进程
    install-state.json       最近一次安装状态

打包后的 ChatSeek 后端是 PyInstaller 单文件环境，不能直接 pip install；这里
下载官方 Windows embeddable Python，把依赖装进 runtime/Lib/site-packages，
再用子进程调用，避免污染应用自身，也避免更新时把运行时一起覆盖。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from . import paths

ROOT_NAME = "local-whisper"
PY_VERSION = "3.11.9"
PY_TAG = "python311"
PY_EMBED_URLS = [
    f"https://registry.npmmirror.com/-/binary/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip",
    f"https://mirrors.huaweicloud.com/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip",
    f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip",
]
GET_PIP_URLS = [
    "https://bootstrap.pypa.io/get-pip.py",
    "https://registry.npmmirror.com/-/binary/pypi/get-pip.py",
]
PIP_INDEXES = [
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://pypi.org/simple",
]
WHISPER_VERSION = "1.2.0"

# repo, 约大小（用于进度条；真实大小以 HEAD 为准）
MODEL_REPOS: dict[str, tuple[str, int]] = {
    "tiny": ("Systran/faster-whisper-tiny", 75 * 1024 * 1024),
    "base": ("Systran/faster-whisper-base", 145 * 1024 * 1024),
    "small": ("Systran/faster-whisper-small", 461 * 1024 * 1024),
}
MODEL_LABELS = {"tiny": "tiny（最快，约 75MB）", "base": "base（约 145MB）", "small": "small（推荐，约 460MB）"}
MODEL_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
HF_ENDPOINT = "https://hf-mirror.com"

WORKER_SOURCE = r'''"""ChatSeek 本地 faster-whisper 独立转写进程。"""
from __future__ import annotations
import argparse
import json
import os
import sys


def emit(payload):
    print(json.dumps(payload, ensure_ascii=False))
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check", "transcribe"])
    parser.add_argument("--model", required=True)
    parser.add_argument("--audio", default="")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--compute", default="int8")
    parser.add_argument("--language", default="zh")
    args = parser.parse_args()
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        emit({"ok": False, "message": "faster-whisper 运行时不可用：" + str(exc)})
        return 2
    try:
        model = WhisperModel(args.model, device=args.device, compute_type=args.compute)
        if args.command == "check":
            emit({"ok": True, "message": "本地模型可以加载", "model": args.model})
            return 0
        kwargs = {"vad_filter": True, "beam_size": 1}
        if args.language in ("zh", "en"):
            kwargs["language"] = args.language
        segments, info = model.transcribe(args.audio, **kwargs)
        text = "".join(segment.text for segment in segments).strip()
        emit({"ok": True, "text": text, "language": getattr(info, "language", "")})
        return 0
    except Exception as exc:
        emit({"ok": False, "message": "本地转写失败：" + str(exc)})
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
'''


class LocalWhisperError(RuntimeError):
    pass


def root_dir() -> Path:
    return paths.home_dir() / ROOT_NAME


def runtime_dir() -> Path:
    return root_dir() / "runtime"


def downloads_dir() -> Path:
    return root_dir() / "downloads"


def worker_file() -> Path:
    return root_dir() / "transcribe_worker.py"


def state_file() -> Path:
    return root_dir() / "install-state.json"


def model_dir(size: str = "small") -> Path:
    size = size if size in MODEL_REPOS else "small"
    return root_dir() / "models" / f"faster-whisper-{size}"


def python_exe() -> Path:
    return runtime_dir() / "python.exe"


def _ready_marker() -> Path:
    return runtime_dir() / ".chatseek-ready"


def _read_state() -> dict[str, Any]:
    try:
        data = json.loads(state_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_state(data: dict[str, Any]) -> None:
    try:
        root_dir().mkdir(parents=True, exist_ok=True)
        tmp = state_file().with_name(state_file().name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, state_file())
    except Exception:
        pass


def _model_ready(folder: Path) -> bool:
    try:
        return (folder / "model.bin").is_file() and (folder / "model.bin").stat().st_size > 1024 * 1024
    except OSError:
        return False


def _runtime_ready() -> bool:
    try:
        if not python_exe().is_file() or not _ready_marker().is_file():
            return False
        site = runtime_dir() / "Lib" / "site-packages"
        return (site / "faster_whisper").is_dir()
    except OSError:
        return False


def status(model_size: str = "small", folder: Path | None = None) -> dict[str, Any]:
    size = model_size if model_size in MODEL_REPOS else "small"
    folder = Path(folder) if folder else model_dir(size)
    runtime = _runtime_ready()
    model_ok = _model_ready(folder)
    state = _read_state()
    if state.get("running") and not bool(state.get("finished")):
        # 后端重启后线程已经不在了，把遗留的 running 标成中断，允许用户重试。
        if time.time() - float(state.get("heartbeat") or 0) > 300:
            state["running"] = False
            state["message"] = "上次安装未完成，可重新点击一键安装"
            _write_state(state)
    return {
        "ok": True,
        "root": str(root_dir()),
        "runtime": str(runtime_dir()),
        "python": str(python_exe()),
        "worker": str(worker_file()),
        "model": str(folder),
        "model_size": size,
        "model_label": MODEL_LABELS.get(size, size),
        "runtime_ready": runtime,
        "model_exists": model_ok,
        "ready": runtime and model_ok,
        "installed": runtime and model_ok,
        "state": state,
    }


def model_size_from_path(folder: str | Path) -> str:
    name = Path(folder).name.lower()
    for size in MODEL_REPOS:
        if name.endswith(size):
            return size
    return "small"


def _job_snapshot() -> dict[str, Any]:
    return _read_state()


class InstallJob:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._hb_thread: threading.Thread | None = None
        self._hb_stop = threading.Event()
        self._state: dict[str, Any] = _read_state()
        self._last_heartbeat = 0.0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self._state)
        if data.get("running"):
            info = status(str(data.get("model_size") or "small"))
            data.update(info)
            if not bool((info.get("state") or {}).get("running")):
                data["running"] = False
                data["message"] = (info.get("state") or {}).get("message") or data.get("message")
        return data

    def _set(self, **fields: Any) -> None:
        with self._lock:
            self._state.update(fields)
            self._state["heartbeat"] = time.time()
            data = dict(self._state)
        _write_state(data)

    def _heartbeat(self) -> None:
        while not self._hb_stop.wait(5):
            with self._lock:
                if not self._state.get("running"):
                    return
                self._state["heartbeat"] = time.time()
                data = dict(self._state)
            _write_state(data)

    def start(self, model_size: str = "small") -> dict[str, Any]:
        size = model_size if model_size in MODEL_REPOS else "small"
        with self._lock:
            busy = bool(self._state.get("running"))
            if not busy:
                self._state = {
                    "running": True, "ok": False, "stage": "prepare", "message": "准备安装…",
                    "percent": 0, "model_size": size, "model": str(model_dir(size)),
                    "started": time.time(), "finished": 0, "heartbeat": time.time(),
                    "error": "", "log": "",
                }
                data = dict(self._state)
                _write_state(data)
                self._hb_stop = threading.Event()
                self._thread = threading.Thread(target=self._run, args=(size,), name="local-whisper-install", daemon=True)
                self._thread.start()
                self._hb_thread = threading.Thread(target=self._heartbeat, name="local-whisper-heartbeat", daemon=True)
                self._hb_thread.start()
        if busy:
            return {"ok": True, "running": True, "message": "本地语音正在安装，请稍候", **self.snapshot()}
        return {"ok": True, "running": True, "message": "已开始安装本地 Whisper", **self.snapshot()}

    def _run(self, size: str) -> None:
        try:
            self._install(size)
            with self._lock:
                self._state.update(
                    running=False, ok=True, stage="done", percent=100,
                    message=f"本地 Whisper 已就绪：{model_dir(size)}",
                    finished=time.time(), model=str(model_dir(size)),
                )
                data = dict(self._state)
            _write_state(data)
        except Exception as exc:
            with self._lock:
                self._state.update(
                    running=False, ok=False, stage="error",
                    message=f"安装失败：{exc}", error=str(exc), finished=time.time(),
                )
                data = dict(self._state)
            _write_state(data)
        finally:
            self._hb_stop.set()

    def _install(self, size: str) -> None:
        root_dir().mkdir(parents=True, exist_ok=True)
        downloads_dir().mkdir(parents=True, exist_ok=True)
        self._set(stage="prepare", percent=1, message=f"安装目录：{root_dir()}")
        self._ensure_runtime()
        worker_file().write_text(WORKER_SOURCE, encoding="utf-8")
        self._download_model(size)
        # 安装完成后把默认模型目录写进 voice.json；仍由 voice_config 原子写和备份。
        try:
            from . import voice_config

            voice_config.save({"local": {"model_dir": str(model_dir(size))}})
        except Exception:
            pass
        self._set(stage="verify", percent=99, message="校验本地模型…")
        if not _model_ready(model_dir(size)):
            raise LocalWhisperError("模型文件校验失败，请检查网络后重试")
        self._set(stage="done", percent=100, message="本地 Whisper 安装完成")

    def _ensure_runtime(self) -> None:
        if _runtime_ready():
            self._set(percent=35, message="本地运行时已存在，跳过 Python 安装")
            return
        runtime_dir().mkdir(parents=True, exist_ok=True)
        # 半成品 runtime 直接重建，避免 _pth 或 pip 状态互相污染。
        if python_exe().exists() and not _ready_marker().exists():
            shutil.rmtree(runtime_dir(), ignore_errors=True)
            runtime_dir().mkdir(parents=True, exist_ok=True)
        self._set(stage="python", percent=3, message="下载嵌入式 Python 3.11…")
        archive = downloads_dir() / f"python-{PY_VERSION}-embed-amd64.zip"
        self._download_file_any(PY_EMBED_URLS, archive, 3, 14, "Python 运行时")
        self._set(stage="python", percent=15, message="解压 Python 运行时…")
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(runtime_dir())
        if not python_exe().is_file():
            raise LocalWhisperError("Python 运行时解压后缺少 python.exe")
        self._prepare_pth()
        (runtime_dir() / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
        self._set(stage="pip", percent=18, message="准备 pip…")
        get_pip = downloads_dir() / "get-pip.py"
        self._download_file_any(GET_PIP_URLS, get_pip, 3, 4, "pip")
        self._run_python([str(get_pip), "--no-warn-script-location", "--target", str(runtime_dir() / "Lib" / "site-packages")], "安装 pip", 18, 26)
        self._set(stage="deps", percent=27, message="安装 faster-whisper（约 1-3 分钟）…")
        last_error = ""
        for index, mirror in enumerate(PIP_INDEXES):
            try:
                self._run_python(
                    ["-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--upgrade",
                     "--target", str(runtime_dir() / "Lib" / "site-packages"), "-i", mirror,
                     f"faster-whisper=={WHISPER_VERSION}", "requests"],
                    "安装 faster-whisper",
                    27 + index * 5,
                    34 + index * 5,
                )
                last_error = ""
                break
            except Exception as exc:
                last_error = str(exc)
                self._set(message=f"pip 源失败，换下一个源重试…（{mirror}）")
        if last_error:
            raise LocalWhisperError(f"faster-whisper 安装失败：{last_error}")
        _ready_marker().write_text(json.dumps({"python": PY_VERSION, "faster_whisper": WHISPER_VERSION}), encoding="utf-8")
        self._set(percent=45, message="本地运行时安装完成")

    def _prepare_pth(self) -> None:
        files = list(runtime_dir().glob("python*._pth"))
        if not files:
            return
        for path in files:
            lines = [line.rstrip("\r\n") for line in path.read_text(encoding="utf-8", errors="replace").splitlines()]
            kept = [line for line in lines if line.strip() not in ("#import site", "import site", "Lib\\site-packages", "Lib/site-packages")]
            kept.extend(["Lib\\site-packages", "import site"])
            path.write_text("\r\n".join(kept) + "\r\n", encoding="utf-8")

    def _run_python(self, args: list[str], label: str, start: int, end: int) -> None:
        python = python_exe()
        if not python.is_file():
            raise LocalWhisperError("Python 运行时不存在")
        env = _worker_env()
        cmd = [str(python), *args]
        proc = subprocess.Popen(
            cmd, cwd=str(runtime_dir()), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        tail: list[str] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            text = line.strip()
            if not text:
                continue
            tail.append(text)
            tail = tail[-5:]
            self._set(stage="pip" if "pip" in label else "python", message=f"{label}：{text[:160]}",
                      percent=min(end, start + 1))
        code = proc.wait()
        if code != 0:
            raise LocalWhisperError(f"{label}失败（退出码 {code}）：" + " | ".join(tail[-3:]))

    def _download_model(self, size: str) -> None:
        repo, expected = MODEL_REPOS[size]
        target = model_dir(size)
        target.mkdir(parents=True, exist_ok=True)
        sizes: dict[str, int] = {}
        total = 0
        self._set(stage="model", percent=46, message="读取模型文件清单…")
        for name in MODEL_FILES:
            url = f"{HF_ENDPOINT}/{repo}/resolve/main/{name}"
            length = _remote_size(url)
            sizes[name] = length
            total += length
        expected_total = total or expected
        done = 0
        for name in MODEL_FILES:
            url = f"{HF_ENDPOINT}/{repo}/resolve/main/{name}"
            dest = target / name
            self._set(stage="model", message=f"下载模型 {name}…")
            before = dest.stat().st_size if dest.exists() else 0
            def progress(current: int, _total: int, *, _name=name) -> None:
                nonlocal done
                pct = 46 + int((done + current) / max(1, expected_total) * 52)
                self._set(percent=min(98, pct), message=f"下载模型 {_name}：{current // (1024 * 1024)}MB")
            _download_resume(url, dest, progress)
            after = dest.stat().st_size if dest.exists() else 0
            done += max(0, after)
            if after < 1024 and name != "vocabulary.txt":
                raise LocalWhisperError(f"模型文件 {name} 下载不完整")
        self._set(percent=99, message="模型下载完成，准备校验…")

    def _download_file_any(self, urls: list[str], dest: Path, start: int, end: int, label: str) -> None:
        last = ""
        for url in urls:
            try:
                self._set(stage="download", percent=start, message=f"下载{label}…")
                _download_resume(url, dest, lambda cur, total: self._set(
                    percent=min(end, start + int(cur / max(1, total) * (end - start))),
                    message=f"下载{label}：{cur // (1024 * 1024)}MB",
                ))
                return
            except Exception as exc:
                last = str(exc)
        raise LocalWhisperError(f"{label}下载失败：{last}")


def _worker_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "HF_ENDPOINT": HF_ENDPOINT,
        "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    })
    return env


def _remote_size(url: str) -> int:
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "ChatSeek/2.6"})
        with urllib.request.urlopen(req, timeout=30) as response:
            value = response.headers.get("Content-Length") or "0"
            return int(value)
    except Exception:
        return 0


def _download_resume(
    url: str,
    dest: Path,
    progress: Callable[[int, int], None],
    attempts: int = 4,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last_error = ""
    for attempt in range(1, attempts + 1):
        try:
            existing = part.stat().st_size if part.exists() else 0
            headers = {"User-Agent": "ChatSeek/2.6"}
            if existing:
                headers["Range"] = f"bytes={existing}-"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=90) as response:
                status = getattr(response, "status", 200)
                if status == 200 and existing:
                    existing = 0
                    part.write_bytes(b"")
                total_header = response.headers.get("Content-Range") or ""
                total = 0
                if "/" in total_header:
                    try:
                        total = int(total_header.rsplit("/", 1)[1])
                    except ValueError:
                        total = 0
                if not total:
                    try:
                        total = existing + int(response.headers.get("Content-Length") or 0)
                    except ValueError:
                        total = 0
                current = existing
                with part.open("ab") as handle:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        handle.write(chunk)
                        current += len(chunk)
                        progress(current, total or current)
            if dest.exists() and dest.stat().st_size == part.stat().st_size:
                part.unlink(missing_ok=True)
                return
            os.replace(part, dest)
            return
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and part.exists():
                part.unlink(missing_ok=True)
                last_error = "断点范围失效，已重新下载"
            else:
                last_error = f"HTTP {exc.code}"
        except Exception as exc:
            last_error = str(exc)
        if attempt < attempts:
            time.sleep(min(6, attempt * 2))
    raise LocalWhisperError(f"下载失败：{last_error}")


_JOB: InstallJob | None = None
_JOB_LOCK = threading.Lock()


def job() -> InstallJob:
    global _JOB
    with _JOB_LOCK:
        if _JOB is None:
            _JOB = InstallJob()
        return _JOB


def start_install(model_size: str = "small") -> dict[str, Any]:
    return job().start(model_size)


def install_status() -> dict[str, Any]:
    size = str(job().snapshot().get("model_size") or "small")
    return status(size)


def _load_json_output(text: str) -> dict[str, Any]:
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
                if isinstance(data, dict):
                    return data
            except Exception:
                continue
    return {}


def run_worker(args: list[str], timeout: float = 600) -> dict[str, Any]:
    python = python_exe()
    worker = worker_file()
    if not python.is_file() or not worker.is_file():
        raise LocalWhisperError("本地 Whisper 运行时尚未安装")
    cmd = [str(python), str(worker), *args]
    try:
        proc = subprocess.run(
            cmd, cwd=str(root_dir()), env=_worker_env(),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise LocalWhisperError("本地转写超时，请缩短语音或换 small/tiny 模型") from exc
    data = _load_json_output(proc.stdout or "")
    if proc.returncode != 0 or not data.get("ok"):
        detail = str(data.get("message") or (proc.stderr or "").strip()[-500:] or "未知错误")
        raise LocalWhisperError(detail)
    return data


def check_model(folder: Path, device: str = "cpu", compute: str = "int8") -> dict[str, Any]:
    return run_worker(["check", "--model", str(folder), "--device", device, "--compute", compute], timeout=180)


def transcribe(path: Path, folder: Path, device: str = "cpu", compute: str = "int8", language: str = "zh") -> str:
    data = run_worker(
        ["transcribe", "--model", str(Path(folder).resolve()), "--audio", str(Path(path).resolve()),
         "--device", device, "--compute", compute, "--language", language],
        timeout=600,
    )
    return str(data.get("text") or "").strip()
