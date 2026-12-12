import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from atlas import speech


def test_not_set_up(tmp_path):
    cfg = {"whisper_server": str(tmp_path / "nope.exe"), "whisper_model": str(tmp_path / "nope.bin")}
    assert not speech.available(cfg)


def test_transcribe_posts_wav_and_reads_text():
    got = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got["path"], got["ctype"], got["body"] = self.path, self.headers["Content-Type"], body
            out = json.dumps({"text": "  put coping in PTS unit four \n"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        w = speech.Whisper({}, url=f"http://127.0.0.1:{srv.server_address[1]}")
        assert w.transcribe(b"RIFF....WAVEfmt ") == "put coping in PTS unit four"
        assert got["path"] == "/inference" and got["ctype"].startswith("multipart/form-data")
        assert b'name="file"' in got["body"] and b"RIFF....WAVEfmt " in got["body"]
    finally:
        srv.shutdown()


def test_refuses_non_wav():
    w = speech.Whisper({}, url="http://127.0.0.1:9")
    try:
        w.transcribe(b"not audio")
        assert False
    except ValueError:
        pass
