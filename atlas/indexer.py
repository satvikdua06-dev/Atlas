"""Incremental indexing: scan -> extract -> chunk -> full-text + embeddings -> duplicates."""
import hashlib
import os
import time
from collections import defaultdict

import numpy as np

from . import db
from . import preflight
from .extract import chunk, extract
from .llm import LLM, LLMError
from .scan import scan
from .textutil import name_tokens, norm_stem


def file_hash(path, size):
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            if size <= 64 * 1024 * 1024:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            else:  # big media / installers: sample head + tail
                h.update(f.read(4 << 20))
                f.seek(-(4 << 20), os.SEEK_END)
                h.update(f.read(4 << 20))
                h.update(str(size).encode())
    except OSError:
        return None
    return h.hexdigest()


def _header(e):
    folder = os.path.dirname(e["rel"]) or "(top level)"
    return f"File name: {e['name']}\nFolder: {folder}\nType: {e['category']}"


def index(cfg, con, progress=print, do_embed=True):
    """Bring the database in line with the folder. Returns number of changed items."""
    t0 = time.time()
    progress(f"Scanning {cfg['root']} ...")
    entries = scan(cfg["root"], cfg)
    progress(f"Found {len(entries)} items ({sum(e['kind'] == 'bundle' for e in entries)} folder bundles)")

    existing = {r["path"]: r for r in con.execute("SELECT id, path, size, mtime FROM items")}
    seen, changed = set(), 0
    new_by_sha = {}
    for i, e in enumerate(entries):
        seen.add(e["path"])
        old = existing.get(e["path"])
        if old and old["size"] == e["size"] and abs((old["mtime"] or 0) - e["mtime"]) < 2:
            continue
        too_big = e["kind"] == "file" and e["size"] > cfg.get("max_read_mb", 300) * 1_000_000
        if too_big:       # a game or disk image: don't open, fingerprint or read it - just list it
            pages, info = [], {"note": f"too large to read ({e['size'] / 1e9:.1f} GB) - listed by name and size only"}
        else:
            pages, info = extract(e, cfg)
        chunks = chunk(pages)
        sha = file_hash(e["path"], e["size"]) if e["kind"] == "file" and not too_big else None
        text_chars = sum(len(t) for _, t in chunks)
        vals = (e["rel"], e["name"], e["kind"], e["ext"], e["size"], e["mtime"], sha, e["category"],
                info.get("pages", 0), text_chars, info.get("needs_ocr", 0), info.get("note"))
        if old:
            item_id = old["id"]
            db.delete_item_content(con, item_id)
            con.execute("""UPDATE items SET rel=?, name=?, kind=?, ext=?, size=?, mtime=?, sha1=?, category=?,
                           pages=?, text_chars=?, needs_ocr=?, note=?, embedded=0, vec=NULL, auto_kind=NULL,
                           auto_reason=NULL, main_subject=NULL, description=NULL, describe_status=NULL WHERE id=?""",
                        vals + (item_id,))
        else:
            cur = con.execute("""INSERT INTO items(rel, name, kind, ext, size, mtime, sha1, category, pages,
                                 text_chars, needs_ocr, note, path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              vals + (e["path"],))
            item_id = cur.lastrowid
            if sha:
                new_by_sha.setdefault(sha, item_id)
        rows = [(item_id, 0, 0, _header(e))] + [(item_id, k + 1, p, t) for k, (p, t) in enumerate(chunks)]
        for r in rows:
            cid = con.execute("INSERT INTO chunks(item_id, seq, page, text) VALUES(?,?,?,?)", r).lastrowid
            con.execute("INSERT INTO chunks_fts(rowid, text) VALUES(?, ?)", (cid, r[3]))
        if info.get("needs_ocr") and sha:
            from .ocr import apply_ocr          # handwriting already read before (moved / renamed / copied file)
            apply_ocr(con, item_id, sha, min(info.get("pages", 0), cfg.get("ocr_max_pages", 80)))
        changed += 1
        if changed % 25 == 0:
            con.commit()
            progress(f"Read {i + 1}/{len(entries)}: {e['name']}")
    listed = list_only_large(con, cfg)
    if listed:
        progress(f"{listed} file(s) over {cfg.get('max_read_mb', 300)} MB are now listed by name and size only")
        changed += listed
    purged = purge_secrets(con)
    if purged:
        progress(f"Removed stored text of {purged} file(s) that look like keys / recovery codes")
        changed += purged
    removed = [r["id"] for p, r in existing.items() if p not in seen]
    for item_id in removed:
        old = con.execute("SELECT sha1, kind_id, kind_source, kind_reason FROM items WHERE id=?", (item_id,)).fetchone()
        if old and old["sha1"] and old["sha1"] in new_by_sha:      # moved / renamed: keep the owner's corrections
            carry_corrections(con, item_id, new_by_sha[old["sha1"]], old)
        forget_owner_rows(con, item_id)
        db.delete_item_content(con, item_id)
        con.execute("DELETE FROM items WHERE id=?", (item_id,))
        con.execute("DELETE FROM edges WHERE a=? OR b=?", (item_id, item_id))
    con.commit()
    progress(f"Text extraction done: {changed} new/changed, {len(removed)} removed")

    if do_embed:
        embed_pending(cfg, con, progress)
    compute_item_vectors(con)
    mark_duplicates(con)
    rebuild_item_fts(con)
    db.bump_version(con)
    progress(f"Index ready in {time.time() - t0:.0f}s")
    return changed + len(removed)


def carry_corrections(con, old_id, new_id, old):
    if old["kind_source"] == "manual":
        con.execute("UPDATE items SET kind_id=?, kind_source='manual', kind_reason=? WHERE id=?",
                    (old["kind_id"], old["kind_reason"], new_id))
    con.execute("INSERT OR IGNORE INTO labels SELECT ?, dim, value, source FROM labels WHERE item_id=? AND source='manual'",
                (new_id, old_id))
    con.execute("INSERT OR IGNORE INTO item_topics SELECT ?, node_id, source, reason FROM item_topics "
                "WHERE item_id=? AND source='manual'", (new_id, old_id))
    con.execute("INSERT OR IGNORE INTO item_topic_blocks SELECT ?, node_id FROM item_topic_blocks WHERE item_id=?",
                (new_id, old_id))
    con.execute("INSERT OR IGNORE INTO examples SELECT ?, target_type, target, created FROM examples WHERE item_id=?",
                (new_id, old_id))
    con.execute("INSERT OR IGNORE INTO course_pins SELECT ?, subject_key, unit_num, created FROM course_pins "
                "WHERE item_id=?", (new_id, old_id))
    con.execute("INSERT OR IGNORE INTO item_order SELECT container, ?, pos FROM item_order WHERE item_id=?",
                (new_id, old_id))


def forget_owner_rows(con, item_id):
    for t in ("labels", "item_topics", "item_topic_blocks", "examples", "course_pins", "item_order"):
        con.execute(f"DELETE FROM {t} WHERE item_id=?", (item_id,))


def list_only_large(con, cfg):
    """Files over the size limit that were read before keep no text: they're listed by name and size only."""
    limit = cfg.get("max_read_mb", 300) * 1_000_000
    n = 0
    for r in con.execute("SELECT id, size FROM items WHERE kind='file' AND size>? "
                         "AND COALESCE(note, '') NOT LIKE 'too large to read%'", (limit,)).fetchall():
        for c in con.execute("SELECT id FROM chunks WHERE item_id=? AND seq>0", (r["id"],)).fetchall():
            con.execute("DELETE FROM chunks_fts WHERE rowid=?", (c[0],))
            con.execute("DELETE FROM chunks WHERE id=?", (c[0],))
        con.execute("UPDATE items SET text_chars=0, note=?, auto_kind=NULL, auto_reason=NULL, main_subject=NULL, "
                    "description=NULL, embedded=0, vec=NULL WHERE id=?",
                    (f"too large to read ({r['size'] / 1e9:.1f} GB) - listed by name and size only", r["id"]))
        n += 1
    con.commit()
    return n


def purge_secrets(con):
    """Make sure files that look like credentials keep no text in the index."""
    n = 0
    for r in con.execute("SELECT id, path, name, rel, category FROM items WHERE kind='file' AND text_chars > 0").fetchall():
        if preflight.check(r["path"], r["name"]) == "protected":
            db.delete_item_content(con, r["id"])
            hdr = _header(dict(r))
            cid = con.execute("INSERT INTO chunks(item_id, seq, page, text) VALUES(?,0,0,?)", (r["id"], hdr)).lastrowid
            con.execute("INSERT INTO chunks_fts(rowid, text) VALUES(?, ?)", (cid, hdr))
            con.execute("UPDATE items SET text_chars=0, embedded=0, vec=NULL, note=? WHERE id=?",
                        ("not read (looks like a secret/credential file)", r["id"]))
            n += 1
    con.commit()
    return n


def embed_pending(cfg, con, progress=print, batch=48):
    llm = LLM(cfg, con)
    st = llm.status()
    if not st["embed"]:
        progress(f"Embedding model '{cfg['embed_model']}' not available on the local AI server - "
                 "meaning-based search disabled until it is (keyword search still works).")
        return False
    todo = con.execute("SELECT COUNT(*) FROM chunks WHERE vec IS NULL").fetchone()[0]
    if not todo:
        return True
    progress(f"Embedding {todo} text chunks with {cfg['embed_model']} ...")
    done = 0
    while True:
        rows = con.execute("SELECT id, text FROM chunks WHERE vec IS NULL LIMIT ?", (batch,)).fetchall()
        if not rows:
            break
        try:
            vecs = llm.embed([r["text"] for r in rows])
        except LLMError as ex:
            progress(f"Embedding stopped: {ex}")
            con.commit()
            return False
        con.executemany("UPDATE chunks SET vec=? WHERE id=?",
                        [(db.to_blob(v), r["id"]) for v, r in zip(vecs, rows)])
        done += len(rows)
        if done % (batch * 10) == 0 or done == todo:
            con.commit()
            progress(f"Embedded {done}/{todo}")
    con.commit()
    return True


def compute_item_vectors(con):
    ids = [r[0] for r in con.execute("SELECT id FROM items WHERE embedded=0")]
    for item_id in ids:
        rows = con.execute("SELECT seq, vec FROM chunks WHERE item_id=? ORDER BY seq", (item_id,)).fetchall()
        if not rows or any(r["vec"] is None for r in rows):
            continue
        vs = np.stack([db.from_blob(r["vec"]) for r in rows])
        w = np.ones(len(rows), dtype=np.float32)
        if len(rows) > 1:
            w[0] = max(1.0, (len(rows) - 1) * 0.15)  # keep the file name meaningful for long docs
        v = (vs * w[:, None]).sum(0)
        con.execute("UPDATE items SET vec=?, embedded=1 WHERE id=?", (db.to_blob(v), item_id))
    con.commit()


def mark_duplicates(con):
    con.execute("UPDATE items SET dup_of=NULL")
    con.execute("DELETE FROM edges WHERE kind='version'")
    by_hash = defaultdict(list)
    by_stem = defaultdict(list)
    for r in con.execute("SELECT id, name, sha1, mtime, kind FROM items WHERE kind='file'"):
        if r["sha1"]:
            by_hash[r["sha1"]].append(r)
    for group in by_hash.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda r: (len(r["name"]), r["mtime"]))
        for r in group[1:]:
            con.execute("UPDATE items SET dup_of=? WHERE id=?", (group[0]["id"], r["id"]))
    for r in con.execute("SELECT id, name FROM items WHERE kind='file' AND dup_of IS NULL"):
        stem = norm_stem(r["name"])
        if len(stem) >= 4:
            by_stem[stem].append(r["id"])
    for ids in by_stem.values():
        for a in ids:
            for b in ids:
                if a < b:
                    con.execute("INSERT OR IGNORE INTO edges(a,b,kind,weight,reason) VALUES(?,?,'version',0.95,"
                                "'another version of this file')", (a, b))
    con.commit()


def rebuild_item_fts(con):
    """items_fts: file name + split name tokens + placement (subject/unit names, aliases)."""
    con.execute("DELETE FROM items_fts")
    nodes = {r["id"]: r for r in con.execute("SELECT id, kind, parent, name, code, num, aliases FROM nodes")}

    def place_words(node_id):
        out = []
        while node_id and node_id in nodes:
            n = nodes[node_id]
            out += [n["name"] or "", n["code"] or "", (n["aliases"] or "").replace('"', " ")]
            if n["kind"] == "unit":
                out.append(f"unit {n['num']}")
            node_id = n["parent"]
        return " ".join(out)

    from . import headings
    hnames = {h["id"]: f"{h['name']} {h['group_name']}" for h in headings.load(con)}
    extra = defaultdict(list)
    for item_id, value in con.execute("SELECT item_id, value FROM labels WHERE dim IN ('origin', 'characteristic')"):
        extra[item_id].append(value.replace("-", " "))
    for item_id, name in con.execute("SELECT m.item_id, n.name FROM item_topics m JOIN nodes n ON n.id=m.node_id"):
        extra[item_id].append(name)
    rows = con.execute("SELECT id, name, rel, node_id, description, main_subject, kind_id FROM items").fetchall()
    con.executemany("INSERT INTO items_fts(rowid, name, keys, rel) VALUES(?,?,?,?)",
                    [(r["id"], r["name"], " ".join([" ".join(name_tokens(r["name"])), place_words(r["node_id"]),
                                                    r["description"] or "", r["main_subject"] or "",
                                                    hnames.get(r["kind_id"] or "", ""), " ".join(extra[r["id"]])]),
                      r["rel"]) for r in rows])
    con.commit()
