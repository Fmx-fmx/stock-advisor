"""Android 入口 —— 仅依赖 Python 标准库（不依赖 Kivy / jnius）。

APK 启动后在本机 127.0.0.1:5000 运行决策服务，
并通过 Android 的 am 命令唤起系统浏览器，避免停留在黑屏。
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
URL = "http://127.0.0.1:5000"


def _open_browser(url: str = URL) -> None:
    """用 Android shell 的 am 命令打开浏览器（纯标准库，无需 jnius）。"""
    cmds = [
        # 直接打开默认浏览器
        ["am", "start", "-a", "android.intent.action.VIEW", "-d", url],
    ]
    for cmd in cmds:
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return
        except Exception:
            continue
    # 兜底：桌面环境
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def _port_ready(url: str, timeout: float = 60.0) -> bool:
    """轮询直到服务真正可访问。"""
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.6)
    return False


def _serve_and_open() -> None:
    from lite_server import serve

    def _watchdog():
        if _port_ready(URL, timeout=60):
            time.sleep(1.0)
            _open_browser(URL)
        else:
            _open_browser(URL)

    threading.Thread(target=_watchdog, daemon=True).start()
    serve("127.0.0.1", 5000)


def main() -> None:
    os.chdir(BASE)
    if BASE not in sys.path:
        sys.path.insert(0, BASE)
    _serve_and_open()


if __name__ == "__main__":
    main()
