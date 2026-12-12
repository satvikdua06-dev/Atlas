"""Learning from the owner's corrections: rules ('always') and examples ('remember for similar files')."""
import re
from collections import Counter, defaultdict

import numpy as np

from . import db

CONTENT_FIELDS = {"description", "kind"}
SIM_ONE, SIM_MANY, MARGIN = 0.85, 0.80, 0.03
NEIGHBOURS = 5          # an example only pulls in files for which it is among their 5 closest files
WORD = re.compile(r"[a-z][a-z0-9]{3,}")
STOPWORDS = {"with", "from", "that", "this", "image", "photo", "picture", "shows", "showing", "text", "file",
             "white", "black", "background", "their", "there", "which", "about", "into", "over", "page"}


def rule_basis(field):
    return "content" if field in CONTENT_FIELDS else "name"


def _field_value(field, item):
    if field == "description":
        return " ".join(x for x in (item.get("description"), item.get("main_subject")) if x)
    if field == "name":
        return item.get("name") or ""
    if field == "folder":
        rel = (item.get("rel") or "").replace("\\", "/")
        return rel.rsplit("/", 1)[0] if "/" in rel else ""
    if field == "extension":
        return (item.get("ext") or "").lstrip(".")
    if field == "kind":
        return item.get("auto_kind") or ""
    return ""


def match_rule(rule, item, labels=()):
    """True when the rule's condition holds for this item (case-insensitive)."""
    have = _field_value(rule["field"], item).lower()
    want = (rule["value"] or "").lower().strip()
    if not want:
        return False
    op = rule["op"]
    if op == "equals":
        return have == want or (rule["field"] == "extension" and have == want.lstrip("."))
    if op == "starts_with":
        return have.startswith(want)
    if rule["field"] == "description":
        return re.search(r"\b" + re.escape(want) + r"\b", have) is not None
    return want in have


FIELD_LABEL = {"name": "file name", "description": "what it's about", "kind": "what Atlas thinks it is",
               "extension": "file type", "folder": "folder"}
OPS = ("contains", "starts_with", "equals")


def describe_rule(rule):
    """A rule as a plain sentence fragment: 'file name starts with "IMG"'."""
    field, op = rule["field"], rule["op"]
    verb = {"contains": "mentions" if field == "description" else "contains",
            "starts_with": "starts with", "equals": "is"}.get(op, op)
    return f'{FIELD_LABEL.get(field, field)} {verb} "{rule["value"]}"'


def rule_members(con, rule):
    """Files (not copies) the rule's condition matches right now."""
    rows = [dict(r) for r in con.execute("SELECT * FROM items WHERE dup_of IS NULL ORDER BY name")]
    return [r for r in rows if match_rule(rule, r)]


def example_targets(con, target_type, extra=None, exclude=None):
    """{target: (matrix of example vectors, [example names])}. extra=(item_id, target) adds a pretend example."""
    rows = con.execute("SELECT e.target, e.item_id, i.name, i.vec FROM examples e JOIN items i ON i.id=e.item_id "
                       "WHERE e.target_type=? AND i.vec IS NOT NULL", (target_type,)).fetchall()
    rows = [tuple(r) for r in rows]
    if extra:
        r = con.execute("SELECT name, vec FROM items WHERE id=?", (extra[0],)).fetchone()
        if r and r["vec"] is not None:
            rows.append((extra[1], extra[0], r["name"], r["vec"]))
    acc = defaultdict(lambda: ([], []))
    for target, item_id, name, vec in rows:
        if exclude is not None and item_id == exclude:
            continue
        acc[str(target)][0].append(db.from_blob(vec))
        acc[str(target)][1].append(name)
    return {t: (np.stack(vs), names) for t, (vs, names) in acc.items()}


def neighbour_floor(con, k=NEIGHBOURS):
    """{item_id: similarity of its k-th closest other file}. Document vectors sit close together, so a fixed
    threshold matches far too much; an example must also be one of the file's own nearest neighbours."""
    rows = con.execute("SELECT id, vec FROM items WHERE vec IS NOT NULL AND dup_of IS NULL").fetchall()
    if len(rows) <= k:
        return {}
    mat = np.stack([db.from_blob(r[1]) for r in rows])
    out = {}
    for start in range(0, len(rows), 256):
        sims = mat[start:start + 256] @ mat.T
        for j in range(sims.shape[0]):
            sims[j, start + j] = -1.0
        kth = np.partition(sims, -k, axis=1)[:, -k]
        for j, v in enumerate(kth):
            out[rows[start + j][0]] = float(v)
    return out


def nearest_target(vec, targets, floor=None):
    """(target, score, closest example name) when one target clearly wins, else None.
    floor: the file's k-th nearest-neighbour similarity; the example must reach it."""
    if vec is None or not targets:
        return None
    scored = []
    for t, (mat, names) in targets.items():
        sims = mat @ vec
        k = int(np.argmax(sims))
        scored.append((float(sims[k]), t, names[k], len(names)))
    scored.sort(reverse=True)
    best, t, name, n = scored[0]
    if best < (SIM_MANY if n >= 3 else SIM_ONE) or (floor is not None and best < floor - 1e-6):
        return None
    if len(scored) > 1 and best - scored[1][0] < MARGIN:
        return None
    return t, best, name


def preview(con, item_id, target_type, target):
    """Files that would also change if this file became an example for `target`."""
    targets = example_targets(con, target_type, extra=(item_id, target))
    floors = neighbour_floor(con)
    out = []
    for r in con.execute("SELECT id, name, vec, kind_id, kind_source FROM items "
                         "WHERE vec IS NOT NULL AND dup_of IS NULL AND id<>?", (item_id,)):
        if target_type == "category":
            if r["kind_id"] == target or r["kind_source"] in ("manual", "rule"):
                continue
        elif target_type == "course":
            # only files no rule placed in any course are pulled in by a course example
            row = con.execute("SELECT node_id, is_anchor FROM items WHERE id=?", (r["id"],)).fetchone()
            if row["node_id"] is not None or row["is_anchor"] or \
                    con.execute("SELECT 1 FROM course_pins WHERE item_id=?", (r["id"],)).fetchone():
                continue
        else:
            node = int(target) if str(target).isdigit() else None
            if node and con.execute("SELECT 1 FROM item_topics WHERE item_id=? AND node_id=?", (r["id"], node)).fetchone():
                continue
            if node and con.execute("SELECT 1 FROM item_topic_blocks WHERE item_id=? AND node_id=?",
                                    (r["id"], node)).fetchone():
                continue
        got = nearest_target(db.from_blob(r["vec"]), targets, floors.get(r["id"]))
        if got and got[0] == str(target):
            out.append({"id": r["id"], "name": r["name"], "current": r["kind_id"], "score": round(got[1], 3)})
    return out


def _members(con, target_type, target, item_id):
    if target_type == "category":
        return [dict(r) for r in con.execute("SELECT * FROM items WHERE kind_id=? AND id<>?", (target, item_id))]
    return [dict(r) for r in con.execute("SELECT i.* FROM items i JOIN item_topics t ON t.item_id=i.id "
                                         "WHERE t.node_id=? AND i.id<>?", (target, item_id))]


def suggest_rule(con, item_id, target_type, target):
    """A rule proposal from this file's strongest clue: description word > automatic kind > folder > name."""
    item = dict(con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone())
    members = _members(con, target_type, target, item_id)
    base = {"target_type": target_type, "target": str(target)}
    words = [w for w in WORD.findall((item.get("description") or "").lower()) if w not in STOPWORDS]
    if words and members:
        counts = Counter(w for m in members for w in set(WORD.findall((m.get("description") or "").lower())))
        shared = [w for w in dict.fromkeys(words) if counts.get(w)]
        if shared:
            w = max(shared, key=lambda x: counts[x])
            return {**base, "field": "description", "op": "contains", "value": w, "basis": "content"}
    if item.get("auto_kind") and target_type == "category" and item["auto_kind"] != target:
        return {**base, "field": "kind", "op": "equals", "value": item["auto_kind"], "basis": "content"}
    folder = _field_value("folder", item)
    if folder:
        return {**base, "field": "folder", "op": "equals", "value": folder, "basis": "name"}
    name = item["name"]
    best = ""
    for m in members:
        n = 0
        while n < min(len(name), len(m["name"])) and name[n].lower() == m["name"][n].lower():
            n += 1
        if n > len(best):
            best = name[:n]
    best = best.rstrip("0123456789-_ .")
    if len(best) < 3:
        best = re.split(r"[-_ .]", name)[0]
    return {**base, "field": "name", "op": "starts_with", "value": best, "basis": "name"}
