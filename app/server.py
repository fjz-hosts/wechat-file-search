"""本地 HTTP 服务（标准库 http.server）。只绑 127.0.0.1，不出网。"""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import APP_NAME, __version__, agent, chat, chat_source, cleanup, db, detect, enrich, imagecrypt, paths, platforms, qq_keyextract, scanner, security, settings, trash, watcher
from . import query as query_syntax
from . import phash, portable
from . import context
from . import asr, chatindex, checkup, docsim
from . import semantic as semantic_mod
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


_BAD_CHARS = '<>:"/\\|?*\r\n\t'


def _safe_part(text: str) -> str:
    value = "".join("_" if ch in _BAD_CHARS else ch for ch in str(text or "")).strip(" .")
    return value[:80] or "未命名"


def _export_name(item: dict, layout: str, used: dict[str, int]) -> str:
    """按「平铺 / 按会话 / 按月份」决定文件在导出目录里的相对路径。"""
    display = str(item.get("display_name") or item.get("name") or "file")
    ext = Path(str(item.get("name") or "")).suffix
    if ext and not display.lower().endswith(ext.lower()):
        display = f"{display}{ext}"
    name = _safe_part(display)
    sub = ""
    if layout == "conv":
        sub = _safe_part(item.get("conv_label") or "未归档会话")
    elif layout == "ym":
        sub = _safe_part(item.get("ym") or "未归档时间")
    key = f"{sub}/{name}".lower()
    if key in used:
        used[key] += 1
        stem, suffix = os.path.splitext(name)
        name = f"{stem}({used[key]}){suffix}"
    else:
        used[key] = 0
    return f"{sub}/{name}" if sub else name


def _export_manifest(items: list[dict]) -> str:
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["文件名", "显示名", "类型", "大小(字节)", "时间", "会话", "账号", "来源平台", "原路径"])
    for item in items:
        writer.writerow(
            [
                item.get("name") or "",
                item.get("display_name") or "",
                item.get("category") or "",
                item.get("size") or 0,
                item.get("mtime_text") or "",
                item.get("conv_label") or item.get("conv") or "",
                item.get("account") or "",
                item.get("platform") or "",
                item.get("path") or "",
            ]
        )
    return buffer.getvalue()


def _disk_usage() -> list[dict]:
    seen: set[str] = set()
    result = []
    try:
        roots = detect.discover(settings.current_platform())
    except Exception:
        roots = []
    for root in roots:
        try:
            anchor = Path(str(root.get("path") or "")).anchor
        except Exception:
            continue
        key = anchor.lower()
        if not anchor or key in seen:
            continue
        seen.add(key)
        try:
            usage = shutil.disk_usage(anchor)
        except Exception:
            continue
        result.append(
            {
                "drive": anchor,
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
                "percent": round(usage.used * 100 / usage.total, 1) if usage.total else 0,
            }
        )
    return result


def _size_text(value) -> str:
    try:
        size = float(value or 0)
    except Exception:
        return ""
    if size < 1024:
        return f"{int(size)} B"
    if size < 1024**2:
        return f"{size / 1024:.0f} KB"
    if size < 1024**3:
        return f"{size / 1024**2:.0f} MB"
    return f"{size / 1024**3:.2f} GB"


def _local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or Path.home())


def _integration_dir() -> Path | None:
    """MCP / 技能源文件目录：开发时在仓库 integration/，打包后在 resources/integration。"""
    candidates: list[Path] = []
    frozen_dir = getattr(sys, "_MEIPASS", "")
    if frozen_dir:
        candidates.append(Path(frozen_dir) / "integration")
    candidates.append(Path(__file__).resolve().parent.parent / "integration")
    candidates.append(paths.app_dir() / "integration")
    for candidate in candidates:
        if (candidate / "chatseek_mcp.py").is_file():
            return candidate
    return None


def _mcp_target() -> Path:
    """MCP 服务固定入口：跟数据目录走，放安装目录下，不占系统盘。"""
    return paths.home_dir() / "mcp" / "chatseek_mcp.py"


def _mcp_version(path: Path) -> str:
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[:60]:
            if line.startswith("VERSION"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def _skill_version(path: Path) -> str:
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[:20]:
            if line.strip().startswith("version:"):
                return line.split(":", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def _python_exe() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe" and exe.exists():
        return str(exe)
    roots = [
        _local_appdata() / "Programs" / "Python",
        Path(os.environ.get("ProgramFiles") or ""),
        Path(os.environ.get("ProgramFiles(x86)") or ""),
    ]
    for root in roots:
        try:
            if not str(root) or not root.exists():
                continue
            found = sorted(root.glob("Python3*/python.exe"), key=lambda item: item.as_posix(), reverse=True)
            if found:
                return str(found[0])
        except Exception:
            continue
    return shutil.which("python") or ""


def _project_root() -> str:
    root = paths.app_dir()
    if (root / "app" / "main.py").is_file():
        return str(root)
    return ""


def _sync_mcp_file() -> dict:
    source = _integration_dir()
    if not source:
        return {"ok": False, "message": "没有找到集成源文件 integration/chatseek_mcp.py"}
    src = source / "chatseek_mcp.py"
    target = _mcp_target()
    try:
        payload = src.read_bytes()
        if target.is_file() and target.read_bytes() == payload:
            return {"ok": True, "changed": False, "path": str(target), "version": _mcp_version(target)}
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            shutil.copy2(target, target.with_name(target.name + ".bak"))
        target.write_bytes(payload)
        return {"ok": True, "changed": True, "path": str(target), "version": _mcp_version(target)}
    except Exception as exc:
        return {"ok": False, "message": f"同步 MCP 服务失败：{exc}"}


def _skill_roots() -> list[Path]:
    home = Path.home()
    roots = []
    for rel in (".dsh/skills", ".trae-cn/skills", ".trae/skills"):
        path = home / rel
        if path.exists() or path.parent.exists():
            roots.append(path)
    return roots


def _sync_skills() -> dict:
    source = _integration_dir()
    if not source:
        return {"ok": False, "message": "没有找到技能源目录 integration/skill/chatseek"}
    src = source / "skill" / "chatseek"
    if not (src / "SKILL.md").is_file():
        return {"ok": False, "message": "技能源目录缺少 SKILL.md"}
    results = []
    for root in _skill_roots():
        try:
            root.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, root / "chatseek", dirs_exist_ok=True)
            results.append({"path": str(root / "chatseek"), "ok": True})
        except Exception as exc:
            results.append({"path": str(root / "chatseek"), "ok": False, "message": str(exc)})
    if not results:
        return {"ok": True, "skipped": True, "roots": []}
    return {"ok": all(item["ok"] for item in results), "roots": results}


def _trae_configs() -> list[Path]:
    appdata = Path(os.environ.get("APPDATA") or "")
    paths_found = []
    for name in ("Trae CN", "Trae"):
        path = appdata / name / "User" / "mcp.json"
        if path.parent.exists():
            paths_found.append(path)
    return paths_found


def _sync_trae_configs() -> dict:
    python = _python_exe()
    mcp = _mcp_target()
    if not python:
        return {"ok": False, "message": "没有找到 python.exe，请先安装 Python 3"}
    env = {"CHATSEEK_MCP_PRIVACY": "content"}
    project = _project_root()
    if project:
        env["CHATSEEK_PROJECT"] = project
    results = []
    for path in _trae_configs():
        try:
            data = {}
            if path.is_file():
                raw = path.read_text(encoding="utf-8-sig")
                if raw.strip():
                    data = json.loads(raw)
                shutil.copy2(path, path.with_name(path.name + f".bak-{time.strftime('%Y%m%d-%H%M%S')}"))
            servers = data.get("mcpServers")
            if not isinstance(servers, dict):
                servers = {}
            servers["chatseek"] = {"command": python, "args": [str(mcp)], "env": env}
            data["mcpServers"] = servers
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            results.append({"path": str(path), "ok": True})
        except Exception as exc:
            results.append({"path": str(path), "ok": False, "message": str(exc)})
    if not results:
        return {"ok": True, "skipped": True, "configs": []}
    return {"ok": all(item["ok"] for item in results), "configs": results}


def _dsh_configs() -> list[Path]:
    profiles = Path.home() / ".dsh" / "profiles"
    found = []
    try:
        for path in profiles.glob("*/cordis.patch.yml"):
            try:
                if "chatseek:" in path.read_text(encoding="utf-8", errors="replace"):
                    found.append(path)
            except Exception:
                continue
    except Exception:
        pass
    return found


def _yaml_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _chatseek_yaml_block(indent: str, python: str, mcp: str, project: str) -> list[str]:
    lines = [
        f"{indent}chatseek:",
        f"{indent}  transport: stdio",
        f"{indent}  command: {_yaml_quote(python)}",
        f"{indent}  args:",
        f"{indent}    - {_yaml_quote(mcp)}",
        f"{indent}  env:",
        f"{indent}    CHATSEEK_MCP_PRIVACY: content",
    ]
    if project:
        lines.append(f"{indent}    CHATSEEK_PROJECT: {_yaml_quote(project)}")
    return lines


def _sync_dsh_configs() -> dict:
    python = _python_exe()
    mcp = _mcp_target()
    if not python:
        return {"ok": False, "message": "没有找到 python.exe，请先安装 Python 3"}
    project = _project_root()
    results = []
    for path in _dsh_configs():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
            replaced = False
            for index, line in enumerate(lines):
                if line.strip() != "chatseek:":
                    continue
                indent = line[: len(line) - len(line.lstrip())]
                if len(indent) < 4:
                    continue
                end = len(lines)
                for cursor in range(index + 1, len(lines)):
                    raw = lines[cursor]
                    if not raw.strip():
                        continue
                    current = raw[: len(raw) - len(raw.lstrip())]
                    if len(current) <= len(indent):
                        end = cursor
                        break
                block = _chatseek_yaml_block(indent, python, str(mcp), project)
                lines = lines[:index] + block + lines[end:]
                replaced = True
                break
            if not replaced:
                results.append({"path": str(path), "ok": False, "message": "没有找到 chatseek MCP 配置块"})
                continue
            shutil.copy2(path, path.with_name(path.name + f".bak-{time.strftime('%Y%m%d-%H%M%S')}"))
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            results.append({"path": str(path), "ok": True})
        except Exception as exc:
            results.append({"path": str(path), "ok": False, "message": str(exc)})
    if not results:
        return {"ok": True, "skipped": True, "configs": []}
    return {"ok": all(item["ok"] for item in results), "configs": results}


def _redact_settings(conf: dict) -> dict:
    """返回给页面 / 前端的设置副本：密钥只保留“是否已保存”。"""
    data = dict(conf)
    for secret in ("image_key", "qq_key"):
        data[secret] = "已保存" if data.get(secret) else ""
    agent_conf = dict(data.get("agent") or {})
    if agent_conf.get("api_key"):
        agent_conf["api_key"] = "已保存"
    data["agent"] = agent_conf
    return data


def _content_disposition(filename, inline: bool = False) -> str:
    name = Path(filename or "file").name or "file"
    fallback = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in name) or "file"
    mode = "inline" if inline else "attachment"
    return f"{mode}; filename=\"{fallback}\"; filename*=UTF-8''{urllib.parse.quote(name)}"


def _tool_summaries(path: Path) -> list[dict]:
    try:
        import importlib.util

        spec = importlib.util.spec_from_file_location("chatseek_mcp_meta", path)
        if not spec or not spec.loader:
            return []
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return [
            {"name": item.get("name", ""), "description": item.get("description", "")}
            for item in module.tool_definitions()
        ]
    except Exception:
        return []


class Api:
    def __init__(self) -> None:
        self.base_url = ""
        db.init()
        scanner.job()
        conf = settings.load()
        previous = str(conf.get("last_run_version") or "")
        self.previous_version = previous
        self.just_updated = bool(previous and previous != __version__)
        if previous != __version__:
            try:
                settings.save({"last_run_version": __version__})
            except Exception:
                # 配置目录暂时不可写也照常启动；不要在升级后因为写版本号失败而打不开
                pass
        # 启动时把随包 / 仓库里的 MCP 服务同步到固定位置，客户端「接入 Agent」随时可用
        try:
            _sync_mcp_file()
        except Exception:
            pass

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
        try:
            data["chat"] = chatindex.stats(platform)
            data["chat_index"] = chatindex.job().snapshot()
        except Exception:
            data["chat"] = {}
        data["checkup"] = {"missing": data.get("missing", 0)}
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
        raw = query.get("q", [""])[0]
        parsed = query_syntax.parse(raw)
        category = query.get("category", [""])[0] or parsed["category"]
        date_from = query.get("from", [""])[0]
        date_to = query.get("to", [""])[0]
        sort = query.get("sort", ["relevance"])[0]
        page = _safe_int(query.get("page", ["1"])[0], 1)
        size = _safe_int(query.get("size", ["30"])[0], 30)
        platform = settings.current_platform()
        conv = parsed["conv"] or query.get("conv", [""])[0]
        fav_only = query.get("fav", ["0"])[0] in ("1", "true")
        group = query.get("group", [""])[0] == "conv"
        semantic = query.get("semantic", ["1"])[0] not in ("0", "false", "off")
        result = db.search(
            parsed["q"],
            category,
            date_from,
            date_to,
            sort,
            page,
            size,
            platform,
            parsed["filters"],
            conv,
            fav_only,
            group,
            semantic,
        )
        result["raw_query"] = raw
        result["parsed"] = {
            "q": parsed["q"],
            "category": parsed["category"],
            "conv": parsed["conv"],
            "tag": parsed["tag"],
            "filters": parsed["filters"],
        }
        # 其他设备导入的索引：只读，和本机结果合并展示，标明来源
        if parsed["q"] and page == 1:
            try:
                remote = db.remote_search(parsed["q"], limit=8, platform=platform)
            except Exception:
                remote = []
            if remote:
                extra = []
                for index, row in enumerate(remote, 1):
                    mtime = float(row.get("mtime") or 0)
                    extra.append(
                        {
                            "id": -index,
                            "remote": True,
                            "device": row.get("device") or "",
                            "path": row.get("path") or "",
                            "name": row.get("name") or "",
                            "display_name": "",
                            "category": row.get("category") or "",
                            "ext": row.get("ext") or "",
                            "size": int(row.get("size") or 0),
                            "mtime": mtime,
                            "mtime_text": time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)) if mtime else "",
                            "conv": row.get("conv") or "",
                            "conv_label": row.get("conv") or "",
                            "account": row.get("account") or "",
                            "snippet": "",
                        }
                    )
                result["items"] = list(result.get("items") or []) + extra
                result["remote_total"] = len(extra)
        result["progress"] = scanner.job().snapshot()
        result["platform"] = platform
        return result

    def file(self, query: dict) -> dict:
        file_id = _safe_int(query.get("id", [""])[0])
        item = db.get_file(file_id)
        if not item:
            return {"ok": False, "message": "文件不存在或索引已更新"}
        item["ok"] = True
        try:
            item["messages"] = chatindex.messages_for_file(file_id)
            if not item["messages"]:
                item["messages"] = chatindex.candidate_messages_for_file(item)
        except Exception:
            item["messages"] = []
        return item

    def file_raw(self, query: dict) -> tuple[bytes, str, str] | None:
        """原始文件字节流：微信图片先解密，其他文件按原名返回。"""
        file_id = _safe_int(query.get("id", [""])[0])
        item = db.get_file(file_id)
        if not item:
            return None
        if item.get("category") == "图片":
            found = self.media_orig(query)
            if not found:
                return None
            data, _ = found
            name = f"图片_{time.strftime('%Y%m%d-%H%M', time.localtime(float(item.get('mtime') or time.time())))}_{file_id}.jpg"
            return data, "image/jpeg", name
        source = Path(str(item.get("path") or ""))
        if not source.is_file():
            return None
        try:
            data = source.read_bytes()
        except Exception:
            return None
        ctype = mimetypes.guess_type(str(item.get("name") or ""))[0] or "application/octet-stream"
        return data, ctype, str(item.get("name") or source.name)

    def agent_integration(self) -> dict:
        sync = _sync_mcp_file()
        mcp_path = _mcp_target()
        python = _python_exe()
        project = _project_root()
        source = _integration_dir()
        tools = _tool_summaries(mcp_path if mcp_path.is_file() else (source / "chatseek_mcp.py" if source else Path()))
        mcp_version = _mcp_version(mcp_path) if mcp_path.is_file() else ""
        if source:
            source_version = _mcp_version(source / "chatseek_mcp.py")
            mcp_version = mcp_version or source_version

        skills = []
        for name, rel in (("DeepSeek Harness", ".dsh/skills"), ("Trae CN", ".trae-cn/skills"), ("Trae", ".trae/skills")):
            root = Path.home() / rel
            skill = root / "chatseek" / "SKILL.md"
            if not root.exists() and not root.parent.exists():
                continue
            skills.append(
                {
                    "name": name,
                    "path": str(skill),
                    "root": str(root),
                    "installed": skill.is_file(),
                    "version": _skill_version(skill),
                }
            )

        clients = []
        for path in _trae_configs():
            registered = False
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
                registered = isinstance(data.get("mcpServers"), dict) and "chatseek" in data["mcpServers"]
            except Exception:
                pass
            clients.append({"name": path.parent.parent.name, "config": str(path), "registered": registered})
        for path in _dsh_configs():
            clients.append({"name": "DeepSeek Harness", "config": str(path), "registered": True})

        trae_entry = {
            "mcpServers": {
                "chatseek": {
                    "command": python or "C:\\path\\to\\python.exe",
                    "args": [str(mcp_path)],
                    "env": {"CHATSEEK_MCP_PRIVACY": "content", **({"CHATSEEK_PROJECT": project} if project else {})},
                }
            }
        }
        dsh_snippet = "\n".join(
            [
                "- id: mcp-manager",
                "  config:",
                "    servers:",
                f"      chatseek:",
                "        transport: stdio",
                f"        command: {_yaml_quote(python or 'C:\\path\\to\\python.exe')}",
                "        args:",
                f"          - {_yaml_quote(str(mcp_path))}",
                "        env:",
                "          CHATSEEK_MCP_PRIVACY: content",
                *([f"          CHATSEEK_PROJECT: {_yaml_quote(project)}"] if project else []),
            ]
        )
        cli = "\n".join(
            [
                f'& "{python or "python.exe"}" "{mcp_path}" --list-tools',
                f'& "{python or "python.exe"}" "{mcp_path}" --cli search --args "{{\\"q\\":\\"合同\\"}}"',
                f'& "{python or "python.exe"}" "{mcp_path}" --cli send_file --args "{{\\"ids\\":[1,2]}}"',
            ]
        )
        outbox = paths.outbox_dir()
        return {
            "ok": True,
            "app_version": __version__,
            "mcp": {
                "path": str(mcp_path),
                "ready": mcp_path.is_file(),
                "version": mcp_version,
                "python": python,
                "source": str(source) if source else "",
                "sync": sync,
            },
            "project_root": project,
            "outbox": str(outbox),
            "skills": skills,
            "clients": clients,
            "tools": tools,
            "snippets": {
                "trae_json": json.dumps(trae_entry, ensure_ascii=False, indent=2),
                "dsh_yaml": dsh_snippet,
                "generic_json": json.dumps(trae_entry, ensure_ascii=False, indent=2),
                "cli": cli,
            },
        }

    def agent_sync(self, body: dict) -> dict:
        targets = body.get("targets") or ["mcp", "skills", "trae", "dsh"]
        targets = [str(item) for item in targets if isinstance(item, str)]
        results: dict[str, object] = {}
        if "mcp" in targets:
            results["mcp"] = _sync_mcp_file()
        if "skills" in targets:
            results["skills"] = _sync_skills()
        if "trae" in targets:
            results["trae"] = _sync_trae_configs()
        if "dsh" in targets:
            results["dsh"] = _sync_dsh_configs()
        return {
            "ok": True,
            "results": results,
            "hint": "同步完成。完全退出并重启 Trae / DeepSeek Harness 后，MCP 与新技能才会生效。",
            "integration": self.agent_integration(),
        }

    # ------------------------------------------------------------------ 内置 AI 助手
    def agent_config_get(self) -> dict:
        return agent.public_config()

    def agent_context(self, query: dict) -> dict:
        """给设置界面算「这个模型 + 这个开关能有多大上下文」，不落盘。"""
        cfg = agent.load_config()
        model = str(query.get("model", [""])[0] or cfg["model"])
        base_url = str(query.get("base_url", [""])[0] or cfg["base_url"])
        big = query.get("big", [""])[0] in ("1", "true", "yes")
        info = context.resolve_budget(model, base_url, big)
        info["ok"] = True
        return info

    def agent_config_save(self, body: dict) -> dict:
        try:
            return agent.save_config(body)
        except agent.AgentError as exc:
            return {"ok": False, "message": str(exc)}
        except Exception as exc:
            return {"ok": False, "message": f"保存失败：{exc}"}

    def agent_chat(self, body: dict) -> dict:
        try:
            return agent.run_chat(self.base_url, body)
        except agent.AgentError as exc:
            return {"ok": False, "message": str(exc)}
        except Exception as exc:
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}

    def agent_chat_stream(self, handler, body: dict):
        """SSE：边生成边推，工具调用阶段也实时可见；前端断开就停。"""
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.send_header("Cache-Control", "no-cache, no-transform")
            handler.send_header("X-Accel-Buffering", "no")
            handler.send_header("Connection", "close")
            handler.end_headers()
        except Exception:
            return None

        def emit(event: dict) -> bool:
            try:
                payload = json.dumps(event, ensure_ascii=False)
                handler.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                handler.wfile.flush()
                return True
            except Exception:
                return False

        try:
            agent.run_chat_stream(self.base_url, body, emit)
            try:
                handler.wfile.write(b"data: [DONE]\n\n")
                handler.wfile.flush()
            except Exception:
                pass
        except Exception as exc:
            try:
                handler.wfile.write(
                    f"data: {json.dumps({'type': 'error', 'message': str(exc)}, ensure_ascii=False)}\n\n".encode("utf-8")
                )
                handler.wfile.flush()
            except Exception:
                pass
        handler.close_connection = True
        return None

    def agent_title(self, body: dict) -> dict:
        """按第一句话给对话起名；模型不可用时返回本地截断标题。"""
        try:
            return agent.suggest_title(body or {})
        except Exception as exc:
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}

    def agent_test(self, body: dict) -> dict:
        try:
            return agent.test_connection(body)
        except agent.AgentError as exc:
            return {"ok": False, "message": str(exc)}
        except Exception as exc:
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}

    def agent_models(self, body: dict | None = None) -> dict:
        try:
            return agent.list_models(body or {})
        except agent.AgentError as exc:
            return {"ok": False, "message": str(exc)}
        except Exception as exc:
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}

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
        platform = settings.current_platform()
        not_needed = platform in ("qq", "wecom")
        if platform == "wecom":
            masked = "企业微信图片按普通图片读取，无需密钥"
        elif not_needed:
            masked = "QQ 图片无需密钥"
        else:
            masked = f"{key[:4]}…{key[-4:]}" if len(key) == 32 else ""
        return {
            "ok": True,
            "has_key": len(key) == 32 or not_needed,
            "not_needed": not_needed,
            "masked": masked,
            "ocr": bool(conf.get("ocr_enabled")),
        }

    def key_extract(self) -> dict:
        platform = settings.current_platform()
        if platform == "wecom":
            return {"ok": False, "message": "企业微信的图片是普通格式，不需要解密密钥；切回微信后再提取"}
        if platform == "qq":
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
        platform = settings.current_platform()
        if platform == "wecom":
            return {"ok": False, "message": "企业微信图片无需密钥，此设置仅对微信生效"}
        if platform == "qq":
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

    # ------------------------------------------------------------ 聊天索引
    def chat_index_start(self, body: dict) -> dict:
        force = bool(body.get("force"))
        per_session = _safe_int(body.get("per_session"), chatindex.DEFAULT_PER_SESSION)
        limit_sessions = _safe_int(body.get("limit_sessions"), chatindex.DEFAULT_SESSION_LIMIT)
        return chatindex.job().start(force=force, per_session=per_session, limit_sessions=limit_sessions)

    def chat_index_status(self) -> dict:
        platform = settings.current_platform()
        return {"ok": True, "platform": platform, "job": chatindex.job().snapshot(), "index": chatindex.stats(platform)}

    def chat_search(self, query: dict) -> dict:
        platform = settings.current_platform()
        return chatindex.search(
            str(query.get("q", [""])[0] or ""),
            platform,
            session=str(query.get("session", [""])[0] or ""),
            date_from=str(query.get("from", [""])[0] or ""),
            date_to=str(query.get("to", [""])[0] or ""),
            has_file=str(query.get("has_file", ["0"])[0]) in ("1", "true"),
            sender=str(query.get("sender", [""])[0] or ""),
            page=_safe_int(query.get("page", ["1"])[0], 1),
            size=_safe_int(query.get("size", ["30"])[0], 30),
        )

    def chat_context(self, query: dict) -> dict:
        uid = str(query.get("uid", [""])[0] or "")
        if not uid:
            return {"ok": False, "message": "缺少消息 id"}
        return chatindex.context(
            uid,
            before=_safe_int(query.get("before", ["10"])[0], 10),
            after=_safe_int(query.get("after", ["10"])[0], 10),
        )

    def chat_export(self, body: dict) -> dict:
        sessions = body.get("sessions")
        if isinstance(sessions, str):
            sessions = [sessions]
        if not isinstance(sessions, list):
            sessions = []
        return chatindex.export(
            settings.current_platform(),
            [str(item) for item in sessions],
            str(body.get("from") or ""),
            str(body.get("to") or ""),
            str(body.get("target") or ""),
            fmt=str(body.get("format") or "html"),
            zip_it=bool(body.get("zip")),
            include_attachments=body.get("attachments", True) is not False,
        )

    # ------------------------------------------------------------ 体检 / 反查
    def checkup_summary(self) -> dict:
        data = checkup.summary(settings.current_platform())
        data["chat"] = chatindex.job().snapshot()
        data["asr"] = asr.status_info()
        data["asr_job"] = asr.job().snapshot()
        return data

    def checkup_run(self, body: dict | None = None) -> dict:
        return checkup.run_check(settings.current_platform(), limit=_safe_int((body or {}).get("limit"), 0))

    def checkup_missing(self, query: dict) -> dict:
        return checkup.missing_list(settings.current_platform(), limit=_safe_int(query.get("limit", ["500"])[0], 500))

    def checkup_clear(self, body: dict) -> dict:
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids:
            return {"ok": False, "message": "没有选中的条目"}
        return checkup.clear_missing([int(item) for item in ids])

    def reverse_lookup(self, body: dict) -> dict:
        path = str(body.get("path") or "").strip()
        if not path:
            return {"ok": False, "message": "没有拿到文件路径；请把文件拖进窗口，或点「选择文件」"}
        return checkup.reverse_lookup(path, settings.current_platform())

    def docsim_compute(self, body: dict | None = None) -> dict:
        return docsim.compute(settings.current_platform(), limit=_safe_int((body or {}).get("limit"), 5000))

    def docsim_groups(self) -> dict:
        return docsim.groups(settings.current_platform())

    # ------------------------------------------------------------ 隐私 / 语音
    def privacy_scan(self, body: dict | None = None) -> dict:
        return checkup.sensitive_scan(settings.current_platform(), limit=_safe_int((body or {}).get("limit"), 3000))

    def privacy_tag(self, body: dict) -> dict:
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids:
            return {"ok": False, "message": "没有选中的文件"}
        return checkup.tag_sensitive([int(item) for item in ids])

    def asr_status(self) -> dict:
        info = asr.status_info()
        info["job"] = asr.job().snapshot()
        return info

    def asr_config_get(self) -> dict:
        return asr.public_config()

    def asr_config_save(self, body: dict | None = None) -> dict:
        return asr.save_config(body or {})

    def asr_config_clear(self) -> dict:
        return asr.clear_secrets()

    def asr_config_test(self, body: dict | None = None) -> dict:
        return asr.test_config(body or {})

    def asr_local_status(self) -> dict:
        return asr.local_install_status()

    def asr_local_install(self, body: dict | None = None) -> dict:
        return asr.install_local(str((body or {}).get("model_size") or "small"))

    def semantic_status(self) -> dict:
        return semantic_mod.status()

    def semantic_install(self) -> dict:
        return semantic_mod.install()

    def semantic_build(self, body: dict | None = None) -> dict:
        return semantic_mod.start_build(bool((body or {}).get("force")))

    def asr_start(self, body: dict | None = None) -> dict:
        return asr.job().start(limit=_safe_int((body or {}).get("limit"), 200))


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

        layout = str(body.get("layout") or "flat")
        if layout not in ("flat", "conv", "ym"):
            layout = "flat"
        as_zip = bool(body.get("zip"))
        manifest = body.get("manifest", True)

        items = []
        failed: list[str] = []
        for file_id in ids:
            item = db.get_file(_safe_int(file_id))
            if not item:
                failed.append(f"#{file_id}")
                continue
            if not Path(item["path"]).exists():
                failed.append(item["name"])
                continue
            items.append(item)
        if not items:
            return {"ok": False, "message": "选中的文件都不在磁盘上了", "failed": failed}

        copied = 0
        with EXPORT_LOCK:
            if as_zip:
                stamp = time.strftime("%Y%m%d-%H%M")
                archive = _unique_target(folder, f"ChatSeek导出_{stamp}.zip")
                used: dict[str, int] = {}
                try:
                    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
                        for item in items:
                            arcname = _export_name(item, layout, used)
                            try:
                                zf.write(item["path"], arcname)
                                copied += 1
                            except Exception:
                                failed.append(item["name"])
                        if manifest:
                            zf.writestr("清单.csv", _export_manifest(items))
                except Exception as exc:
                    return {"ok": False, "message": f"打包失败：{exc}"}
                return {
                    "ok": True,
                    "copied": copied,
                    "failed": failed,
                    "target": str(archive),
                    "zip": True,
                    "size": archive.stat().st_size if archive.exists() else 0,
                }

            used = {}
            for item in items:
                relative = _export_name(item, layout, used)
                destination = folder / relative
                try:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item["path"], destination)
                    copied += 1
                except Exception:
                    failed.append(item["name"])
            if manifest:
                try:
                    (folder / "清单.csv").write_text("\ufeff" + _export_manifest(items), encoding="utf-8")
                except OSError:
                    pass
        return {"ok": True, "copied": copied, "failed": failed, "target": str(folder)}

    # ------------------------------------------------------------ 空间与周期
    def space(self) -> dict:
        data = db.space(settings.current_platform())
        data["disks"] = _disk_usage()
        return data

    def summary(self, query: dict) -> dict:
        period = str(query.get("period", ["week"])[0] or "week")
        days = {"day": 1, "week": 7, "month": 30, "year": 365}.get(period, 7)
        data = db.summary(settings.current_platform(), days=days)
        data["period"] = period
        data["period_label"] = {"day": "今天", "week": "最近 7 天", "month": "最近 30 天", "year": "最近一年"}.get(period, "最近 7 天")
        return data

    def convs(self) -> dict:
        return {"ok": True, "items": db.conv_groups(settings.current_platform(), limit=60)}

    # ------------------------------------------------------------ 收藏与标签
    def marks_set(self, body: dict) -> dict:
        file_id = _safe_int(body.get("id"))
        if not file_id:
            return {"ok": False, "message": "缺少文件 id"}
        if not db.get_file(file_id):
            return {"ok": False, "message": "文件不在索引里"}
        return db.set_mark(
            file_id,
            fav=body.get("fav") if "fav" in body else None,
            tags=body.get("tags"),
            note=body.get("note"),
        )

    def marks_export(self) -> dict:
        return {"ok": True, "items": db.marks_export(), "count": len(db.marks_export())}

    def marks_import(self, body: dict) -> dict:
        entries = body.get("items")
        if entries is None and body.get("path"):
            path = Path(str(body.get("path")))
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                return {"ok": False, "message": f"读取文件失败：{error}"}
            if isinstance(raw, dict):
                entries = raw.get("items")
            elif isinstance(raw, list):
                entries = raw
        if not isinstance(entries, list):
            return {"ok": False, "message": "导入内容必须是数组"}
        return db.marks_import(entries)

    # ------------------------------------------------------------ 相似图
    def dupes_similar(self) -> dict:
        data = phash.similar_groups(platform=settings.current_platform())
        if not data.get("indexed"):
            data["message"] = "还没有图片指纹：先在设置里运行一次「识别图片与视频」"
        return data

    def phash_compute(self, body: dict | None = None) -> dict:
        return phash.compute_missing(platform=settings.current_platform(), limit=2000)

    def similar_to(self, query: dict) -> dict:
        file_id = _safe_int(query.get("id", [""])[0])
        if not file_id:
            return {"ok": False, "message": "缺少 id"}
        data = phash.similar_to(file_id)
        data["source"] = db.get_file(file_id)
        return data

    # ------------------------------------------------------------ 清理记录
    def cleanup_log(self) -> dict:
        runs = trash.list_runs(limit=30)
        for run in runs:
            run["time_text"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(run.get("created") or 0)))
            run["size_text"] = _size_text(run.get("size"))
        return {"ok": True, "items": runs}

    def cleanup_restore(self, body: dict) -> dict:
        run_id = str(body.get("run") or "")
        if not run_id:
            return {"ok": False, "message": "缺少清理记录 id"}
        ids = body.get("ids")
        result = trash.restore(run_id, [int(x) for x in ids] if isinstance(ids, list) else None)
        if result.get("restored"):
            scanner.job().start(full=False, platform=settings.current_platform())
        return result

    def cleanup_purge(self, body: dict) -> dict:
        run_id = str(body.get("run") or "")
        if not run_id:
            return {"ok": False, "message": "缺少清理记录 id"}
        return trash.purge(run_id)

    def cleanup_ids(self, body: dict) -> dict:
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids:
            return {"ok": False, "message": "缺少要清理的文件"}
        reason = str(body.get("reason") or "清理")[:40]
        result = cleanup.cleanup_ids([int(x) for x in ids], reason=reason)
        result["reason"] = reason
        return result

    # ------------------------------------------------------------ 跨设备索引
    def device_list(self) -> dict:
        return {"ok": True, "items": db.remote_devices(settings.current_platform())}

    def device_export(self, body: dict) -> dict:
        target = str(body.get("target") or "").strip()
        if not target:
            return {"ok": False, "message": "请选择导出位置"}
        return portable.export_snapshot(Path(target), settings.current_platform())

    def device_import(self, body: dict) -> dict:
        source = str(body.get("path") or "").strip()
        if not source:
            return {"ok": False, "message": "请选择索引快照文件"}
        return portable.import_snapshot(Path(source))

    def save_settings(self, body: dict) -> dict:
        data = settings.save(body)
        return {"ok": True, "settings": _redact_settings(data)}

    def rescan_root(self, body: dict) -> dict:
        return scanner.job().start(full=True, platform=settings.current_platform())


class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/" + __version__
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    # ------------------------------------------------------------------ 工具
    def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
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

    def _static(self, path: str, extra_headers: dict | None = None) -> None:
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
        self._send(200, data, ctype, extra_headers)

    # ------------------------------------------------------------------ 路由
    def do_OPTIONS(self):  # noqa: N802
        # 不出 CORS 头：任何跨站预检都直接失败
        self._send(403, b"forbidden", "text/plain; charset=utf-8")

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        api: Api = self.server.api  # type: ignore[attr-defined]
        trusted = security.authorize(self)
        if not trusted and route.startswith("/api/"):
            return self._json(
                {
                    "ok": False,
                    "code": "unauthorized",
                    "message": "只允许 ChatSeek 自己的界面调用本机接口。请通过桌面端打开，或使用带 token 的地址。",
                },
                401,
            )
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
            if route == "/api/file/raw":
                found = api.file_raw(query)
                if not found:
                    return self._send(404, b"not found", "text/plain; charset=utf-8")
                data, ctype, filename = found
                inline = query.get("inline", [""])[0] == "1"
                return self._send(200, data, ctype, {"Content-Disposition": _content_disposition(filename, inline)})
            if route == "/api/agent-integration":
                return self._json(api.agent_integration())
            if route == "/api/agent/config":
                return self._json(api.agent_config_get())
            if route == "/api/agent/context":
                return self._json(api.agent_context(query))
            if route == "/api/agent/models":
                return self._json(api.agent_models())
            if route == "/api/duplicates":
                return self._json(api.duplicates())
            if route == "/api/dupes/exact":
                return self._json(api.dupes_exact())
            if route == "/api/dupes/similar":
                return self._json(api.dupes_similar())
            if route == "/api/similar":
                return self._json(api.similar_to(query))
            if route == "/api/space":
                return self._json(api.space())
            if route == "/api/summary":
                return self._json(api.summary(query))
            if route == "/api/convs":
                return self._json(api.convs())
            if route == "/api/marks":
                return self._json(api.marks_export())
            if route == "/api/cleanup/log":
                return self._json(api.cleanup_log())
            if route == "/api/device/list":
                return self._json(api.device_list())
            if route == "/api/cleanup/summary":
                return self._json(api.cleanup_summary())
            if route == "/api/progress":
                return self._json(scanner.job().snapshot())
            if route == "/api/enrich/progress":
                return self._json(enrich.job().snapshot())
            if route == "/api/key":
                return self._json(api.key_status())
            if route == "/api/settings":
                conf = _redact_settings(settings.load())
                return self._json({"settings": conf, "home": str(paths.home_dir()),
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
                                   "message": st.get("message", ""), "sessions": chat.sessions(),
                                   "index": chatindex.stats(settings.current_platform()),
                                   "index_job": chatindex.job().snapshot()})
            if route == "/api/chat/index":
                return self._json(api.chat_index_status())
            if route == "/api/chat/search":
                return self._json(api.chat_search(query))
            if route == "/api/chat/context":
                return self._json(api.chat_context(query))
            if route == "/api/checkup":
                return self._json(api.checkup_summary())
            if route == "/api/checkup/missing":
                return self._json(api.checkup_missing(query))
            if route == "/api/docs/similar":
                return self._json(api.docsim_groups())
            if route == "/api/asr/status":
                return self._json(api.asr_status())
            if route == "/api/asr/config":
                return self._json(api.asr_config_get())
            if route == "/api/asr/local/status":
                return self._json(api.asr_local_status())
            if route == "/api/semantic/status":
                return self._json(api.semantic_status())
            if route == "/api/chat/messages":
                sid = urllib.parse.parse_qs(parsed.query).get("session", [""])[0]
                rows = chat.messages(sid, limit=500)
                try:
                    rows = chatindex.decorate_messages(settings.current_platform(), sid, rows)
                except Exception:
                    pass
                return self._json({"ok": True, "session": sid, "messages": rows})
            if route.startswith("/api/"):
                return self._json({"ok": False, "message": "未知接口"}, 404)
            # 页面本身不下发任何数据，但带着 token 打开时顺手换成同站 cookie，
            # 之后前端 fetch / <img> 就不用再带参数了。
            extra = {"Set-Cookie": security.cookie_header()} if trusted else None
            return self._static(route, extra)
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
        if not security.authorize(self):
            return self._json(
                {
                    "ok": False,
                    "code": "unauthorized",
                    "message": "只允许 ChatSeek 自己的界面调用本机接口。",
                },
                401,
            )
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
            "/api/agent/sync": lambda: api.agent_sync(body),
            "/api/agent/config": lambda: api.agent_config_save(body),
            "/api/agent/models": lambda: api.agent_models(body),
            "/api/agent/chat": lambda: api.agent_chat(body),
            "/api/agent/title": lambda: api.agent_title(body),
            "/api/agent/test": lambda: api.agent_test(body),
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
            "/api/cleanup/restore": lambda: api.cleanup_restore(body),
            "/api/cleanup/purge": lambda: api.cleanup_purge(body),
            "/api/cleanup/ids": lambda: api.cleanup_ids(body),
            "/api/marks": lambda: api.marks_set(body),
            "/api/marks/import": lambda: api.marks_import(body),
            "/api/device/export": lambda: api.device_export(body),
            "/api/device/import": lambda: api.device_import(body),
            "/api/phash/compute": lambda: api.phash_compute(body),
            "/api/chat/index": lambda: api.chat_index_start(body),
            "/api/chat/export": lambda: api.chat_export(body),
            "/api/checkup/run": lambda: api.checkup_run(body),
            "/api/checkup/clear": lambda: api.checkup_clear(body),
            "/api/reverse": lambda: api.reverse_lookup(body),
            "/api/docs/simhash": lambda: api.docsim_compute(body),
            "/api/privacy/scan": lambda: api.privacy_scan(body),
            "/api/privacy/tag": lambda: api.privacy_tag(body),
            "/api/asr/transcribe": lambda: api.asr_start(body),
            "/api/asr/config": lambda: api.asr_config_save(body),
            "/api/asr/config/test": lambda: api.asr_config_test(body),
            "/api/asr/config/clear": lambda: api.asr_config_clear(),
            "/api/asr/local/install": lambda: api.asr_local_install(body),
            "/api/semantic/install": lambda: api.semantic_install(),
            "/api/semantic/build": lambda: api.semantic_build(body),
            "/api/agent/chat/stream": lambda: api.agent_chat_stream(self, body),
            "/api/shutdown": lambda: {"ok": True},
        }
        handler = handlers.get(route)
        if route == "/api/agent/chat/stream":
            return api.agent_chat_stream(self, body)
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
    security.ensure_token()
    api = Api()
    httpd = _Server((host, port), Handler)
    httpd.daemon_threads = True
    httpd.api = api  # type: ignore[attr-defined]
    api.base_url = f"http://{host}:{httpd.server_address[1]}"
    try:
        trash.prune()
    except Exception:
        pass
    threading.Thread(target=_key_watcher, name="wxs-key-watch", daemon=True).start()
    if os.environ.get("WXS_NO_WATCH") not in ("1", "true"):
        try:
            watcher.start_if_enabled()
        except Exception:
            pass
    return httpd
