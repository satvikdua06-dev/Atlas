"""Placement audit: lists files whose placement looks suspicious, grouped by the kind of problem.

    python audit.py            # summary + details
"""
import os
import re
import sys
from collections import defaultdict

from atlas import config
from atlas.engine import Engine
from atlas.structure import LEADING_ROMAN, WHOLE_COURSE, item_text
from atlas.textutil import name_tokens, squash, units_in

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
e = Engine(config.load())
e.refresh()
con = e.con
nodes = e._nodes
subjects = {i: n for i, n in nodes.items() if n["kind"] == "subject"}
units = {i: n for i, n in nodes.items() if n["kind"] == "unit"}
items = [dict(r) for r in con.execute("""SELECT id, name, rel, category, kind, node_id, place_conf, place_reason,
                                         needs_ocr, text_chars, pages FROM items WHERE dup_of IS NULL""")]
issues = defaultdict(list)


def subj(nid):
    return e.subject_of(nid)


def alias_hits(text):
    toks, sq = set(name_tokens(text)), squash(text)
    out = []
    for sid, s in subjects.items():
        for a in s["aliases"]:
            if a.lower() in toks or (len(a) >= 4 and squash(a) in sq):
                out.append(sid)
                break
    return out


for it in items:
    nm, folder = it["name"], os.path.dirname(it["rel"])
    place = e.place_label(it["node_id"])
    sid = subj(it["node_id"])
    kind = nodes.get(it["node_id"], {}).get("kind")
    # 1. course alias in name or folder, but not placed in that course
    hits = alias_hits(nm + " " + folder)
    if hits and sid not in hits and kind != "personal":
        issues["A. names a course but is elsewhere"].append((nm, place or "(unplaced)", [subjects[h]["name"] for h in hits]))
    # 2. in a course, unit clue in name/folder, but sitting at course level
    if sid and kind == "subject" and not WHOLE_COURSE.search(nm):
        us = units_in(nm) or units_in(folder)
        m = LEADING_ROMAN.match(nm)
        if us or m:
            issues["B. unit clue but at course level"].append((nm, place, us or [m.group(1)]))
    # 3. unit in name/folder disagrees with the unit it was placed in
    if kind == "unit":
        us = units_in(nm) or units_in(folder)
        if len(us) == 1 and us[0] != nodes[it["node_id"]]["num"]:
            issues["C. unit in name disagrees with placement"].append((nm, place, us))
    # 4. scanned / unreadable docs left unplaced
    if it["category"] == "document" and it["needs_ocr"] and not it["node_id"]:
        issues["D. scanned/handwritten and unplaced"].append((nm, folder or "(top)", ""))
    # 5. document unplaced entirely
    if it["category"] == "document" and not it["node_id"] and not it["needs_ocr"]:
        issues["E. readable document left unsorted"].append((nm, folder or "(top)", it["text_chars"]))
    # 6. weak placement in a course
    if sid and it["place_conf"] == "low":
        issues["F. low-confidence course placement"].append((nm, place, (it["place_reason"] or "")[:70]))

# 7. folders split across several courses
folders = defaultdict(set)
for it in items:
    s = subj(it["node_id"])
    if s and os.path.dirname(it["rel"]):
        folders[os.path.dirname(it["rel"])].add(subjects[s]["name"])
for f, ss in folders.items():
    if len(ss) > 1:
        issues["G. folder split across courses"].append((f, ", ".join(sorted(ss)), ""))
# 8. units with no files
for uid, u in units.items():
    if not any(it["node_id"] == uid for it in items):
        issues["H. empty unit"].append((f"{nodes[u['parent']]['name']} - Unit {u['num']}: {u['name']}", "", ""))

print("SUMMARY")
for k in sorted(issues):
    print(f"  {len(issues[k]):4}  {k}")
if "--summary" in sys.argv:
    sys.exit()
for k in sorted(issues):
    print(f"\n=== {k} ({len(issues[k])})")
    for row in issues[k][:60]:
        print("  ", " | ".join(str(x) for x in row if x != ""))
