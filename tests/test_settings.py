import json
import threading
import urllib.request

import pytest

from atlas import config, db, models, preflight
from test_api import free_port


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE", tmp_path)
    (tmp_path / "Downloads").mkdir()
    return tmp_path


def test_save_settings_roundtrip(base):
    (base / "config.local.json").write_text(json.dumps({"some_old_key": 1}), encoding="utf-8")
    cfg = config.save_settings({"max_read_mb": 500, "root": str(base / "Downloads"), "private_words": ["salary"]})
    assert cfg["max_read_mb"] == 500 and cfg["private_words"] == ["salary"]
    saved = json.loads((base / "config.local.json").read_text(encoding="utf-8"))
    assert saved["some_old_key"] == 1 and saved["max_read_mb"] == 500
    assert config.load()["max_read_mb"] == 500


@pytest.mark.parametrize("bad", [{"max_read_mb": -5}, {"nonsense": 1}, {"root": "Z:/no/such/folder/xyz"},
                                 {"llm_base_url": "http://example.com/v1"}, {"private_words": ["x"]},
                                 {"watch_seconds": "fast"}])
def test_bad_value_writes_nothing(base, bad):
    with pytest.raises(ValueError):
        config.save_settings(bad)
    assert not (base / "config.local.json").exists()


def test_private_word_protects_name():
    try:
        preflight.set_private_words(["salary"])
        assert preflight.check("nowhere", "My Salary slip.pdf") == "protected"
        assert preflight.check("nowhere", "salaryman comic.pdf") is None
    finally:
        preflight.set_private_words([])
    assert preflight.check("nowhere", "My Salary slip.pdf") is None


def test_api_settings_get_reports_index_empty(base, monkeypatch, add_item):
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    cfg = config.load()
    cfg.update(db_path=str(base / "a.db"), port=free_port(), watch_minutes=0, root=str(base / "Downloads"))
    con = db.connect(cfg["db_path"])
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(url.rstrip("/") + path, headers={"X-Atlas": "1", "Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    try:
        got = call("/api/settings")
        assert got["index_empty"] is True and got["values"]["max_read_mb"] == cfg["max_read_mb"]
        add_item(con, name="a.pdf")
        assert call("/api/settings")["index_empty"] is False
        assert "error" in call("/api/settings", {"changes": {"max_read_mb": -1}})
        assert call("/api/settings", {"changes": {"watch_seconds": 20}})["values"]["watch_seconds"] == 20
    finally:
        server.shutdown()


def test_new_install_waits_for_the_welcome_guide(base, monkeypatch):
    import time
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    cfg = config.load()
    cfg.update(db_path=str(base / "n.db"), port=free_port(), watch_minutes=0, watch_seconds=3,
               root=str(base / "Downloads"), setup_done=False)
    (base / "Downloads" / "a.txt").write_text("hello", encoding="utf-8")
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None, initial_scan=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        time.sleep(4.5)
        con = db.connect(cfg["db_path"])
        assert con.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0     # nothing read before the guide
    finally:
        server.shutdown()


def test_tour_done_is_a_saved_yes_no_setting(base):
    assert config.load()["tour_done"] is False
    assert config.save_settings({"tour_done": True})["tour_done"] is True
    assert config.load()["tour_done"] is True
    with pytest.raises(ValueError):
        config.save_settings({"tour_done": "yes"})


def test_every_script_the_page_loads_is_served():
    import re
    from atlas import server
    html = (server.WEB / "index.html").read_text(encoding="utf-8")
    for src in re.findall(r'<script src="([^"]+)"', html):
        assert src in server.STATIC, src
