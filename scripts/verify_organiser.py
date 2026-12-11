"""Read-only health check of the organiser on an index.

  python scripts/verify_organiser.py [path/to/atlas.db] [--backup path/to/backup.db] [--sample 50] [--seed 1]

Prints: files without a category, share of Unknown, protected files that kept content, topic sizes, course/unit
placement changes against a backup, and a random sample of non-course files with their category, topics and
reasons for a spot check.
"""
import argparse
import random
import sqlite3
import sys
from collections import Counter
from pathlib import Path


def ro(path):
    c = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def course_places(c):
    nodes = {r["id"]: (r["kind"], r["parent"], r["name"], r["num"]) for r in c.execute("SELECT * FROM nodes")}

    def label(nid):
        n = nodes.get(nid)
        if not n:
            return None
        if n[0] == "subject":
            return n[2]
        if n[0] == "unit":
            return f"{nodes[n[1]][2]} / U{n[3]}"
        if n[0] == "cluster" and n[1] in nodes and nodes[n[1]][0] == "subject":
            return f"{nodes[n[1]][2]} / group"
        return None
    return {r["path"]: label(r["node_id"]) for r in c.execute("SELECT path, node_id FROM items")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db", nargs="?", default=str(Path(__file__).resolve().parent.parent / "data" / "atlas.db"))
    ap.add_argument("--backup")
    ap.add_argument("--sample", type=int, default=50)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    c = ro(a.db)
    q = lambda s, *p: c.execute(s, p).fetchone()[0]  # noqa: E731
    total = q("SELECT count(*) FROM items WHERE dup_of IS NULL")
    missing = q("SELECT count(*) FROM items WHERE kind_id IS NULL")
    unknown = q("SELECT count(*) FROM items WHERE kind_id='other.unknown' AND dup_of IS NULL")
    leaks = q("SELECT count(*) FROM items i WHERE kind_id='protected.credentials' AND (description IS NOT NULL OR "
              "EXISTS(SELECT 1 FROM chunks WHERE item_id=i.id AND seq>0))")
    sizes = [r[0] for r in c.execute("SELECT count(*) FROM item_topics GROUP BY node_id")]
    ok = True
    print(f"files: {total}  without category: {missing}  unknown: {unknown} ({unknown / max(total, 1):.1%})")
    print(f"protected files that kept content: {leaks}")
    print(f"topics: {len(sizes)}  sizes: {sorted(sizes, reverse=True)[:15]}  largest: {max(sizes, default=0)}")
    print("categories:", ", ".join(f"{k} {v}" for k, v in Counter(
        r[0] for r in c.execute("SELECT kind_id FROM items WHERE dup_of IS NULL")).most_common(12)))
    ok &= missing == 0 and unknown / max(total, 1) < 0.05 and leaks == 0 and max(sizes, default=0) <= 40
    if a.backup:
        before, after = course_places(ro(a.backup)), course_places(c)
        changed = [(p, before[p], after.get(p)) for p in before if p in after and before[p] != after[p]]
        print(f"course/unit placement changes vs backup: {len(changed)}")
        for p, b, n in changed[:20]:
            print(f"   {Path(p).name[:50]:50} {b} -> {n}")
        ok &= not changed
    rows = [dict(r) for r in c.execute(
        "SELECT i.id, i.name, i.kind_id, i.kind_reason, i.description FROM items i LEFT JOIN nodes n ON n.id=i.node_id "
        "WHERE i.dup_of IS NULL AND (i.node_id IS NULL OR n.kind NOT IN ('subject', 'unit', 'cluster'))")]
    random.seed(a.seed)
    print(f"\nspot check ({min(a.sample, len(rows))} random non-course files):")
    for r in random.sample(rows, min(a.sample, len(rows))):
        tps = [t[0] for t in c.execute("SELECT n.name FROM item_topics m JOIN nodes n ON n.id=m.node_id WHERE m.item_id=?",
                                       (r["id"],))]
        print(f" - {r['name'][:48]:48} | {r['kind_id']:24} | {', '.join(tps)[:30]:30} | {(r['kind_reason'] or '')[:60]}")
    print("\nOK" if ok else "\nCHECK THE NUMBERS ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
