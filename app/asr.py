"""语音转写：本地 faster-whisper + 云端语音 API。

默认首推讯飞语音听写（每日有免费测试额度、中文效果好），也支持：
- 阿里云百炼 Qwen3-ASR-Flash（OpenAI 兼容接口）
- 任意 OpenAI 兼容 /audio/transcriptions（OpenAI、Groq、硅基流动等）
- 本地 faster-whisper（完全离线）

语音配置存在 <数据目录>/voice.json，密钥存在 <数据目录>/voice.key，
都由独立文件 + 原子写 + .bak 保护，升级安装不会丢；不会写进会被整文件
重写的 config.json。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

from . import asr_cloud, audio_transcode, db, local_whisper, voice_config, voice_secrets

AUDIO_EXTS = {".amr", ".silk", ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma"}
MAX_AUDIO_BYTES = 60 * 1024 * 1024
_lock = threading.Lock()


class AsrJob:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "running": False, "done": 0, "total": 0, "ok": 0, "failed": 0,
            "message": "", "started": 0, "finished": 0, "provider": "",
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _set(self, **fields) -> None:
        with self._lock:
            self._state.update(fields)

    def _bump(self, field: str) -> None:
        with self._lock:
            self._state[field] = int(self._state.get(field, 0)) + 1

    def start(self, limit: int = 200) -> dict:
        status = status_info()
        if not status["ready"]:
            return {"ok": False, "message": status["message"], **status}
        with self._lock:
            if self._state["running"]:
                return {"ok": True, "running": True, "message": "正在转写，请稍候", **self.snapshot()}
            self._state.update(
                running=True, done=0, total=0, ok=0, failed=0,
                message=f"准备中…（{status['provider_label']}）",
                started=time.time(), finished=0, provider=status["provider"],
            )
        threading.Thread(target=self._run, args=(max(1, min(2000, int(limit or 200))),), name="asr", daemon=True).start()
        return {"ok": True, "running": True, "message": f"已开始用{status['provider_label']}转写", **self.snapshot()}

    def _run(self, limit: int) -> None:
        try:
            with _lock:
                conn = db.connect()
                try:
                    rows = conn.execute(
                        "SELECT id, path, name, platform FROM files WHERE category='语音' AND text_len=0 ORDER BY mtime DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                finally:
                    conn.close()
                self._set(total=len(rows), message=f"共 {len(rows)} 条语音")
                for row in rows:
                    path = Path(str(row["path"]))
                    self._set(message=f"正在转写：{row['name']}")
                    if not path.is_file() or path.suffix.lower() not in AUDIO_EXTS:
                        self._bump("failed")
                        self._bump("done")
                        continue
                    try:
                        if path.stat().st_size > MAX_AUDIO_BYTES:
                            raise RuntimeError("文件超过 60MB")
                        text = transcribe(path)
                        if text.strip():
                            db.upsert_text(int(row["id"]), text.strip(), state="asr")
                            self._bump("ok")
                        else:
                            self._bump("failed")
                    except Exception:
                        self._bump("failed")
                    self._bump("done")
                self._set(message=f"完成：{self._state['ok']} 条转写成功，{self._state['failed']} 条跳过")
        except Exception as exc:
            self._set(message=f"转写失败：{exc}")
        finally:
            self._set(running=False, finished=time.time())


_JOB: AsrJob | None = None


def job() -> AsrJob:
    global _JOB
    if _JOB is None:
        _JOB = AsrJob()
    return _JOB


def model_dir(cfg: dict | None = None) -> Path:
    config = cfg or voice_config.load()
    local = config.get("local") if isinstance(config.get("local"), dict) else {}
    configured = str(local.get("model_dir") or "").strip()
    if configured:
        return Path(configured)
    override = os.environ.get("CHATSEEK_ASR_MODEL") or ""
    if override:
        return Path(override)
    return local_whisper.model_dir("small")


def _local_info(cfg: dict) -> dict:
    folder = model_dir(cfg)
    size = local_whisper.model_size_from_path(folder)
    info = local_whisper.status(size, folder)
    return {
        "installed": info["runtime_ready"],
        "model": str(folder),
        "model_exists": info["model_exists"],
        "ready": info["ready"],
        "error": "",
        "runtime": info["runtime"],
        "root": info["root"],
        "install": info["state"],
    }


def status_info() -> dict:
    cfg = voice_config.load()
    provider = str(cfg.get("provider") or "xfyun")
    secrets = voice_secrets.read()
    local = _local_info(cfg)
    ready = False
    message = ""
    if provider == "xfyun":
        block = cfg.get("xfyun") or {}
        sec = secrets.get("xfyun") or {}
        missing = [
            label
            for label, value in (
                ("AppID", block.get("app_id")),
                ("APIKey", sec.get("api_key")),
                ("APISecret", sec.get("api_secret")),
            )
            if not str(value or "").strip()
        ]
        ready = not missing
        message = (
            "已就绪：讯飞语音听写（每日有免费测试额度，音频会上传到讯飞）"
            if ready
            else "讯飞还差：" + "、".join(missing) + "。点「语音模型设置」填写"
        )
    elif provider == "qwen":
        block = cfg.get("qwen") or {}
        sec = secrets.get("qwen") or {}
        ready = bool(str(sec.get("api_key") or "").strip())
        message = (
            f"已就绪：阿里云百炼 {block.get('model') or 'qwen3-asr-flash'}（音频会上传到阿里云）"
            if ready
            else "阿里云百炼还差：API Key。点「语音模型设置」填写"
        )
    elif provider == "openai":
        block = cfg.get("openai") or {}
        sec = secrets.get("openai") or {}
        base = str(block.get("base_url") or "")
        ready = bool(str(sec.get("api_key") or "").strip()) or "127.0.0.1" in base or "localhost" in base
        message = (
            f"已就绪：OpenAI 兼容接口 {block.get('model') or 'whisper-1'}"
            if ready
            else "OpenAI 兼容接口还差：API Key（本地服务可留空）。点「语音模型设置」填写"
        )
    else:
        ready = bool(local["ready"])
        if not local["installed"]:
            message = "本地语音运行时还没安装：点「语音模型设置 → 一键安装本地 Whisper」，会自动装好运行时和模型"
        elif not local["model_exists"]:
            message = f"缺少本地模型：点「一键安装本地 Whisper」，或把模型放到 {local['model']}"
        else:
            message = f"已就绪：{Path(local['model']).name}（只在本机转写，不上传语音）"
    return {
        "ok": True,
        "provider": provider,
        "provider_label": voice_config.PROVIDER_LABELS.get(provider, provider),
        "ready": ready,
        "message": message,
        "model": local["model"],
        "installed": local["installed"],
        "local": local,
        "config_path": str(voice_config.config_file()),
        "key_path": str(voice_secrets.key_file()),
        "secrets": voice_secrets.presence(),
        "error": local["error"],
    }


def public_config() -> dict:
    data = voice_config.public_config()
    data["secrets"] = voice_secrets.presence()
    data["status"] = status_info()
    data["local_install"] = local_install_status()
    data["hint"] = "配置保存在安装目录的 data 文件夹，升级 / 覆盖安装会保留；密钥用 Windows 当前用户 DPAPI 加密。"
    return data


def save_config(payload: dict) -> dict:
    config_patch = payload.get("config") if isinstance(payload.get("config"), dict) else payload
    secrets_patch = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else {}
    cfg = voice_config.save(config_patch or {})
    if secrets_patch:
        voice_secrets.write(secrets_patch)
    data = public_config()
    data["ok"] = True
    data["message"] = "已保存"
    data["provider"] = cfg.get("provider")
    return data


def clear_secrets() -> dict:
    voice_secrets.clear()
    data = public_config()
    data["message"] = "已清除本机保存的语音 API 密钥"
    return data


def local_install_status() -> dict:
    snapshot = local_whisper.job().snapshot()
    cfg = voice_config.load()
    folder = Path(str(snapshot.get("model") or model_dir(cfg)))
    size = str(snapshot.get("model_size") or local_whisper.model_size_from_path(folder))
    data = local_whisper.status(size, folder)
    data["job"] = snapshot
    data["model_sizes"] = [
        {"id": key, "label": label, "bytes": local_whisper.MODEL_REPOS[key][1]}
        for key, label in local_whisper.MODEL_LABELS.items()
    ]
    return data


def install_local(model_size: str = "small") -> dict:
    data = local_whisper.start_install(model_size)
    data["install"] = local_install_status()
    return data


def test_config(payload: dict) -> dict:
    current = voice_config.load()
    patch = payload.get("config") if isinstance(payload.get("config"), dict) else payload
    cfg = voice_config._merge(current, patch or {})
    stored = voice_secrets.read()
    provided = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else {}
    secrets: dict[str, dict[str, str]] = {}
    for provider, fields in voice_secrets.SECRET_FIELDS.items():
        secrets[provider] = dict(stored.get(provider) or {})
        source = provided.get(provider) if isinstance(provided.get(provider), dict) else {}
        for field in fields:
            value = str(source.get(field) or "").strip()
            if value:
                secrets[provider][field] = value
    provider = str(cfg.get("provider") or "xfyun")
    language = str(cfg.get("language") or "zh")
    if provider == "local":
        info = _local_info(cfg)
        if info["ready"]:
            local_cfg = cfg.get("local") if isinstance(cfg.get("local"), dict) else {}
            try:
                local_whisper.check_model(
                    Path(info["model"]),
                    str(local_cfg.get("device") or "cpu"),
                    str(local_cfg.get("compute_type") or "int8"),
                )
            except Exception as exc:
                return {"ok": False, "message": str(exc)}
            return {"ok": True, "message": f"本地模型可以加载：{info['model']}；点「转写未识别语音」可实测"}
        if not info["installed"]:
            return {"ok": False, "message": "本地运行时还没安装，请点「一键安装本地 Whisper」"}
        return {"ok": False, "message": f"模型目录不存在：{info['model']}"}
    block = cfg.get(provider) if isinstance(cfg.get(provider), dict) else {}
    return asr_cloud.test(provider, block, secrets.get(provider) or {}, language)


def _transcribe_local(path: Path, cfg: dict) -> str:
    local = cfg.get("local") if isinstance(cfg.get("local"), dict) else {}
    folder = model_dir(cfg)
    return local_whisper.transcribe(
        path,
        folder,
        str(local.get("device") or "cpu"),
        str(local.get("compute_type") or "int8"),
        str(cfg.get("language") or "zh"),
    )


def transcribe(path: Path) -> str:
    cfg = voice_config.load()
    provider = str(cfg.get("provider") or "xfyun")
    language = str(cfg.get("language") or "zh")
    if provider == "local":
        return _transcribe_local(path, cfg)
    pcm = audio_transcode.pcm16k(path, max_seconds=60)
    secrets = voice_secrets.read()
    block = cfg.get(provider) if isinstance(cfg.get(provider), dict) else {}
    secret = secrets.get(provider) or {}
    if provider == "xfyun":
        return asr_cloud.xfyun_transcribe(pcm, block, secret, language)
    if provider == "qwen":
        return asr_cloud.qwen_transcribe(pcm, block, secret, language)
    if provider == "openai":
        return asr_cloud.openai_transcribe(pcm, block, secret, language)
    raise asr_cloud.AsrError(f"未知的语音服务：{provider}")
