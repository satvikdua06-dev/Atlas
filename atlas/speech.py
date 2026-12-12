"""Speech to text on this computer, with whisper.cpp's small server (whisper-server.exe) on 127.0.0.1.

The server is started the first time someone speaks and stopped after a few idle minutes. Audio is passed in
memory and never written to disk. The browser's own speech recognition is never used: it sends audio to Google or
Microsoft.
"""
import json
import os
import socket
import subprocess
import threading
import time
import urllib.request
import uuid

IDLE_SECONDS = 300


def available(cfg):
    return bool(cfg.get("whisper_server")) and os.path.exists(cfg["whisper_server"]) and \
        bool(cfg.get("whisper_model")) and os.path.exists(cfg["whisper_model"])


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Whisper:
    def __init__(self, cfg, url=None):
        self.cfg, self.url, self.proc = cfg, url, None
        self.lock = threading.Lock()
        self.last = 0.0

    def _start(self):
        if self.url and (self.proc is None or self.proc.poll() is None):
            return
        port = _free_port()
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.proc = subprocess.Popen(
            [self.cfg["whisper_server"], "-m", self.cfg["whisper_model"], "--host", "127.0.0.1", "--port", str(port),
             "-l", self.cfg.get("voice_language", "en"), "-t", str(max(2, (os.cpu_count() or 4) // 2))],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        from .localai import _tie_to_atlas
        _tie_to_atlas(self.proc)                   # closes with Atlas, even if Atlas crashes
        self.url = f"http://127.0.0.1:{port}"
        for _ in range(120):                       # the model loads in a second or two
            time.sleep(0.25)
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                if self.proc.poll() is not None:
                    raise RuntimeError("The speech engine stopped while starting.")
        threading.Thread(target=self._idle_stop, daemon=True).start()

    def _idle_stop(self):
        while self.proc and self.proc.poll() is None:
            time.sleep(15)
            if time.time() - self.last > IDLE_SECONDS:
                self.stop()

    def stop(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
            self.proc, self.url = None, None

    def transcribe(self, wav):
        if not wav.startswith(b"RIFF"):
            raise ValueError("expected WAV audio")
        with self.lock:
            self.last = time.time()
            if self.proc is None and not self.url:
                self._start()
            elif self.proc is not None and self.proc.poll() is not None:
                self.url = None
                self._start()
            url = self.url
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in (("response_format", b"json"), ("temperature", b"0.0")):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode() + value + b"\r\n")
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
                     "Content-Type: audio/wav\r\n\r\n".encode() + wav + b"\r\n")
        body = b"".join(parts) + f"--{boundary}--\r\n".encode()
        req = urllib.request.Request(url + "/inference", data=body, method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.loads(r.read())
        self.last = time.time()
        return " ".join((out.get("text") or "").split())
