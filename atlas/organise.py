"""Deciding each file's one category: set by hand > content rule > name rule (content wins on conflict) >
learned example > automatic pick > Unknown."""
import time

from . import db, headings, kinds, labels, learning, links, topics

WEAK_KINDS = {headings.UNKNOWN, "images.other"}     # an automatic pick too vague to contradict a rule


def _rules(con, target_type="category"):
    return [dict(r) for r in con.execute("SELECT * FROM rules WHERE enabled=1 AND target_type=? ORDER BY id",
                                         (target_type,))]


def resolve_category(item, rules, cat_examples):
    """(kind_id, source, reason, conflict) for one item."""
    if item.get("auto_kind") in (headings.PROTECTED, headings.INCOMPLETE, headings.LARGE):   # never overridden
        return item["auto_kind"], "kind", item.get("auto_reason") or "protected", False
    if item.get("kind_source") == "manual" and item.get("kind_id"):
        return item["kind_id"], "manual", item.get("kind_reason") or "set by you", False
    auto, auto_reason = item.get("auto_kind"), item.get("auto_reason") or ""
    for r in rules:
        if r["basis"] == "content" and learning.match_rule(r, item):
            return r["target"], "rule", f"your rule: {learning.describe_rule(r)}", False
    for r in rules:
        if r["basis"] in ("name", "name-strict") and learning.match_rule(r, item):
            if r["basis"] == "name" and auto and auto not in WEAK_KINDS and auto != r["target"]:
                return (auto, "kind", f"{auto_reason}; your rule ({learning.describe_rule(r)}) was skipped "
                                      f"because the content says otherwise", True)
            return r["target"], "rule", f"your rule: {learning.describe_rule(r)}", False
    vec = item.get("_vec")
    got = learning.nearest_target(vec, cat_examples, item.get("_floor")) if vec is not None else None
    if got:
        return got[0], "example", f"similar to '{got[2]}', which you put here", False
    if auto:
        return auto, "kind", auto_reason, False
    return headings.UNKNOWN, "kind", "no heading fits", False


def _set_status(con, item_id, conflict):
    con.execute("DELETE FROM labels WHERE item_id=? AND source='organiser'", (item_id,))
    if conflict:
        con.executemany("INSERT OR IGNORE INTO labels(item_id, dim, value, source) VALUES(?, 'status', ?, 'organiser')",
                        [(item_id, "rule-conflict"), (item_id, "needs-review")])


def apply_categories(con):
    """Decide every file's category; returns counts per source."""
    rules = _rules(con)
    examples = learning.example_targets(con, "category")
    floors = learning.neighbour_floor(con) if examples else {}
    counts = {"manual": 0, "rule": 0, "example": 0, "kind": 0, "conflicts": 0}
    for r in con.execute("SELECT * FROM items WHERE dup_of IS NULL").fetchall():
        item = dict(r)
        item["_vec"] = db.from_blob(item["vec"]) if item["vec"] is not None else None
        item["_floor"] = floors.get(item["id"])
        kind_id, source, reason, conflict = resolve_category(item, rules, examples)
        counts[source] += 1
        counts["conflicts"] += int(conflict)
        if source != "manual":
            con.execute("UPDATE items SET kind_id=?, kind_source=?, kind_reason=? WHERE id=?",
                        (kind_id, source, reason, item["id"]))
        _set_status(con, item["id"], conflict)
    # duplicates live wherever their original is
    con.execute("UPDATE items SET kind_id=(SELECT o.kind_id FROM items o WHERE o.id=items.dup_of), kind_source='copy', "
                "kind_reason='same file as another copy' WHERE dup_of IS NOT NULL")
    con.commit()
    return counts


def set_category(con, item_id, kind_id, remember=False):
    """The owner chose this file's category: kept for good; optionally learned for similar files."""
    con.execute("UPDATE items SET kind_id=?, kind_source='manual', kind_reason='set by you' WHERE id=?",
                (kind_id, item_id))
    con.execute("INSERT OR IGNORE INTO labels(item_id, dim, value, source) VALUES(?, 'status', 'manually-placed', 'manual')",
                (item_id,))
    con.execute("DELETE FROM labels WHERE item_id=? AND source='organiser'", (item_id,))
    con.execute("DELETE FROM examples WHERE item_id=? AND target_type='category'", (item_id,))
    if remember:
        con.execute("INSERT OR REPLACE INTO examples(item_id, target_type, target, created) VALUES(?, 'category', ?, ?)",
                    (item_id, kind_id, time.time()))
    con.commit()


def refresh_labels(con):
    """Recompute automatic labels for every file (cheap: names and image headers only)."""
    from . import preflight
    for r in con.execute("SELECT * FROM items WHERE dup_of IS NULL").fetchall():
        it = dict(r)
        if it["kind_id"] == headings.PROTECTED or (it["kind"] == "file" and preflight.check(it["path"], it["name"]) == "protected"):
            labels.store(con, it["id"], [("status", "protected")])
            continue
        it["handwritten"] = it["needs_ocr"] == 2
        labels.store(con, it["id"], labels.compute(it, it["path"]))
    con.commit()


def organise(cfg, con, progress=print, stop=lambda: False, llm=None):
    """Labels -> categories -> topics -> links, after indexing and the course structure. Returns counts."""
    from .indexer import rebuild_item_fts
    refresh_labels(con)
    n = kinds.run_kinds(cfg, con, llm=llm, progress=progress, stop=stop)
    if n:
        progress(f"Categorised {n} files")
    cats = apply_categories(con)
    tps = topics.build_topics(con)
    topics.apply_topic_rules_and_examples(con)
    topics.attach_topics(con)
    lks = links.build_links(con)
    rebuild_item_fts(con)
    db.bump_version(con)
    unknown = con.execute("SELECT count(*) FROM items WHERE kind_id=?", (headings.UNKNOWN,)).fetchone()[0]
    progress(f"Organised: {sum(v for k, v in cats.items() if k != 'conflicts')} files in categories "
             f"({unknown} unknown), {tps['topics']} topics, {sum(lks.values())} links")
    return {"categories": cats, "topics": tps, "links": lks, "unknown": unknown}
