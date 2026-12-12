import json
import threading
import time
import urllib.request

from atlas import config, localai, models, modelstore
from test_api import free_port


def test_download_set_then_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log=print: None)
    monkeypatch.setattr(localai, "stop_all", lambda: None)
    fetched = []

    def fake_fetch(s, models_dir, progress, cancelled):
        fetched.append(s["file"])
        (tmp_path / "m").mkdir(exist_ok=True)
        open(f"{models_dir}/{s['file']}", "wb").close()
        progress(s["size"], s["size"])
    monkeypatch.setattr(modelstore, "fetch", fake_fetch)
    import os
    monkeypatch.setattr(modelstore, "present", lambda d, s: os.path.exists(os.path.join(d, s["file"])))
    monkeypatch.setattr(modelstore, "detect_devices", lambda cfg: [("NVIDIA GeForce RTX 4070", 7948)])
    (tmp_path / "config.local.json").write_text(json.dumps({"ai_backend": "builtin", "models_dir": str(tmp_path / "m")}))
    cfg = config.load()
    cfg.update(port=free_port(), watch_minutes=0, watch_seconds=0, root=str(tmp_path))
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
        st = call("/api/models")
        assert st["backend"] == "builtin" and st["recommended"] == "best" and not st["sets"]["standard"]["ready"]
        call("/api/models", {"action": "download", "set": "standard"})
        for _ in range(50):
            st = call("/api/models")
            if not st["job"]["running"]:
                break
            time.sleep(0.1)
        assert not st["job"]["error"], st["job"]
        assert st["sets"]["standard"]["ready"] and st["chosen"] == "standard", st
        assert len(fetched) == 5
        assert json.loads((tmp_path / "config.local.json").read_text())["model_set"] == "standard"
    finally:
        server.shutdown()
