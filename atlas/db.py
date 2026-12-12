"""SQLite storage: items (files / folder bundles), text chunks, full-text index, vectors, structure."""
import sqlite3

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY,
  path TEXT UNIQUE,
  rel TEXT,
  name TEXT,
  kind TEXT,            -- file | bundle
  ext TEXT,
  size INTEGER,
  mtime REAL,
  sha1 TEXT,
  category TEXT,        -- document, code, image, audio, video, archive, installer, other,
                        -- code-project, game-mod, tool, dataset, folder
  pages INTEGER DEFAULT 0,
  text_chars INTEGER DEFAULT 0,
  needs_ocr INTEGER DEFAULT 0,
  note TEXT,
  dup_of INTEGER,
  is_anchor INTEGER DEFAULT 0,
  node_id INTEGER,      -- placement in the structure (subject / unit / cluster)
  place_conf TEXT,      -- high | medium | low
  place_reason TEXT,
  embedded INTEGER DEFAULT 0,
  vec BLOB
);

CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY,
  item_id INTEGER,
  seq INTEGER,
  page INTEGER,
  text TEXT,
  vec BLOB
);
CREATE INDEX IF NOT EXISTS ix_chunks_item ON chunks(item_id);
CREATE INDEX IF NOT EXISTS ix_chunks_vec ON chunks(item_id) WHERE vec IS NULL;

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, tokenize='porter unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(name, keys, rel, tokenize='unicode61');

CREATE TABLE IF NOT EXISTS nodes(
  id INTEGER PRIMARY KEY,
  kind TEXT,            -- subject | unit | cluster
  parent INTEGER,
  name TEXT,
  code TEXT,
  num INTEGER,
  aliases TEXT,         -- JSON list
  topics TEXT,          -- JSON list
  anchor_items TEXT,    -- JSON list of item ids
  vec BLOB
);

CREATE TABLE IF NOT EXISTS edges(
  a INTEGER, b INTEGER, kind TEXT, weight REAL,
  PRIMARY KEY(a, b, kind)
);

CREATE TABLE IF NOT EXISTS llm_cache(key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS ocr_pages(
  sha1 TEXT, page INTEGER, text TEXT, orient TEXT, model TEXT, seconds REAL,
  PRIMARY KEY(sha1, page)
);
"""


ORGANISER_SCHEMA = """
CREATE TABLE IF NOT EXISTS headings(id TEXT PRIMARY KEY, grp TEXT, name TEXT, description TEXT,
  hidden INTEGER DEFAULT 0, user_added INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS labels(item_id INTEGER, dim TEXT, value TEXT, source TEXT,
  PRIMARY KEY(item_id, dim, value));
CREATE TABLE IF NOT EXISTS item_topics(item_id INTEGER, node_id INTEGER, source TEXT, reason TEXT,
  PRIMARY KEY(item_id, node_id));
CREATE INDEX IF NOT EXISTS ix_item_topics_node ON item_topics(node_id);
CREATE TABLE IF NOT EXISTS item_topic_blocks(item_id INTEGER, node_id INTEGER, PRIMARY KEY(item_id, node_id));
CREATE TABLE IF NOT EXISTS examples(item_id INTEGER, target_type TEXT, target TEXT, created REAL,
  PRIMARY KEY(item_id, target_type, target));
CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY, target_type TEXT, target TEXT, field TEXT, op TEXT,
  value TEXT, basis TEXT, enabled INTEGER DEFAULT 1, created REAL);
CREATE TABLE IF NOT EXISTS course_pins(item_id INTEGER PRIMARY KEY, subject_key TEXT, unit_num INTEGER, created REAL);
CREATE TABLE IF NOT EXISTS item_order(container TEXT, item_id INTEGER, pos REAL, PRIMARY KEY(container, item_id));
CREATE TABLE IF NOT EXISTS disk_batches(id INTEGER PRIMARY KEY, container TEXT, label TEXT, dest TEXT,
    created REAL, undone INTEGER DEFAULT 0, summary TEXT);
CREATE TABLE IF NOT EXISTS disk_ops(batch_id INTEGER, seq INTEGER, op TEXT, src TEXT, dst TEXT, size INTEGER,
    mtime REAL, item_id INTEGER, done INTEGER DEFAULT 0, PRIMARY KEY(batch_id, seq));
CREATE TABLE IF NOT EXISTS real_folders(container TEXT PRIMARY KEY, path TEXT, created REAL);
CREATE TABLE IF NOT EXISTS suggestions(id INTEGER PRIMARY KEY, kind TEXT, payload TEXT, status TEXT DEFAULT 'open',
  created REAL);
"""

NEW_COLUMNS = {
    "items": ["description TEXT", "main_subject TEXT", "kind_id TEXT", "kind_source TEXT", "kind_reason TEXT",
              "describe_status TEXT", "auto_kind TEXT", "auto_reason TEXT"],
    "edges": ["reason TEXT"],
}


def migrate(con):
    """Bring an existing index up to the current schema in place (adds tables and columns, never drops)."""
    con.executescript(ORGANISER_SCHEMA)
    for table, columns in NEW_COLUMNS.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for col in columns:
            if col.split()[0] not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
    con.commit()


def connect(path):
    con = sqlite3.connect(path, check_same_thread=False, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(SCHEMA)
    migrate(con)
    return con


def to_blob(v):
    v = np.asarray(v, dtype=np.float32)
    n = np.linalg.norm(v)
    if n > 0:
        v = v / n
    return v.astype(np.float16).tobytes()


def from_blob(b):
    return np.frombuffer(b, dtype=np.float16).astype(np.float32)


def get_meta(con, key, default=None):
    r = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def set_meta(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, str(value)))


def bump_version(con):
    v = int(get_meta(con, "version", "0")) + 1
    set_meta(con, "version", v)
    con.commit()
    return v


def delete_item_content(con, item_id):
    ids = [r[0] for r in con.execute("SELECT id FROM chunks WHERE item_id=?", (item_id,))]
    con.executemany("DELETE FROM chunks_fts WHERE rowid=?", [(i,) for i in ids])
    con.execute("DELETE FROM chunks WHERE item_id=?", (item_id,))
