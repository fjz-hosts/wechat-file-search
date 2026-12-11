"""入口：python -m app.main [--port 0] [--no-browser]

桌面端（Electron）会设置 WXS_EMBEDDED=1 并用 WXS_PORT 指定端口，
就绪后由 Electron 加载 http://127.0.0.1:<port>。
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

from . import __version__, paths, security
from .server import serve


def pick_port(preferred: int = 0) -> int:
    if preferred:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", preferred))
                return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main() -> int:
    parser = argparse.ArgumentParser(description="ChatSeek · 微信 / QQ / 企业微信聊天附件本地检索工具")
    parser.add_argument("--port", type=int, default=int(os.environ.get("WXS_PORT", "0")))
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--version", action="store_true")
    args = parser.parse_args()

    if args.version:
        print(__version__)
        return 0

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    embedded = os.environ.get("WXS_EMBEDDED") == "1"
    port = pick_port(args.port)
    httpd = serve(port=port, host="127.0.0.1")
    url = f"http://127.0.0.1:{port}"

    print(f"WXS_HOME={paths.home_dir()}", flush=True)
    print(f"WXS_READY {url} v{__version__}", flush=True)

    # 老库升级后补拼音索引，后台跑，不挡启动
    try:
        from . import pinyin_index

        pinyin_index.start()
    except Exception:
        pass

    # 语义模型已下载、但向量索引还没建（或落后）时，后台补齐
    try:
        from . import semantic

        if semantic.ready():
            semantic.start_build()
    except Exception:
        pass

    if not embedded and not args.no_browser:
        # 浏览器直连也要带 token：接口只认这个进程自己
        token_url = f"{url}/?token={security.current_token()}"
        threading.Thread(target=lambda: (time.sleep(0.6), webbrowser.open(token_url)), daemon=True).start()

    try:
        httpd.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
