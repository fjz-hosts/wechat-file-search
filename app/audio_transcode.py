"""把语音消息统一转成 16k / 16bit / 单声道 PCM。

微信 / QQ 的语音格式很杂：QQ 常见 .amr，部分新版是 .silk，其它还有 mp3 / m4a。
云端识别接口通常只收 pcm / wav / mp3，所以先在本地解码、重采样，再发出去。

优先用 PyAV（安装包已带），不依赖系统 ffmpeg；解不了的格式会给出明确提示。
"""
from __future__ import annotations

import io
import wave
from pathlib import Path

SAMPLE_RATE = 16000
MAX_SECONDS = 60


class AudioError(Exception):
    pass


def pcm16k(path: str | Path, max_seconds: int = MAX_SECONDS) -> bytes:
    source = Path(path)
    if not source.is_file():
        raise AudioError(f"语音文件不存在：{source}")
    try:
        import av
    except Exception as exc:
        raise AudioError("缺少音频解码组件 PyAV，无法转写这条语音") from exc
    chunks: list[bytes] = []
    try:
        with av.open(str(source)) as container:
            if not container.streams.audio:
                raise AudioError("这个文件里没有音频轨道")
            stream = container.streams.audio[0]
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(stream):
                for item in resampler.resample(frame):
                    chunks.append(bytes(item.planes[0]))
            for item in resampler.resample(None):
                chunks.append(bytes(item.planes[0]))
    except AudioError:
        raise
    except Exception as exc:
        raise AudioError(f"音频解码失败（{source.suffix or '未知格式'}）：{exc}") from exc
    data = b"".join(chunks)
    limit = SAMPLE_RATE * 2 * max(1, int(max_seconds))
    return data[:limit]


def wav_bytes(pcm: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(SAMPLE_RATE)
        fh.writeframes(pcm)
    return buffer.getvalue()


def seconds(pcm: bytes) -> float:
    return len(pcm) / float(SAMPLE_RATE * 2)


def silence(seconds_value: float = 0.6) -> bytes:
    return b"\x00\x00" * int(SAMPLE_RATE * max(0.1, float(seconds_value)))
