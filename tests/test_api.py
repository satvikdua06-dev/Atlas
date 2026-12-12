import json
import socket
import threading
import urllib.request

import pytest

from atlas import config, db, headings, models, topics


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def api(tmp_path, monkeypatch, add_item):
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    cfg = config.load()
    cfg.update(db_path=str(tmp_path / "a.db"), port=free_port(), watch_minutes=0, root=str(tmp_path))
    con = db.connect(cfg["db_path"])
    ids = {}
    ids["logo"] = add_item(con, name="ChatGPT Image.png", category="image", kind_id="images.logos", kind_source="kind",
                           auto_kind="images.logos", description="Red ONGC logo", vec=db.to_blob([1, 0, 0]))
    ids["prop"] = add_item(con, name="ONGC_proposal.pdf", kind_id="work.reports", kind_source="kind",
                           auto_kind="work.reports", vec=db.to_blob([0, 1, 0]))
    ids["badge"] = add_item(con, name="badge.png", category="image", kind_id="images.other", kind_source="kind",
                            auto_kind="images.other", vec=db.to_blob([0.98, 0.15, 0]))
    ids["img"] = add_item(con, name="IMG_001.jpg", category="image", kind_id="images.logos", kind_source="kind",
                          auto_kind="images.logos", description="ONGC logo")
    ids["meme"] = add_item(con, name="funny.png", category="image", kind_id="images.memes", kind_source="kind",
                           auto_kind="images.memes")
    t = topics.get_or_create_topic(con, "ONGC")
    for k in ("logo", "prop"):
        con.execute("INSERT INTO item_topics VALUES(?, ?, 'entity', 'about ONGC')", (ids[k], t))
    con.execute("INSERT INTO labels VALUES(?, 'origin', 'ai-generated', 'auto')", (ids["logo"],))
    con.commit()
    ids["topic"] = t
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(url.rstrip("/") + path, headers={"X-Atlas": "1", "Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    yield call, ids, con
    server.shutdown()


def find(nodes, key):
    for n in nodes:
        if n["key"] == key:
            return n
        got = find(n.get("children", []), key)
        if got:
            return got


def ids_in(node):
    return {i["id"] for i in node["items"]}


def test_file_listed_under_category_and_topic(api):
    call, ids, _ = api
    tree = call("/api/tree")
    assert [s["key"] for s in tree] == ["topics", "categories", "smart"]
    assert ids["logo"] in ids_in(find(tree, f"n{ids['topic']}"))
    assert ids["logo"] in ids_in(find(tree, "h-images.logos"))
    assert find(tree, "h-media.music")["count"] == 0
    assert find(tree, "g-images")["count"] == 4


def test_smart_views(api):
    call, ids, _ = api
    assert {i["id"] for i in call("/api/smart?key=ai-generated")["items"]} == {ids["logo"]}
    assert {i["id"] for i in call("/api/smart?key=logos")["items"]} == {ids["logo"], ids["img"]}


def test_item_details(api):
    call, ids, _ = api
    d = call(f"/api/item?id={ids['logo']}")
    assert d["category"]["id"] == "images.logos" and d["category"]["name"] == "Logos & brand assets"
    assert [t["name"] for t in d["topics"]] == ["ONGC"] and d["labels"]["origin"] == ["ai-generated"]
    assert "connections" in d and d["description"] == "Red ONGC logo"


def test_category_remember_moves_lookalikes(api):
    call, ids, con = api
    prev = call("/api/preview", {"item": ids["logo"], "target_type": "category", "target": "images.logos"})
    assert [i["id"] for i in prev["items"]] == [ids["badge"]]
    out = call("/api/category", {"item": ids["logo"], "kind_id": "images.logos", "remember": True})
    assert ids["badge"] in out["moved"]
    assert con.execute("SELECT kind_id, kind_source FROM items WHERE id=?", (ids["badge"],)).fetchone()[:] == \
        ("images.logos", "example")


def test_rule_proposal_then_save(api):
    call, ids, con = api
    out = call("/api/category", {"item": ids["meme"], "kind_id": "images.photos", "remember": False, "rule": True})
    assert out["rule"]["target"] == "images.photos" and out["saved_rule"] is None
    rule = {"target_type": "category", "target": "images.photos", "field": "name", "op": "starts_with", "value": "IMG"}
    call("/api/rules", {"action": "create", "rule": rule})
    rules = call("/api/rules")["rules"]
    assert len(rules) == 1 and rules[0]["basis"] == "name" and rules[0]["count"] == 1


def test_conflict_follow_makes_rule_strict(api):
    call, ids, con = api
    call("/api/rules", {"action": "create", "rule": {"target_type": "category", "target": "images.photos",
                                                     "field": "name", "op": "starts_with", "value": "IMG"}})
    assert call(f"/api/item?id={ids['img']}")["category"]["id"] == "images.logos"
    review = call("/api/smart?key=needs-review")
    assert ids["img"] in {i["id"] for i in review["items"]}
    call("/api/conflict", {"item": ids["img"], "action": "follow"})
    assert call(f"/api/item?id={ids['img']}")["category"]["id"] == "images.photos"
    assert con.execute("SELECT basis FROM rules").fetchone()[0] == "name-strict"


def test_topics_add_remove(api):
    call, ids, con = api
    call("/api/topics", {"item": ids["meme"], "add": ["Goa trip"], "remove": [], "remember": False})
    call("/api/topics", {"item": ids["logo"], "add": [], "remove": [ids["topic"]], "remember": False})
    d = call(f"/api/item?id={ids['meme']}")
    assert [t["name"] for t in d["topics"]] == ["Goa trip"]
    assert call(f"/api/item?id={ids['logo']}")["topics"] == []


def test_headings_rename_hide_add(api):
    call, ids, con = api
    call("/api/headings", {"action": "rename", "id": "images.logos", "name": "Logos"})
    call("/api/headings", {"action": "hide", "id": "images.memes"})
    hid = call("/api/headings", {"action": "add", "group": "images", "name": "Car photos", "description": "Cars"})["id"]
    hs = {h["id"]: h for h in call("/api/headings")["headings"]}
    assert hs["images.logos"]["name"] == "Logos" and hs["images.memes"]["hidden"] and hid in hs
    tree = call("/api/tree")
    assert find(tree, "h-images.memes") is None
    unk = find(tree, "h-other.unknown")
    assert ids["meme"] in ids_in(unk) and any("hidden" in (i.get("note") or "") for i in unk["items"])


def test_suggestion_accept(api):
    call, ids, con = api
    topics.add_cluster_suggestions(con, [("Badges", [ids["badge"], ids["meme"]])])
    sid = call("/api/smart?key=needs-review")["suggestions"][0]["id"]
    call("/api/suggestion", {"id": sid, "action": "accept", "name": "Badges"})
    assert "Badges" in [t["name"] for t in call(f"/api/item?id={ids['badge']}")["topics"]]


def test_search_finds_image_by_caption(api):
    call, ids, con = api
    from atlas.indexer import rebuild_item_fts
    rebuild_item_fts(con)
    db.bump_version(con)
    res = call("/api/search?q=ONGC%20logo")["results"]
    assert res and res[0]["id"] in (ids["logo"], ids["img"])


def test_propose_rule_changes_nothing(api):
    call, ids, con = api
    out = call("/api/propose_rule", {"item": ids["meme"], "target_type": "category", "target": "images.photos"})
    assert out["rule"]["target"] == "images.photos"
    assert con.execute("SELECT kind_id FROM items WHERE id=?", (ids["meme"],)).fetchone()[0] == "images.memes"


def test_stop_pressed_before_image_step_is_kept(tmp_path, monkeypatch):
    import time as _t
    from atlas import describe, indexer, organise, structure
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    cfg = config.load()
    cfg.update(db_path=str(tmp_path / "s.db"), port=free_port(), watch_minutes=0, root=str(tmp_path), auto_ocr=True)
    db.connect(cfg["db_path"]).close()
    seen = {}
    monkeypatch.setattr(indexer, "index", lambda cfg, con, log: 0)
    monkeypatch.setattr(structure, "build", lambda *a, **k: None)
    monkeypatch.setattr(describe, "pending", lambda con: [{"id": 1}])

    def fake_organise(cfg, con, log, *a, **k):
        if "stop_sent" not in seen:
            seen["stop_sent"] = True
            req = urllib.request.Request(f"http://127.0.0.1:{cfg['port']}/api/describe", data=b'{"stop": true}',
                                         headers={"X-Atlas": "1", "Content-Type": "application/json"}, method="POST")
            urllib.request.urlopen(req, timeout=5).read()
    monkeypatch.setattr(organise, "organise", fake_organise)
    monkeypatch.setattr(describe, "run_describe", lambda cfg, con, log, stop: seen.setdefault("stopped", stop()) and 0)
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(url + "api/reindex", data=b"{}", headers={"X-Atlas": "1",
                                     "Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=5).read()
        for _ in range(50):
            st = urllib.request.urlopen(urllib.request.Request(url + "api/status", headers={"X-Atlas": "1"}), timeout=10)
            if not json.loads(st.read())["busy"] and "stop_sent" in seen:
                break
            _t.sleep(0.1)
        assert seen.get("stop_sent") and seen.get("stopped", True) is True   # skipped, or told to stop at once
    finally:
        server.shutdown()


def test_unticked_lookalikes_keep_their_category(api):
    call, ids, con = api
    out = call("/api/category", {"item": ids["logo"], "kind_id": "images.logos", "remember": True,
                                 "exclude": [ids["badge"]]})
    assert ids["badge"] not in out["moved"]
    assert con.execute("SELECT kind_id FROM items WHERE id=?", (ids["badge"],)).fetchone()[0] == "images.other"


def test_search_results_carry_category(api):
    call, ids, con = api
    from atlas.indexer import rebuild_item_fts
    rebuild_item_fts(con)
    db.bump_version(con)
    res = call("/api/search?q=ONGC%20logo")["results"]
    assert res[0]["kind_id"] == "images.logos"


def test_new_download_is_indexed_automatically(tmp_path, monkeypatch):
    import time as _t
    from atlas import describe, indexer, organise, structure
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    root = tmp_path / "dl"
    root.mkdir()
    cfg = config.load()
    cfg.update(db_path=str(tmp_path / "w.db"), port=free_port(), root=str(root), watch_seconds=0.2, watch_minutes=0, setup_done=True)
    db.connect(cfg["db_path"]).close()
    calls = []
    monkeypatch.setattr(indexer, "index", lambda cfg, con, log: calls.append(1) or 0)
    monkeypatch.setattr(structure, "build", lambda *a, **k: None)
    monkeypatch.setattr(organise, "organise", lambda *a, **k: None)
    monkeypatch.setattr(describe, "pending", lambda con: [])
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None)
    try:
        _t.sleep(0.6)
        assert calls == []                           # nothing new yet
        (root / "lecture.pdf").write_bytes(b"%PDF-1.4 hello")
        for _ in range(40):
            if calls:
                break
            _t.sleep(0.1)
        assert calls, "a new file in the folder should start indexing by itself"
    finally:
        server.server_close()


def test_new_download_indexed_while_scans_are_being_read(tmp_path, monkeypatch):
    import time as _t
    from atlas import describe, indexer, ocr, organise, structure
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    root = tmp_path / "dl"
    root.mkdir()
    cfg = config.load()
    cfg.update(db_path=str(tmp_path / "v.db"), port=free_port(), root=str(root), watch_seconds=0.2, watch_minutes=0, setup_done=True)
    db.connect(cfg["db_path"]).close()
    calls, release = [], threading.Event()
    monkeypatch.setattr(indexer, "index", lambda cfg, con, log: calls.append(_t.time()) or 0)
    monkeypatch.setattr(structure, "build", lambda *a, **k: None)
    monkeypatch.setattr(organise, "organise", lambda *a, **k: None)
    monkeypatch.setattr(describe, "pending", lambda con: [])
    monkeypatch.setattr(ocr, "pending", lambda con, cfg: [{"id": 1}])
    monkeypatch.setattr(ocr, "run_ocr", lambda cfg, con, log, stop: release.wait(20) and 0)   # a long read
    from atlas.server import make_server
    server, url = make_server(cfg, lambda m: None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(url + "api/ocr", data=b"{}", headers={"X-Atlas": "1",
                                     "Content-Type": "application/json"}, method="POST")
        assert json.loads(urllib.request.urlopen(req, timeout=5).read())["started"]
        _t.sleep(0.8)
        n = len(calls)
        (root / "new_lecture.pdf").write_bytes(b"%PDF-1.4 hi")
        for _ in range(40):
            if len(calls) > n:
                break
            _t.sleep(0.1)
        assert len(calls) > n, "a new download must be indexed even while scans are being read"
    finally:
        release.set()
        server.shutdown()


def test_course_api_and_topic_box_course_name(api):
    call, ids, con = api
    sid = con.execute("INSERT INTO nodes(kind, name, code, aliases) VALUES('subject', 'Psychology', '', '[\"PTS\"]')").lastrowid
    uid = con.execute("INSERT INTO nodes(kind, parent, name, num) VALUES('unit', ?, 'Health', 4)", (sid,)).lastrowid
    con.commit()
    db.bump_version(con)
    call("/api/course", {"item": ids["prop"], "subject": sid, "unit": 4})
    d = call(f"/api/item?id={ids['prop']}")
    assert d["course_pin"] == {"subject": sid, "unit": 4} and "Unit 4" in d["place"]
    out = call("/api/topics", {"item": ids["meme"], "add": ["PTS"], "remove": []})
    assert out.get("course") == sid
    assert not con.execute("SELECT 1 FROM nodes WHERE kind='topic' AND lower(name)='pts'").fetchone()
    assert con.execute("SELECT node_id FROM items WHERE id=?", (ids["meme"],)).fetchone()[0] == sid


def test_course_preview_lists_unplaced_lookalikes(api):
    call, ids, con = api
    sid = con.execute("INSERT INTO nodes(kind, name, code, aliases) VALUES('subject', 'Psychology', '', '[\"PTS\"]')").lastrowid
    con.execute("INSERT INTO nodes(kind, parent, name, num) VALUES('unit', ?, 'Health', 4)", (sid,))
    con.commit()
    got = call("/api/preview", {"item": ids["logo"], "target_type": "course", "target": f"{sid}|4"})["items"]
    assert [g["id"] for g in got] == [ids["badge"]]


def test_read_scans_are_not_flagged_unread(api):
    call, ids, con = api
    con.execute("UPDATE items SET needs_ocr=2 WHERE id=?", (ids["prop"],))
    con.execute("UPDATE items SET needs_ocr=1 WHERE id=?", (ids["logo"],))
    con.commit()
    db.bump_version(con)
    tree = call("/api/tree")
    flat = {}
    def walk(n):
        for i in n["items"]:
            flat[i["id"]] = i
        for c in n["children"]:
            walk(c)
    for s in tree:
        walk(s)
    assert flat[ids["prop"]]["ocr"] is False and flat[ids["logo"]]["ocr"] is True


def _find_key(nodes, key):
    for n in nodes:
        if n["key"] == key:
            return n
        got = _find_key(n.get("children", []), key)
        if got:
            return got


def test_manual_order_inside_a_unit_survives_rebuild(api):
    call, ids, con = api
    sid = con.execute("INSERT INTO nodes(kind, name, code, aliases) VALUES('subject', 'Psychology', '', '[\"PTS\"]')").lastrowid
    uid = con.execute("INSERT INTO nodes(kind, parent, name, num) VALUES('unit', ?, 'Social', 3)", (sid,)).lastrowid
    for k in ("logo", "prop", "badge"):
        con.execute("UPDATE items SET node_id=? WHERE id=?", (uid, ids[k]))
    con.commit()
    db.bump_version(con)
    unit = _find_key(call("/api/tree"), f"n{uid}")
    assert unit["okey"] == "course:psychology|3"
    want = [ids["prop"], ids["badge"], ids["logo"]]
    call("/api/order", {"container": unit["okey"], "items": want})
    assert [i["id"] for i in _find_key(call("/api/tree"), f"n{uid}")["items"]] == want
    # rebuild: the unit gets a new id, the order stays
    con.execute("DELETE FROM nodes WHERE kind IN ('subject', 'unit')")
    con.execute("INSERT INTO nodes(kind, name) VALUES('subject', 'Other')")
    sid2 = con.execute("INSERT INTO nodes(kind, name, code, aliases) VALUES('subject', 'Psychology', '', '[\"PTS\"]')").lastrowid
    uid2 = con.execute("INSERT INTO nodes(kind, parent, name, num) VALUES('unit', ?, 'Social', 3)", (sid2,)).lastrowid
    for k in ("logo", "prop", "badge"):
        con.execute("UPDATE items SET node_id=? WHERE id=?", (uid2, ids[k]))
    con.commit()
    db.bump_version(con)
    assert [i["id"] for i in _find_key(call("/api/tree"), f"n{uid2}")["items"]] == want


def test_unordered_files_come_after_ordered_ones(api):
    call, ids, con = api
    node = _find_key(call("/api/tree"), "h-images.logos")
    assert node["okey"] == "h:images.logos"
    call("/api/order", {"container": node["okey"], "items": [ids["img"]]})
    got = [i["id"] for i in _find_key(call("/api/tree"), "h-images.logos")["items"]]
    assert got[0] == ids["img"] and set(got) == {ids["img"], ids["logo"]}


def test_smart_views_have_no_order(api):
    call, ids, con = api
    assert "okey" not in _find_key(call("/api/tree"), "s-recent")


def test_status_reports_ui_version_that_changes_with_web_files(api, tmp_path):
    call, ids, con = api
    from atlas import server
    v1 = call("/api/status")["ui_version"]
    js = server.WEB / "app.js"
    old = js.stat().st_mtime
    import os
    os.utime(js, (old + 5, old + 5))
    try:
        assert call("/api/status")["ui_version"] != v1
    finally:
        os.utime(js, (old, old))
