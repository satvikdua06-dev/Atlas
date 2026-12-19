"""Query side: hybrid search, AI answers, tree, graph and item details."""
import json
import os
import re
import subprocess
import sys
import threading
from collections import Counter, defaultdict

import numpy as np

from . import db, views
from .llm import LLM, LLMError
from .structure import section_in_name
from .textutil import STOP, squash, units_in, words

QSEC = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})(?![\d.])")

BUNDLE_SECTIONS = [("code-project", "Code projects"), ("game-mod", "Games & mods"), ("tool", "Tools & apps"),
                   ("dataset", "Datasets"), ("folder", "Other folders")]
FILE_SECTIONS = [("document", "Documents (unsorted)"), ("code", "Code files"), ("image", "Images"),
                 ("audio", "Audio"), ("video", "Video"), ("archive", "Archives"),
                 ("installer", "Installers"), ("other", "Other files")]


def prune_graph(g):
    """Keep only the network's places that still lead to a file (for a person who sees part of the files)."""
    nodes = g["nodes"]
    keep = {n["id"] for n in nodes if n["kind"] == "file"}
    parent = {n["id"]: n["parent"] for n in nodes}
    for f in list(keep):
        p = parent.get(f)
        while p and p not in keep:
            keep.add(p)
            p = parent.get(p)
    for lk in g["links"]:                      # a place linked to a visible file stays too (organised view)
        if lk["s"] in keep and lk["s"].startswith("i"):
            keep.add(lk["t"])
    nodes = [n for n in nodes if n["id"] in keep]
    links = [lk for lk in g["links"] if lk["s"] in keep and lk["t"] in keep]
    bridges = [b for b in g.get("bridges", []) if b["s"] in keep and b["t"] in keep]
    return {**g, "nodes": nodes, "links": links, "bridges": bridges}


class Engine:
    def __init__(self, cfg):
        self.cfg = cfg
        self.con = db.connect(cfg["db_path"])
        self.lock = threading.RLock()
        self.llm = LLM(cfg, self.con)
        self._ver = None
        self._M = None
        self._nodes = {}
        self._llm_status = None
        self.set_parallel(cfg.get("parallel_answers", 1))

    def set_parallel(self, n):
        """How many questions the AI answers at once; anyone past that waits for a free spot."""
        self._gate = threading.BoundedSemaphore(max(1, int(n)))

    # ------------------------------------------------------------ caches
    def refresh(self):
        ver = db.get_meta(self.con, "version", "0")
        if ver == self._ver:
            return
        rows = self.con.execute("SELECT id, item_id, vec FROM chunks WHERE vec IS NOT NULL").fetchall()
        if rows:
            self._cids = np.array([r[0] for r in rows])
            self._citems = np.array([r[1] for r in rows])
            self._M = np.frombuffer(b"".join(r[2] for r in rows), dtype=np.float16).reshape(len(rows), -1).astype(np.float32)
        else:
            self._M = None
        irows = self.con.execute("SELECT id, vec FROM items WHERE vec IS NOT NULL AND dup_of IS NULL").fetchall()
        self._iids = np.array([r[0] for r in irows])
        self._IM = (np.frombuffer(b"".join(r[1] for r in irows), dtype=np.float16).reshape(len(irows), -1)
                    .astype(np.float32) if irows else None)
        self._nodes = {r["id"]: dict(r) for r in self.con.execute(
            "SELECT id, kind, parent, name, code, num, aliases, topics, anchor_items FROM nodes")}
        for n in self._nodes.values():
            n["aliases"] = json.loads(n["aliases"] or "[]")
            n["topics"] = json.loads(n["topics"] or "[]")
        self._ver = ver

    def llm_status(self, fresh=False):
        if fresh or self._llm_status is None:
            self._llm_status = self.llm.status()
        return self._llm_status

    def place_label(self, node_id):
        parts = []
        while node_id and node_id in self._nodes:
            n = self._nodes[node_id]
            if n["kind"] == "unit":
                parts.append(f"Unit {n['num']}: {n['name']}")
            elif n["kind"] == "subject":
                parts.append(n["name"] + (f" ({n['code']})" if n["code"] else ""))
            else:
                parts.append(n["name"])
            node_id = n["parent"]
        return " › ".join(reversed(parts))

    def subject_of(self, node_id):
        while node_id and node_id in self._nodes:
            if self._nodes[node_id]["kind"] == "subject":
                return node_id
            node_id = self._nodes[node_id]["parent"]
        return None

    # ------------------------------------------------------------ search
    def parse_query(self, q):
        toks = set(re.findall(r"\w+", q.lower()))
        sq = squash(q)
        wq = " " + " ".join(words(q)) + " "
        subs = []
        for nid, n in self._nodes.items():
            if n["kind"] != "subject":
                continue
            hit = any(a.lower() in toks or (len(a) >= 4 and squash(a) in sq) for a in n["aliases"])
            content = [w for w in words(n["name"]) if len(w) > 3 and w not in STOP]
            if not hit and len(content) >= 2:
                hit = sum(f" {w} " in wq for w in content) >= max(2, len(content) - 1)
            if hit:
                subs.append(nid)
        units = units_in(q)
        sections = [(int(a), int(b)) for a, b in QSEC.findall(q)]
        for a, _ in sections:
            if a not in units:
                units.append(a)
        titles = []
        for sid in subs:
            for n in self._nodes.values():
                if n["kind"] == "unit" and n["parent"] == sid and n["num"] in units:
                    for t in n["topics"]:
                        m = re.match(r"(\d+)\.(\d+)\s+(.*)", t)
                        if m and (int(m.group(1)), int(m.group(2))) in sections:
                            titles.append(m.group(3))
        return subs, units, sections, titles

    @staticmethod
    def _snippet(text, toks, width=300):
        low = text.lower()
        pos = min([p for p in (low.find(t) for t in toks if len(t) > 2) if p >= 0], default=0)
        start = max(0, pos - 90)
        s = text[start:start + width].replace("\n", " ").strip()
        return ("…" if start else "") + s + ("…" if start + width < len(text) else "")

    def visible_subjects(self, allowed):
        """Courses that have at least one file this person may see (None = every course)."""
        if allowed is None:
            return None
        out = set()
        for r in self.con.execute("SELECT id, node_id FROM items WHERE node_id IS NOT NULL"):
            if r["id"] in allowed:
                out.add(self.subject_of(r["node_id"]))
        return out

    def search(self, q, limit=30, want_context=False, allowed=None):
        """allowed: item ids this person may see (None = everything). Nothing outside it is scored or returned."""
        with self.lock:
            self.refresh()
            q = (q or "").strip()
            if not q:
                return {"results": [], "semantic": False}
            con = self.con
            ok = (lambda i: True) if allowed is None else (lambda i: i in allowed)
            subs, units, sections, sec_titles = self.parse_query(q)
            if allowed is not None:
                vis_subj = self.visible_subjects(allowed)
                subs = [s for s in subs if s in vis_subj]
                if not subs:
                    sec_titles = []
            qx = q + (" " + " ".join(sec_titles) if sec_titles else "")   # "4.2" -> "Communication Protocols (MQTT, CoAP)"
            toks = [t for t in re.findall(r"\w+", qx.lower()) if t not in STOP] or re.findall(r"\w+", q.lower())
            scores = defaultdict(float)
            best = {}
            if toks:
                fq = " OR ".join(f'"{t}"' for t in toks[:24])
                per = Counter()
                rows = con.execute("""SELECT c.id, c.item_id, c.text, c.page FROM chunks_fts f
                                      JOIN chunks c ON c.id = f.rowid WHERE chunks_fts MATCH ?
                                      ORDER BY bm25(chunks_fts) LIMIT ?""",
                                   (fq, 200 if allowed is None else 2000)).fetchall()
                rows = [r for r in rows if ok(r["item_id"])][:200]
                for rank, r in enumerate(rows):
                    if per[r["item_id"]] >= 3:
                        continue
                    per[r["item_id"]] += 1
                    scores[r["item_id"]] += (1.0 if per[r["item_id"]] == 1 else 0.4) / (60 + rank)
                    best.setdefault(r["item_id"], (r["text"], r["page"]))
                rows = con.execute("""SELECT rowid FROM items_fts WHERE items_fts MATCH ?
                                      ORDER BY bm25(items_fts) LIMIT ?""", (fq, 80 if allowed is None else 1000)).fetchall()
                rows = [r for r in rows if ok(r[0])][:80]
                for rank, r in enumerate(rows):
                    scores[r[0]] += 1.6 / (60 + rank)
            semantic = False
            if self._M is not None and self.llm_status()["embed"]:
                try:
                    qv = np.asarray(self.llm.embed([qx], query=True)[0], dtype=np.float32)
                    qv /= np.linalg.norm(qv) or 1
                    sims = self._M @ qv
                    if allowed is not None:                    # pieces of files this person can't see never rank
                        sims = np.where(np.isin(self._citems, np.fromiter(allowed, dtype=np.int64, count=len(allowed))),
                                        sims, -np.inf)
                    top = np.argpartition(-sims, min(300, len(sims) - 1))[:300]
                    top = top[np.argsort(-sims[top])]
                    per = Counter()
                    for rank, i in enumerate(top):
                        item = int(self._citems[i])
                        if not np.isfinite(sims[i]):
                            break
                        if per[item] >= 3:
                            continue
                        per[item] += 1
                        scores[item] += (1.0 if per[item] == 1 else 0.4) / (60 + rank)
                        if item not in best:
                            r = con.execute("SELECT text, page FROM chunks WHERE id=?", (int(self._cids[i]),)).fetchone()
                            best[item] = (r["text"], r["page"])
                    semantic = True
                except LLMError:
                    self._llm_status = None
            wanted_units = set()
            if subs:
                ph = ",".join("?" * len(subs))
                unit_rows = con.execute(f"SELECT id, num, parent FROM nodes WHERE kind='unit' AND parent IN ({ph})",
                                        subs).fetchall()
                wanted_units = {r["id"] for r in unit_rows if r["num"] in units}
                all_nodes = set(subs) | {r["id"] for r in unit_rows}
                ph2 = ",".join("?" * len(all_nodes))
                for r in con.execute(f"SELECT id, node_id FROM items WHERE node_id IN ({ph2})", list(all_nodes)):
                    if not ok(r["id"]):
                        continue
                    boost = 0.03
                    if units:
                        boost = 0.05 if r["node_id"] in wanted_units else (0.01 if r["node_id"] in subs else 0.0)
                    scores[r["id"]] += boost
            if not scores:
                return {"results": [], "semantic": semantic}
            ids = list(scores)
            info = {}
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                for r in con.execute(f"""SELECT id, name, rel, path, kind, ext, category, node_id, place_conf,
                                         dup_of, is_anchor, needs_ocr, pages, kind_id FROM items
                                         WHERE id IN ({','.join('?' * len(part))})""", part):
                    info[r["id"]] = dict(r)
            merged = defaultdict(float)
            for item, s in scores.items():
                r = info.get(item)
                if not r:
                    continue
                prim = r["dup_of"] or item
                if not ok(prim):
                    prim = item                   # the original is out of reach: show this copy itself
                if subs:
                    so = self.subject_of(r["node_id"])
                    if so and so not in subs:
                        s *= 0.3          # placed in a different course than the one asked for
                    sec = section_in_name(r["name"])
                    if sec and sections and any((sec[0], b) in sections for b in sec[1]) and (not so or so in subs):
                        s += 0.06         # file name carries the exact section number asked for
                merged[prim] = max(merged[prim], s)
                if prim != item and prim not in best and item in best:
                    best[prim] = best[item]
            missing = [p for p in merged if p not in info]
            for p in missing:
                r = con.execute("""SELECT id, name, rel, path, kind, ext, category, node_id, place_conf, dup_of,
                                   is_anchor, needs_ocr, pages, kind_id FROM items WHERE id=?""", (p,)).fetchone()
                if r:
                    info[p] = dict(r)
            ranked = sorted(((i, s) for i, s in merged.items() if i in info), key=lambda kv: -kv[1])
            elsewhere = []
            if subs:
                # A course was named: results come only from that course; the rest is listed separately.
                inside = [(i, s) for i, s in ranked if self.subject_of(info[i]["node_id"]) in subs]
                if inside:
                    outside = [(i, s) for i, s in ranked if self.subject_of(info[i]["node_id"]) not in subs]
                    if units and wanted_units:
                        # A unit was named too: that unit's files (plus strong course-wide files) first;
                        # files from the course's other units go to the secondary list.
                        top_in = inside[0][1]
                        in_unit = [(i, s) for i, s in inside if info[i]["node_id"] in wanted_units
                                   or (info[i]["node_id"] in subs and s >= 0.5 * top_in)]
                        if in_unit:
                            rest = [x for x in inside if x not in in_unit]
                            inside, outside = in_unit, rest[:6] + outside
                    elsewhere = outside[:8]
                    ranked = inside
            ranked = ranked[:limit]
            top = ranked[0][1] if ranked else 1
            copies = Counter(r[0] for r in con.execute("SELECT dup_of, id FROM items WHERE dup_of IS NOT NULL")
                             if ok(r[1]))

            def to_res(item, s):
                r = info[item]
                text, page = best.get(item, ("", None))
                res = {
                    "id": item, "name": r["name"], "rel": r["rel"], "kind": r["kind"], "ext": r["ext"],
                    "category": r["category"], "kind_id": r.get("kind_id"), "place": self.place_label(r["node_id"]),
                    "conf": r["place_conf"], "anchor": bool(r["is_anchor"]), "ocr": r["needs_ocr"] == 1,
                    "page": page if page and page > 0 else None, "copies": copies.get(item, 0),
                    "score": round(s / top, 3),
                    "snippet": self._snippet(text, toks) if text and not text.startswith("File name:") else "",
                }
                if want_context:
                    res["_text"] = text
                return res

            out = [to_res(i, s) for i, s in ranked]
            others = [to_res(i, s) for i, s in elsewhere]
            for o in others:
                o.pop("_text", None)
            return {"results": out, "others": others, "semantic": semantic,
                    "matched_subjects": [self.place_label(s) for s in subs], "units": units,
                    "sections": [f"{a}.{b}" for a, b in sections], "section_titles": sec_titles}

    def _prepare_ask(self, q, allowed=None):
        """Retrieve files and build the prompt. Returns (found, messages or None, error or None).
        allowed: only these files' text may reach the AI (None = everything)."""
        found = self.search(q, limit=15, want_context=True, allowed=allowed)
        res = found["results"]
        if not self.llm_status(fresh=True)["chat"]:
            busy = self.cfg.get("vision_model") in (self.llm.models() or [])
            return found, None, ("Ask AI is paused while handwriting is being read (the GPU is busy with the vision "
                                 "model). Search still works - showing search results." if busy else
                                 f"Chat model '{self.cfg['chat_model']}' is not available in LM Studio / Ollama. "
                                 "Showing search results only.")
        blocks, budget = [], 5000
        for i, r in enumerate(res[:6], 1):
            text = (r.get("_text") or "").strip()
            where = r["place"] or r["category"]
            pg = f", page {r['page']}" if r["page"] else ""
            body = text[:800] if text and not text.startswith("File name:") else "(no readable text - matched by name)"
            block = f"[{i}] {r['name']} — {where}{pg}\n{body}\n"
            if budget - len(block) < 0 and blocks:
                break
            budget -= len(block)
            blocks.append(block)
        syllabus = []
        with self.lock:
            subs, units, sections, _ = self.parse_query(q)
            if allowed is not None:                 # the syllabus comes from a course file: only if they can see it
                subs = [s for s in subs if self._nodes[s]["anchor_items"] and
                        all(int(a) in allowed for a in json.loads(self._nodes[s]["anchor_items"] or "[]"))]
            for sid in subs[:2]:
                s = self._nodes[sid]
                for n in sorted((n for n in self._nodes.values() if n["kind"] == "unit" and n["parent"] == sid),
                                key=lambda n: n["num"]):
                    if not units or n["num"] in units:
                        tops = n["topics"]
                        if sections:
                            wanted = [t for t in tops if any(t.startswith(f"{a}.{b} ") for a, b in sections)]
                            tops = wanted or tops
                        syllabus.append(f"{s['name']} Unit {n['num']}: {n['name']} — topics: {', '.join(tops)}")
        syl = ("Course syllabus (from the course information file):\n" + "\n".join(syllabus) + "\n\n") if syllabus else ""
        msgs = [
            {"role": "system", "content": (
                "You are File Atlas, an offline assistant that helps a student find and use files on their own "
                "computer. Use ONLY the syllabus and numbered excerpts given. Write:\n"
                "1) A short helpful answer (2-5 sentences or a few bullet points) that explains what the files "
                "cover for this question, naming the relevant syllabus topics, and citing files like [1], [2].\n"
                "2) A final line starting with 'Open:' listing the best files as '[n] file name'.\n"
                "Never reply with only citations. If the excerpts do not answer the question, say so and point "
                "to the closest files.")},
            {"role": "user", "content": f"Question: {q}\n\n{syl}Excerpts from my files:\n\n" + "\n".join(blocks)},
        ]
        return found, msgs, None

    @staticmethod
    def _finish(found, answer):
        cited = {int(x) for x in re.findall(r"\[(\d+)\]", answer or "")}
        for i, r in enumerate(found["results"], 1):
            r.pop("_text", None)
            r["ref"] = i
            r["cited"] = i in cited
        return found

    def ask(self, q, allowed=None):
        found, msgs, err = self._prepare_ask(q, allowed)
        answer = None
        if msgs:
            gate = self._gate
            gate.acquire()
            try:
                answer = self.llm.chat(msgs, max_tokens=400, temperature=0.2, cache=False)
            except LLMError as e:
                err = str(e)
            finally:
                gate.release()
        found = self._finish(found, answer)
        return {**found, "answer": answer, **({"error": err} if err else {})}

    def ask_stream(self, q, allowed=None):
        """Yield events: results first (instant), then answer text as it is generated."""
        found, msgs, err = self._prepare_ask(q, allowed)
        self._finish(found, None)
        yield {"type": "results", **found}
        if err:
            yield {"type": "error", "error": err}
            return
        gate = self._gate                       # kept, so a settings change mid-answer frees the right one
        if not gate.acquire(blocking=False):
            yield {"type": "waiting"}           # every spot is taken: say so instead of looking stuck
            gate.acquire()
        try:                                    # released even if the person closes the page mid-answer
            for piece in self.llm.chat_stream(msgs, max_tokens=400, temperature=0.2):
                yield {"type": "delta", "text": piece}
        except LLMError as e:
            yield {"type": "error", "error": str(e)}
        finally:
            gate.release()
        yield {"type": "done"}

    # ------------------------------------------------------------ tree / graph
    def _items(self):
        return [dict(r) for r in self.con.execute(
            """SELECT id, name, ext, kind, category, node_id, dup_of, is_anchor, needs_ocr, place_conf
               FROM items ORDER BY name COLLATE NOCASE""")]

    def tree(self, visible=None):
        with self.lock:
            self.refresh()
            return views.tree(self, visible)

    def smart(self, key, visible=None):
        with self.lock:
            return views.smart(self, key, visible)

    def organiser(self, fn, *args, **kw):
        """Run one of views' correction functions under the lock (they bump the version)."""
        with self.lock:
            out = getattr(views, fn)(self, *args, **kw)
            self.refresh()
            return out

    def graph(self, scope="courses", visible=None):
        with self.lock:
            g = self._graph(scope, visible)
        return g if visible is None else prune_graph(g)

    def _graph(self, scope="courses", visible=None):
        """Hierarchy for the network view. Every node has a parent (None for hubs), so the browser can lay
        it out as one 'solar system' per course. scope: courses | study (+ auto topics) | all (+ everything)
        | organised (topics and category groups)."""
        with self.lock:
            self.refresh()
            if scope == "organised":
                return views.graph_organised(self, visible)
            items = [i for i in views.only_visible(self._items(), visible) if not i["dup_of"]]
            nodes, present, item_course = [], {}, {}

            def add(nid, label, kind, parent, group, **extra):
                nodes.append({"id": nid, "label": label, "kind": kind, "parent": parent, "group": group, **extra})
                present[nid] = group

            for n in sorted(self._nodes.values(), key=lambda n: (n["kind"] != "subject", n["name"])):
                if n["kind"] == "subject":
                    letters = [a for a in n["aliases"] if a.isalpha() and a.isupper()]
                    acro = "".join(w[0] for w in words(n["name"]) if w not in STOP).upper()
                    add(f"n{n['id']}", n["name"] + (f" ({n['code']})" if n["code"] else ""), "subject", None,
                        f"n{n['id']}", short=(letters[0] if letters else acro or n["code"] or n["name"][:8]))
            if scope in ("study", "all"):
                add("hub-topics", "Other topics", "hub", None, "hub-topics")
            if scope == "all":
                add("hub-personal", "Personal documents", "hub", None, "hub-personal")
                for cat, label in BUNDLE_SECTIONS + FILE_SECTIONS:
                    add(f"c-{cat}", label, "hub", None, f"c-{cat}")
            for n in sorted(self._nodes.values(), key=lambda n: (n["num"] or 0, n["name"])):
                sid = self.subject_of(n["id"])
                if n["kind"] == "unit":
                    add(f"n{n['id']}", f"Unit {n['num']}: {n['name']}", "unit", f"n{n['parent']}", f"n{sid}",
                        num=n["num"])
                elif n["kind"] == "cluster" and n["parent"]:
                    add(f"n{n['id']}", n["name"], "group", f"n{n['parent']}", f"n{sid}")
                elif n["kind"] == "cluster" and "hub-topics" in present:
                    add(f"n{n['id']}", n["name"], "group", "hub-topics", "hub-topics")
                elif n["kind"] == "personal" and "hub-personal" in present:
                    add(f"n{n['id']}", n["name"], "group", "hub-personal", "hub-personal")
            for i in items:
                parent = f"n{i['node_id']}" if i["node_id"] else f"c-{i['category']}"
                if parent not in present:
                    continue
                add(f"i{i['id']}", i["name"], "file", parent, present[parent],
                    anchor=bool(i["is_anchor"]), bundle=i["kind"] == "bundle", ext=i["ext"])
                if i["node_id"]:
                    item_course[i["id"]] = self.subject_of(i["node_id"])
            links, bridges = [], Counter()
            for r in self.con.execute("SELECT a, b, kind, weight FROM edges"):
                a, b = f"i{r['a']}", f"i{r['b']}"
                if a in present and b in present:
                    links.append({"s": a, "t": b, "kind": r["kind"]})
                ca, cb = item_course.get(r["a"]), item_course.get(r["b"])
                if r["kind"] == "similar" and ca and cb and ca != cb:
                    bridges[tuple(sorted((ca, cb)))] += 1
            bridge_links = [{"s": f"n{a}", "t": f"n{b}", "kind": "bridge", "count": c}
                            for (a, b), c in bridges.items() if c >= 1]
            return {"nodes": nodes, "links": links, "bridges": bridge_links}

    # ------------------------------------------------------------ item
    def item(self, item_id, visible=None):
        ok = (lambda i: True) if visible is None else (lambda i: i in visible)
        if not ok(item_id):
            return None
        with self.lock:
            self.refresh()
            r = self.con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
            if not r:
                return None
            r = dict(r)
            r.pop("vec", None)
            prim = r["dup_of"] or r["id"]
            if not ok(prim):
                prim = r["id"]
            copies = [dict(x) for x in self.con.execute(
                "SELECT id, name, rel FROM items WHERE (id=? OR dup_of=?) AND id<>?", (prim, prim, r["id"]))
                if ok(x["id"])]
            versions = [x for x in (dict(x) for x in self.con.execute(
                """SELECT i.id, i.name, i.rel FROM edges e JOIN items i ON i.id = CASE WHEN e.a=? THEN e.b ELSE e.a END
                   WHERE e.kind='version' AND (e.a=? OR e.b=?)""", (prim, prim, prim))) if ok(x["id"])]
            related = []
            if self._IM is not None:
                pos = np.where(self._iids == prim)[0]
                if len(pos):
                    sims = self._IM @ self._IM[pos[0]]
                    for j in [j for j in np.argsort(-sims)[1:] if ok(int(self._iids[j]))][:8]:
                        x = self.con.execute("SELECT id, name, node_id FROM items WHERE id=?",
                                             (int(self._iids[j]),)).fetchone()
                        if x:
                            related.append({"id": x["id"], "name": x["name"], "place": self.place_label(x["node_id"]),
                                            "sim": round(float(sims[j]), 2)})
            preview = [dict(x) for x in self.con.execute(
                "SELECT page, substr(text, 1, 700) AS text FROM chunks WHERE item_id=? AND seq>0 ORDER BY seq LIMIT 3",
                (item_id,))]
            units = []
            if r["is_anchor"]:
                sid = self.subject_of(r["node_id"])
                units = [{"num": n["num"], "title": n["name"], "topics": n["topics"]} for n in
                         sorted((n for n in self._nodes.values() if n["kind"] == "unit" and n["parent"] == sid),
                                key=lambda n: n["num"])]
            r.update({"place": self.place_label(r["node_id"]), "copies": copies, "versions": versions,
                      "related": related, "preview": preview, "units": units,
                      "exists": os.path.exists(r["path"])})
            r.update(views.item_extra(self, r))
            return r

    def open(self, item_id, reveal=False):
        r = self.con.execute("SELECT path FROM items WHERE id=?", (item_id,)).fetchone()
        if not r or not os.path.exists(r["path"]):
            return False
        path = os.path.normpath(r["path"])
        if sys.platform == "win32":
            if reveal:
                subprocess.Popen(["explorer", "/select,", path])
            else:
                os.startfile(path)  # noqa: S606 - user clicked Open on their own file
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path] if reveal else ["open", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path) if reveal else path])
        return True

    def stats(self):
        with self.lock:
            c = self.con
            q = lambda s: c.execute(s).fetchone()[0]  # noqa: E731
            return {
                "items": q("SELECT COUNT(*) FROM items"),
                "documents": q("SELECT COUNT(*) FROM items WHERE category='document'"),
                "bundles": q("SELECT COUNT(*) FROM items WHERE kind='bundle'"),
                "chunks": q("SELECT COUNT(*) FROM chunks"),
                "embedded": q("SELECT COUNT(*) FROM chunks WHERE vec IS NOT NULL"),
                "subjects": q("SELECT COUNT(*) FROM nodes WHERE kind='subject'"),
                "placed": q("SELECT COUNT(*) FROM items WHERE node_id IS NOT NULL"),
                "needs_ocr": q("SELECT COUNT(*) FROM items WHERE needs_ocr=1 AND dup_of IS NULL"),
                "duplicates": q("SELECT COUNT(*) FROM items WHERE dup_of IS NOT NULL"),
                "root": self.cfg["root"],
                "version": db.get_meta(c, "version", "0"),
                "ocr_pages": __import__("atlas.ocr", fromlist=["pending_pages"]).pending_pages(c, self.cfg),
                "ocr_done": q("SELECT COUNT(*) FROM items WHERE needs_ocr=2 AND dup_of IS NULL"),
                "llm": self.llm_status(fresh=True),
                "categorised": q("SELECT COUNT(*) FROM items WHERE kind_id IS NOT NULL"),
                "unknown": q("SELECT COUNT(*) FROM items WHERE kind_id='other.unknown' AND dup_of IS NULL"),
                "topics": q("SELECT COUNT(*) FROM nodes WHERE kind='topic'"),
                "describe_pending": len(__import__("atlas.describe", fromlist=["pending"]).pending(c)),
                "review_count": q("SELECT COUNT(DISTINCT item_id) FROM labels WHERE value='needs-review'")
                                + q("SELECT COUNT(*) FROM suggestions WHERE status='open'"),
            }
