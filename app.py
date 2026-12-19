"""File Atlas as a desktop app: the same local server, shown in its own window instead of a browser tab.

  pythonw app.py      (or double-click the "File Atlas" shortcut made by  python make_shortcut.py)
  pythonw app.py --shared   the shared Atlas: its own folder and index; people on the same network sign in

Closing the window stops everything. If File Atlas is already running (for example from  python run.py serve),
the window simply attaches to it.
"""
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent


def already_running(url):
    try:
        req = urllib.request.Request(url + "api/status", headers={"X-Atlas": "1"})
        with urllib.request.urlopen(req, timeout=1.5) as r:
            json.load(r)
        return True
    except Exception:
        return False


class Api:
    """Things the page can ask the window for (window.pywebview.api.*)."""

    def pick_folder(self):
        import webview
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        got = webview.windows[0].create_file_dialog(kind)
        return got[0] if got else None


def main():
    from atlas import config
    shared = "--shared" in sys.argv
    if shared:
        config.use_shared()
    cfg = config.load()
    log_path = Path(cfg["db_path"]).parent / "atlas.log"
    log_file = open(log_path, "a", encoding="utf-8", buffering=1)

    def log(msg):
        line = time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg
        log_file.write(line + "\n")
        if sys.stdout:
            try:
                print(line, flush=True)
            except Exception:
                pass

    import webview

    url = f"http://127.0.0.1:{cfg['port']}/"
    server = None
    if already_running(url):
        log("File Atlas is already running - attaching a window to it")
    else:
        from atlas.server import make_server
        server, url = make_server(cfg, log, initial_scan=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        log(f"File Atlas app started ({url})")

    icon = BASE / "web" / "icon.ico"
    webview.create_window("File Atlas — shared" if shared else "File Atlas", url, width=1440, height=900, min_size=(900, 600),
                          background_color="#0f1115", text_select=True, maximized=True, js_api=Api())
    webview.start(private_mode=False, storage_path=str(Path(cfg["db_path"]).parent / "webview"),
                  icon=str(icon) if icon.exists() else None)
    if server:
        if shared:
            server.stop_lan()
        server.shutdown()
    from atlas import localai
    localai.stop_all()
    log("File Atlas app closed")


if __name__ == "__main__":
    main()
