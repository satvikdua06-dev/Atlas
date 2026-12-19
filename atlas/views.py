"""What the app shows for the general organiser (tree, smart views, details) and the owner's corrections.

Used by Engine (engine.py) under its lock; every change bumps the index version so the views refresh.
"""
import json
import time
from collections import Counter, defaultdict

from . import courses, db, headings, learning, links, organise, topics

SMART = [("needs-review", "Needs review"), ("recent", "Recently downloaded"), ("duplicates", "Duplicates"),
         ("versions", "Versions"), ("handwritten", "Handwritten notes"), ("logos", "All logos"),
         ("ai-generated", "AI-generated")]


def _slim(i, copies, note=None):
    d = {"id": i["id"], "name": i["name"], "ext": i["ext"], "cat": i["category"], "conf": i["place_conf"],
         "anchor": bool(i["is_anchor"]), "ocr": i["needs_ocr"] == 1,   # 1 = not read yet, 2 = read "copies": copies.get(i["id"], 0),
         "kind_id": i["kind_id"]}
    if note:
        d["note"] = note
    return d


def _mk(key, label, kind, items=None, children=None, **meta):
    n = {"key": key, "label": label, "kind": kind, "items": items or [], "children": children or [], **meta}
    n["count"] = len({i["id"] for i in _all_items(n)})
    return n


def _all_items(n):
    yield from n["items"]
    for c in n["children"]:
        yield from _all_items(c)


def _items(con):
    return [dict(r) for r in con.execute(
        "SELECT id, name, ext, kind, category, node_id, dup_of, is_anchor, needs_ocr, place_conf, kind_id, mtime "
        "FROM items ORDER BY name COLLATE NOCASE")]


def smart_items(con, key):
    """Item ids for a smart view, newest/most relevant first."""
    q = {
        "needs-review": "SELECT DISTINCT item_id FROM labels WHERE value='needs-review'",
        "recent": "SELECT id FROM items WHERE dup_of IS NULL ORDER BY mtime DESC LIMIT 60",
        "duplicates": "SELECT DISTINCT dup_of FROM items WHERE dup_of IS NOT NULL",
        "versions": "SELECT a FROM edges WHERE kind='version' UNION SELECT b FROM edges WHERE kind='version'",
        "handwritten": "SELECT DISTINCT item_id FROM labels WHERE value='handwritten'",
        "logos": "SELECT id FROM items WHERE kind_id='images.logos' AND dup_of IS NULL",
        "ai-generated": "SELECT DISTINCT item_id FROM labels WHERE value='ai-generated'",
    }.get(key)
    return [r[0] for r in con.execute(q)] if q else []


def open_suggestions(con):
    out = []
    for r in con.execute("SELECT id, payload FROM suggestions WHERE status='open' ORDER BY id"):
        p = json.loads(r[1])
        names = [x[0] for x in con.execute(
            f"SELECT name FROM items WHERE id IN ({','.join('?' * len(p['items']))}) LIMIT 8", p["items"])]
        out.append({"id": r[0], "name": p["name"], "count": len(p["items"]), "reason": p.get("reason", ""),
                    "sample": names})
    return out


def _order_map(con):
    out = defaultdict(dict)
    for c, i, pos in con.execute("SELECT container, item_id, pos FROM item_order"):
        out[c][i] = pos
    return out


def _ordered(items, order):
    """Files the owner arranged first, in their order; the rest after, as they were (alphabetical)."""
    if not order:
        return items
    return sorted(items, key=lambda x: (0, order[x["id"]]) if x["id"] in order else (1, 0))


def set_order(eng, container, item_ids):
    """The owner dragged files into this order inside one tree node (unit, topic, heading...)."""
    con = eng.con
    con.execute("DELETE FROM item_order WHERE container=?", (container,))
    con.executemany("INSERT INTO item_order(container, item_id, pos) VALUES(?,?,?)",
                    [(container, int(i), k) for k, i in enumerate(item_ids)])
    con.commit()          # no version bump: the tree reads the order live, and a bump would redraw (collapse) it
    return {"ok": True}


def only_visible(items, visible):
    """Keep the files a person may see. A copy whose original they can't see stands in for it."""
    if visible is None:
        return items
    out = [dict(i) for i in items if i["id"] in visible]
    for i in out:
        if i.get("dup_of") and i["dup_of"] not in visible:
            i["dup_of"] = None
    return out


def prune(nodes):
    """Drop topics, courses and groups with nothing left in them (sections stay)."""
    out = []
    for n in nodes:
        n["children"] = prune(n["children"])
        n["count"] = len({i["id"] for i in _all_items(n)})
        if n["count"] or n["kind"] == "section" or (n["kind"] == "smart" and n["key"] == "s-needs-review"):
            out.append(n)
    return out


def tree(eng, visible=None):
    con = eng.con
    orders = _order_map(con)
    items = only_visible(_items(con), visible)
    by_id = {i["id"]: i for i in items}
    copies = Counter(i["dup_of"] for i in items if i["dup_of"])
    live = [i for i in items if not i["dup_of"]]
    by_node, by_kind = defaultdict(list), defaultdict(list)
    for i in live:
        if i["node_id"]:
            by_node[i["node_id"]].append(i)
    for r in con.execute("SELECT item_id, node_id FROM item_topics"):
        if r[0] in by_id and not by_id[r[0]]["dup_of"]:
            by_node[r[1]].append(by_id[r[0]])
    hs = headings.load(con)
    hmap = {h["id"]: h for h in hs}
    for i in live:
        h = hmap.get(i["kind_id"] or headings.UNKNOWN)
        if h is None or h["hidden"]:
            note = f"its heading '{h['name']}' is hidden" if h else None
            by_kind[headings.UNKNOWN].append(_slim(i, copies, note))
        else:
            by_kind[h["id"]].append(_slim(i, copies))
    nodes = eng._nodes

    def files(nid):
        seen, out = set(), []
        for i in by_node.get(nid, []):
            if i["id"] not in seen:
                seen.add(i["id"])
                out.append(_slim(i, copies))
        return out

    def mk_ordered(key, label, kind, items, okey, **meta):
        return _mk(key, label, kind, _ordered(items, orders.get(okey)), okey=okey, **meta)

    def topic_node(t):
        return mk_ordered(f"n{t['id']}", t["name"], "topic", files(t["id"]), f"topic:{t['code'] or t['id']}")

    subj_nodes = []
    for s in sorted((n for n in nodes.values() if n["kind"] == "subject"), key=lambda n: n["name"]):
        units = sorted((n for n in nodes.values() if n["kind"] == "unit" and n["parent"] == s["id"]), key=lambda n: n["num"])
        skey = courses.subject_key(s)
        kids = [mk_ordered(f"n{u['id']}", f"Unit {u['num']} · {u['name']}", "unit", files(u["id"]),
                           f"course:{skey}|{u['num']}", topics=u["topics"]) for u in units]
        kids += [mk_ordered(f"n{c['id']}", c["name"], "cluster", files(c["id"]), f"group:{skey}|{c['name']}")
                 for c in sorted((n for n in nodes.values() if n["kind"] == "cluster" and n["parent"] == s["id"]),
                                 key=lambda n: n["name"])]
        kids += [topic_node(t) for t in sorted((n for n in nodes.values() if n["kind"] == "topic" and n["parent"] == s["id"]),
                                               key=lambda n: n["name"].lower())]
        its = sorted(files(s["id"]), key=lambda x: (not x["anchor"], x["name"].lower()))
        subj_nodes.append(mk_ordered(f"n{s['id']}", s["name"] + (f" ({s['code']})" if s["code"] else ""), "subject", its,
                                     f"course:{skey}|", aliases=s["aliases"]))
        subj_nodes[-1]["children"] = kids
        subj_nodes[-1]["count"] = len({i["id"] for i in _all_items(subj_nodes[-1])})
    topic_kids = []
    if subj_nodes:
        topic_kids.append(_mk("courses", "Courses", "section", children=subj_nodes))
    topic_kids += [x for x in (topic_node(t) for t in sorted(
        (n for n in nodes.values() if n["kind"] == "topic" and not n["parent"]), key=lambda n: n["name"].lower()))
        if x["count"]]
    groups, order = defaultdict(list), []
    for h in hs:
        if h["group"] not in order:
            order.append(h["group"])
        if not h["hidden"]:
            groups[h["group"]].append(mk_ordered(f"h-{h['id']}", h["name"], "heading", by_kind.get(h["id"], []),
                                                 f"h:{h['id']}", hid=h["id"], description=h["description"]))
    gname = {h["group"]: h["group_name"] for h in hs}
    cat_kids = [_mk(f"g-{g}", gname[g], "group", children=groups[g]) for g in order if groups[g]]
    sugg = open_suggestions(con) if visible is None else []
    smart_kids = []
    for key, label in SMART:
        ids = smart_items(con, key)
        its = [_slim(by_id[i], copies) for i in ids if i in by_id]
        extra = {"suggestions": len(sugg)} if key == "needs-review" else {}
        node = _mk(f"s-{key}", label, "smart", its, **extra)
        if key == "needs-review":
            node["count"] += len(sugg)
        smart_kids.append(node)
    out = [_mk("topics", "Topics", "section", children=topic_kids),
           _mk("categories", "Categories", "section", children=cat_kids),
           _mk("smart", "Smart views", "section", children=smart_kids)]
    return out if visible is None else prune(out)


def smart(eng, key, visible=None):
    con = eng.con
    rows = {r["id"]: dict(r) for r in con.execute("SELECT id, name, ext, category, kind_id, kind_reason, rel FROM items")
            if visible is None or r["id"] in visible}
    out = {"items": [rows[i] for i in smart_items(con, key) if i in rows]}
    if key == "needs-review":
        out["suggestions"] = open_suggestions(con) if visible is None else []
    return out


def item_extra(eng, r):
    """Category, topics, labels, description and connections for the details panel."""
    con = eng.con
    hmap = headings.by_id(con)
    h = hmap.get(r.get("kind_id") or "")
    cat = {"id": r.get("kind_id"), "name": h["name"] if h else "Unknown files", "group": h["group_name"] if h else "",
           "source": r.get("kind_source"), "reason": r.get("kind_reason")}
    tps = [{"id": t[0], "name": t[1], "source": t[2], "reason": t[3]} for t in con.execute(
        "SELECT n.id, n.name, m.source, m.reason FROM item_topics m JOIN nodes n ON n.id=m.node_id "
        "WHERE m.item_id=? ORDER BY n.name", (r["id"],))]
    labs = defaultdict(list)
    for d, v in con.execute("SELECT dim, value FROM labels WHERE item_id=? ORDER BY dim, value", (r["id"],)):
        labs[d].append(v)
    return {"type": r.get("category"), "course_pin": courses.pin_of(con, r["id"]), "category": cat, "topics": tps,
            "labels": dict(labs),
            "description": r.get("description"),
            "connections": links.connections(con, r["id"])}


def _changed(con, before):
    now = dict(con.execute("SELECT id, kind_id FROM items").fetchall())
    return [i for i, k in now.items() if before.get(i) != k]


def set_category(eng, item_id, kind_id, remember=False, rule=None, exclude=()):
    """exclude: look-alikes the owner unticked; they are pinned where they are before anything is learned."""
    con = eng.con
    before = dict(con.execute("SELECT id, kind_id FROM items").fetchall())
    for other in exclude or ():
        if before.get(other):
            organise.set_category(con, other, before[other])
    organise.set_category(con, item_id, kind_id, remember=remember)
    saved, proposal = None, None
    if rule is True:
        proposal = learning.suggest_rule(con, item_id, "category", kind_id)
    elif isinstance(rule, dict):
        saved = save_rule(eng, {**rule, "target_type": "category", "target": kind_id}, reapply=False)
    organise.apply_categories(con)
    db.bump_version(con)
    return {"moved": [i for i in _changed(con, before) if i != item_id], "rule": proposal, "saved_rule": saved}


def set_course(eng, item_id, subject, unit=None, remember=False):
    courses.set_course(eng.con, item_id, subject, unit, remember=remember)
    from .indexer import rebuild_item_fts
    rebuild_item_fts(eng.con)
    db.bump_version(eng.con)
    return {"ok": True}


def set_topics(eng, item_id, add, remove, remember=False, rule=None):
    con = eng.con
    # typing a course's name ('PTS') means "put it in that course", not "make a topic called PTS"
    for name in [a for a in add if isinstance(a, str) and not a.isdigit()]:
        sid = courses.find_course(con, name)
        if sid:
            add = [a for a in add if a != name]
            courses.set_course(con, item_id, sid, None, remember=remember)
            if not add and not remove:
                db.bump_version(con)
                return {"added": [], "rule": None, "course": sid}
    added = topics.set_topics(con, item_id, add=add, remove=remove, remember=remember)
    proposal = learning.suggest_rule(con, item_id, "topic", added[0]) if rule is True and added else None
    topics.apply_topic_rules_and_examples(con)
    topics.build_topics(con)
    db.bump_version(con)
    return {"added": added, "rule": proposal}


def save_rule(eng, rule, reapply=True):
    con = eng.con
    field = rule["field"]
    basis = rule.get("basis") or learning.rule_basis(field)
    rid = con.execute("INSERT INTO rules(target_type, target, field, op, value, basis, enabled, created) "
                      "VALUES(?,?,?,?,?,?,1,?)", (rule["target_type"], str(rule["target"]), field, rule.get("op", "contains"),
                                                  rule["value"], basis, time.time())).lastrowid
    con.commit()
    if reapply:
        _reapply(con)
    return rid


def _reapply(con):
    courses.apply_course_pins(con)
    organise.apply_categories(con)
    topics.apply_topic_rules_and_examples(con)
    db.bump_version(con)


def rules(eng, body=None):
    con = eng.con
    if body:
        act, r = body.get("action"), body.get("rule") or {}
        if act == "create":
            return {"id": save_rule(eng, r)}
        if act == "parse":
            return parse_rule(eng, body.get("text") or "")
        if act == "preview":
            hits = learning.rule_members(con, r)
            return {"count": len(hits), "sample": [h["name"] for h in hits[:20]],
                    "target_name": _target_name(con, r)}
        if act == "update":
            old = con.execute("SELECT target_type FROM rules WHERE id=?", (r["id"],)).fetchone()
            con.execute("UPDATE rules SET field=?, op=?, value=?, basis=?, target_type=?, target=?, enabled=? WHERE id=?",
                        (r["field"], r["op"], r["value"], learning.rule_basis(r["field"]),
                         r.get("target_type") or (old and old["target_type"]) or "category", str(r["target"]),
                         int(r.get("enabled", 1)), r["id"]))
        elif act == "toggle":
            con.execute("UPDATE rules SET enabled=1-enabled WHERE id=?", (body["id"],))
        elif act == "delete":
            con.execute("DELETE FROM rules WHERE id=?", (body["id"],))
        con.commit()
        _reapply(con)
        return {"ok": True}
    items = [dict(r) for r in con.execute("SELECT * FROM items WHERE dup_of IS NULL")]
    out = []
    for r in con.execute("SELECT * FROM rules ORDER BY id"):
        r = dict(r)
        r["count"] = sum(1 for i in items if learning.match_rule(r, i))
        r["text"] = learning.describe_rule(r)
        r["target_name"] = _target_name(con, r)
        out.append(r)
    return {"rules": out, "targets": rule_target_lists(con)}


def rule_target_lists(con):
    """Everything a rule can put files in, for the rule builder's last dropdown."""
    cats = [{"id": h["id"], "name": h["name"], "group": h.get("group_name", "")}
            for h in headings.load(con) if not h.get("hidden")]
    tops = [{"id": t["id"], "name": t["name"]} for t in con.execute("SELECT id, name FROM nodes WHERE kind='topic' ORDER BY name")]
    crs = []
    for s in con.execute("SELECT id, name, code FROM nodes WHERE kind='subject' ORDER BY name"):
        key = courses.subject_key(s)
        crs.append({"target": f"{key}|", "name": s["name"]})
        for u in con.execute("SELECT num FROM nodes WHERE kind='unit' AND parent=? AND num IS NOT NULL ORDER BY num", (s["id"],)):
            crs.append({"target": f"{key}|{u['num']}", "name": f"{s['name']} › Unit {u['num']}"})
    return {"category": cats, "topic": tops, "course": crs}


def _target_name(con, r):
    """What a rule's target is called on screen: a heading, a topic, or 'Course › Unit 4'."""
    t, target = r.get("target_type"), str(r.get("target", ""))
    if t == "category":
        return headings.by_id(con).get(target, {}).get("name", target)
    if t == "topic":
        row = con.execute("SELECT name FROM nodes WHERE kind='topic' AND id=?",
                          (int(target) if target.isdigit() else -1,)).fetchone()
        return row[0] if row else "?"
    if t == "course":
        key, _, num = target.partition("|")
        for s in con.execute("SELECT id, name, code FROM nodes WHERE kind='subject'"):
            if courses.subject_key(s) == key:
                return f"{s['name']} › Unit {num}" if num else s["name"]
        return "?"
    return target


def headings_api(eng, body=None):
    con = eng.con
    if body:
        act = body.get("action")
        if act == "rename":
            headings.set_override(con, body["id"], name=body["name"])
        elif act in ("hide", "show"):
            headings.set_override(con, body["id"], hidden=act == "hide")
        elif act == "describe":
            headings.set_override(con, body["id"], description=body["description"])
        elif act == "add":
            hid = headings.add_heading(con, body["group"], body["name"], body.get("description", ""))
            db.bump_version(con)
            return {"id": hid}
        db.bump_version(con)
        return {"ok": True}
    return {"headings": headings.load(con)}


def suggestion(eng, sid, action, name=None):
    con = eng.con
    if action == "accept":
        node = topics.accept_suggestion(con, sid, name=name)
        topics.attach_topics(con)
        db.bump_version(con)
        return {"topic": node}
    topics.dismiss_suggestion(con, sid)
    db.bump_version(con)
    return {"ok": True}


def conflict(eng, item_id, action):
    """Needs-review conflict: keep the content's category, or follow the name rule from now on."""
    con = eng.con
    it = dict(con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone())
    if action == "keep":
        organise.set_category(con, item_id, it["kind_id"])
    else:
        for r in con.execute("SELECT * FROM rules WHERE enabled=1 AND target_type='category' AND basis='name'"):
            if learning.match_rule(dict(r), it):
                con.execute("UPDATE rules SET basis='name-strict' WHERE id=?", (r["id"],))
                organise.set_category(con, item_id, r["target"])
                break
    organise.apply_categories(con)
    db.bump_version(con)
    return {"ok": True}


def graph_organised(eng, visible=None):
    """Network of topics and category groups: files sit with their first topic (else their category group)
    and have a line to every other topic and to their category group."""
    con = eng.con
    hs = headings.by_id(con)
    nodes, present, links_out = [], set(), []

    def add(nid, label, kind, parent, group, **extra):
        nodes.append({"id": nid, "label": label, "kind": kind, "parent": parent, "group": group, **extra})
        present.add(nid)

    tps = {r[0]: r[1] for r in con.execute("SELECT id, name FROM nodes WHERE kind='topic'")}
    for tid, name in tps.items():
        add(f"t{tid}", name, "subject", None, f"t{tid}", short=name[:10])
    groups = {h["group"]: h["group_name"] for h in hs.values()}
    for g, name in groups.items():
        add(f"g-{g}", name, "hub", None, f"g-{g}")
    member = defaultdict(list)
    for r in con.execute("SELECT item_id, node_id FROM item_topics"):
        if r[1] in tps:
            member[r[0]].append(r[1])
    for i in con.execute("SELECT id, name, ext, kind_id, kind, is_anchor, dup_of FROM items"):
        if visible is None and i["dup_of"]:
            continue
        if visible is not None and (i["id"] not in visible or (i["dup_of"] and i["dup_of"] in visible)):
            continue
        g = hs.get(i["kind_id"] or "", {}).get("group", "other")
        ts = member.get(i["id"], [])
        home = f"t{ts[0]}" if ts else f"g-{g}"
        add(f"i{i['id']}", i["name"], "file", home, home, ext=i["ext"], bundle=i["kind"] == "bundle",
            anchor=bool(i["is_anchor"]))
        for t in ts[1:]:
            links_out.append({"s": f"i{i['id']}", "t": f"t{t}", "kind": "topic", "reason": "also in this topic"})
        if ts:
            links_out.append({"s": f"i{i['id']}", "t": f"g-{g}", "kind": "category", "reason": "its category group"})
    for r in con.execute("SELECT a, b, kind, reason FROM edges"):
        a, b = f"i{r['a']}", f"i{r['b']}"
        if a in present and b in present:
            links_out.append({"s": a, "t": b, "kind": r["kind"], "reason": r["reason"] or r["kind"]})
    return {"nodes": nodes, "links": links_out, "bridges": []}


PARSE_ERROR = "Couldn't work that out. Pick the parts below."


def _visible_places(con, visible):
    """Topic and course node ids that hold at least one file this person may see."""
    topics_seen = {r[1] for r in con.execute("SELECT item_id, node_id FROM item_topics") if r[0] in visible}
    parent = {r[0]: r[1] for r in con.execute("SELECT id, parent FROM nodes")}
    subjects = set()
    for r in con.execute("SELECT id, node_id FROM items WHERE node_id IS NOT NULL"):
        if r[0] in visible:
            n = r[1]
            while parent.get(n):
                n = parent[n]
            subjects.add(n)
    return topics_seen, subjects


def _rule_targets(con, visible=None):
    """{'category'|'topic'|'course': {shown name: target}} for everything a rule can point at.
    visible: only topics and courses holding a file this person may see (None = all)."""
    out = {"category": {}, "topic": {}, "course": {}}
    topics_seen, subjects_seen = _visible_places(con, visible) if visible is not None else (None, None)
    for h in headings.load(con):
        if not h.get("hidden"):
            out["category"][h["name"]] = h["id"]
    for t in con.execute("SELECT id, name FROM nodes WHERE kind='topic'"):
        if topics_seen is None or t["id"] in topics_seen:
            out["topic"][t["name"]] = t["id"]
    subj = {s["id"]: s for s in con.execute("SELECT id, name, code, aliases FROM nodes WHERE kind='subject'")
            if subjects_seen is None or s["id"] in subjects_seen}
    names = {sid: [n for n in [s["name"], s["code"], *json.loads(s["aliases"] or "[]")] if n] for sid, s in subj.items()}
    for sid, s in subj.items():
        for n in names[sid]:
            out["course"][n] = f"{courses.subject_key(s)}|"
    for u in con.execute("SELECT parent, num FROM nodes WHERE kind='unit'"):
        s = subj.get(u["parent"])
        if s and u["num"] is not None:
            for n in names[s["id"]]:
                out["course"][f"{n} › Unit {u['num']}"] = f"{courses.subject_key(s)}|{u['num']}"
    return out


def _lookup(table, name):
    """Match a model's answer to a real name, ignoring case, spaces and punctuation ('PTS unit 4' = 'PTS › Unit 4')."""
    from .textutil import squash
    want = squash(name or "")
    if not want:
        return None
    for shown, target in table.items():
        if squash(shown) == want:
            return target
    close = {t for shown, t in table.items() if len(want) >= 5 and want in squash(shown)}
    return close.pop() if len(close) == 1 else None      # 'Payment proofs' -> 'Cheques & payment proofs


def parse_rule(eng, text):
    """A sentence like 'payment screenshots go in Payment proofs' -> a rule for the form. Never saved here."""
    targets = _rule_targets(eng.con)
    names = {t: sorted(v) for t, v in targets.items()}
    schema = {"type": "object", "additionalProperties": False,
              "required": ["field", "op", "value", "target_type", "target_name"],
              "properties": {"field": {"type": "string", "enum": list(learning.FIELD_LABEL)},
                             "op": {"type": "string", "enum": list(learning.OPS)},
                             "value": {"type": "string"},
                             "target_type": {"type": "string", "enum": ["category", "topic", "course"]},
                             "target_name": {"type": "string"}}}
    labels = "; ".join(f"{k} = {v}" for k, v in learning.FIELD_LABEL.items())
    system = ("You turn a person's sentence about sorting files into one rule: WHICH files (field, op, value) and "
              "WHERE they go (target_type, target_name). Fields: " + labels + ".\n"
              "- 'value' is the clue that picks out the files, never the place they go to.\n"
              "- Use field 'description' when the sentence says what files show or are about (screenshots of payments, "
              "photos of receipts, notes on stress). Use 'name' only when the sentence talks about the file name "
              "(named, called, starting with). Use 'extension' for file types like pdf or mp3.\n"
              "- Keep 'value' to the one or two most telling words. Use 'contains' unless the sentence says 'starts "
              "with' or 'is exactly'. Do not use field 'kind' or 'folder' unless the sentence names one.\n"
              "Examples:\n"
              "'payment screenshots go in Payment proofs' -> description contains 'payment', category "
              "'Cheques & payment proofs'\n"
              "'files named IMG are photos' -> name starts_with 'IMG', category 'Photos'\n"
              "'all mp3 files are music' -> extension equals 'mp3', category 'Music'\n"
              "'notes about stress go in PTS unit 4' -> description contains 'stress', course 'PTS › Unit 4'\n"
              "A course or unit is target_type 'course'; keep the unit number when the sentence gives one.\n"
              "target_name must be copied exactly from one of these lists.\n"
              f"Categories: {', '.join(h['name'] for h in headings.load(eng.con) if not h.get('hidden'))}\n"
              f"Topics: {', '.join(names['topic']) or '(none)'}\n"
              f"Courses and units: {', '.join(names['course']) or '(none)'}")
    try:
        got = eng.llm.chat_json([{"role": "system", "content": system}, {"role": "user", "content": text}],
                                schema, max_tokens=200)
    except Exception:
        got = None
    if not isinstance(got, dict):
        return {"error": PARSE_ERROR}
    t, value = got.get("target_type"), (got.get("value") or "").strip()
    target = _lookup(targets.get(t, {}), got.get("target_name"))
    for other in ("course", "topic", "category"):           # the model named a real place but picked the wrong kind
        if target is None and other != t:
            target = _lookup(targets[other], got.get("target_name"))
            if target is not None:
                t = other
    if not value or target is None or got.get("field") not in learning.FIELD_LABEL or got.get("op") not in learning.OPS:
        return {"error": PARSE_ERROR}
    return {"rule": {"field": got["field"], "op": got["op"], "value": value, "target_type": t, "target": target}}
