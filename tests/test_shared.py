"""Shared Atlas: sign-in, access levels and that nobody sees files outside their folders, through any route."""
import json
import os
import threading
import urllib.error
import urllib.request

import pytest

from atlas import access, config, db, models, topics
from test_api import free_port


class Client:
    def __init__(self, url):
        self.url, self.cookie = url.rstrip("/"), ""

    def raw(self, path, body=None, data=None, method=None):
        headers = {"X-Atlas": "1"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url + path, headers=headers, data=data,
                                     method=method or ("POST" if data is not None else "GET"))
        try:
            r = urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as e:
            r = e
        sc = r.headers.get("Set-Cookie")
        if sc:
            self.cookie = sc.split(";")[0]
        return r.status, r.read(), r.headers

    def call(self, path, body=None, data=None):
        code, raw, _ = self.raw(path, body, data)
        try:
            return code, json.loads(raw)
        except ValueError:
            return code, raw


@pytest.fixture
def site(tmp_path, monkeypatch, add_item):
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    root = tmp_path / "share"
    for d in ("Finance/Payroll", "Engineering"):
        (root / d).mkdir(parents=True)
    for key, rel in (("q1", "Finance/q1 report.pdf"), ("pay", "Finance/Payroll/may report.pdf"),
                     ("spec", "Engineering/secret engine report.pdf")):
        (root / rel).write_bytes(b"%PDF-1.4 " + key.encode())
    cfg = config.load()
    cfg.update(db_path=str(tmp_path / "data" / "a.db"), port=free_port(), watch_minutes=0, watch_seconds=0,
               root=str(root), shared=True, share_enabled=False, setup_done=True, auto_accept_uploads=False)
    os.makedirs(tmp_path / "data")
    con = db.connect(cfg["db_path"])
    ids = {}
    for key, rel in (("q1", "Finance/q1 report.pdf"), ("pay", "Finance/Payroll/may report.pdf"),
                     ("spec", "Engineering/secret engine report.pdf")):
        ids[key] = add_item(con, path=str(root / rel), rel=rel, name=os.path.basename(rel), kind_id="work.reports",
                            kind_source="kind", auto_kind="work.reports", vec=db.to_blob([1, 0, 0]))
        con.execute("INSERT INTO chunks(item_id, seq, page, text) VALUES(?,1,1,?)", (ids[key], f"quarterly report {key}"))
    t = topics.get_or_create_topic(con, "Engines")
    con.execute("INSERT INTO item_topics VALUES(?, ?, 'entity', 'about engines')", (ids["spec"], t))
    from atlas.indexer import rebuild_item_fts
    rebuild_item_fts(con)
    con.execute("INSERT INTO chunks_fts(rowid, text) SELECT id, text FROM chunks")
    db.bump_version(con)
    con.commit()
    ids["topic"] = t
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    admin = Client(url)
    code, out = admin.call("/api/setup", {"username": "boss", "name": "Boss", "password": "boss-pass-1"})
    assert out == {"ok": True}
    _, out = admin.call("/api/admin", {"action": "add_level", "name": "Finance staff"})
    lvl = out["levels"][0]["id"]
    admin.call("/api/admin", {"action": "set_grants", "id": lvl, "grants": [
        {"folder": "Finance", "mode": "view"}, {"folder": "Finance/Payroll", "mode": "edit"}]})
    admin.call("/api/admin", {"action": "add_user", "username": "anna", "name": "Anna", "password": "temp-pass-1",
                              "level_id": lvl})
    anna = Client(url)
    _, out = anna.call("/api/login", {"username": "anna", "password": "temp-pass-1"})
    assert out == {"must_change": True}
    _, out = anna.call("/api/login", {"username": "anna", "password": "temp-pass-1", "new_password": "anna-pass-1"})
    assert out == {"ok": True}
    yield {"url": url, "admin": admin, "anna": anna, "ids": ids, "root": root, "cfg": cfg, "server": server,
           "con": con}
    server.shutdown()


def tree_ids(nodes, out=None):
    out = set() if out is None else out
    for n in nodes:
        out |= {i["id"] for i in n["items"]}
        tree_ids(n["children"], out)
    return out


def labels(nodes, out=None):
    out = set() if out is None else out
    for n in nodes:
        out.add(n["label"])
        labels(n["children"], out)
    return out


def test_nothing_works_without_signing_in(site):
    c = Client(site["url"])
    code, raw, _ = c.raw("/")
    assert code == 200 and b"Sign in" in raw and b"app.js" not in raw
    for path in ("/api/tree", "/api/search?q=report", f"/api/item?id={site['ids']['q1']}",
                 f"/download/{site['ids']['q1']}", "/app.js"):
        assert c.raw(path)[0] == 401, path
    assert c.call("/api/ask", {"q": "report"})[0] == 401


def test_admin_account_only_once(site):
    code, out = Client(site["url"]).call("/api/setup", {"username": "x", "password": "another-pass"})
    assert code == 403


def test_wrong_password_then_lockout(site):
    c = Client(site["url"])
    for _ in range(5):
        assert c.call("/api/login", {"username": "anna", "password": "nope"})[1]["error"]
    code, out = c.call("/api/login", {"username": "anna", "password": "anna-pass-1"})
    assert code == 429


def test_tree_search_and_counts_only_show_their_folders(site):
    anna, ids = site["anna"], site["ids"]
    tree = anna.call("/api/tree")[1]
    assert tree_ids(tree) == {ids["q1"], ids["pay"]}
    assert "Engines" not in labels(tree)                        # a topic with only hidden files disappears
    res = anna.call("/api/search?q=report")[1]
    assert {r["id"] for r in res["results"]} == {ids["q1"], ids["pay"]}
    assert anna.call("/api/status")[1]["items"] == 2
    boss_tree = site["admin"].call("/api/tree")[1]
    assert ids["spec"] in tree_ids(boss_tree)


def test_hidden_file_unreachable_by_id(site):
    anna, spec = site["anna"], site["ids"]["spec"]
    status = anna.call("/api/status")[1]
    assert anna.call(f"/api/item?id={spec}")[0] == 404
    assert anna.raw(f"/download/{spec}")[0] == 404
    assert anna.raw(f"/file/{status['file_token']}/{spec}")[0] == 404
    code, raw, hdr = anna.raw(f"/download/{site['ids']['q1']}")
    assert code == 200 and raw == b"%PDF-1.4 q1" and "attachment" in hdr["Content-Disposition"]


def test_network_and_smart_views_filtered(site):
    anna, ids = site["anna"], site["ids"]
    for scope in ("all", "organised"):
        g = anna.call(f"/api/graph?scope={scope}")[1]
        files = {n["id"] for n in g["nodes"] if n["kind"] == "file"}
        assert files <= {f"i{ids['q1']}", f"i{ids['pay']}"} and f"i{ids['spec']}" not in files
        assert not any(n["label"] == "Engines" for n in g["nodes"])
    sm = anna.call("/api/smart?key=recent")[1]
    assert ids["spec"] not in {i["id"] for i in sm["items"]}


def test_ask_only_gives_the_ai_their_files(site):
    from atlas.engine import Engine
    eng = Engine(site["cfg"])
    eng.llm_status = lambda fresh=False: {"chat": True, "embed": False}
    sc = access.scope(site["con"], {"admin": False, "level_id": site["con"].execute(
        "SELECT level_id FROM users WHERE username='anna'").fetchone()[0]})
    found, msgs, err = eng._prepare_ask("engine report", allowed=sc.visible)
    assert "secret engine report" not in json.dumps(msgs)
    assert ids_of(found) <= sc.visible


def ids_of(found):
    return {r["id"] for r in found["results"]}


def test_admin_only_routes_refused(site):
    anna = site["anna"]
    for path in ("/api/rules", "/api/admin", "/api/audit", "/api/models", "/api/real"):
        assert anna.call(path)[0] == 403, path
    for path, body in (("/api/reindex", {}), ("/api/settings", {"changes": {"root": "C:/"}}),
                       ("/api/open", {"id": site["ids"]["q1"]}), ("/api/order", {"container": "x", "items": []}),
                       ("/api/rules", {"action": "create"}), ("/api/admin", {"action": "add_level", "name": "x"}),
                       ("/api/real", {"action": "plan", "container": "x"})):
        assert anna.call(path, body)[0] == 403, path


def test_view_only_folder_cant_request_changes(site):
    code, out = site["anna"].call("/api/category", {"item": site["ids"]["q1"], "kind_id": "records.receipts"})
    assert code == 403


def test_edit_request_waits_for_admin(site):
    anna, admin, ids, con = site["anna"], site["admin"], site["ids"], site["con"]
    code, out = anna.call("/api/category", {"item": ids["pay"], "kind_id": "records.receipts"})
    assert out["requested"]
    kind = lambda: con.execute("SELECT kind_id FROM items WHERE id=?", (ids["pay"],)).fetchone()[0]  # noqa: E731
    assert kind() == "work.reports"
    reqs = admin.call("/api/admin")[1]["requests"]
    assert len(reqs) == 1 and "may report.pdf" in reqs[0]["summary"]
    admin.call("/api/admin", {"action": "decide", "id": reqs[0]["id"], "approve": True})
    assert kind() == "records.receipts"
    mine = anna.call("/api/mine")[1]["requests"]
    assert mine[0]["status"] == "approved"


def test_upload_waits_then_lands_in_folder(site):
    anna, admin, root = site["anna"], site["admin"], site["root"]
    code, out = anna.call("/api/upload?folder=Engineering&name=x.pdf", data=b"hello")
    assert code == 403
    code, out = anna.call("/api/upload?folder=Finance%2FPayroll&name=june.pdf", data=b"june pay")
    assert out["requested"] and not (root / "Finance" / "Payroll" / "june.pdf").exists()
    ups = admin.call("/api/admin")[1]["uploads"]
    assert ups[0]["name"] == "june.pdf"
    admin.call("/api/admin", {"action": "decide_upload", "id": ups[0]["id"], "approve": True})
    assert (root / "Finance" / "Payroll" / "june.pdf").read_bytes() == b"june pay"


def test_upload_name_cant_escape(site):
    code, out = site["anna"].call("/api/upload?folder=Finance%2FPayroll&name=..%2F..%2Fevil.pdf", data=b"x")
    assert out["requested"]
    up = site["admin"].call("/api/admin")[1]["uploads"][0]
    assert up["name"] == "evil.pdf"
    code, out = site["anna"].call("/api/upload?folder=..%2F..&name=a.pdf", data=b"x")
    assert code == 400


def test_auto_accept_puts_uploads_straight_in(site):
    site["admin"].call("/api/settings", {"changes": {"auto_accept_uploads": True}})
    code, out = site["anna"].call("/api/upload?folder=Finance%2FPayroll&name=auto.pdf", data=b"auto")
    assert out["added"] and (site["root"] / "Finance" / "Payroll" / "auto.pdf").exists()


def test_activity_log_and_signout(site):
    anna, admin = site["anna"], site["admin"]
    anna.call("/api/search?q=quarterly")
    log = admin.call("/api/audit")[1]["log"]
    assert any(e["username"] == "anna" and e["action"] == "searched" and e["detail"] == "quarterly" for e in log)
    anna.call("/api/logout", {})
    assert anna.call("/api/tree")[0] == 401


def test_admin_cant_lock_themselves_out(site):
    admin = site["admin"]
    me = admin.call("/api/me")[1]["user"]
    assert admin.call("/api/admin", {"action": "update_user", "id": me["id"], "admin": False})[1]["error"]
    assert admin.call("/api/admin", {"action": "delete_user", "id": me["id"]})[1]["error"]


def test_personal_atlas_unchanged_without_shared(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    cfg = config.load()
    cfg.update(db_path=str(tmp_path / "a.db"), port=free_port(), watch_minutes=0, root=str(tmp_path))
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        c = Client(url)
        assert c.call("/api/tree")[0] == 200
        assert c.call("/api/me")[1]["user"]["admin"] is True
    finally:
        server.shutdown()


def test_shared_profile_has_its_own_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(config, "SHARED", True)
    monkeypatch.setattr(config, "SHARED_DEFAULTS", {**config.SHARED_DEFAULTS, "root": str(tmp_path / "AtlasShared")})
    cfg = config.load()
    assert cfg["shared"] and cfg["port"] == 8781 and cfg["ai_backend"] == "builtin"
    assert cfg["db_path"] == str(tmp_path / "shared" / "data" / "atlas.db")
    assert os.path.isdir(tmp_path / "AtlasShared")
    config.save_settings({"auto_accept_uploads": True})
    assert (tmp_path / "shared" / "settings.json").exists() and not (tmp_path / "config.local.json").exists()


def test_tell_atlas_only_names_their_topics(site):
    from atlas import views
    sc = access.scope(site["con"], {"admin": False, "level_id": site["con"].execute(
        "SELECT level_id FROM users WHERE username='anna'").fetchone()[0]})
    assert "Engines" not in views._rule_targets(site["con"], sc.visible)["topic"]
    assert "Engines" in views._rule_targets(site["con"])["topic"]
