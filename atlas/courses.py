"""Putting a file into a course or unit by hand ("Course / Unit" in a file's details).

Choices are stored by the course's stable key (its code or name) and the unit number, not by node id, because a
structure rebuild recreates every course and unit node. They are re-applied after every rebuild, and can be
learned for similar files ("remember"): look-alikes that no rule placed in any course go to the same place.
"""
import json
import time

from . import db, headings, learning
from .textutil import squash


def subject_key(node):
    return squash(node["code"] or "") or squash(node["name"] or "")


def _subjects(con):
    return [dict(r) for r in con.execute("SELECT id, name, code, aliases FROM nodes WHERE kind='subject'")]


def find_course(con, text):
    """Subject node id whose name, code or alias is exactly `text` (case/punctuation-insensitive), else None."""
    want = squash(text or "")
    if not want:
        return None
    for s in _subjects(con):
        names = [s["name"], s["code"]] + json.loads(s["aliases"] or "[]")
        if any(want == squash(n or "") for n in names if n):
            return s["id"]
    return None


def _target(key, unit):
    return f"{key}|{unit if unit is not None else ''}"


def set_course(con, item_id, subject_id, unit_num=None, remember=False):
    """subject_id None means 'not in any course'. Kept for good, through re-indexing and rebuilds."""
    key = ""
    if subject_id is not None:
        node = con.execute("SELECT id, name, code FROM nodes WHERE id=? AND kind='subject'", (subject_id,)).fetchone()
        if not node:
            raise ValueError("not a course")
        key = subject_key(node)
    con.execute("INSERT OR REPLACE INTO course_pins(item_id, subject_key, unit_num, created) VALUES(?,?,?,?)",
                (item_id, key, unit_num if subject_id is not None else None, time.time()))
    con.execute("DELETE FROM examples WHERE item_id=? AND target_type='course'", (item_id,))
    if remember and key:
        con.execute("INSERT OR REPLACE INTO examples(item_id, target_type, target, created) VALUES(?, 'course', ?, ?)",
                    (item_id, _target(key, unit_num), time.time()))
    con.execute("INSERT OR IGNORE INTO labels(item_id, dim, value, source) VALUES(?, 'status', 'manually-placed', 'manual')",
                (item_id,))
    con.commit()
    apply_course_pins(con)


def _places(con):
    subj, unit = {}, {}
    for s in _subjects(con):
        subj[subject_key(s)] = s["id"]
    for u in con.execute("SELECT u.id, u.num, s.name, s.code FROM nodes u JOIN nodes s ON s.id=u.parent "
                         "WHERE u.kind='unit' AND s.kind='subject'"):
        unit[(subject_key(u), u["num"])] = u["id"]
    return subj, unit


def resolve(con, target):
    """'pts|4' -> unit node id (or the course node id when no unit / the unit no longer exists)."""
    subj, unit = _places(con)
    key, _, num = target.partition("|")
    if num and (key, int(num)) in unit:
        return unit[(key, int(num))]
    return subj.get(key)


def apply_course_pins(con):
    """Re-apply the owner's course choices, then let course examples place look-alikes no rule placed."""
    subj, unit = _places(con)
    pinned = set()
    for p in con.execute("SELECT item_id, subject_key, unit_num FROM course_pins").fetchall():
        pinned.add(p["item_id"])
        if not p["subject_key"]:
            node, why = None, None
        else:
            node = unit.get((p["subject_key"], p["unit_num"])) or subj.get(p["subject_key"])
            why = "set by you"
            if node is None:
                continue                      # that course no longer exists: leave the file where rules put it
        con.execute("UPDATE items SET node_id=?, place_conf=?, place_reason=? WHERE id=?",
                    (node, "high" if node else None, why, p["item_id"]))
    apply_course_rules(con, pinned)
    targets = learning.example_targets(con, "course")
    if targets:
        floors = learning.neighbour_floor(con)
        rows = con.execute("SELECT id, vec FROM items WHERE node_id IS NULL AND dup_of IS NULL AND is_anchor=0 "
                           "AND vec IS NOT NULL AND COALESCE(kind_id, '') NOT IN (?, ?, ?)",
                           (headings.PROTECTED, headings.LARGE, headings.INCOMPLETE)).fetchall()
        for r in rows:
            if r["id"] in pinned:
                continue
            got = learning.nearest_target(db.from_blob(r["vec"]), targets, floors.get(r["id"]))
            if got:
                node = resolve(con, got[0])
                if node:
                    con.execute("UPDATE items SET node_id=?, place_conf='medium', place_reason=? WHERE id=?",
                                (node, f"similar to '{got[2]}', which you put here", r["id"]))
    con.commit()


def apply_course_rules(con, pinned):
    """The owner's 'always' rules that put files in a course or unit. A file the owner placed by hand is left alone."""
    rules = [dict(r) for r in con.execute("SELECT * FROM rules WHERE enabled=1 AND target_type='course' ORDER BY id")]
    if not rules:
        return
    for it in con.execute("SELECT * FROM items WHERE dup_of IS NULL AND is_anchor=0").fetchall():
        if it["id"] in pinned:
            continue
        it = dict(it)
        for r in rules:
            if learning.match_rule(r, it):
                node = resolve(con, r["target"])
                if node:
                    con.execute("UPDATE items SET node_id=?, place_conf='high', place_reason=? WHERE id=?",
                                (node, f"your rule: {learning.describe_rule(r)}", it["id"]))
                break


def pin_of(con, item_id):
    """{'subject': node id or None, 'unit': n or None} when the owner chose, else None."""
    p = con.execute("SELECT subject_key, unit_num FROM course_pins WHERE item_id=?", (item_id,)).fetchone()
    if not p:
        return None
    subj, _ = _places(con)
    return {"subject": subj.get(p["subject_key"]) if p["subject_key"] else None, "unit": p["unit_num"]}
