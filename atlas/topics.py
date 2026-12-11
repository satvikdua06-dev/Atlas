"""Topics: groups of files about the same thing ("ONGC"), whatever their type. A file can be in several topics.

Created only on strong evidence (2+ files share a specific subject that isn't just versions of one file);
weaker groupings become suggestions the owner accepts or dismisses. Owner choices are never undone.
"""
import json
import re
import time
from collections import Counter, defaultdict

from . import db, headings, learning

GENERIC_WORDS = {"notes", "note", "report", "reports", "image", "images", "photo", "photos", "document", "documents",
                 "assignment", "assignments", "file", "files", "screenshot", "screenshots", "presentation", "slides",
                 "lab", "labs", "task", "tasks", "project", "projects", "diagram", "diagrams", "logo", "logos", "icon",
                 "icons", "template", "templates", "form", "forms", "untitled", "copy", "lecture", "lectures",
                 "portrait", "abstract", "graphics", "graphic", "pattern", "text", "data", "code", "resume", "cv",
                 "certificate", "receipt", "invoice", "bill", "ticket", "letter", "summary", "the", "a", "an", "of",
                 "and", "for", "on", "in", "to", "with", "my", "new", "final", "draft", "sample", "example", "test",
                 "unknown", "none", "misc", "general", "other", "various", "book", "chapter", "unit", "part",
                 "quiz", "exam", "paper", "question", "questions", "solution", "solutions", "problem", "problems",
                 "ecg", "report", "scan", "bank", "cheque", "web", "page", "website", "app", "application", "system",
                 "systems", "software", "design", "ui", "user", "interface", "event", "events", "song", "songs",
                 "music", "video", "videos", "cover", "meeting", "notice", "announcement", "schedule", "list",
                 "document", "info", "information", "details", "overview", "introduction", "basics",
                 "recording", "recordings", "sound", "sounds", "effect", "effects", "audio", "clip", "clips",
                 "voice", "photo", "picture", "wallpaper", "background", "study", "studies", "revision",
                 "review", "guide", "handout", "handouts", "material", "materials"}
NOISE_SUFFIX = re.compile(r"(?i)\b(ltd|limited|inc|corp|corporation|pvt|private|co)\.?$")
VERSION_TAIL = re.compile(r"(?i)([-_ .]*(v\d+|ver\d+|version\d*|final|draft|rev\d*|copy|updated|new|\(\d+\)))+$")
MAX_TOPIC = 40
GENERIC_SHARE = 0.08


def _norm_words(s):
    return [w for w in re.findall(r"[a-z0-9]+", s.lower())]


def _stem(w):
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def normalise_subject(s, course_keys=frozenset()):
    """'ONGC Ltd' -> 'ongc'; generic or course subjects -> None."""
    if not s:
        return None
    s = NOISE_SUFFIX.sub("", s.strip()).strip(" .-_")
    words = [_stem(w) for w in _norm_words(s)]
    if not words or all(w in GENERIC_WORDS or _stem(w) in {_stem(g) for g in GENERIC_WORDS} or w.isdigit()
                        for w in words):
        return None
    if " ".join(words) in course_keys or "".join(words) in course_keys:
        return None
    specific = [w for w in words if w not in GENERIC_WORDS and _stem(w) not in GENERIC_WORDS]
    if any(set(specific) <= ck for ck in course_keys if isinstance(ck, frozenset)):
        return None            # 'DSP Lab Task', 'signal processing': the course itself, not a new topic
    return " ".join(specific)  # 'physics notes' and 'physics study notes' are one topic: 'physics'


def names_something(display):
    """'ONGC', 'RigVision', 'RigVision-3D', 'United Nations' name a specific thing; 'chessboard',
    'Restaurant scene', 'pixel art' only describe what an image looks like."""
    words = re.findall(r"[A-Za-z0-9]+", display)
    if any(len(w) >= 2 and w.isupper() and w.isalpha() for w in words):
        return True                                       # acronym
    if any(re.search(r"[a-z][A-Z]", w) or (re.search(r"\d", w) and re.search(r"[A-Za-z]", w)) for w in words):
        return True                                       # CamelCase or letters+digits
    big = [w for w in words if w.lower() not in ("of", "and", "the", "for", "in", "on", "to", "a")]
    return len(big) >= 2 and all(w[0].isupper() for w in big)   # Title Case name


def _course_keys(con):
    keys = set()
    for r in con.execute("SELECT name, code, aliases FROM nodes WHERE kind='subject'"):
        for a in [r["name"], r["code"]] + json.loads(r["aliases"] or "[]"):
            if a:
                ws = [_stem(w) for w in _norm_words(a)]
                keys.add(" ".join(ws))
                keys.add("".join(ws))
                keys.add(frozenset(w for w in ws if w not in GENERIC_WORDS and w not in ("and", "of")))
    return keys


def _name_stem(name):
    base = name.rsplit(".", 1)[0]
    return VERSION_TAIL.sub("", base).lower().strip(" -_.")


def get_or_create_topic(con, name, key=None):
    key = key or normalise_subject(name) or "manual:" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    r = con.execute("SELECT id FROM nodes WHERE kind='topic' AND code=?", ("topic:" + key,)).fetchone()
    if r:
        return r[0]
    return con.execute("INSERT INTO nodes(kind, parent, name, code) VALUES('topic', NULL, ?, ?)",
                       (name.strip(), "topic:" + key)).lastrowid


def _blocked(con):
    return {(r[0], r[1]) for r in con.execute("SELECT item_id, node_id FROM item_topic_blocks")}


def _add_member(con, item_id, node_id, source, reason, blocked):
    if (item_id, node_id) in blocked:
        return
    con.execute("INSERT OR IGNORE INTO item_topics(item_id, node_id, source, reason) VALUES(?,?,?,?)",
                (item_id, node_id, source, reason))


def _suggest(con, name, items, reason=""):
    """Store a topic suggestion unless (nearly) the same files were already suggested, in any state."""
    items = sorted(set(items))
    if len(items) < 2:
        return False
    s = set(items)
    for r in con.execute("SELECT payload FROM suggestions WHERE kind='topic'"):
        old = set(json.loads(r[0]).get("items", []))
        if old and len(s & old) / len(s | old) >= 0.6:
            return False
    con.execute("INSERT INTO suggestions(kind, payload, status, created) VALUES('topic', ?, 'open', ?)",
                (json.dumps({"name": name, "items": items, "reason": reason}), time.time()))
    return True


def add_cluster_suggestions(con, clusters):
    n = sum(_suggest(con, name, ids, "files with similar content") for name, ids in clusters)
    con.commit()
    return n


def suggest_root_clusters(con):
    """Content groups not attached to a course stop being groups: they become suggestions."""
    out = []
    for c in con.execute("SELECT id, name FROM nodes WHERE kind='cluster' AND parent IS NULL").fetchall():
        ids = [r[0] for r in con.execute("SELECT id FROM items WHERE node_id=?", (c["id"],))]
        out.append((c["name"], ids))
        con.execute("UPDATE items SET node_id=NULL, place_conf=NULL, place_reason=NULL WHERE node_id=?", (c["id"],))
        con.execute("DELETE FROM nodes WHERE id=?", (c["id"],))
    add_cluster_suggestions(con, out)
    return len(out)


def build_topics(con):
    """Create/update topics from the files' main subjects; returns counts."""
    keys = _course_keys(con)
    rows = con.execute("SELECT id, name, main_subject FROM items WHERE dup_of IS NULL AND main_subject IS NOT NULL "
                       "AND main_subject<>'' AND COALESCE(kind_id, '')<>?", (headings.PROTECTED,)).fetchall()
    total = con.execute("SELECT count(*) FROM items WHERE dup_of IS NULL").fetchone()[0] or 1
    # the subject of a resume, ID or certificate is a person: never a topic, in any file
    people = {normalise_subject(r[0]) for r in con.execute(
        "SELECT main_subject FROM items WHERE kind_id IN ('work.resumes', 'records.identity', 'records.certificates') "
        "AND main_subject IS NOT NULL")} - {None}
    groups, shown = defaultdict(list), defaultdict(Counter)
    image_ids = {r[0] for r in con.execute("SELECT id FROM items WHERE category='image'")}
    doc_names = " ".join(r[0].lower() for r in con.execute("SELECT name FROM items WHERE category<>'image'"))
    for r in rows:
        k = normalise_subject(r["main_subject"], keys)
        if k and k not in people:
            groups[k].append(r)
            shown[k][NOISE_SUFFIX.sub("", r["main_subject"].strip()).strip(" .-_")] += 1
    versions = {(r[0], r[1]) for r in con.execute("SELECT a, b FROM edges WHERE kind IN ('version', 'duplicate')")}
    blocked = _blocked(con)
    want = set()
    made = suggested = 0
    for k, mem in groups.items():
        if len(mem) < 2 or len(mem) / total >= GENERIC_SHARE:
            continue
        if all(m["id"] in image_ids for m in mem):
            # images only: their subject must name something, or also turn up among the documents
            display = shown[k].most_common(1)[0][0]
            backed = k in doc_names or any(normalise_subject(r["main_subject"], keys) == k
                                           for r in rows if r["id"] not in image_ids)
            if not (names_something(display) or backed):
                continue
        stems = {_name_stem(m["name"]) for m in mem}
        ids = [m["id"] for m in mem]
        only_versions = len(stems) == 1 or all((a, b) in versions or (b, a) in versions
                                               for i, a in enumerate(ids) for b in ids[i + 1:])
        if only_versions:
            continue
        name = shown[k].most_common(1)[0][0]
        if len(mem) > MAX_TOPIC:
            suggested += _suggest(con, name, ids, f"{len(mem)} files are about {name}: too many to group automatically")
            continue
        node = get_or_create_topic(con, name, k)
        made += 1
        for m in mem:
            want.add((m["id"], node))
            _add_member(con, m["id"], node, "entity", f"about {name}", blocked)
    for r in con.execute("SELECT item_id, node_id FROM item_topics WHERE source='entity'").fetchall():
        if (r[0], r[1]) not in want:
            con.execute("DELETE FROM item_topics WHERE item_id=? AND node_id=?", (r[0], r[1]))
    # keep a topic the owner's choices still point at, so it keeps its id if it comes back
    con.execute("""DELETE FROM nodes WHERE kind='topic' AND id NOT IN (SELECT node_id FROM item_topics)
                   AND id NOT IN (SELECT node_id FROM item_topic_blocks)
                   AND id NOT IN (SELECT CAST(target AS INTEGER) FROM rules WHERE target_type='topic')
                   AND id NOT IN (SELECT CAST(target AS INTEGER) FROM examples WHERE target_type='topic')""")
    con.commit()
    return {"topics": made, "suggested": suggested}


def accept_suggestion(con, sid, name=None):
    p = json.loads(con.execute("SELECT payload FROM suggestions WHERE id=?", (sid,)).fetchone()[0])
    node = get_or_create_topic(con, name or p["name"])
    blocked = _blocked(con)
    for i in p["items"]:
        con.execute("DELETE FROM item_topic_blocks WHERE item_id=? AND node_id=?", (i, node))
        con.execute("INSERT OR REPLACE INTO item_topics(item_id, node_id, source, reason) VALUES(?,?,'manual',?)",
                    (i, node, "you accepted this group"))
    con.execute("UPDATE suggestions SET status='accepted' WHERE id=?", (sid,))
    con.commit()
    return node


def dismiss_suggestion(con, sid):
    con.execute("UPDATE suggestions SET status='dismissed' WHERE id=?", (sid,))
    con.commit()


def set_topics(con, item_id, add, remove, remember=False):
    """The owner adds the file to topics (ids, or names for new topics) and removes it from others."""
    added = []
    for t in add:
        node = int(t) if isinstance(t, int) or str(t).isdigit() else get_or_create_topic(con, str(t))
        con.execute("DELETE FROM item_topic_blocks WHERE item_id=? AND node_id=?", (item_id, node))
        con.execute("INSERT OR REPLACE INTO item_topics(item_id, node_id, source, reason) VALUES(?,?,'manual','added by you')",
                    (item_id, node))
        if remember:
            con.execute("INSERT OR REPLACE INTO examples(item_id, target_type, target, created) VALUES(?, 'topic', ?, ?)",
                        (item_id, str(node), time.time()))
        added.append(node)
    for node in remove:
        con.execute("DELETE FROM item_topics WHERE item_id=? AND node_id=?", (item_id, node))
        con.execute("INSERT OR IGNORE INTO item_topic_blocks(item_id, node_id) VALUES(?, ?)", (item_id, node))
        con.execute("DELETE FROM examples WHERE item_id=? AND target_type='topic' AND target=?", (item_id, str(node)))
    con.execute("INSERT OR IGNORE INTO labels(item_id, dim, value, source) VALUES(?, 'status', 'manually-placed', 'manual')",
                (item_id,))
    con.commit()
    return added


def apply_topic_rules_and_examples(con):
    """Topic rules and topic examples add files to topics (recomputed every run)."""
    con.execute("DELETE FROM item_topics WHERE source IN ('rule', 'example')")
    rules = [dict(r) for r in con.execute("SELECT * FROM rules WHERE enabled=1 AND target_type='topic'")]
    targets = learning.example_targets(con, "topic")
    floors = learning.neighbour_floor(con) if targets else {}
    live = {r[0] for r in con.execute("SELECT id FROM nodes WHERE kind='topic'")}
    blocked = _blocked(con)
    n = 0
    for r in con.execute("SELECT * FROM items WHERE dup_of IS NULL AND COALESCE(kind_id, '')<>?", (headings.PROTECTED,)):
        item = dict(r)
        for rule in rules:
            node = int(rule["target"])
            if node in live and learning.match_rule(rule, item):
                _add_member(con, item["id"], node, "rule", f"your rule: {learning.describe_rule(rule)}", blocked)
                n += 1
        if item["vec"] is not None and targets:
            got = learning.nearest_target(db.from_blob(item["vec"]), targets, floors.get(item["id"]))
            if got and int(got[0]) in live:
                _add_member(con, item["id"], int(got[0]), "example", f"similar to '{got[2]}', which you added", blocked)
                n += 1
    con.commit()
    return n


def attach_topics(con):
    """A topic whose files are mostly in one course is shown under that course."""
    course_of = {}
    for r in con.execute("SELECT id, kind, parent FROM nodes WHERE kind IN ('subject', 'unit', 'cluster')"):
        course_of[r["id"]] = r["id"] if r["kind"] == "subject" else r["parent"]
    for t in con.execute("SELECT id FROM nodes WHERE kind='topic'").fetchall():
        cs = Counter(course_of.get(r[0]) for r in con.execute(
            "SELECT i.node_id FROM item_topics m JOIN items i ON i.id=m.item_id WHERE m.node_id=?", (t[0],)))
        n = sum(cs.values())
        best = max(((c, k) for k, c in cs.items() if k), default=(0, None))
        con.execute("UPDATE nodes SET parent=? WHERE id=?", (best[1] if n and best[0] / n >= 0.6 else None, t[0]))
    con.commit()
