"""云端语音识别适配：讯飞听写、阿里云百炼 Qwen-ASR、OpenAI 兼容 Whisper。

所有请求都只从本机发出，音频不落第三方磁盘；密钥由 voice_secrets 管理，
不写日志、不回传给前端。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from email.utils import formatdate
from typing import Any

from . import audio_transcode

USER_AGENT = "ChatSeek/2.5 (+local desktop)"


class AsrError(Exception):
    pass


# ---------------------------------------------------------------- 通用 HTTP


def _http_json(url: str, payload: dict, headers: dict, timeout: float = 60) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("User-Agent", USER_AGENT)
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:800]
        raise AsrError(f"服务返回 HTTP {exc.code}：{_error_text(detail)}") from exc
    except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
        raise AsrError(f"连接语音服务失败：{exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception as exc:
        raise AsrError("语音服务返回的不是 JSON，请检查 Base URL 是否填错") from exc
    if not isinstance(data, dict):
        raise AsrError("语音服务返回格式异常")
    return data


def _http_multipart(url: str, fields: dict[str, str], file_field: str, filename: str, content: bytes, headers: dict, timeout: float = 90) -> dict:
    boundary = f"----ChatSeek{uuid.uuid4().hex}"
    lines: list[bytes] = []
    for key, value in fields.items():
        lines.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode("utf-8"))
    lines.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
        "Content-Type: audio/wav\r\n\r\n".encode("utf-8")
    )
    lines.append(content)
    lines.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(lines)
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    request.add_header("User-Agent", USER_AGENT)
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:800]
        raise AsrError(f"服务返回 HTTP {exc.code}：{_error_text(detail)}") from exc
    except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
        raise AsrError(f"连接语音服务失败：{exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception as exc:
        raise AsrError("语音服务返回的不是 JSON，请检查 Base URL 是否填错") from exc
    if not isinstance(data, dict):
        raise AsrError("语音服务返回格式异常")
    return data


def _error_text(raw: str) -> str:
    try:
        data = json.loads(raw)
    except Exception:
        return raw
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or raw)
        if isinstance(error, str):
            return error
        for key in ("message", "msg", "error_msg"):
            if data.get(key):
                return str(data[key])
    return raw[:300]


def _join(base: str, path: str) -> str:
    base = str(base or "").strip().rstrip("/")
    if not base:
        raise AsrError("Base URL 不能为空")
    if base.endswith(path):
        return base
    return base + path


# ---------------------------------------------------------------- 讯飞听写


def _xfyun_url(endpoint: str, api_key: str, api_secret: str) -> str:
    parsed = urllib.parse.urlparse(endpoint)
    host = parsed.netloc
    path = parsed.path or "/v2/iat"
    date = formatdate(timeval=None, localtime=False, usegmt=True)
    origin = f"host: {host}\ndate: {date}\nGET {path} HTTP/1.1"
    signature = base64.b64encode(
        hmac.new(api_secret.encode("utf-8"), origin.encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")
    auth_origin = (
        f'api_key="{api_key}", algorithm="hmac-sha256", headers="host date request-line", '
        f'signature="{signature}"'
    )
    authorization = base64.b64encode(auth_origin.encode("utf-8")).decode("ascii")
    query = urllib.parse.urlencode(
        {"authorization": authorization, "date": date, "host": host},
        quote_via=urllib.parse.quote,
    )
    return f"{parsed.scheme}://{host}{path}?{query}"


def _xfyun_business(cfg: dict, language: str) -> dict:
    lang = str(language or "zh").lower()
    if lang == "en":
        language_value = "en_us"
        accent = "mandarin"
    else:
        language_value = "zh_cn"
        accent = str(cfg.get("accent") or "mandarin")
    return {
        "language": language_value,
        "domain": str(cfg.get("domain") or "iat"),
        "accent": accent,
        "eos": 2000,
        "ptt": 1,
        "nunum": 1,
    }


def xfyun_transcribe(pcm: bytes, cfg: dict, secrets: dict, language: str = "zh", timeout: float = 90) -> str:
    try:
        import websocket
    except Exception as exc:
        raise AsrError("缺少 websocket-client 组件，无法调用讯飞接口") from exc
    app_id = str(cfg.get("app_id") or "").strip()
    api_key = str(secrets.get("api_key") or "").strip()
    api_secret = str(secrets.get("api_secret") or "").strip()
    if not (app_id and api_key and api_secret):
        raise AsrError("讯飞需要 AppID、APIKey、APISecret 三项")
    url = _xfyun_url(str(cfg.get("endpoint") or "wss://iat-api.xfyun.cn/v2/iat"), api_key, api_secret)
    business = _xfyun_business(cfg, language)
    if not pcm:
        pcm = audio_transcode.silence(0.3)
    chunks = [pcm[i : i + 1280] for i in range(0, len(pcm), 1280)] or [b""]
    text = ""
    try:
        ws = websocket.create_connection(url, timeout=timeout, enable_multithread=False)
    except Exception as exc:
        message = str(exc)
        if "401" in message or "403" in message:
            raise AsrError("讯飞鉴权失败：检查 AppID / APIKey / APISecret，或控制台 IP 白名单") from exc
        raise AsrError(f"连接讯飞失败：{exc}") from exc
    try:
        for index, chunk in enumerate(chunks):
            status = 0 if index == 0 else (2 if index == len(chunks) - 1 else 1)
            frame: dict[str, Any] = {
                "data": {
                    "status": status,
                    "format": "audio/L16;rate=16000",
                    "encoding": "raw",
                    "audio": base64.b64encode(chunk).decode("ascii"),
                }
            }
            if index == 0:
                frame["common"] = {"app_id": app_id}
                frame["business"] = business
            ws.send(json.dumps(frame, ensure_ascii=False))
            if index < len(chunks) - 1:
                time.sleep(0.04)
        if len(chunks) == 1:
            ws.send(json.dumps({"data": {"status": 2}}, ensure_ascii=False))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = ws.recv()
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", "replace")
            try:
                message = json.loads(raw)
            except Exception:
                continue
            code = int(message.get("code") or 0)
            if code:
                raise AsrError(_xfyun_error(code, str(message.get("message") or "")))
            data = message.get("data") or {}
            result = data.get("result") or {}
            for sentence in result.get("ws") or []:
                for word in sentence.get("cw") or []:
                    text += str(word.get("w") or "")
            if int(data.get("status") or 0) == 2:
                break
        return text.strip()
    except AsrError:
        raise
    except Exception as exc:
        raise AsrError(f"讯飞识别中断：{exc}") from exc
    finally:
        try:
            ws.close()
        except Exception:
            pass


def _xfyun_error(code: int, message: str) -> str:
    hints = {
        10005: "AppID 未授权或未开通语音听写",
        10006: "音频参数不合法",
        10007: "采样率不合法",
        10009: "输入音频数据非法",
        10114: "音频超过 60 秒",
        10160: "请求格式非法",
        10163: "缺少参数或参数不合法",
        11200: "该语种 / 方言未授权",
    }
    hint = hints.get(code)
    return f"讯飞返回 {code}：{hint or message or '识别失败'}"


# ---------------------------------------------------------------- 阿里云百炼


def _qwen_text(payload: dict) -> str:
    choices = payload.get("choices") or []
    if not choices:
        raise AsrError(_error_text(json.dumps(payload, ensure_ascii=False)))
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or ""))
            else:
                parts.append(str(item))
        return "".join(parts).strip()
    return str(content or "").strip()


def qwen_transcribe(pcm: bytes, cfg: dict, secrets: dict, language: str = "zh", timeout: float = 90) -> str:
    api_key = str(secrets.get("api_key") or "").strip()
    if not api_key:
        raise AsrError("阿里云百炼需要 API Key")
    base = str(cfg.get("base_url") or "https://dashscope.aliyuncs.com/compatible-mode/v1")
    model = str(cfg.get("model") or "qwen3-asr-flash").strip()
    data_uri = "data:audio/wav;base64," + base64.b64encode(audio_transcode.wav_bytes(pcm or audio_transcode.silence(0.3))).decode("ascii")
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [{"type": "input_audio", "input_audio": {"data": data_uri}}],
            }
        ],
        "stream": False,
        "asr_options": {"enable_itn": True},
    }
    if language in ("zh", "en"):
        payload["asr_options"]["language"] = language
    data = _http_json(
        _join(base, "/chat/completions"),
        payload,
        {"Authorization": f"Bearer {api_key}"},
        timeout=timeout,
    )
    return _qwen_text(data)


# ---------------------------------------------------------------- OpenAI 兼容


def openai_transcribe(pcm: bytes, cfg: dict, secrets: dict, language: str = "zh", timeout: float = 90) -> str:
    api_key = str(secrets.get("api_key") or "").strip()
    base = str(cfg.get("base_url") or "https://api.openai.com/v1")
    model = str(cfg.get("model") or "whisper-1").strip()
    if not api_key and "127.0.0.1" not in base and "localhost" not in base:
        raise AsrError("这个接口需要 API Key")
    fields = {"model": model, "response_format": "json"}
    if language in ("zh", "en"):
        fields["language"] = language
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    data = _http_multipart(
        _join(base, "/audio/transcriptions"),
        fields,
        "file",
        "voice.wav",
        audio_transcode.wav_bytes(pcm or audio_transcode.silence(0.3)),
        headers,
        timeout=timeout,
    )
    text = data.get("text")
    if isinstance(text, str):
        return text.strip()
    results = data.get("results")
    if isinstance(results, list) and results:
        return str(results[0].get("text") or "").strip()
    raise AsrError(_error_text(json.dumps(data, ensure_ascii=False)))


# ---------------------------------------------------------------- 测试


def test(provider: str, cfg: dict, secrets: dict, language: str = "zh") -> dict:
    pcm = audio_transcode.silence(0.8)
    started = time.time()
    try:
        if provider == "xfyun":
            text = xfyun_transcribe(pcm, cfg, secrets, language, timeout=30)
        elif provider == "qwen":
            text = qwen_transcribe(pcm, cfg, secrets, language, timeout=30)
        elif provider == "openai":
            text = openai_transcribe(pcm, cfg, secrets, language, timeout=30)
        else:
            raise AsrError("本地模型请直接点「转写未识别语音」验证")
        elapsed = round((time.time() - started) * 1000)
        return {
            "ok": True,
            "message": f"连接成功（{elapsed} ms）" + ("，静音测试未返回文字，属正常" if not text else ""),
            "elapsed_ms": elapsed,
            "sample": text[:60],
        }
    except Exception as exc:
        message = str(exc) if isinstance(exc, AsrError) else f"{type(exc).__name__}: {exc}"
        return {"ok": False, "message": message}
