"""Switching between the personal and the shared Atlas from inside the app."""
import threading

from atlas import config, models
from test_api import free_port
from test_shared import Client, site  # noqa: F401  (fixture)


def _data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)


def test_opens_the_one_used_last(tmp_path, monkeypatch):
    _data(tmp_path, monkeypatch)
    assert config.choose_mode(["app.py"]) == "personal"          # first start ever
    config.remember_mode("shared")
    assert config.choose_mode(["app.py"]) == "shared"
    assert config.choose_mode(["app.py", "--personal"]) == "personal"   # a flag always wins
    config.remember_mode("personal")
    assert config.choose_mode(["app.py", "--shared"]) == "shared"


def test_unreadable_memory_means_personal(tmp_path, monkeypatch):
    _data(tmp_path, monkeypatch)
    config.mode_path().parent.mkdir(parents=True, exist_ok=True)
    config.mode_path().write_text("nonsense")
    assert config.choose_mode(["app.py"]) == "personal"


def _personal(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    cfg = config.load()
    cfg.update(db_path=str(tmp_path / "a.db"), port=free_port(), watch_minutes=0, root=str(tmp_path))
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, Client(url)


def test_personal_atlas_switches_to_shared(tmp_path, monkeypatch):
    server, c = _personal(tmp_path, monkeypatch)
    try:
        assert c.call("/api/settings")[1]["can_switch"] is False       # no app window to reopen
        assert "error" in c.call("/api/switch_mode", {"to": "shared"})[1]
        asked = []
        server.on_switch = asked.append
        assert c.call("/api/settings")[1]["can_switch"] is True
        assert "error" in c.call("/api/switch_mode", {"to": "personal"})[1]   # already personal
        assert "error" in c.call("/api/switch_mode", {"to": "elsewhere"})[1]
        assert asked == []
        assert c.call("/api/switch_mode", {"to": "shared"})[1] == {"ok": True}
        assert asked == ["shared"]
    finally:
        server.shutdown()


def test_only_the_admin_on_this_computer_switches_back(site):
    asked = []
    site["server"].on_switch = asked.append
    assert site["anna"].call("/api/switch_mode", {"to": "personal"})[0] == 403
    assert site["admin"].call("/api/switch_mode", {"to": "personal"})[1] == {"ok": True}
    assert asked == ["personal"]


def test_huge_request_refused_before_sign_in(site):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(site["url"] + "api/login", data=b"{" + b" " * 2_000_000 + b"}",
                                 headers={"X-Atlas": "1", "Content-Type": "application/json"})
    try:
        code = urllib.request.urlopen(req, timeout=15).status
    except urllib.error.HTTPError as e:
        code = e.code
    except (ConnectionError, urllib.error.URLError):
        code = 413                                   # refused before it finished sending: just as good
    assert code == 413


def test_shared_atlas_skips_the_welcome_guide(tmp_path, monkeypatch):
    _data(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "SHARED", True)
    monkeypatch.setattr(config, "SHARED_DEFAULTS", {**config.SHARED_DEFAULTS, "root": str(tmp_path / "AtlasShared")})
    assert config.load()["setup_done"] is True


def test_shared_atlas_uses_the_same_ai_quality(tmp_path, monkeypatch):
    import json
    _data(tmp_path, monkeypatch)
    (tmp_path / "config.local.json").write_text(json.dumps({"ai_backend": "builtin", "model_set": "best"}))
    monkeypatch.setattr(config, "SHARED", True)
    monkeypatch.setattr(config, "SHARED_DEFAULTS", {**config.SHARED_DEFAULTS, "root": str(tmp_path / "AtlasShared")})
    cfg = config.load()
    assert cfg["model_set"] == "best" and cfg["chat_model"] == "qwen2.5-7b-instruct"   # the models already downloaded
    config.save_settings({"model_set": "standard"})                                       # its own choice wins
    assert config.load()["model_set"] == "standard"
