import os

import pytest

from atlas import config, db, realfolders as rf, topics
from atlas.engine import Engine


@pytest.fixture
def world(tmp_path, add_item):
    root = tmp_path / "Downloads"
    root.mkdir()
    cfg = config.load()
    cfg.update(db_path=str(tmp_path / "r.db"), root=str(root))
    eng = Engine(cfg)
    con = eng.con

    def file(name, text="hello", sub=None):
        d = root / sub if sub else root
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        p.write_text(text, encoding="utf-8")
        st = p.stat()
        rel = os.path.relpath(p, root)
        return add_item(con, path=str(p), rel=rel, name=name, size=st.st_size, mtime=st.st_mtime,
                        kind_id="work.reports", kind_source="kind")
    t = topics.get_or_create_topic(con, "ONGC")

    def in_topic(*ids, node=t):
        for i in ids:
            con.execute("INSERT INTO item_topics VALUES(?, ?, 'entity', 'about ONGC')", (i, node))
        con.commit()
        db.bump_version(con)
    yield eng, con, root, file, in_topic, t
    con.close()


def container_of(con, t):
    code = con.execute("SELECT code FROM nodes WHERE id=?", (t,)).fetchone()[0]
    return f"topic:{code or t}"


def path_of(con, i):
    return con.execute("SELECT path FROM items WHERE id=?", (i,)).fetchone()[0]


def test_plan_defaults_and_skips(world):
    eng, con, root, file, in_topic, t = world
    a = file("ONGC logo.png")
    secret = file("ongc api_key.txt")
    in_topic(a, secret)
    p = rf.plan(eng, container_of(con, t))
    assert p["dest"] == str(root / "ONGC")
    rows = {r["id"]: r for r in p["rows"]}
    assert rows[a]["action"] == "move" and rows[a]["dst"] == str(root / "ONGC" / "ONGC logo.png")
    assert rows[secret]["action"] == "skip" and "private" in rows[secret]["reason"]
    assert rows[a]["also"] and rows[a]["also"][0]["label"] == "Reports & proposals"


def test_run_moves_and_updates_index(world):
    eng, con, root, file, in_topic, t = world
    a = file("ONGC logo.png")
    in_topic(a)
    c = container_of(con, t)
    out = rf.run(eng, c, str(root / "ONGC"), {})
    assert out["moved"] == 1
    assert (root / "ONGC" / "ONGC logo.png").exists() and not (root / "ONGC logo.png").exists()
    assert path_of(con, a) == str(root / "ONGC" / "ONGC logo.png")
    assert con.execute("SELECT rel FROM items WHERE id=?", (a,)).fetchone()[0] == os.path.join("ONGC", "ONGC logo.png")
    assert rf.real_folders(con)[c] == str(root / "ONGC")
    assert con.execute("SELECT node_id FROM item_topics WHERE item_id=?", (a,)).fetchone()[0] == t


def test_name_clash_gets_suffix(world):
    eng, con, root, file, in_topic, t = world
    (root / "ONGC").mkdir()
    (root / "ONGC" / "plan.pdf").write_text("someone else's", encoding="utf-8")
    a = file("plan.pdf", "mine")
    in_topic(a)
    rf.run(eng, container_of(con, t), str(root / "ONGC"), {})
    assert (root / "ONGC" / "plan (2).pdf").read_text(encoding="utf-8") == "mine"
    assert con.execute("SELECT name FROM items WHERE id=?", (a,)).fetchone()[0] == "plan (2).pdf"


def test_already_filed_file_is_linked(world):
    eng, con, root, file, in_topic, t = world
    a = file("logo.png", "pixels")
    in_topic(a)
    rf.run(eng, container_of(con, t), str(root / "ONGC"), {})
    logos = "h:work.reports"
    p = rf.plan(eng, logos)
    row = next(r for r in p["rows"] if r["id"] == a)
    assert row["action"] == "link" and "ONGC" in row["reason"]
    out = rf.run(eng, logos, p["dest"], {})
    linked = root / "Reports & proposals" / "logo.png"
    assert out["linked"] == 1 and linked.read_text(encoding="utf-8") == "pixels"
    assert os.stat(linked).st_nlink == 2 and (root / "ONGC" / "logo.png").exists()


def test_copy_choice(world):
    eng, con, root, file, in_topic, t = world
    a = file("logo.png", "pixels")
    in_topic(a)
    rf.run(eng, container_of(con, t), str(root / "ONGC"), {})
    out = rf.run(eng, "h:work.reports", str(root / "Logos"), {a: "copy"})
    assert out["copied"] == 1 and os.stat(root / "Logos" / "logo.png").st_nlink == 1


def test_undo_restores_everything(world):
    eng, con, root, file, in_topic, t = world
    a = file("a.pdf")
    b = file("b.pdf", sub="old")
    in_topic(a, b)
    c = container_of(con, t)
    out = rf.run(eng, c, str(root / "ONGC"), {})
    res = rf.undo(eng, out["batch"])
    assert res["restored"] == 2 and not res["kept"]
    assert (root / "a.pdf").exists() and (root / "old" / "b.pdf").exists() and not (root / "ONGC").exists()
    assert path_of(con, a) == str(root / "a.pdf")
    assert c not in rf.real_folders(con)
    assert rf.batches(con)[0]["undone"]


def test_undo_keeps_changed_copy(world):
    eng, con, root, file, in_topic, t = world
    a = file("logo.png", "pixels")
    in_topic(a)
    rf.run(eng, container_of(con, t), str(root / "ONGC"), {})
    out = rf.run(eng, "h:work.reports", str(root / "Logos"), {a: "copy"})
    (root / "Logos" / "logo.png").write_text("edited a lot more", encoding="utf-8")
    res = rf.undo(eng, out["batch"])
    assert (root / "Logos" / "logo.png").exists() and res["kept"][0]["name"] == "logo.png"


def test_undo_when_original_spot_taken(world):
    eng, con, root, file, in_topic, t = world
    a = file("a.pdf", "mine")
    in_topic(a)
    out = rf.run(eng, container_of(con, t), str(root / "ONGC"), {})
    (root / "a.pdf").write_text("new download", encoding="utf-8")
    rf.undo(eng, out["batch"])
    assert (root / "a (2).pdf").read_text(encoding="utf-8") == "mine"
    assert (root / "a.pdf").read_text(encoding="utf-8") == "new download"


def test_locked_or_missing_file_is_skipped(world):
    eng, con, root, file, in_topic, t = world
    a = file("gone.pdf")
    b = file("ok.pdf")
    in_topic(a, b)
    os.remove(root / "gone.pdf")
    out = rf.run(eng, container_of(con, t), str(root / "ONGC"), {})
    assert out["moved"] == 1 and out["skipped"][0]["name"] == "gone.pdf"


def test_dest_outside_root_refused(world, tmp_path):
    eng, con, root, file, in_topic, t = world
    a = file("a.pdf")
    in_topic(a)
    with pytest.raises(ValueError):
        rf.run(eng, container_of(con, t), str(tmp_path / "elsewhere"), {})
    assert (root / "a.pdf").exists()


def test_course_units_get_subfolders(world):
    eng, con, root, file, in_topic, t = world
    sid = con.execute("INSERT INTO nodes(kind, name, code) VALUES('subject', 'Psychology', 'PTS')").lastrowid
    uid = con.execute("INSERT INTO nodes(kind, parent, name, num) VALUES('unit', ?, 'Health: and Wellbeing', 4)",
                      (sid,)).lastrowid
    a = file("Coping.pdf")
    b = file("Overview.pptx")
    con.execute("UPDATE items SET node_id=? WHERE id=?", (uid, a))
    con.execute("UPDATE items SET node_id=? WHERE id=?", (sid, b))
    con.commit()
    db.bump_version(con)
    p = rf.plan(eng, "course:pts|")
    rows = {r["id"]: r for r in p["rows"]}
    assert p["dest"] == str(root / "Courses" / "Psychology (PTS)")
    assert rows[a]["dst"] == str(root / "Courses" / "Psychology (PTS)" / "Unit 4 - Health and Wellbeing" / "Coping.pdf")
    assert rows[b]["dst"] == str(root / "Courses" / "Psychology (PTS)" / "Overview.pptx")


def test_api_plan_run_undo(world, monkeypatch):
    import json
    import threading
    import urllib.request
    from atlas import models
    from test_api import free_port
    eng, con, root, file, in_topic, t = world
    a = file("a.pdf")
    in_topic(a)
    monkeypatch.setattr(models, "ensure_loaded", lambda cfg, log: None)
    cfg = dict(eng.cfg, port=free_port(), watch_minutes=0, watch_seconds=0)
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
        c = container_of(con, t)
        p = call("/api/real", {"action": "plan", "container": c})
        assert p["rows"][0]["action"] == "move"
        out = call("/api/real", {"action": "run", "container": c, "dest": p["dest"], "choices": {}})
        assert out["moved"] == 1 and (root / "ONGC" / "a.pdf").exists()
        got = call("/api/real")
        assert got["folders"][c] == p["dest"] and got["batches"][0]["id"] == out["batch"]
        assert call("/api/real", {"action": "undo", "batch": out["batch"]})["restored"] == 1
        assert "error" in call("/api/real", {"action": "run", "container": c, "dest": str(root.parent), "choices": {}})
    finally:
        server.shutdown()
