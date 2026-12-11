"""The fixed list of category headings (atlas/headings.json) plus the owner's renames, hides and additions."""
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

UNKNOWN = "other.unknown"
PROTECTED = "protected.credentials"
INCOMPLETE = "other.incomplete"
LARGE = "other.large"
ARCHIVES = "other.archives"

_FILE = Path(__file__).with_name("headings.json")


@lru_cache(maxsize=1)
def _shipped():
    return json.loads(_FILE.read_text(encoding="utf-8"))


def load(con):
    """All headings, shipped and owner-added, with the owner's overrides applied."""
    data = _shipped()
    over = {r["id"]: r for r in con.execute("SELECT * FROM headings")}
    out, group_broad = [], {}
    for g in data["groups"]:
        group_broad[g["id"]] = sorted({b for h in g["headings"] for b in h["broad"]})
        for h in g["headings"]:
            o = over.get(h["id"])
            out.append({**h, "group": g["id"], "group_name": g["name"],
                        "name": (o["name"] if o and o["name"] else h["name"]),
                        "description": (o["description"] if o and o["description"] else h["description"]),
                        "hidden": bool(o and o["hidden"]), "user_added": False})
    names = {g["id"]: g["name"] for g in data["groups"]}
    for o in over.values():
        if o["user_added"]:
            out.append({"id": o["id"], "group": o["grp"], "group_name": names.get(o["grp"], o["grp"]),
                        "name": o["name"], "description": o["description"] or "", "includes": [], "excludes": [],
                        "broad": group_broad.get(o["grp"], []), "hidden": bool(o["hidden"]), "user_added": True})
    return out


def by_id(con):
    return {h["id"]: h for h in load(con)}


def candidates(con, broad):
    """Visible headings a file of this broad category (items.category) may get."""
    return [h for h in load(con) if not h["hidden"] and broad in h["broad"]]


def list_version(con):
    """Changes whenever the shipped list or the owner's edits change (used in cache keys)."""
    rows = [tuple(r) for r in con.execute("SELECT id, grp, name, description, hidden, user_added FROM headings ORDER BY id")]
    return f"{_shipped()['version']}-{hashlib.sha1(repr(rows).encode()).hexdigest()[:8]}"


def set_override(con, hid, *, name=None, hidden=None, description=None):
    con.execute("INSERT OR IGNORE INTO headings(id, grp) VALUES(?, ?)", (hid, hid.split(".")[0]))
    if name is not None:
        con.execute("UPDATE headings SET name=? WHERE id=?", (name, hid))
    if hidden is not None:
        con.execute("UPDATE headings SET hidden=? WHERE id=?", (int(bool(hidden)), hid))
    if description is not None:
        con.execute("UPDATE headings SET description=? WHERE id=?", (description, hid))
    con.commit()


def add_heading(con, group_id, name, description):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "heading"
    hid, n = f"user.{slug}", 2
    while con.execute("SELECT 1 FROM headings WHERE id=?", (hid,)).fetchone():
        hid, n = f"user.{slug}-{n}", n + 1
    con.execute("INSERT INTO headings(id, grp, name, description, user_added) VALUES(?,?,?,?,1)",
                (hid, group_id, name, description))
    con.commit()
    return hid
