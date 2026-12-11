"""Connections between files, each with a reason: same series, mentions, downloaded together.

(Copies, versions and similar-content links are made elsewhere; `connections` lists all of them.)
"""
import re
from collections import defaultdict

import numpy as np

from . import db, headings
from .topics import GENERIC_WORDS

SERIES_TAIL = re.compile(r"(?i)[-_ ]?(\d+|front|back|side|profile|hero|3q|top|bottom|left|right|closeup|full)$")
COPY_TAIL = re.compile(r"\s*\(\d+\)$")
CAMERA_STEM = re.compile(r"(?i)^(img|dsc|dscn|dcim|pxl|vid|mov|photo|image|pic|scan|screenshot|screen shot|"
                         r"whatsapp (image|video)|document|untitled|file|new|download|capture|snapshot)[-_ ]?\d*$")
WEIGHT = {"duplicate": 1.0, "version": 0.95, "series": 0.9, "mentions": 0.85, "together": 0.6}
TOGETHER_SECONDS, TOGETHER_SIM, MAX_BURST = 120, 0.6, 8
MAX_TOPIC_FOR_MENTION = 10


def _folder(rel):
    rel = (rel or "").replace("\\", "/")
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def _series_stem(name):
    base = COPY_TAIL.sub("", name.rsplit(".", 1)[0])
    stem = SERIES_TAIL.sub("", base)
    if stem == base or len(stem) < 3 or CAMERA_STEM.match(stem):
        return None, None             # camera/scanner numbering is not a series
    return stem.lower(), base.lower()


def _edge(con, a, b, kind, reason):
    if a == b:
        return 0
    a, b = min(a, b), max(a, b)
    return con.execute("INSERT OR IGNORE INTO edges(a, b, kind, weight, reason) VALUES(?,?,?,?,?)",
                       (a, b, kind, WEIGHT[kind], reason)).rowcount


def _series(con, items):
    groups = defaultdict(list)
    for r in items:
        stem, base = _series_stem(r["name"])
        if stem:
            groups[(_folder(r["rel"]), stem)].append((base, r))
    n = 0
    for (_, stem), mem in groups.items():
        if len({b for b, _ in mem}) < 2:
            continue
        mem.sort(key=lambda x: x[0])
        ids = [r["id"] for _, r in mem]
        pairs = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]] if len(ids) <= 12 else list(zip(ids, ids[1:]))
        for a, b in pairs:
            n += _edge(con, a, b, "series", f"same series: {stem}")
    return n


def _distinct_stems(items):
    """File-name stems that name one specific file (≥ 5 letters, not generic, used by at most 3 files)."""
    by = defaultdict(list)
    for r in items:
        base = COPY_TAIL.sub("", r["name"].rsplit(".", 1)[0]).lower()
        words = re.findall(r"[a-z]+", base)
        multi = len(re.findall(r"[a-z]+|\d+", base)) >= 2      # 'kalman_tutorial', 'lab3' - not 'react'
        if multi and len(re.sub(r"[^a-z]", "", base)) >= 5 and not all(w in GENERIC_WORDS for w in words):
            by[base].append(r["id"])
    return {s: ids for s, ids in by.items() if len(ids) <= 3}


def _mentions(con, items):
    texts = {}
    for r in items:
        t = " ".join(x[0] for x in con.execute("SELECT text FROM chunks WHERE item_id=? AND seq>0 ORDER BY seq LIMIT 8",
                                               (r["id"],)))[:8000]
        texts[r["id"]] = ((r["description"] or "") + " " + t).lower()
    terms = defaultdict(set)            # term -> files it points to
    reason = {}
    for t in con.execute("SELECT id, name FROM nodes WHERE kind='topic'").fetchall():
        mem = [r[0] for r in con.execute("SELECT item_id FROM item_topics WHERE node_id=?", (t[0],))]
        key = t[1].lower().strip()
        if 0 < len(mem) <= MAX_TOPIC_FOR_MENTION and len(key) >= 3:
            terms[key].update(mem)
            reason[key] = t[1]
    for stem, ids in _distinct_stems(items).items():
        terms[stem].update(ids)
        reason.setdefault(stem, stem)
    if not terms:
        return 0
    pat = re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(k) for k in sorted(terms, key=len, reverse=True)) +
                     r")(?![a-z0-9])")
    found = {a: set(m.group(1) for m in pat.finditer(text)) for a, text in texts.items()}
    df = defaultdict(int)
    for terms_in in found.values():
        for term in terms_in:
            df[term] += 1
    background = max(10, int(0.02 * len(texts)))    # a name in that many files is background, not a connection
    n = 0
    for a, terms_in in found.items():
        for term in terms_in:
            if df[term] > background:
                continue
            for b in terms[term]:
                if b != a:
                    n += _edge(con, a, b, "mentions", f"mentions '{reason[term]}'")
    return n


def _together(con, items):
    """Small bursts of downloads into one folder (at most 8 files within 2 minutes) whose content is related.
    Bigger bursts are unzips or bulk copies, not deliberate downloads."""
    by_folder = defaultdict(list)
    for r in items:
        if r["vec"] is not None and r["mtime"]:
            by_folder[_folder(r["rel"])].append(r)
    n = 0
    for rows in by_folder.values():
        rows.sort(key=lambda r: r["mtime"])
        bursts, cur = [], [rows[0]] if rows else []
        for r in rows[1:]:
            if r["mtime"] - cur[-1]["mtime"] <= TOGETHER_SECONDS:
                cur.append(r)
            else:
                bursts.append(cur)
                cur = [r]
        if cur:
            bursts.append(cur)
        for b in bursts:
            if not 2 <= len(b) <= MAX_BURST:
                continue
            vecs = [db.from_blob(r["vec"]) for r in b]
            for i in range(len(b)):
                for j in range(i + 1, len(b)):
                    if len(vecs[i]) == len(vecs[j]) and float(np.dot(vecs[i], vecs[j])) >= TOGETHER_SIM:
                        n += _edge(con, b[i]["id"], b[j]["id"], "together", "downloaded together")
    return n


def build_links(con):
    """Recompute series, mention and downloaded-together links. Returns counts."""
    con.execute("DELETE FROM edges WHERE kind IN ('series', 'mentions', 'together')")
    items = con.execute("SELECT id, name, rel, mtime, vec, description FROM items WHERE dup_of IS NULL "
                        "AND COALESCE(kind_id, '')<>?", (headings.PROTECTED,)).fetchall()
    out = {"series": _series(con, items), "mentions": _mentions(con, items), "together": _together(con, items)}
    con.commit()
    return out


DEFAULT_REASON = {"version": "another version of this file", "similar": "similar content", "series": "same series",
                  "mentions": "mentions it", "together": "downloaded together"}


def connections(con, item_id, limit=10):
    """Other files linked to this one, strongest first: [{id, name, kind, reason, weight}]."""
    out = {}
    orig = con.execute("SELECT dup_of FROM items WHERE id=?", (item_id,)).fetchone()
    copies = [r[0] for r in con.execute("SELECT id FROM items WHERE dup_of=?", (item_id,))]
    if orig and orig[0]:
        copies.append(orig[0])
    for c in copies:
        out[c] = ("duplicate", "same file (a copy)", WEIGHT["duplicate"])
    for r in con.execute("SELECT a, b, kind, weight, reason FROM edges WHERE a=? OR b=?", (item_id, item_id)):
        other = r[1] if r[0] == item_id else r[0]
        w = r[3] if r[3] is not None else WEIGHT.get(r[2], 0.5)
        if other not in out or w > out[other][2]:
            out[other] = (r[2], r[4] or DEFAULT_REASON.get(r[2], r[2]), w)
    names = {r[0]: r[1] for r in con.execute(
        f"SELECT id, name FROM items WHERE id IN ({','.join('?' * len(out))})", list(out))} if out else {}
    rows = [{"id": i, "name": names.get(i, "?"), "kind": k, "reason": why, "weight": round(float(w), 3)}
            for i, (k, why, w) in out.items()]
    rows.sort(key=lambda x: -x["weight"])
    return rows[:limit]
