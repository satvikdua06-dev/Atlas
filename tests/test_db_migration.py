import sqlite3

from atlas import db

NEW_TABLES = ["headings", "labels", "item_topics", "item_topic_blocks", "examples", "rules", "suggestions"]


def cols(c, table):
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}


def test_fresh_db_has_new_tables(con):
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in NEW_TABLES:
        assert t in names
    assert {"description", "main_subject", "kind_id", "kind_source", "kind_reason", "describe_status"} <= cols(con, "items")
    assert "reason" in cols(con, "edges")


def test_migrates_old_db(tmp_path):
    p = str(tmp_path / "old.db")
    old = sqlite3.connect(p)
    old.executescript("""
    CREATE TABLE items(id INTEGER PRIMARY KEY, path TEXT UNIQUE, rel TEXT, name TEXT, kind TEXT, ext TEXT,
      size INTEGER, mtime REAL, sha1 TEXT, category TEXT, pages INTEGER DEFAULT 0, text_chars INTEGER DEFAULT 0,
      needs_ocr INTEGER DEFAULT 0, note TEXT, dup_of INTEGER, is_anchor INTEGER DEFAULT 0, node_id INTEGER,
      place_conf TEXT, place_reason TEXT, embedded INTEGER DEFAULT 0, vec BLOB);
    CREATE TABLE edges(a INTEGER, b INTEGER, kind TEXT, weight REAL, PRIMARY KEY(a, b, kind));
    INSERT INTO items(path, name) VALUES('C:/x.pdf', 'x.pdf');
    INSERT INTO edges VALUES(1, 2, 'similar', 0.9);
    """)
    old.commit()
    old.close()
    c = db.connect(p)
    assert "description" in cols(c, "items") and "kind_id" in cols(c, "items")
    assert "reason" in cols(c, "edges")
    assert c.execute("SELECT name FROM items").fetchone()[0] == "x.pdf"
    assert c.execute("SELECT weight FROM edges").fetchone()[0] == 0.9
