"""Regression tests for the final review's Critical and Important findings."""
import json
import os
import sqlite3
import time

import pytest
from PIL import Image

from atlas import config, db, describe, headings, indexer, kinds, organise, topics, vision

CFG = {"vision_model": "g", "llm_base_url": "http://127.0.0.1:1234/v1", "chat_model": "q", "embed_model": "e"}


def img(tmp_path, name):
    p = tmp_path / name
    Image.new("RGB", (200, 100)).save(p)
    return str(p)


# 1 (Critical) protected files stay protected whatever rules or hand-set choices say, and are never described
def test_protected_image_stays_protected_and_unread(tmp_path, con, add_item):
    p = img(tmp_path, "backup_codes.png")
    i = add_item(con, name="backup_codes.png", path=p, category="image", rel="Screenshots/backup_codes.png",
                 auto_kind=headings.PROTECTED, kind_id=headings.PROTECTED, kind_source="kind")
    con.execute("INSERT INTO rules(target_type, target, field, op, value, basis, enabled, created) "
                "VALUES('category', 'images.screenshots', 'folder', 'equals', 'Screenshots', 'name', 1, 0)")
    con.commit()
    organise.apply_categories(con)
    assert con.execute("SELECT kind_id FROM items WHERE id=?", (i,)).fetchone()[0] == headings.PROTECTED
    organise.set_category(con, i, "images.screenshots")
    organise.apply_categories(con)
    assert con.execute("SELECT kind_id FROM items WHERE id=?", (i,)).fetchone()[0] == headings.PROTECTED
    assert i not in [r["id"] for r in describe.pending(con)]


def test_secret_named_image_never_pending_even_if_miscategorised(tmp_path, con, add_item):
    p = img(tmp_path, "recovery codes.png")
    add_item(con, name="recovery codes.png", path=p, category="image", kind_id="images.other")
    assert describe.pending(con) == []


# 3 + 4 (Important) Gemma failing to load restores the chat model; a model outage leaves images pending
def test_gemma_load_failure_restores_chat_and_leaves_pending(tmp_path, monkeypatch, con, add_item):
    i = add_item(con, name="a.png", path=img(tmp_path, "a.png"), category="image")
    back = []

    def boom(cfg, log):
        raise vision.VisionError("could not load")
    monkeypatch.setattr(vision, "swap_to_vision", boom)
    monkeypatch.setattr(vision, "swap_back", lambda cfg, log: back.append(1))
    describe.run_describe(CFG, con, progress=lambda m: None, embed=lambda t: [[1.0]])
    assert back == [1]
    assert con.execute("SELECT describe_status FROM items WHERE id=?", (i,)).fetchone()[0] in (None, "pending")


def test_model_outage_mid_run_leaves_images_pending(tmp_path, monkeypatch, con, add_item):
    ids = [add_item(con, name=f"{k}.png", path=img(tmp_path, f"{k}.png"), category="image") for k in range(3)]
    monkeypatch.setattr(vision, "swap_to_vision", lambda c, l: None)
    monkeypatch.setattr(vision, "swap_back", lambda c, l: None)

    def down(*a, **k):
        raise vision.VisionError("connection refused")
    monkeypatch.setattr(vision, "ask_image", down)
    describe.run_describe(CFG, con, progress=lambda m: None, embed=lambda t: [[1.0]])
    st = [r[0] for r in con.execute("SELECT describe_status FROM items")]
    assert "failed" not in st


# 5 (Important) a removed topic stays removed even if the topic disappears and comes back
def test_blocked_topic_survives_topic_recreation(con, add_item):
    for k in range(80):
        add_item(con, name=f"misc{k}.pdf", main_subject=f"thing {k}", kind_id="work.general")
    a = add_item(con, name="a.pdf", main_subject="ONGC", kind_id="work.reports")
    b = add_item(con, name="b.pdf", main_subject="ONGC", kind_id="work.reports")
    c = add_item(con, name="c.pdf", main_subject="ONGC", kind_id="work.reports")
    topics.build_topics(con)
    t = con.execute("SELECT id FROM nodes WHERE kind='topic'").fetchone()[0]
    topics.set_topics(con, a, add=[], remove=[t])
    con.execute("UPDATE items SET main_subject=NULL WHERE id IN (?, ?)", (b, c))
    topics.build_topics(con)
    con.execute("INSERT INTO nodes(kind, name) VALUES('subject', 'Unrelated')")   # so a reused id can't hide the bug
    con.execute("UPDATE items SET main_subject='ONGC' WHERE id IN (?, ?)", (b, c))
    topics.build_topics(con)
    t2 = con.execute("SELECT id FROM nodes WHERE kind='topic'").fetchone()[0]
    assert a not in {r[0] for r in con.execute("SELECT item_id FROM item_topics WHERE node_id=?", (t2,))}


# 6, 7, 8 (Important) indexer: owner rows follow renames and are cleaned on delete; changed files are re-read;
# a key anywhere in a text file keeps it out of the index
@pytest.fixture
def idx(tmp_path):
    root = tmp_path / "dl"
    root.mkdir()
    cfg = config.load()
    cfg.update(root=str(root), db_path=str(tmp_path / "i.db"))
    con = db.connect(cfg["db_path"])
    run = lambda: indexer.index(cfg, con, progress=lambda m: None, do_embed=False)  # noqa: E731
    yield root, con, run
    con.close()


def test_rename_carries_owner_corrections(idx):
    root, con, run = idx
    (root / "a.txt").write_text("binary exponential backoff notes " * 20)
    run()
    i = con.execute("SELECT id FROM items WHERE name='a.txt'").fetchone()[0]
    organise.set_category(con, i, "study.notes", remember=True)
    topics.set_topics(con, i, add=["Networks"], remove=[])
    os.rename(root / "a.txt", root / "b.txt")
    run()
    j = con.execute("SELECT id, kind_id, kind_source FROM items WHERE name='b.txt'").fetchone()
    assert tuple(j[1:]) == ("study.notes", "manual")
    assert con.execute("SELECT count(*) FROM item_topics WHERE item_id=? AND source='manual'", (j[0],)).fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM examples WHERE item_id=?", (j[0],)).fetchone()[0] == 1


def test_deleted_file_leaves_no_owner_rows(idx):
    root, con, run = idx
    (root / "a.txt").write_text("hello world " * 20)
    run()
    i = con.execute("SELECT id FROM items").fetchone()[0]
    organise.set_category(con, i, "study.notes", remember=True)
    topics.set_topics(con, i, add=["X"], remove=[])
    os.remove(root / "a.txt")
    run()
    for t in ("labels", "item_topics", "item_topic_blocks", "examples"):
        assert con.execute(f"SELECT count(*) FROM {t} WHERE item_id=?", (i,)).fetchone()[0] == 0


def test_changed_file_is_re_read(idx):
    root, con, run = idx
    p = root / "n.txt"
    p.write_text("first version " * 20)
    run()
    con.execute("UPDATE items SET auto_kind='work.general', main_subject='Old', description='old', describe_status='done'")
    con.commit()
    p.write_text("second, longer version " * 40)
    os.utime(p, (time.time() + 10, time.time() + 10))
    run()
    r = con.execute("SELECT auto_kind, main_subject, description, describe_status FROM items").fetchone()
    assert tuple(r) == (None, None, None, None)


def test_key_after_4kb_keeps_text_out(idx):
    root, con, run = idx
    (root / "notes.txt").write_text("ordinary notes line\n" * 400 + "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n")
    run()
    r = con.execute("SELECT text_chars, (SELECT count(*) FROM chunks c WHERE c.item_id=items.id AND seq>0) FROM items").fetchone()
    assert tuple(r) == (0, 0)
    it = dict(con.execute("SELECT * FROM items").fetchone())
    assert kinds.rule_kind(it, None)[0] == headings.PROTECTED


# 9 (Important) categorising must not hold the database write lock while waiting for the model
def test_run_kinds_does_not_block_writers(tmp_path, add_item):
    path = str(tmp_path / "w.db")
    con = db.connect(path)
    for k in range(3):
        add_item(con, name=f"d{k}.pdf")
    other = sqlite3.connect(path, timeout=0.3)

    class Probe:
        def status(self):
            return {"chat": True}

        def chat_json(self, messages, schema, max_tokens=0):
            try:
                other.execute("INSERT INTO meta(key, value) VALUES(?, '1')", (f"probe{time.time()}",))
                other.commit()
            except sqlite3.OperationalError as e:
                errors.append(str(e))
            return {"kind": "work.reports", "reason": "r", "main_subject": ""}
    errors = []
    kinds.run_kinds({}, con, Probe(), progress=lambda m: None)
    assert errors == []


# big downloads (games, disk images): listed by name and size only, never read or fingerprinted
def test_big_file_is_listed_not_read(idx, monkeypatch):
    root, con, run = idx
    from atlas import indexer as ix
    read = []
    monkeypatch.setattr(ix, "file_hash", lambda path, size: read.append(path) or "h")
    (root / "GTA_Setup.zip").write_bytes(b"x" * 5000)
    (root / "notes.txt").write_text("small notes " * 10)
    con.execute("DELETE FROM items")
    import atlas.config as C
    cfg = C.load()
    cfg.update(root=str(root), max_read_mb=0.002)
    ix.index(cfg, con, progress=lambda m: None, do_embed=False)
    big = dict(con.execute("SELECT * FROM items WHERE name='GTA_Setup.zip'").fetchone())
    assert big["text_chars"] == 0 and big["sha1"] is None and "too large" in big["note"]
    assert not any(p.endswith("GTA_Setup.zip") for p in read)
    assert kinds.rule_kind(big, None)[0] == "other.large"
    assert con.execute("SELECT text_chars FROM items WHERE name='notes.txt'").fetchone()[0] > 0


def test_already_indexed_big_file_becomes_list_only(idx):
    root, con, run = idx
    (root / "reports.zip").write_bytes(b"x" * 5000)
    run()                                                   # indexed with the default 300 MB limit: read
    import atlas.config as C
    cfg = C.load()
    cfg.update(root=str(root), max_read_mb=0.002)
    indexer.index(cfg, con, progress=lambda m: None, do_embed=False)
    r = dict(con.execute("SELECT * FROM items WHERE name='reports.zip'").fetchone())
    assert "too large" in r["note"] and r["text_chars"] == 0 and r["auto_kind"] is None
    assert con.execute("SELECT count(*) FROM chunks WHERE item_id=? AND seq>0", (r["id"],)).fetchone()[0] == 0
