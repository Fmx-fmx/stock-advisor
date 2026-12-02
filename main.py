"""Android 入口（service_only 引导）—— 纯标准库，不依赖 Kivy。

APK 启动后即在本机 127.0.0.1:5000 运行决策服务，
用户用手机浏览器打开即可使用（可添加到主屏幕当 APP）。
"""
from __future__ import annotations

import os
import sys
import threading
import time

BASE = os.path.dirname(os.path.abspath(__file__))


def _open_browser(url: str = "http://127.0.0.1:5000") -> None:
    """尽力尝试用系统浏览器打开页面（拿不到 Context 就静默跳过）。"""
    try:
        from jnius import autoclass  # type: ignore
        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")

        ctx = None
        # sdl2/kivy 引导
        try:
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            ctx = PythonActivity.mActivity
        except Exception:
            pass
        # service_only 引导
        if ctx is None:
            try:
                PythonService = autoclass("org.kivy.android.PythonService")
                ctx = PythonService.mService
            except Exception:
                pass
        if ctx is None:
            return

        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        intent.addFlags(0x10000000)  # FLAG_ACTIVITY_NEW_TASK
        ctx.startActivity(intent)
    except Exception:
        pass


def main() -> None:
    os.chdir(BASE)
    if BASE not in sys.path:
        sys.path.insert(0, BASE)

    # 服务起来后延迟几秒，等端口就绪再拉起浏览器
    def _delayed_open():
        time.sleep(3.0)
        _open_browser()

    threading.Thread(target=_delayed_open, daemon=True).start()

    from lite_server import serve
    serve("127.0.0.1", 5000)


if __name__ == "__main__":
    main()
