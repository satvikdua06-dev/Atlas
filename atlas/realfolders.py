"""Making a topic, course, unit or category a real folder: moving its files on disk, only when asked.

Everything happens inside the organised folder. Each step is written to a journal before it is done, so a batch
can always be undone, even after a crash or a restart. Files Atlas moves keep their index entry (path updated in
place), so corrections, pins, topics and order stay attached.
"""
import json
import os
import re
import shutil
import time

from . import db, headings, preflight, views

BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

def clean(label):
    """A folder name Windows accepts: 'Unit 4 · Health: and Wellbeing' -> 'Unit 4 - Health and Wellbeing'."""
    s = (label or "").replace(" · ", " - ")
    s = re.sub(r"\s+", " ", BAD.sub("", s)).strip(" .")
    return s[:80].rstrip(" .") or "Folder"


def _walk(nodes, parents=()):
    for n in nodes:
        yield n, parents
        yield from _walk(n.get("children", []), parents + (n,))


def _find(eng, container):
    eng.refresh()
    tree = views.tree(eng)
    for n, parents in _walk(tree):
        if n.get("okey") == container:
            return tree, n, parents
    raise ValueError("That topic, course or category no longer exists.")


def members(eng, container):
    """(node, parents, [(item, subfolder)]): files in the node and in its units / groups, each with its subfolder."""
    tree, node, parents = _find(eng, container)
    out, seen = [], set()

    def collect(n, sub):
        for i in n["items"]:
            if i["id"] not in seen:
                seen.add(i["id"])
                out.append((i, sub))
        for c in n["children"]:
            collect(c, os.path.join(sub, clean(c["label"])) if sub else clean(c["label"]))
    collect(node, "")
    return tree, node, parents, out


def default_dest(eng, container, node=None, parents=()):
    root = eng.cfg["root"]
    if node is None:
        _, node, parents = _find(eng, container)
    if node["kind"] == "subject":
        return os.path.join(root, "Courses", clean(node["label"]))
    if node["kind"] == "unit":
        course = next((p for p in reversed(parents) if p["kind"] == "subject"), None)
        return os.path.join(root, "Courses", clean(course["label"]) if course else "", clean(node["label"]))
    return os.path.join(root, clean(node["label"]))


def real_folders(con):
    return dict(con.execute("SELECT container, path FROM real_folders").fetchall())


def batches(con, limit=30):
    rows = con.execute("SELECT * FROM disk_batches ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{**dict(r), "summary": json.loads(r["summary"] or "{}"), "undone": bool(r["undone"])} for r in rows]


def _inside(path, folder):
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(folder)]) == os.path.abspath(folder)
    except ValueError:
        return False


def _unique(path, taken=()):
    if not os.path.exists(path) and path not in taken:
        return path
    stem, ext = os.path.splitext(path)
    k = 2
    while os.path.exists(f"{stem} ({k}){ext}") or f"{stem} ({k}){ext}" in taken:
        k += 1
    return f"{stem} ({k}){ext}"


def _check_dest(eng, dest):
    root = eng.cfg["root"]
    dest = os.path.abspath(dest)
    if not _inside(dest, root) or os.path.abspath(root) == dest:
        raise ValueError(f"The folder must be inside {root}.")
    return dest


def plan(eng, container, dest=None):
    con = eng.con
    tree, node, parents, its = members(eng, container)
    dest = _check_dest(eng, dest or default_dest(eng, container, node, parents))
    paths = {r["id"]: dict(r) for r in con.execute("SELECT id, path, name, kind, kind_id FROM items")}
    reals = {c: p for c, p in real_folders(con).items() if c != container and os.path.abspath(p) != dest}
    real_names = {}
    for n, _ in _walk(tree):
        if n.get("okey") in reals:
            real_names[n["okey"]] = n["label"]
    below = {n.get("okey") for n, _ in _walk([node])}
    where = {}
    for n, _ in _walk(tree):
        if n.get("okey") and n["okey"] not in below:
            for i in n["items"]:
                where.setdefault(i["id"], []).append({"container": n["okey"], "label": n["label"]})
    rows, taken = [], set()
    for i, sub in its:
        it = paths.get(i["id"])
        if not it:
            continue
        src, name = it["path"], it["name"]
        row = {"id": i["id"], "name": name, "src": src, "sub": sub, "also": where.get(i["id"], []),
               "action": "move", "reason": "", "dst": ""}
        pre = preflight.check(src, name) if it["kind"] == "file" else None
        if it["kind_id"] == headings.PROTECTED or pre == "protected":
            row.update(action="skip", reason="private file (keys, passwords): never moved")
        elif it["kind_id"] == headings.INCOMPLETE or pre == "incomplete":
            row.update(action="skip", reason="still downloading")
        elif _inside(src, dest):
            row.update(action="skip", reason="already in this folder")
        else:
            home = next((c for c, p in reals.items() if _inside(src, p)), None)
            if home:
                if it["kind"] != "file":
                    row.update(action="skip", reason=f"already in the real folder {real_names.get(home, home)}")
                else:
                    row.update(action="link", reason=f"already filed in the real folder {real_names.get(home, home)}")
        if row["action"] != "skip":
            row["dst"] = _unique(os.path.join(dest, sub, name), taken)
            taken.add(row["dst"])
        rows.append(row)
    return {"container": container, "label": node["label"], "dest": dest, "rows": rows}


def _journal(con, batch, seq, op, src, dst, item_id=None):
    con.execute("INSERT INTO disk_ops(batch_id, seq, op, src, dst, item_id) VALUES(?,?,?,?,?,?)",
                (batch, seq, op, src, dst, item_id))
    con.commit()


def _done(con, batch, seq, dst):
    st = os.stat(dst)
    con.execute("UPDATE disk_ops SET done=1, size=?, mtime=? WHERE batch_id=? AND seq=?",
                (st.st_size, st.st_mtime, batch, seq))


def _set_path(con, root, item_id, path):
    con.execute("UPDATE items SET path=?, rel=?, name=? WHERE id=?",
                (path, os.path.relpath(path, root), os.path.basename(path), item_id))


def run(eng, container, dest, choices):
    """Do the moves / links / copies the preview showed. choices: {item id: 'move'|'link'|'copy'|'skip'}."""
    con, root = eng.con, eng.cfg["root"]
    p = plan(eng, container, dest)
    dest = p["dest"]
    choices = {int(k): v for k, v in (choices or {}).items()}
    batch = con.execute("INSERT INTO disk_batches(container, label, dest, created) VALUES(?,?,?,?)",
                        (container, p["label"], dest, time.time())).lastrowid
    con.commit()
    seq, made = 0, set()
    out = {"batch": batch, "moved": 0, "linked": 0, "copied": 0, "skipped": []}

    def mkdirs(folder):
        nonlocal seq
        missing = []
        f = folder
        while not os.path.isdir(f) and _inside(f, root) and f not in made:
            missing.append(f)
            f = os.path.dirname(f)
        for d in reversed(missing):
            seq += 1
            _journal(con, batch, seq, "mkdir", "", d)
            os.mkdir(d)
            made.add(d)
            con.execute("UPDATE disk_ops SET done=1 WHERE batch_id=? AND seq=?", (batch, seq))

    for row in p["rows"]:
        act = choices.get(row["id"], row["action"])
        if row["action"] == "skip":
            out["skipped"].append({"name": row["name"], "reason": row["reason"]})
            continue
        if act == "skip":
            continue
        src = row["src"]
        if not os.path.exists(src):
            out["skipped"].append({"name": row["name"], "reason": "no longer there"})
            continue
        dst = _unique(row["dst"])
        try:
            mkdirs(os.path.dirname(dst))
            seq += 1
            if act == "move":
                _journal(con, batch, seq, "move", src, dst, row["id"])
                os.rename(src, dst)
                _set_path(con, root, row["id"], dst)
                out["moved"] += 1
            else:
                if act == "link":
                    try:
                        _journal(con, batch, seq, "link", src, dst, row["id"])
                        os.link(src, dst)
                        out["linked"] += 1
                    except OSError:            # another drive or a file system without links: copy instead
                        con.execute("UPDATE disk_ops SET op='copy' WHERE batch_id=? AND seq=?", (batch, seq))
                        shutil.copy2(src, dst)
                        out["copied"] += 1
                else:
                    _journal(con, batch, seq, "copy", src, dst, row["id"])
                    shutil.copy2(src, dst)
                    out["copied"] += 1
            _done(con, batch, seq, dst)
            con.commit()
        except OSError as e:
            con.rollback()
            out["skipped"].append({"name": row["name"], "reason": "in use or locked" if isinstance(e, PermissionError)
                                   else f"could not be moved ({e.strerror or e})"})
    con.execute("INSERT OR REPLACE INTO real_folders(container, path, created) VALUES(?,?,?)",
                (container, dest, time.time()))
    con.execute("UPDATE disk_batches SET summary=? WHERE id=?", (json.dumps({k: v for k, v in out.items() if k != "batch"}), batch))
    con.commit()
    db.bump_version(con)
    return out


def undo(eng, batch):
    """Put a batch back. Files changed since Atlas made them, and links that became the only copy, are kept."""
    con, root = eng.con, eng.cfg["root"]
    b = con.execute("SELECT * FROM disk_batches WHERE id=?", (batch,)).fetchone()
    if not b or b["undone"]:
        raise ValueError("Nothing to undo.")
    res = {"restored": 0, "removed": 0, "kept": []}
    for op in con.execute("SELECT * FROM disk_ops WHERE batch_id=? AND done=1 ORDER BY seq DESC", (batch,)).fetchall():
        dst, src, name = op["dst"], op["src"], os.path.basename(op["dst"])
        try:
            if op["op"] == "mkdir":
                if os.path.isdir(dst) and not os.listdir(dst):
                    os.rmdir(dst)
            elif not os.path.exists(dst):
                res["kept"].append({"name": name, "reason": "no longer where Atlas put it"})
            elif op["op"] == "move":
                back = _unique(src)
                os.makedirs(os.path.dirname(back), exist_ok=True)
                os.rename(dst, back)
                for r in con.execute("SELECT id FROM items WHERE path=?", (dst,)).fetchall():
                    _set_path(con, root, r["id"], back)
                res["restored"] += 1
            elif op["op"] == "link":
                if os.stat(dst).st_nlink > 1:
                    os.remove(dst)
                    res["removed"] += 1
                else:
                    res["kept"].append({"name": name, "reason": "it is now the only copy of the file"})
            elif op["op"] == "copy":
                st = os.stat(dst)
                if st.st_size == op["size"] and abs(st.st_mtime - (op["mtime"] or 0)) < 2:
                    os.remove(dst)
                    res["removed"] += 1
                else:
                    res["kept"].append({"name": name, "reason": "it was changed after Atlas copied it"})
        except OSError as e:
            res["kept"].append({"name": name, "reason": f"could not be put back ({e.strerror or e})"})
    con.execute("UPDATE disk_batches SET undone=1 WHERE id=?", (batch,))
    con.execute("DELETE FROM real_folders WHERE container=? AND path=?", (b["container"], b["dest"]))
    con.commit()
    db.bump_version(con)
    return res
