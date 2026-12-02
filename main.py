"""Android (Kivy) 入口 —— 启动本地决策服务，并自动唤起浏览器。

APK 打开后：后台跑 127.0.0.1:5000，前台给出大按钮，也自动尝试打开浏览器。
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time

BASE = os.path.dirname(os.path.abspath(__file__))


def _start_server() -> None:
    os.chdir(BASE)
    if BASE not in sys.path:
        sys.path.insert(0, BASE)
    try:
        from lite_server import serve
        serve("127.0.0.1", 5000)
    except Exception as exc:  # noqa: BLE001
        import traceback
        try:
            with open(os.path.join(BASE, "server_error.log"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        print("server failed:", exc)


def _wait_port(port: int = 5000, timeout: float = 45.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.5)
    return False


def _open_browser(url: str = "http://127.0.0.1:5000") -> None:
    try:
        from jnius import autoclass  # type: ignore
        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        activity = PythonActivity.mActivity
        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        activity.startActivity(intent)
        return
    except Exception:
        pass
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def _run_kivy() -> bool:
    try:
        from kivy.app import App
        from kivy.clock import Clock
        from kivy.uix.boxlayout import BoxLayout
        from kivy.uix.button import Button
        from kivy.uix.label import Label
    except Exception:
        return False

    class Root(BoxLayout):
        def __init__(self, **kw):
            super().__init__(orientation="vertical", padding=40, spacing=18, **kw)
            self.add_widget(Label(text="A股决策助手", font_size="30sp",
                                  halign="center", valign="middle"))
            self.status = Label(text="正在启动服务，请稍候…", font_size="16sp",
                                halign="center", valign="middle")
            self.add_widget(self.status)
            btn = Button(text="打开决策页面", font_size="20sp", size_hint=(1, .25))
            btn.bind(on_release=lambda *_: _open_browser())
            self.add_widget(btn)
            self.add_widget(Label(
                text="若按钮无效，请在手机浏览器打开：\nhttp://127.0.0.1:5000",
                font_size="13sp", halign="center"))

    class AdvisorApp(App):
        def build(self):
            self.title = "A股决策助手"
            self.root_widget = Root()
            return self.root_widget

        def on_start(self):
            self._tries = 0
            Clock.schedule_interval(self._tick, 2.0)

        def _tick(self, dt):
            self._tries += 1
            if _wait_port(5000, timeout=0.1):
                self.root_widget.status.text = "已就绪，正在打开页面…"
                _open_browser()
                self.root_widget.status.text = "运行中：http://127.0.0.1:5000"
                return False
            if self._tries > 25:
                self.root_widget.status.text = "启动较慢，请点击上方按钮重试"
                return False
            return True

    AdvisorApp().run()
    return True


def main() -> None:
    threading.Thread(target=_start_server, daemon=True).start()
    if not _run_kivy():
        print("服务已启动: http://127.0.0.1:5000")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
