"""Android 入口 —— 仅依赖 Python 标准库（不依赖 Kivy）。

APK 启动后在本机 127.0.0.1:5000 运行决策服务，
并尽力唤起系统浏览器打开页面。
"""
from __future__ import annotations

import os
import sys
import threading
import time

BASE = os.path.dirname(os.path.abspath(__file__))


def _open_browser(url: str = "http://127.0.0.1:5000") -> None:
    """尽力尝试调用 Android Intent 打开浏览器。"""
    try:
        from jnius import autoclass  # type: ignore
        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")

        ctx = None
        for cls_name in ("org.kivy.android.PythonActivity",
                         "org.kivy.android.PythonService"):
            try:
                c = autoclass(cls_name)
                ctx = getattr(c, "mActivity", None) or getattr(c, "mService", None)
                if ctx is not None:
                    break
            except Exception:
                continue
        if ctx is None:
            return
        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        intent.addFlags(0x10000000)
        ctx.startActivity(intent)
    except Exception:
        pass


def main() -> None:
    os.chdir(BASE)
    if BASE not in sys.path:
        sys.path.insert(0, BASE)

    def _delayed_open():
        time.sleep(4.0)
        _open_browser()

    threading.Thread(target=_delayed_open, daemon=True).start()

    from lite_server import serve
    serve("127.0.0.1", 5000)


if __name__ == "__main__":
    main()
