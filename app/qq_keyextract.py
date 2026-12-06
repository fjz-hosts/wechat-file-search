"""调用随包内置的 QQBackup 脚本，在本机提取 QQ NT 数据库口令。

脚本来自 QQBackup/qq-win-db-key（非商用开源协议，原样内置，见
app/tools/qqkey/LICENSE）。只在用户主动点击「自动提取密钥」时运行；
运行期间会关闭 QQ，脚本用调试器重新拉起 QQ，取到口令后再结束 QQ，
本模块负责把 QQ 重新打开。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import qq_chat, qq_crypto, settings

_LOCK = threading.Lock()
_TIMEOUT = 300


def _tool_dir() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        return base / "app" / "tools" / "qqkey"
    return Path(__file__).resolve().parent / "tools" / "qqkey"


def script_path() -> Path:
    return _tool_dir() / "windows_ntqq_get_key.ps1"


def available() -> bool:
    return os.name == "nt" and script_path().exists()


def _run(cmd: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=flags,
    )


def _qq_running() -> bool:
    try:
        out = _run(["tasklist", "/FI", "IMAGENAME eq QQ.exe", "/FO", "CSV", "/NH"]).stdout
        return "QQ.exe" in (out or "")
    except Exception:
        return False


def _stop_qq() -> None:
    try:
        _run(["taskkill", "/F", "/T", "/IM", "QQ.exe"], timeout=20)
    except Exception:
        pass
    for _ in range(12):
        if not _qq_running():
            return
        time.sleep(0.5)


def _qq_exe_from_log(log: str) -> Path | None:
    match = re.search(r"安装目录:\s*(.+)", log or "")
    if match:
        path = Path(match.group(1).strip()) / "QQ.exe"
        if path.exists():
            return path
    for raw in (
        r"C:\Program Files\Tencent\QQNT\QQ.exe",
        r"C:\Program Files (x86)\Tencent\QQNT\QQ.exe",
    ):
        path = Path(raw)
        if path.exists():
            return path
    return None


def _start_qq(exe: Path | None) -> None:
    if not exe or not exe.exists():
        return
    try:
        os.startfile(str(exe))
    except Exception:
        try:
            subprocess.Popen([str(exe)], cwd=str(exe.parent), close_fds=True)
        except Exception:
            pass


def _parse_key(log: str) -> str:
    # 脚本会因 UTF-8 自重载打印两遍，取第一条有效行
    for match in re.finditer(r"加密密钥[:：]\s*(.+)", log or ""):
        key = match.group(1).strip()
        # 去掉可能的 ANSI 颜色残留
        key = re.sub(r"\x1b\[[0-9;]*m", "", key).strip()
        if 8 <= len(key) <= 32:
            return key
    return ""


def _clean_log(log: str) -> str:
    log = re.sub(r"加密密钥[:：].*", "加密密钥: [已隐藏]", log or "")
    return log[-3500:]


def extract_key(close_qq: bool = True, restart_qq: bool = True) -> dict:
    if not available():
        return {"ok": False, "message": "内置的 QQ 密钥脚本不存在，请重新安装完整版本"}
    if not _LOCK.acquire(blocking=False):
        return {"ok": False, "message": "已经在提取密钥，请等当前任务结束"}
    try:
        db = qq_chat.db_path()
        if not db or not Path(db).exists():
            return {"ok": False, "message": "没有找到 nt_msg.db，请先在设置里添加 QQ 数据目录"}
        if close_qq:
            _stop_qq()
        script = script_path()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # 脚本在 Windows PowerShell 5.1 下会为了 UTF-8 再重载执行一次，
        # 静态分析会跑两遍、耗时翻倍；这里把版本号临时标成 7，只跑一遍。
        # 脚本本身只把 PSVersionTable 用于是否重载，不影响实际逻辑。
        command = (
            "$PSVersionTable.PSVersion=[version]'7.0'; "
            f"& '{str(script).replace(chr(39), chr(39) + chr(39))}'"
        )
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                command,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT,
            creationflags=flags,
        )
        log = (proc.stdout or "") + "\n" + (proc.stderr or "")
        key = _parse_key(log)
        qq_exe = _qq_exe_from_log(log)
        if restart_qq:
            _start_qq(qq_exe)
        if not key:
            return {
                "ok": False,
                "message": "没有读到密钥。请确认 QQ 已安装、已登录，并在提取过程中按提示完成登录。",
                "log": _clean_log(log),
            }
        if not qq_crypto.verify_key(Path(db), key):
            return {
                "ok": False,
                "message": "读到了口令但校验失败，可能是 QQ 版本或数据库不匹配；请更新 QQ 后重试。",
                "log": _clean_log(log),
            }
        settings.save({"qq_key": key})
        return {
            "ok": True,
            "masked": f"{key[:2]}…{key[-2:]}",
            "message": "密钥已提取并保存，QQ 已重新打开",
            "log": _clean_log(log),
        }
    except subprocess.TimeoutExpired:
        if restart_qq and not _qq_running():
            _start_qq(_qq_exe_from_log(""))
        return {"ok": False, "message": "提取超时：QQ 登录或调试没有完成。请重新打开 QQ 登录后再试。"}
    except Exception as exc:
        if restart_qq and not _qq_running():
            _start_qq(_qq_exe_from_log(""))
        return {"ok": False, "message": f"提取失败：{exc}"}
    finally:
        _LOCK.release()
