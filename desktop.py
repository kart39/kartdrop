"""
kart drop as a desktop app: the same UI in its own native window
(Edge WebView2 on Windows, WebKit on macOS) instead of a browser tab.

The local server from app.py runs on a background thread; the window runs
on the main thread (required on macOS).
"""

import asyncio
import logging
import sys
import threading

import webview

import app

LOG_FILE = app.CONFIG_DIR / "kartdrop.log"


class Api:
    """Functions the page can call through window.pywebview.api."""

    def pick_folder(self):
        result = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        return result[0] if result else None


def _serve(ready: threading.Event, box: dict):
    def on_ready(url):
        box["url"] = url
        ready.set()

    try:
        asyncio.run(app.main(open_browser=False, on_ready=on_ready))
    except Exception:
        logging.exception("server stopped")
    finally:
        ready.set()  # never leave the window waiting


ERROR_PAGE = """<!doctype html><meta charset="utf-8">
<body style="font-family:system-ui,sans-serif;background:#e9f2ec;color:#14362a;padding:32px">
<h2>kart drop không khởi động được</h2>
<p>Xem chi tiết lỗi trong file:<br><code>{log}</code></p></body>"""


def _system_dark() -> bool:
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft"
                                r"\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        if sys.platform == "darwin":
            import subprocess
            r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                               capture_output=True, text=True)
            return "Dark" in r.stdout
    except Exception:
        pass
    return False


def _window_background() -> str:
    """Match the window's first paint to the theme, so it doesn't flash."""
    theme = app.get_theme()
    if theme == "auto":
        theme = "dark" if _system_dark() else "light"
    return "#0D1714" if theme == "dark" else "#E9F2EC"


def main():
    logging.basicConfig(
        filename=str(LOG_FILE), level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    app.migrate_legacy_autostart()
    app.refresh_autostart_path()
    at_login = "--autostart" in sys.argv   # started with the computer

    ready, box = threading.Event(), {}
    threading.Thread(target=_serve, args=(ready, box), daemon=True).start()
    ready.wait(20)

    common = dict(width=560, height=780, min_size=(420, 560),
                  background_color=_window_background(), text_select=True,
                  minimized=at_login)      # quietly wait in the taskbar/Dock
    if "url" in box:
        webview.create_window("kart drop", box["url"], js_api=Api(), **common)
    else:
        webview.create_window("kart drop", html=ERROR_PAGE.format(log=LOG_FILE),
                              **common)
    webview.start()  # returns when the window is closed -> app exits


if __name__ == "__main__":
    main()
