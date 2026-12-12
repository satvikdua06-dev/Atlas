import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from atlas import modelstore as ms

DATA = b"0123456789" * 5000


@pytest.fixture
def server():
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append(self.headers.get("Range"))
            start = int((self.headers.get("Range") or "bytes=0-")[6:].split("-")[0])
            body = DATA[start:]
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/f.gguf", seen
    srv.shutdown()


def spec(url, sha=None):
    return {"key": "embed", "file": "f.gguf", "url": url, "size": len(DATA),
            "sha256": sha or hashlib.sha256(DATA).hexdigest(), "name": "x"}


def test_download_resumes_and_checks(server, tmp_path):
    url, seen = server
    (tmp_path / "f.gguf.part").write_bytes(DATA[:1234])
    got = []
    ms.fetch(spec(url), str(tmp_path), lambda done, total: got.append(done), lambda: False)
    assert (tmp_path / "f.gguf").read_bytes() == DATA and not (tmp_path / "f.gguf.part").exists()
    assert seen[-1] == "bytes=1234-" and got[-1] == len(DATA)


def test_bad_checksum_is_rejected(server, tmp_path):
    url, _ = server
    with pytest.raises(ms.DownloadError):
        ms.fetch(spec(url, sha="0" * 64), str(tmp_path), lambda d, t: None, lambda: False)
    assert not (tmp_path / "f.gguf").exists() and not (tmp_path / "f.gguf.part").exists()


def test_cancel_keeps_partial(server, tmp_path):
    url, _ = server
    with pytest.raises(ms.Cancelled):
        ms.fetch(spec(url), str(tmp_path), lambda d, t: None, lambda: True)
    assert not (tmp_path / "f.gguf").exists()


def test_set_status_and_recommendation(tmp_path):
    st = ms.status(str(tmp_path))
    assert set(st) == {"standard", "best"} and not st["standard"]["ready"]
    assert st["standard"]["size"] < st["best"]["size"]
    assert ms.recommend([("NVIDIA GeForce RTX 4070 Laptop GPU", 7948), ("Intel(R) Graphics", 16237)]) == "best"
    assert ms.recommend([("Intel(R) Iris Xe Graphics", 16000)]) == "standard"
    assert ms.recommend([]) == "standard"


def test_parse_devices():
    out = "Available devices:\n  Vulkan0: NVIDIA GeForce RTX 4070 Laptop GPU (7948 MiB, 5551 MiB free)\n  Vulkan1: Intel(R) X (16237 MiB, 1 MiB free)\n"
    assert ms.parse_devices(out) == [("NVIDIA GeForce RTX 4070 Laptop GPU", 7948), ("Intel(R) X", 16237)]


def test_downloads_check_certificates_with_bundled_list(tmp_path, monkeypatch):
    """A fresh Windows may not have the root certificate yet; Atlas brings its own list (certifi)."""
    import ssl
    seen = {}

    def fake_urlopen(req, timeout=None, context=None):
        seen["ctx"] = context
        raise OSError("stop here")
    monkeypatch.setattr(ms.urllib.request, "urlopen", fake_urlopen)
    s = spec("https://huggingface.co/x/f.gguf")
    with pytest.raises(ms.DownloadError):
        ms.fetch(s, str(tmp_path), lambda d, t: None, lambda: False)
    ctx = seen["ctx"]
    assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert ctx.cert_store_stats()["x509_ca"] > 100
