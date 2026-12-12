import json
import threading
import urllib.error
import urllib.request

import fitz
import pytest
from PIL import Image

from atlas import config, db, headings, models


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def srv(tmp_path, monkeypatch, add_item):
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    cfg = config.load()
    cfg.update(db_path=str(tmp_path / "v.db"), port=free_port(), watch_seconds=0, watch_minutes=0, root=str(tmp_path))
    con = db.connect(cfg["db_path"])
    pdf = tmp_path / "notes.pdf"
    d = fitz.open()
    d.new_page().insert_text((72, 72), "hello")
    d.save(pdf)
    png = tmp_path / "logo.png"
    Image.new("RGB", (10, 10)).save(png)
    svg = tmp_path / "x.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
    key = tmp_path / "id_rsa.pdf"
    key.write_bytes(pdf.read_bytes())
    ids = {"pdf": add_item(con, name="notes.pdf", path=str(pdf), ext=".pdf"),
           "png": add_item(con, name="logo.png", path=str(png), ext=".png", category="image"),
           "svg": add_item(con, name="x.svg", path=str(svg), ext=".svg", category="image"),
           "key": add_item(con, name="id_rsa.pdf", path=str(key), ext=".pdf", kind_id=headings.PROTECTED),
           "gone": add_item(con, name="gone.pdf", path=str(tmp_path / "gone.pdf"), ext=".pdf")}
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    req = urllib.request.Request(url + "api/status", headers={"X-Atlas": "1"})
    token = json.loads(urllib.request.urlopen(req, timeout=20).read())["file_token"]

    def get(path):
        try:
            with urllib.request.urlopen(url.rstrip("/") + path, timeout=10) as r:
                return r.status, r.headers.get("Content-Type"), r.read()
        except urllib.error.HTTPError as e:
            return e.code, None, b""
    yield get, token, ids
    server.shutdown()


def test_pdf_served_inline_with_token(srv):
    get, token, ids = srv
    code, ctype, body = get(f"/file/{token}/{ids['pdf']}")
    assert code == 200 and ctype == "application/pdf" and body.startswith(b"%PDF")


def test_image_served(srv):
    get, token, ids = srv
    code, ctype, _ = get(f"/file/{token}/{ids['png']}")
    assert code == 200 and ctype == "image/png"


def test_wrong_token_refused(srv):
    get, token, ids = srv
    assert get(f"/file/not-the-token/{ids['pdf']}")[0] == 403


def test_protected_svg_and_missing_refused(srv):
    get, token, ids = srv
    assert get(f"/file/{token}/{ids['key']}")[0] == 403
    assert get(f"/file/{token}/{ids['svg']}")[0] == 415          # could carry scripts: not served as a page
    assert get(f"/file/{token}/{ids['gone']}")[0] == 404
    assert get(f"/file/{token}/999999")[0] == 404
