"""File Atlas as a desktop app: the same local server, shown in its own window instead of a browser tab.

  pythonw app.py      (or double-click the "File Atlas" shortcut made by  python make_shortcut.py)
  pythonw app.py --shared   the shared Atlas: its own folder and index; people on the same network sign in
  pythonw app.py --personal the personal Atlas
With neither, it opens the one used last. Settings has a button to switch; the window closes and reopens as the other.

Closing the window stops everything. If File Atlas is already running (for example from  python run.py serve),
the window simply attaches to it.
"""
import json
import os
import subprocess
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


def relaunch(mode):
    """Start File Atlas again as the other Atlas, detached so it outlives this window."""
    from atlas import config
    flag = "--shared" if mode == "shared" else "--personal"
    if config.FROZEN:
        cmd = [sys.executable, flag]
    else:
        exe = sys.executable
        quiet = os.path.join(os.path.dirname(exe), "pythonw.exe")      # no console window
        cmd = [quiet if os.path.exists(quiet) else exe, str(BASE / "app.py"), flag]
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(cmd, cwd=str(BASE), creationflags=flags, close_fds=True)


def main():
    from atlas import config
    mode = config.choose_mode(sys.argv)
    shared = mode == "shared"
    if shared:
        config.use_shared()
    try:
        config.remember_mode(mode)
    except OSError:
        pass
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

    switch_to = []

    def on_switch(target):
        """The page asked to become the other Atlas: remember it, close this window, reopen below."""
        config.remember_mode(target)
        switch_to.append(target)
        threading.Timer(0.5, lambda: webview.windows and webview.windows[0].destroy()).start()

    if server:
        server.on_switch = on_switch

    icon = BASE / "web" / "icon.ico"
    webview.create_window("File Atlas — shared" if shared else "File Atlas", url, width=1440, height=900, min_size=(900, 600),
                          background_color="#0f1115", text_select=True, maximized=True, js_api=Api())
    webview.start(private_mode=False, storage_path=str(Path(cfg["db_path"]).parent / "webview"),
                  icon=str(icon) if icon.exists() else None)
    if server:
        if shared:
            server.stop_lan()
        server.shutdown()
        server.server_close()
    from atlas import localai
    localai.stop_all()                          # the other Atlas starts its own AI; never two at once
    log("File Atlas app closed")
    if switch_to:
        log(f"Reopening as the {switch_to[0]} Atlas")
        relaunch(switch_to[0])


if __name__ == "__main__":
    main()
