"""'Tell Atlas': a spoken or typed request -> one proposed action.

Looking things up (search, ask, open, settings) runs at once. Anything that changes where files are shown or moves
them comes back as a proposal the person confirms; nothing is changed here.
"""
import os
import re

from . import headings, views
from .textutil import squash

ACTIONS = {
    "search": "find files", "ask": "answer a question about the files", "open": "open one file",
    "set_category": "put files in a category", "set_course": "put files in a course or unit",
    "add_topic": "add files to a topic (an existing one or a new one)", "make_rule": "make a lasting rule",
    "make_real": "turn a topic, course, unit or category into a real folder on disk",
    "undo_last_move": "undo the last real-folder change", "open_settings": "open settings", "unknown": "none of these",
}
QUESTION = re.compile(r"(?i)^(what|which|why|how|when|where|who|do|does|did|is|are|can|could|should|summari[sz]e|explain)\b")
CONFIRM = {"set_category", "set_course", "add_topic", "make_rule", "make_real", "undo_last_move"}
NEEDS_TARGET = {"set_category": "category", "set_course": "course", "add_topic": "topic", "make_real": None}


def _unknown(text, why="I couldn't tell what to do."):
    return {"action": "unknown", "query": text, "confirm": False, "summary": f"{why} Search for “{text}” instead?"}


def _files(eng, words, limit=12, allowed=None):
    """Files the person means: an exact file name first, otherwise the best search matches."""
    words = (words or "").strip()
    if not words:
        return []
    want = squash(words)
    for r in eng.con.execute("SELECT id, name FROM items WHERE dup_of IS NULL"):
        if allowed is not None and r["id"] not in allowed:
            continue
        if want in (squash(r["name"]), squash(os.path.splitext(r["name"])[0])):
            return [{"id": r["id"], "name": r["name"]}]
    hits = (eng.search(words, limit=limit) if allowed is None else
            eng.search(words, limit=limit, allowed=allowed)).get("results", [])
    return [{"id": h["id"], "name": h["name"]} for h in hits[:limit]]


def _container(con, kind, target):
    if kind == "category":
        return f"h:{target}"
    if kind == "course":
        return f"course:{target}"
    code = con.execute("SELECT code FROM nodes WHERE id=?", (target,)).fetchone()
    return f"topic:{(code and code[0]) or target}"


def interpret(eng, text, allowed=None):
    text = (text or "").strip()
    if not text:
        return _unknown(text, "I didn't catch anything.")
    targets = views._rule_targets(eng.con, allowed)
    lists = "\n".join(f"{k.title()}: {', '.join(sorted(v)) or '(none)'}" for k, v in targets.items())
    schema = {"type": "object", "additionalProperties": False, "required": ["action", "files", "target_name"],
              "properties": {"action": {"type": "string", "enum": list(ACTIONS)},
                             "files": {"type": "string"}, "target_name": {"type": "string"}}}
    system = ("You read one request to File Atlas, an app that organises a person's files, and pick one action:\n" +
              "\n".join(f"- {k}: {v}" for k, v in ACTIONS.items()) +
              "\n'files' = the words that describe which files (a file name, or what they are about); empty if none. "
              "'target_name' = where they go, copied exactly from the lists below, or for add_topic a new topic name. "
              "For make_real, target_name is the topic, course, unit or category to turn into a folder. "
              "A question about what the files say is 'ask'; looking for files is 'search'. If the request says always, "
              "every time, from now on or should be, it is 'make_rule'. Putting files somewhere once is set_category, "
              "set_course or add_topic: prefer an existing category, course or topic over a new topic.\n"
              "Examples: 'find the ONGC logo' -> search, files 'ONGC logo'. 'what is in DSP unit 2?' -> ask. "
              "'put payment screenshots in payment proofs' -> set_category, files 'payment screenshots', target "
              "'Cheques & payment proofs'. 'files named IMG should always be photos' -> make_rule. "
              "'move Coping.pdf to PTS unit 4' -> set_course, target 'PTS › Unit 4'.\n" + lists)
    try:
        got = eng.llm.chat_json([{"role": "system", "content": system}, {"role": "user", "content": text}],
                                schema, max_tokens=150)
    except Exception:
        got = None
    if not isinstance(got, dict) or got.get("action") not in ACTIONS or got["action"] == "unknown":
        return _unknown(text)
    act = got["action"]
    if act == "search" and QUESTION.match(text):
        act = "ask"
    if act in ("search", "ask"):
        q = text if act == "ask" else (got.get("files") or text)
        return {"action": act, "query": q, "confirm": False, "summary": ""}
    if act == "open_settings":
        return {"action": act, "confirm": False, "summary": ""}
    if act == "open":
        files = _files(eng, got.get("files") or text, limit=1, allowed=allowed)
        return {"action": "open", "files": files, "confirm": False, "summary": ""} if files else _unknown(text, "I couldn't find that file.")
    if act == "undo_last_move":
        b = eng.con.execute("SELECT id, label FROM disk_batches WHERE undone=0 ORDER BY id DESC LIMIT 1").fetchone()
        if not b:
            return _unknown(text, "There is no folder change to undo.")
        return {"action": act, "batch": b["id"], "confirm": True, "summary": f"Undo making “{b['label']}” a real folder."}
    if act == "make_rule":
        return {"action": act, "sentence": text, "confirm": True, "summary": "Make a rule from what you said."}
    kind = NEEDS_TARGET[act]
    name = (got.get("target_name") or "").strip()
    kinds = [kind] if kind else ["topic", "course", "category"]
    tid, tkind = None, kind
    for k in kinds:
        tid = views._lookup(targets[k], name)
        if tid is not None:
            tkind = k
            break
    if tid is None and act == "add_topic":       # 'payment proofs' is a category the person meant, not a new topic
        for k, a in (("category", "set_category"), ("course", "set_course")):
            tid = views._lookup(targets[k], name)
            if tid is not None:
                tkind, act = k, a
                break
    if tid is None and act != "add_topic":
        return _unknown(text, f"I couldn't find “{name}”." if name else "I couldn't tell where to put them.")
    if tid is None and not name:
        return _unknown(text, "What should the new topic be called?")
    shown = next((n for n, v in targets.get(tkind, {}).items() if v == tid), name)
    if tkind == "category":
        shown = headings.by_id(eng.con).get(tid, {}).get("name", shown)
    target = {"type": tkind, "id": tid, "name": shown}
    if act == "make_real":
        return {"action": act, "target": target, "container": _container(eng.con, tkind, tid), "confirm": True,
                "summary": f"Make “{shown}” a real folder (you'll see every file before anything moves)."}
    files = _files(eng, got.get("files"), allowed=allowed)
    if not files:
        return _unknown(text, "I couldn't find the files you meant.")
    n = len(files)
    where = {"category": "in", "course": "in", "topic": "in the topic"}[tkind]
    new = " (a new topic)" if tkind == "topic" and tid is None else ""
    return {"action": act, "files": files, "target": target, "confirm": True,
            "summary": f"Put {'this file' if n == 1 else f'these {n} files'} {where} “{shown}”{new}."}


def do(eng, action, item_ids, target):
    """Carry out a proposal the person confirmed: put these files in that category / course / topic."""
    from . import courses
    con = eng.con
    if action == "set_category":
        for i in item_ids:
            views.set_category(eng, int(i), target["id"])
    elif action == "set_course":
        key, _, num = str(target["id"]).partition("|")
        subj, _ = courses._places(con)
        if key not in subj:
            raise ValueError("That course no longer exists.")
        for i in item_ids:
            courses.set_course(con, int(i), subj[key], int(num) if num else None)
    elif action == "add_topic":
        want = target["id"] if target.get("id") is not None else target["name"]
        for i in item_ids:
            out = views.set_topics(eng, int(i), add=[want], remove=[])
            if target.get("id") is None and out.get("added"):
                want = out["added"][0]             # the new topic exists now: add the rest to the same one
    else:
        raise ValueError("unknown action")
    return {"ok": True, "count": len(item_ids)}
