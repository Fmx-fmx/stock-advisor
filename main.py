"""Android 入口 —— 启动本地决策服务，并立刻打开浏览器显示页面。

浏览器唤起策略（按可靠性排序）：
1. jnius 直接构造 Android Intent（APP 内最可靠，不依赖 PATH）
2. /system/bin/am 绝对路径兜底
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


def _log(msg: str) -> None:
    try:
        print("[boot]", msg, flush=True)
    except Exception:
        pass


def _open_via_jnius(url: str) -> bool:
    """用 jnius 直接起 Intent。"""
    try:
        from jnius import autoclass  # type: ignore

        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        activity = PythonActivity.mActivity
        if activity is None:
            return False
        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        activity.startActivity(intent)
        _log("jnius intent ok")
        return True
    except Exception as exc:
        _log(f"jnius failed: {exc}")
        return False


def _open_via_am(url: str) -> bool:
    """用 /system/bin/am 绝对路径兜底。"""
    for exe in ("/system/bin/am", "am"):
        try:
            subprocess.Popen(
                [exe, "start", "-a", "android.intent.action.VIEW", "-d", url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={"PATH": "/system/bin:/system/xbin:/vendor/bin"},
            )
            _log(f"am ok: {exe}")
            return True
        except Exception as exc:
            _log(f"am failed {exe}: {exc}")
    return False


def _open_browser(url: str = URL) -> bool:
    if _open_via_jnius(url):
        return True
    if _open_via_am(url):
        return True
    try:
        import webbrowser
        webbrowser.open(url)
        return True
    except Exception:
        return False


def _port_ready(url: str, timeout: float = 60.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _watchdog() -> None:
    """等服务就绪后打开浏览器；多次重试，防止首次失败。"""
    ready = _port_ready(URL, timeout=60)
    _log(f"port ready={ready}")
    for attempt in range(5):
        time.sleep(1.2)
        if _open_browser(URL):
            return
        _log(f"retry open {attempt + 1}")


def main() -> None:
    os.chdir(BASE)
    if BASE not in sys.path:
        sys.path.insert(0, BASE)

    threading.Thread(target=_watchdog, daemon=True).start()

    from lite_server import serve
    serve("127.0.0.1", 5000)


if __name__ == "__main__":
    main()
