"""Structure building.

1. Find anchor documents (CIF / syllabus / course pack) and turn each into Subject -> Units -> Topics.
2. Place every other file at the most specific subject/unit, with a confidence and a reason.
3. Group the remaining study documents into auto-named topic clusters.
4. Add 'similar content' edges for the network.
"""
import json
import os
import re
from collections import Counter, defaultdict

import numpy as np

from . import db, topics
from .indexer import rebuild_item_fts
from .llm import LLM, LLMError
from .textutil import STOP, UNIT_RE, name_tokens, squash, to_int, units_in, words

ANCHOR_NAME = re.compile(
    r"(?i)((?<![a-z])cif(?![a-z])|syllab|course[\s_-]*(information|outline|handout|plan|file|pack)"
    r"|curricul|scheme[\s_-]*of[\s_-]*(study|instruction|teaching|examination))")
COURSE_KW = ["course", "credit", "outcome", "syllabus", "l-t-p", "evaluation", "text book", "textbook",
             "reference", "lecture", "assessment", "objective", "prerequisite"]
ALIAS_STOP = {"cif", "cce", "cse", "ece", "eee", "pdf", "doc", "docx", "new", "final", "latest", "shared",
              "btech", "unit", "units", "lab", "labs", "notes", "ucc", "the", "and", "sem", "course"}

SCHEMA = {
    "type": "object",
    "properties": {
        "subject_name": {"type": "string"},
        "subject_code": {"type": "string"},
        "short_names": {"type": "array", "items": {"type": "string"}},
        "units": {"type": "array", "items": {
            "type": "object",
            "properties": {"number": {"type": "integer"}, "title": {"type": "string"},
                           "topics": {"type": "array", "items": {"type": "string"}}},
            "required": ["number", "title", "topics"], "additionalProperties": False}},
    },
    "required": ["subject_name", "subject_code", "short_names", "units"],
    "additionalProperties": False,
}


def item_text(con, item_id, limit=20000):
    out, n = [], 0
    for r in con.execute("SELECT text FROM chunks WHERE item_id=? AND seq>0 ORDER BY seq", (item_id,)):
        out.append(r[0])
        n += len(r[0])
        if n >= limit:
            break
    return "\n".join(out)[:limit]


# ---------------------------------------------------------------- anchors
def find_anchors(con):
    found = []
    rows = con.execute("""SELECT id, name, pages FROM items WHERE kind='file' AND category='document'
                          AND dup_of IS NULL AND text_chars > 300""").fetchall()
    for r in rows:
        name_hit = bool(ANCHOR_NAME.search(r["name"]))
        if not name_hit and (r["pages"] or 0) > 25:
            continue
        t = item_text(con, r["id"], 25000).lower()
        n_units = len(units_in(t))
        kw = sum(k in t for k in COURSE_KW)
        if name_hit and (n_units >= 2 and kw >= 2 or kw >= 4):
            found.append(r)
        elif (not name_hit and n_units >= 3 and kw >= 5 and (r["pages"] or 0) <= 25
              and any(k in t for k in ("course information", "course outcome", "course objective"))):
            found.append(r)
    return found


def _syllabus_window(text, width=7000):
    """Pick the part of the document that mentions the most distinct units."""
    ms = list(UNIT_RE.finditer(text))
    best, best_n = 0, -1
    for m in ms:
        p = max(0, m.start() - 200)
        n = len({to_int(x.group(1)) for x in ms if p <= x.start() < p + width})
        if n > best_n:
            best, best_n = p, n
    return text[best:best + width]


def _regex_units(text):
    units = {}
    for m in UNIT_RE.finditer(text):
        n = to_int(m.group(1))
        if not n or n in units or n > 12:
            continue
        rest = text[m.end():m.end() + 120].split("\n")[0].strip(" :-.–")
        units[n] = {"number": n, "title": rest[:80] or f"Unit {n}", "topics": []}
    return [units[k] for k in sorted(units)]


TITLE_RE = re.compile(r"(?i)(?:course|subject)\s*(?:title|name)\s*[:|\-]?\s*\|?\s*([A-Za-z][^|\n]{3,80})")
CODE_RE = re.compile(r"(?i)(?:course|subject)\s*code\s*[:|\-]?\s*\|?\s*([A-Z]{2,4}\s?-?\d{3,4})")


SECTION_LINE = re.compile(r"(?m)^\s*(\d{1,2})\.(\d{1,2})\s+([A-Za-z][^\n]{3,100})")


def extract_course(llm, con, item, can_chat):
    text = item_text(con, item["id"], 60000)
    head = text[:1800]
    tm, cm = TITLE_RE.search(text), CODE_RE.search(text)
    found_title = tm.group(1).strip(" :|-") if tm else ""
    found_code = cm.group(1).replace(" ", "").replace("-", "") if cm else ""
    if found_title:
        head = f"Course title (from table): {found_title}\nCourse code: {found_code or 'unknown'}\n" + head
    window = _syllabus_window(text)
    info = None
    if can_chat:
        msgs = [
            {"role": "system", "content": "You extract the structure of a university course from its course "
                                          "information file / syllabus. Reply with JSON only."},
            {"role": "user", "content": (
                f"File name: {item['name']}\n\n--- Beginning of document ---\n{head}\n\n"
                f"--- Syllabus section ---\n{window}\n\n"
                "Return JSON with: subject_name (full course title), subject_code (like CC311, empty if none), "
                "short_names (abbreviations students would put in file names, e.g. WCOM, DSP, CEC; include the "
                "code), units (every syllabus unit/module in order, each with number, a short title, and up to "
                "12 short topic phrases taken from the text). Do not invent units that are not in the text. "
                "If the document lists course topics but does not number units, group those topics into 3-6 "
                "logical units in the order given.")},
        ]
        try:
            info = llm.chat_json(msgs, SCHEMA, max_tokens=1800)
        except LLMError:
            info = None
    if not info or not info.get("units"):
        info = {"subject_name": re.sub(r"(?i)\bcif\b|[_\-]+|\(\d+\)|\.\w+$", " ", item["name"]).strip(),
                "subject_code": "", "short_names": [], "units": _regex_units(window)}
    units, seen = [], set()
    for u in info.get("units", []):
        n = to_int(u.get("number"))
        title = str(u.get("title", "")).strip()
        m = re.match(r"(?i)\s*(?:unit|module)[\s\-.:–—]*([ivx]+|\d{1,2})\b[\s\-.:–—]*\(?(.*?)\)?\s*$", title)
        if m:
            n = to_int(m.group(1)) or n
            u["title"] = m.group(2).strip() or title
        if not n or n in seen or n > 15:
            continue
        if re.search(r"(?i)^(course (outcomes?|objectives?|context|overview)|assessment|evaluation|text ?books?|"
                     r"references?|grading|introduction to the course)\b", str(u.get("title", "")).strip()):
            continue
        seen.add(n)
        units.append({"number": n, "title": str(u.get("title", "")).strip()[:120] or f"Unit {n}",
                      "topics": [str(t).strip()[:80] for t in u.get("topics", []) if str(t).strip()][:12]})
    # Numbered sections straight from the CIF text ("4.2 Communication Protocols (MQTT, CoAP)").
    # When present they replace the AI's topic list, so section numbers stay exact.
    sections = {}
    found = list(SECTION_LINE.finditer(text))
    for i, m in enumerate(found):
        a, b = int(m.group(1)), int(m.group(2))
        if (a, b) in sections:
            continue
        # a section's text runs until the next section / unit heading (CIF lines wrap)
        end = found[i + 1].start() if i + 1 < len(found) else m.end() + 300
        body = text[m.start(3):end]
        body = re.split(r"(?i)\n\s*(?:unit|module)\b|\n\s*\d+\s*\n\s*CO\d|\btext\s*books?\b|\breference\s*books?\b|"
                        r"\breferences?\s*:|\bcourse\s*outcomes?\b|\blab(?:oratory)?\s*experiments?\b|"
                        r"\bassessment\b|\bevaluation\s*(?:scheme|criteria)\b|\badditional\s*resources\b", body)[0]
        body = re.sub(r"\s*\n\s*\d{1,2}\s*(?=\n|$)", " ", body)            # stray lecture-hour numbers
        sections[(a, b)] = re.sub(r"\s+", " ", body).strip()[:220]
    for u in units:
        secs = sorted((b, t) for (a, b), t in sections.items() if a == u["number"])
        if len(secs) >= 2:
            u["topics"] = [f"{u['number']}.{b} {t}" for b, t in secs]
    info["units"] = sorted(units, key=lambda u: u["number"])
    info["subject_name"] = str(info.get("subject_name") or item["name"]).strip()[:120]
    info["subject_code"] = re.sub(r"[^A-Za-z0-9]", "", str(info.get("subject_code") or ""))[:20]
    looks_like_filename = "cif" in info["subject_name"].lower() or squash(info["subject_name"]) in squash(item["name"])
    if found_title and looks_like_filename:
        info["subject_name"] = found_title
    if found_code and not re.search(r"\d", info["subject_code"]):
        info["subject_code"] = found_code
    return info


def make_aliases(info, anchor_names):
    al = set()
    for s in list(info.get("short_names", [])) + [info.get("subject_code", "")]:
        for part in re.split(r"[/,;]| or ", str(s)):
            part = re.sub(r"[^A-Za-z0-9]", "", part)
            if part and " " not in part and 3 <= len(part) <= 10 and part.lower() not in ALIAS_STOP:
                al.add(part)
    acr = "".join(w[0] for w in words(info["subject_name"]) if w not in STOP and not w.isdigit())
    if 3 <= len(acr) <= 6:
        al.add(acr.upper())
    for an in anchor_names:
        for tok in re.findall(r"(?<![A-Za-z])([A-Z]{3,6}\d{0,3})(?![a-z])", an):
            if tok.lower() not in ALIAS_STOP:
                al.add(tok)
    return sorted(al, key=str.lower)


# ---------------------------------------------------------------- matching helpers
def name_match(subject, toks, sq, wtext):
    for a in subject["aliases"]:
        al = a.lower()
        if al in toks or (len(al) >= 4 and squash(al) in sq):
            return True, f"name contains '{a}'"
    content = [w for w in words(subject["name"]) if len(w) > 3 and w not in STOP]
    if len(content) >= 2:
        present = [w for w in content if f" {w} " in wtext]
        if len(present) >= max(2, len(content) - 1):
            return True, f"name mentions '{' '.join(present)}'"
    return False, ""


SECTION_NAME = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})(?:\.\d+)?(?:\s*(?:-|–|to|&|,|_)\s*(\d{1,2})\.(\d{1,2}))?(?![\d])")
SECTION_STOP = STOP | {"notes", "note", "unit", "lecture", "lect", "slides", "part", "pdf", "ppt", "pptx",
                       "docx", "final", "new", "and", "intro"}


def section_in_name(name):
    """'4.2 MQTT-CoAP.pdf' -> (4, [2]); '4.1-4.3 Advanced Edge.pdf' -> (4, [1, 2, 3])."""
    m = SECTION_NAME.match(name)
    if not m:
        return None
    a, b = int(m.group(1)), int(m.group(2))
    if m.group(3) and int(m.group(3)) == a and int(m.group(4)) >= b:
        return a, list(range(b, int(m.group(4)) + 1))
    return a, [b]


def _content_words(s):
    return {w for w in words(re.sub(r"[\d.]+", " ", s)) if len(w) > 2 and w not in SECTION_STOP}


def match_section(sec, name, subjects):
    """Find a course whose CIF section with this number shares words with the file name."""
    a, bs = sec
    nm = _content_words(name.rsplit(".", 1)[0])
    if not nm:
        return None
    for si, s in enumerate(subjects):
        for u in s["units"]:
            if u["num"] != a:
                continue
            for t in u.get("topics", []):
                m = re.match(r"(\d+)\.(\d+)\s+(.*)", t)
                if m and int(m.group(1)) == a and int(m.group(2)) in bs:
                    common = nm & _content_words(m.group(3))
                    if common:
                        return si, u, (f"file name '{name}' matches section {a}.{m.group(2)} "
                                       f"'{m.group(3)}' of the course file")
    return None


LEADING_ROMAN = re.compile(r"^\s*([IVX]{1,4})\s*[-–.:)]\s+")
GENERIC_TITLE_WORDS = {"introduction", "intro", "basics", "fundamentals", "overview", "notes", "part", "unit",
                       "chapter", "lecture", "and", "the", "of", "to", "in", "for", "with", "on", "a", "an", "pdf"}


WHOLE_COURSE = re.compile(r"(?i)(complete|all[\s_-]*(units|notes|chapters)|combined|merged|full[\s_-]*notes|"
                          r"entire|course[\s_-]*pack|question[\s_-]*bank|syllabus)")


def _title_tokens(s):
    return [t for t in name_tokens(re.sub(r"[\d.]+", " ", s)) if len(t) >= 2]


def match_section_title(name, subjects):
    """'Introduction to EdgeAI and TinyML.pdf' -> CIF section 3.5 'Introduction to Edge AI and TinyML'."""
    if WHOLE_COURSE.search(name):
        return None   # 'Complete notes' / 'all units' files belong to the course, not one topic
    nm = set(_title_tokens(name.rsplit(".", 1)[0]))
    nm_specific = nm - GENERIC_TITLE_WORDS - {"btech", "copy", "final", "new", "updated", "merged", "ppt", "pptx"}
    best, best_score = None, 0.0
    for si, s in enumerate(subjects):
        for u in s["units"]:
            for t in u.get("topics", []):
                title = re.sub(r"^\d+\.\d+\s+", "", t)
                tt = set(_title_tokens(title))
                specific = tt - GENERIC_TITLE_WORDS
                common = nm & specific
                if len(specific) < 2 or len(common) < 2 or not nm_specific:
                    continue
                # both the topic title and the file name must be mostly covered by the shared words
                score = (len(common) / len(specific) + len(common) / len(nm_specific)) / 2
                if score >= 0.6 and score > best_score:
                    best, best_score = (si, u, f"file name matches CIF topic '{t}' (Unit {u['num']})"), score
    return best


INTRO_UNIT = re.compile(r"(?i)\s*(introduction|overview|fundamentals of)")
NAME_NOISE = {"btech", "copy", "final", "new", "updated", "merged", "ppt", "pptx", "pdf", "docx", "notes", "note",
              "lecture", "slides", "class", "version", "draft", "rev", "and", "problem", "problems", "sol", "solution",
              "solutions", "numerical", "numericals", "practice", "tutorial", "exercise", "exercises", "worksheet",
              "handout", "summary", "revision", "important", "question", "questions", "answer", "answers", "part"}
PHRASE_SPLIT = re.compile(r"\s*(?:[,;:()|/]|\s[-–]\s*|[-–]\s|&|\band\b|\bvs\.?(?=\s))\s*", re.I)
COMPOUND = re.compile(r"\b[A-Za-z]-[A-Za-z]{3,}\b")                # Z-transform, e-learning, X-ray
ACRONYM = re.compile(r"^[A-Z][A-Z0-9]{1,7}$|^[a-z]{1,2}[A-Z]{2,}$")   # 'MIMO', 'FFT', 'mmWave'-style mixed


def _abbrevs(raw_words):
    """Abbreviations a run of CIF words can be written as: 'Z-transform' -> zt, 'massive MIMO' -> mmimo,
    'Fast Fourier Transform' -> fft. Only windows of 2-5 consecutive content words."""
    ws = [w for w in raw_words if w.lower() not in STOP and not w.isdigit()]
    out = set()
    for n in range(2, 6):
        for i in range(len(ws) - n + 1):
            win = ws[i:i + n]
            ini = "".join(w[0] for w in win).lower()
            # two letters are too ambiguous ('LT': Laplace or Linear Transformation?) unless one word is a
            # single letter itself, as in 'Z-transform' -> zt
            if n > 2 or any(len(w) == 1 for w in win):
                out.add(ini)
            if ACRONYM.match(win[-1]):                      # initials + a trailing acronym: massive MIMO -> mmimo
                out.add(("".join(w[0] for w in win[:-1]) + win[-1]).lower())
    return out


def topic_phrases(s):
    """Per course, every way its CIF names a topic: whole topics, the comma/colon-separated pieces of long
    section lines, bracketed and capitalised acronyms, and the abbreviations of multi-word pieces.
    Returns [(unit, frozenset(word stems), set(abbreviations), source text)]. Cached on the subject."""
    if "topic_phrases" in s:
        return s["topic_phrases"]
    units = s["units"]
    raw = []
    for u in units:
        texts = [u["title"]] + [re.sub(r"^\d+\.\d+\s+", "", t) for t in u.get("topics", [])]
        for text in texts:
            text = re.sub(r"\|\s*\d+\s*\|?|\bCO\d+\b", " ", text)           # table junk from CIF exports
            # a long CIF line is a list of topics: use its pieces, so abbreviations never span two topics and
            # the line isn't counted twice
            pieces = [p for p in PHRASE_SPLIT.split(text) if p and p.strip()] or [text]
            for piece in pieces:
                rw = re.findall(r"[A-Za-z][A-Za-z0-9]*", piece)
                if not rw:
                    continue
                stems = frozenset(_stem(t) for t in _title_tokens(piece)) - GENERIC_TITLE_WORDS - NAME_NOISE
                abbr = _abbrevs([p for w in rw for p in re.split(r"(?<=[a-z])(?=[A-Z][a-z])", w)])
                abbr |= {w.lower() for w in rw if ACRONYM.match(w) or sum(c.isupper() for c in w) >= 2}
                abbr |= {squash(m) for m in COMPOUND.findall(piece)}        # 'Z-transform' -> ztransform
                raw.append((u, stems, abbr, piece.strip()))
    # words that appear in most units of this course ('software', 'cloud') say nothing about which unit
    df = Counter(t for _, t in {(u["num"], t) for u, st, _, _ in raw for t in st})
    common = {t for t, c in df.items() if len(units) >= 3 and c >= max(3, 0.75 * len(units))}
    own = {_stem(a.lower()) for a in s["aliases"]}
    out = []
    for u, st, ab, src in raw:
        st = frozenset(st - common - own)
        ab = {a for a in ab if a not in own and len(a) >= 2}
        if st and not st <= KW_GENERIC or ab:
            out.append((u, st, ab, src))
    s["topic_phrases"] = out
    return out


def topic_unit_from_name(s, name):
    """Which unit a file name is a topic of, using the unit titles and CIF topic lists:
    'Emotions.pdf' -> PTS 'Emotion'; 'mMIMO.pdf' -> WCOM 'massive MIMO'; 'ZT-problems.pdf' -> DSP 'Z-transform';
    'DTFT-sol.pdf' -> DSP 'DTFT'. A topic matches when all its words are in the name, or when the name writes
    one of its abbreviations in capitals. The matched topics must make up at least half of the name, and the
    winning unit must clearly beat every other unit."""
    stem = name.rsplit(".", 1)[0]
    if WHOLE_COURSE.search(name):
        return None
    own = {_stem(a.lower()) for a in s["aliases"]}
    title = {_stem(t) for t in _title_tokens(s.get("name", ""))} - GENERIC_TITLE_WORDS
    if title and title <= {_stem(t) for t in _title_tokens(stem)}:
        return None   # 'CC312_CIF_Digital Signal Processing.pdf' is about the whole course
    # the name as a list of words, each with the forms it can match: its word stems ('tiny', 'ml'), and for
    # capitalised / mixed-case words and 'Z-transform' compounds the whole word ('tinyml', 'ztransform')
    words_ = []
    for w in COMPOUND.findall(stem) + re.findall(r"[A-Za-z0-9]+", COMPOUND.sub(" ", stem)):
        pieces = {_stem(t) for t in _title_tokens(w)} - NAME_NOISE - GENERIC_TITLE_WORDS - own
        alts = set()
        if "-" in w:
            alts.add(squash(w))
        elif sum(c.isupper() for c in w) >= 2 and w.lower() not in NAME_NOISE and w.lower() not in own:
            alts.add(w.lower())
        if pieces or alts:
            words_.append((pieces, alts))
    if not words_:
        return None
    nm = set().union(*(p for p, _ in words_))
    caps = set().union(*(a for _, a in words_))
    score, covered, why = defaultdict(float), defaultdict(set), defaultdict(list)
    for u, st, ab, src in topic_phrases(s):
        hit = set()
        core = st - KW_GENERIC          # 'Docker Concepts', 'Design by the Bilinear Transformation'
        if core and core <= nm:
            hit = set(st & nm)
        got = ab & caps
        if got:
            hit |= got
        weight = len(hit)
        name_core = nm - KW_GENERIC
        if not hit and name_core and name_core <= st:
            # the whole name is part of a longer topic ('Fading' in 'Narrowband Fading'): half weight, so the
            # unit that keeps coming back to it wins ('Fading' -> WCOM Unit 2, not the one 'Fading' in Unit 5)
            hit, weight = set(name_core), len(name_core) / 2
        if not hit:
            continue
        score[u["num"]] += weight
        covered[u["num"]] |= hit
        if src not in why[u["num"]]:
            why[u["num"]].append(src)
    if not score:
        return None
    intro = {u["num"] for u in s["units"] if INTRO_UNIT.match(u["title"])}
    ranked = sorted(score.items(), key=lambda kv: (-len(covered[kv[0]]), -kv[1]))
    best, sc = ranked[0]
    def coverage(n):
        return sum(1 for p, a in words_ if (p | a) & covered[n]) / len(words_)

    if coverage(best) < 0.5:
        return None
    others = ranked[1:]
    if others:
        nxt, sc2 = others[0]
        # a tie, or another unit covering as much of the name with comparable weight -> ambiguous
        if not (len(covered[best]) > len(covered[nxt]) or sc >= 2 * sc2):
            # a tie between an 'Introduction' unit and one other unit: the topic is taught in the other one
            rivals = [n for n, v in ranked if len(covered[n]) == len(covered[best]) and v * 2 > sc]
            real = [n for n in rivals if n not in intro]
            if len(real) != 1 or not intro & set(rivals):
                return None
            best, sc = real[0], score[real[0]]
            others = [(n, v) for n, v in ranked if n != best]
    if best in intro:
        # an 'Introduction' unit previews later units' topics: it keeps a topic only if it covers it at least
        # twice as much as any other unit ('Z-transform' x3 in DSP Unit 1; 'PLC' goes to PAR Unit 2)
        rest = [v for n, v in others if n not in intro]
        if rest and sc < 2 * max(rest):
            return None
    unit = next(u for u in s["units"] if u["num"] == best)
    return unit, [w[:60] for w in why[best]]


def place_by_folder(con, subjects, progress):
    """Files the rules could not place, sitting in a folder whose other files all belong to one course,
    go to that course (and to Unit N if the folder is called 'Unit N')."""
    by_subject_node = {}
    for s in subjects:
        by_subject_node[s["id"]] = s
        for u in s["units"]:
            by_subject_node[u["id"]] = s
    rows = con.execute("""SELECT id, rel, node_id, category, place_conf, place_reason FROM items
                          WHERE dup_of IS NULL AND kind='file' AND instr(rel, '\\') > 0""").fetchall()
    folders = defaultdict(list)
    for r in rows:
        folders[os.path.dirname(r["rel"])].append(r)
    moved = 0
    for folder, rs in folders.items():
        sure = [r for r in rs if r["node_id"] in by_subject_node and r["place_conf"] in ("high", "medium")]
        placed = {by_subject_node[r["node_id"]]["id"] for r in sure}
        docs = [r for r in rs if r["category"] == "document"]
        # only trust the folder when at least 2 files, and half its documents, confidently belong to one course
        if len(placed) != 1 or len(sure) < 2 or len(sure) * 2 < len(docs):
            continue
        s = by_subject_node[next(iter(placed))]
        units = [u for u in units_in(os.path.basename(folder)) if u in {x["num"] for x in s["units"]}]
        target = next((u["id"] for u in s["units"] if units and u["num"] == units[0]), s["id"])
        for r in rs:
            auto = (r["place_reason"] or "").startswith("grouped by similar")
            if r["category"] == "document" and (r["node_id"] is None or auto):
                con.execute("UPDATE items SET node_id=?, place_conf='medium', place_reason=? WHERE id=?",
                            (target, f"in folder '{folder}' with other {s['name']} files", r["id"]))
                moved += 1
    con.commit()
    if moved:
        progress(f"Placed {moved} more files using their folder")


def text_match(subject, head):
    # One passing mention ("skills: software engineering") is not evidence; course material repeats it.
    if subject["name"] and head.count(subject["name"].lower()) >= 2:
        return f"text mentions '{subject['name']}' repeatedly"
    if subject["code"] and len(subject["code"]) >= 4 and subject["code"].lower() in head:
        return f"text mentions code {subject['code']}"
    return ""


# ---------------------------------------------------------------- main
def build(cfg, con, progress=print):
    llm = LLM(cfg, con)
    st = llm.status()
    if not st["chat"]:
        progress(f"Chat model '{cfg['chat_model']}' not available - using rule-based structure only.")
    con.execute("DELETE FROM nodes WHERE kind<>'topic'")      # topics (and the owner's choices) survive rebuilds
    con.execute("UPDATE nodes SET parent=NULL WHERE kind='topic'")
    con.execute("DELETE FROM edges WHERE kind IN ('similar')")
    con.execute("UPDATE items SET node_id=NULL, place_conf=NULL, place_reason=NULL, is_anchor=0")
    con.commit()

    # 1. anchors -> subjects
    anchors = find_anchors(con)
    progress(f"Found {len(anchors)} course/syllabus anchor files")
    subjects = {}
    for a in anchors:
        progress(f"Reading structure of: {a['name']}")
        info = extract_course(llm, con, a, st["chat"])
        if len(info["units"]) < 2:
            progress(f"  skipped (no unit list found)")
            continue
        key = squash(info["subject_code"]) or squash(info["subject_name"])
        prev = subjects.get(key)
        if prev:
            prev["anchors"].append(a)
            if len(info["units"]) > len(prev["info"]["units"]):
                prev["info"] = info
        else:
            subjects[key] = {"info": info, "anchors": [a]}
        progress(f"  -> {info['subject_name']} {info['subject_code']}: {len(info['units'])} units")

    can_embed = st["embed"]
    subj_list = []
    for s in subjects.values():
        info = s["info"]
        aliases = make_aliases(info, [x["name"] for x in s["anchors"]])
        desc = f"{info['subject_name']} ({info['subject_code']}). " + " ".join(
            f"Unit {u['number']}: {u['title']}. {', '.join(u['topics'])}." for u in info["units"])
        sid = con.execute(
            "INSERT INTO nodes(kind, parent, name, code, aliases, topics, anchor_items) VALUES('subject',NULL,?,?,?,?,?)",
            (info["subject_name"], info["subject_code"], json.dumps(aliases), "[]",
             json.dumps([x["id"] for x in s["anchors"]]))).lastrowid
        units = []
        for u in info["units"]:
            uid = con.execute(
                "INSERT INTO nodes(kind, parent, name, num, topics) VALUES('unit',?,?,?,?)",
                (sid, u["title"], u["number"], json.dumps(u["topics"]))).lastrowid
            units.append({"id": uid, "num": u["number"], "title": u["title"], "topics": u["topics"],
                          "text": f"{info['subject_name']} - Unit {u['number']}: {u['title']}. "
                                  f"Topics: {', '.join(u['topics'])}"})
        subj_list.append({"id": sid, "name": info["subject_name"], "code": info["subject_code"],
                          "aliases": aliases, "units": units, "desc": desc,
                          "anchor_ids": [x["id"] for x in s["anchors"]]})
        progress(f"Subject: {info['subject_name']}  aliases={aliases}")
    con.commit()

    if can_embed and subj_list:
        texts = [s["desc"] for s in subj_list] + [u["text"] for s in subj_list for u in s["units"]]
        try:
            vecs = llm.embed(texts)
            k = len(subj_list)
            for s, v in zip(subj_list, vecs[:k]):
                s["vec"] = np.asarray(v, dtype=np.float32) / (np.linalg.norm(v) or 1)
                con.execute("UPDATE nodes SET vec=? WHERE id=?", (db.to_blob(v), s["id"]))
            i = k
            for s in subj_list:
                for u in s["units"]:
                    v = vecs[i]
                    i += 1
                    u["vec"] = np.asarray(v, dtype=np.float32) / (np.linalg.norm(v) or 1)
                    con.execute("UPDATE nodes SET vec=? WHERE id=?", (db.to_blob(v), u["id"]))
        except LLMError as e:
            progress(f"Could not embed subjects: {e}")
            can_embed = False

    # 2. placement
    mark_personal(con, progress, {a for s in subj_list for a in s["anchor_ids"]})
    placed = place_items(cfg, con, subj_list, can_embed, progress)
    folder_veto(con, progress)
    # 3. clusters for the rest
    clusters = cluster_rest(cfg, con, llm, st["chat"], progress)
    attach_clusters(cfg, con, subj_list, progress)
    place_by_folder(con, subj_list, progress)
    from .courses import apply_course_pins
    apply_course_pins(con)                       # the owner's own course / unit choices win over every rule
    n_sugg = topics.suggest_root_clusters(con)   # groups outside courses become suggestions, not topics
    if n_sugg:
        progress(f"Turned {n_sugg} content groups outside courses into topic suggestions")
    # 4. similarity edges
    n_edges = similarity_edges(cfg, con)
    rebuild_item_fts(con)
    db.bump_version(con)
    progress(f"Structure ready: {len(subj_list)} subjects, {placed} files placed, "
             f"{clusters} auto topics, {n_edges} similarity links")


PERSONAL_NAME = [
    ("Resumes & CVs", re.compile(r"(?i)(resume|r[ée]sum[ée]|(?<![a-z])cv(?![a-z])|curriculum[\s_-]*vitae|^res__copy)")),
    ("Cover letters", re.compile(r"(?i)cover[\s_-]*letter")),
    ("Certificates & ID documents", re.compile(r"(?i)(certificate|aadhaa?r|pan[\s_-]*card|passport|marksheet|"
                                               r"grade[\s_-]*card|offer[\s_-]*letter)")),
    ("Receipts & tickets", re.compile(r"(?i)(receipt|invoice|ticket|boarding|booking|bank[\s_-]*statement)")),
    ("Work & HR documents", re.compile(r"(?i)(performance[\s_-]*appraisal|(?<![a-z])kra(?![a-z])|(?<![a-z])kpi(?![a-z])"
                                       r"|payslip|salary[\s_-]*slip|joining[\s_-]*letter|appointment[\s_-]*letter)")),
]
RESUME_HEADINGS = ["education", "experience", "skills", "projects", "certifications", "achievements",
                   "internship", "linkedin", "github.com", "objective", "summary", "extracurricular",
                   "positions of responsibility", "technical skills", "coursework"]
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def personal_kind(name, head, pages):
    for label, rx in PERSONAL_NAME:
        if rx.search(name):
            return label
    if pages and pages > 4:
        return None
    if sum(h in head for h in RESUME_HEADINGS) >= 4 and EMAIL.search(head):
        return "Resumes & CVs"
    if (("dear hiring" in head or "dear recruit" in head or "dear sir" in head) and "sincerely" in head
            and any(w in head for w in ("position", "role at", "apply", "application for", "opportunity to join",
                                        "internship at", "resume"))
            and (pages or 1) <= 2):
        return "Cover letters"
    return None


def mark_personal(con, progress, skip=()):
    """Resumes, cover letters, certificates... are personal documents, never course material."""
    rows = con.execute("""SELECT id, name, pages FROM items WHERE kind='file' AND dup_of IS NULL
                          AND is_anchor=0 AND category IN ('document','code')""").fetchall()
    groups = {}
    for r in rows:
        if r["id"] in skip:
            continue
        head = item_text(con, r["id"], 2500).lower()
        label = personal_kind(r["name"], head, r["pages"])
        if not label:
            continue
        if label not in groups:
            groups[label] = con.execute("INSERT INTO nodes(kind, parent, name) VALUES('personal', NULL, ?)",
                                        (label,)).lastrowid
        con.execute("UPDATE items SET node_id=?, place_conf='high', place_reason=? WHERE id=?",
                    (groups[label], f"personal document ({label.lower()}), kept out of course material", r["id"]))
    # copies follow their original
    con.commit()
    progress(f"Personal documents: " + ", ".join(f"{k}" for k in groups) if groups else "No personal documents found")


def place_items(cfg, con, subjects, can_embed, progress):
    for s in subjects:
        for aid in s["anchor_ids"]:
            con.execute("UPDATE items SET is_anchor=1, node_id=?, place_conf='high', place_reason=? WHERE id=?",
                        (s["id"], "Course file (CIF / syllabus) that defines this subject's units", aid))
    if not subjects:
        con.commit()
        return 0
    thr, uthr = cfg["subject_similarity_threshold"], cfg["unit_similarity_threshold"]
    margin = cfg.get("subject_similarity_margin", 0.04)
    build_keyword_index(subjects)
    S = np.stack([s["vec"] for s in subjects]) if can_embed and all("vec" in s for s in subjects) else None
    rows = con.execute("""SELECT id, name, rel, category, kind, vec, is_anchor, pages FROM items
                          WHERE dup_of IS NULL AND is_anchor=0 AND node_id IS NULL""").fetchall()
    placed = 0
    for r in rows:
        parent = os.path.dirname(r["rel"])
        nm = r["name"] + " " + parent
        toks, sq = set(name_tokens(nm)), squash(nm)
        wtext = " " + " ".join(words(nm)) + " "
        hits = [name_match(s, toks, sq, wtext) for s in subjects]
        is_doc = r["category"] == "document"
        head = item_text(con, r["id"], 3000).lower() if is_doc else ""
        thits = [text_match(s, head) if head else "" for s in subjects]
        v = db.from_blob(r["vec"]) if r["vec"] is not None else None
        sims = S @ v if (S is not None and v is not None) else np.zeros(len(subjects))
        if S is not None and v is not None:
            # 3-letter abbreviations collide ('PAR' in an HR file): they only count if the content agrees
            top = float(sims.max())
            best_i = int(np.argmax(sims))
            hits = [(False, "") if h[0] and _short_alias_hit(h[1]) and sims[best_i] - sims[i] > 0.05 else h
                    for i, h in enumerate(hits)]
        long_doc = (r["pages"] or 0) > 60
        score = sims + 0.4 * np.array([h[0] for h in hits]) + 0.15 * np.array([bool(t) for t in thits])
        order = np.argsort(-score)
        b = int(order[0])
        second = float(sims[order[1]]) if len(order) > 1 else 0.0
        n_name_hits = sum(h[0] for h in hits)
        conf, reason = None, ""
        sec = section_in_name(r["name"])
        sec_hit = match_section(sec, r["name"], subjects) if sec else None
        title_hit = None if sec_hit else match_section_title(r["name"], subjects)
        if sec_hit and not (hits[b][0] and sec_hit[0] != b):
            b = sec_hit[0]
            conf, reason = "high", sec_hit[2]
        elif title_hit and not (hits[b][0] and title_hit[0] != b):
            b = title_hit[0]
            conf, reason = "high", title_hit[2]
        elif hits[b][0] and n_name_hits == 1:
            conf, reason = "high", hits[b][1]
        elif hits[b][0]:
            conf, reason = "medium", hits[b][1] + f"; best content match among {n_name_hits} name matches"
        elif thits[b] and (v is None or S is None or int(np.argmax(sims)) == b):
            conf, reason = "medium", thits[b]
        elif kw_subject(r["name"], subjects, sims, thr, S is not None and v is not None):
            b, word = kw_subject(r["name"], subjects, sims, thr, S is not None and v is not None)
            conf, reason = "medium", f"name word '{word}' is a {subjects[b]['name']} topic in its CIF"
        elif is_doc and v is not None and sims[b] >= thr and sims[b] - second >= margin:
            conf, reason = "low", f"content most similar to this subject ({sims[b]:.2f})"
        if not conf:
            continue
        s = subjects[b]
        node = s["id"]
        unit_by_num = {u["num"]: u for u in s["units"]}
        name_units = [u for u in units_in(r["name"]) if u in unit_by_num]
        if not name_units:   # 'III - Edge Computing Fundamentals.pdf' -> Unit 3
            m = LEADING_ROMAN.match(r["name"])
            if m and to_int(m.group(1)) in unit_by_num:
                name_units = [to_int(m.group(1))]
        folder_units = [u for u in units_in(parent) if u in unit_by_num]
        head_units = [u for u in units_in(head[:1500]) if u in unit_by_num] if head else []
        if WHOLE_COURSE.search(r["name"]) and len(name_units) != 1:
            reason += "; covers the whole course"
        elif title_hit and title_hit[0] == b and not name_units:
            node = title_hit[1]["id"]
        elif len(folder_units) == 1 and not (sec and sec[0] != folder_units[0]):
            node = unit_by_num[folder_units[0]]["id"]
            reason += f"; inside folder '{parent}'"
        elif sec and sec[0] in unit_by_num and not name_units:
            node = unit_by_num[sec[0]]["id"]
            if not (sec_hit and sec_hit[0] == b):
                reason += f"; file name starts with section {sec[0]}.{sec[1][0]}"
        elif len(name_units) == 1:
            node = unit_by_num[name_units[0]]["id"]
            reason += f"; file name says Unit {name_units[0]}"
        elif len(name_units) > 1:
            reason += "; covers units " + ", ".join(map(str, name_units))
        elif (tu := topic_unit_from_name(s, r["name"])):
            node = tu[0]["id"]
            reason += f"; file name is Unit {tu[0]['num']} topic " + ", ".join(f"'{t}'" for t in tu[1][:3])
        elif len(head_units) == 1:
            node = unit_by_num[head_units[0]]["id"]
            reason += f"; first page says Unit {head_units[0]}"
        elif (kw := unit_vote(s, r["name"], item_text(con, r["id"], 8000) if is_doc else "", long_doc)):
            node = kw[0]["id"]
            reason += f"; mentions Unit {kw[0]['num']} topics ({', '.join(kw[1])})"
        elif is_doc and not long_doc and not GENERIC_DOC.search(r["name"]) and v is not None and all("vec" in u for u in s["units"]):
            us = np.array([float(u["vec"] @ v) for u in s["units"]])
            o = np.argsort(-us)
            if us[o[0]] >= uthr and (len(o) == 1 or us[o[0]] - us[o[1]] >= 0.03):
                u = s["units"][int(o[0])]
                node = u["id"]
                reason += f"; topics closest to Unit {u['num']} ({us[o[0]]:.2f})"
        con.execute("UPDATE items SET node_id=?, place_conf=?, place_reason=? WHERE id=?",
                    (node, conf, reason, r["id"]))
        placed += 1
    con.commit()
    progress(f"Placed {placed} files into subjects")
    return placed


# ---------------------------------------------------------------- CIF topic keywords
KW_GENERIC = GENERIC_TITLE_WORDS | STOP | {
    "system", "basic", "concept", "application", "design", "analysis", "model", "method", "technique",
    "type", "data", "based", "process", "processing", "communication", "engineering", "technology",
    "management", "introduction", "principle", "theory", "example", "study", "case", "lab", "practical",
    "student", "course", "unit", "topic", "use", "using", "different", "various", "general", "important",
    "role", "work", "working", "level", "part", "approach", "tool", "issue", "concepts", "applications",
    "pdf", "docx", "pptx", "task", "assignment", "notes", "lecture", "final", "copy", "new"}


def _stem(t):
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 5 and t.endswith("es") and not t.endswith("ses"):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        return t[:-1]
    return t


def _terms(text):
    return [_stem(t) for t in name_tokens(text) if len(t) >= 3 and not t.isdigit()]


def build_keyword_index(subjects):
    """For each course: words that appear in exactly one unit's CIF title/topics ('plc' -> Unit 2), and words
    that appear in only this course's CIF across all courses ('emotion' -> PTS)."""
    per_subject = {}
    for s in subjects:
        unit_of = defaultdict(set)
        for u in s["units"]:
            for t in set(_terms(u["title"] + " " + " ".join(u.get("topics", [])))):
                if t not in KW_GENERIC:
                    unit_of[t].add(u["num"])
        by_num = {u["num"]: u for u in s["units"]}
        # the course's own name/abbreviations say nothing about which unit ('dsp' is in every DSP file)
        own = {_stem(a.lower()) for a in s["aliases"]}   # abbreviations only; title words stay usable
        # an 'Introduction / Overview' unit previews later units' topics: it shouldn't steal their words
        intro = {u["num"] for u in s["units"] if INTRO_UNIT.match(u["title"])}
        kw = {}
        for t, us in unit_of.items():
            if t in own:
                continue
            core = us - intro if len(us - intro) == 1 else us
            if len(core) == 1:
                kw[t] = by_num[next(iter(core))]
        s["unit_kw"] = kw
        per_subject[s["id"]] = set(unit_of) - own
    for s in subjects:
        others = set().union(*(v for k, v in per_subject.items() if k != s["id"])) if len(subjects) > 1 else set()
        s["subj_kw"] = {t for t in per_subject[s["id"]] - others if len(t) >= 5 and t not in SUBJ_KW_STOP}


# Everyday words that happen to be in one CIF but say nothing about the course when seen in a file name.
SUBJ_KW_STOP = {"project", "requirement", "classe", "class", "question", "report", "plan", "team", "quality",
                "review", "meeting", "user", "interface", "python", "language", "function", "variable",
                "program", "programming", "code", "coding", "object", "relationship", "document", "documentation",
                "structure", "control", "machine", "learning", "smart", "health", "society", "group", "people",
                "personal", "social", "power", "energy", "model", "network", "security", "industry", "service",
                "storage", "resource", "architecture", "integration", "solution", "skill", "communication"}


def _short_alias_hit(reason):
    m = re.match(r"name contains '([^']+)'", reason or "")
    return bool(m) and len(m.group(1)) <= 3


def kw_subject(name, subjects, sims, thr, have_sims):
    """A distinctive CIF topic word in the file name identifies the course (content must clearly agree)."""
    words_ = set(_terms(name.rsplit(".", 1)[0]))
    found = [(i, sorted(words_ & s.get("subj_kw", set()))) for i, s in enumerate(subjects)]
    found = [(i, w) for i, w in found if w]
    if len(found) != 1:
        return None
    i, w = found[0]
    if have_sims:
        o = np.argsort(-sims)
        second = float(sims[o[1]]) if len(o) > 1 else 0.0
        if int(o[0]) != i or sims[i] < thr - 0.04 or sims[i] - second < 0.02:
            return None
    return i, w[0]


# Templates / reports / project write-ups span a course; meaning-only similarity must not pin them to a unit.
GENERIC_DOC = re.compile(r"(?i)(template|report|proposal|project|appendix|format|guidelines?|instructions?|"
                         r"question[\s_-]*paper|quiz|exam|syllabus|schedule|timetable)")


def _initialisms(text):
    """'Programmable_Logic_Controllers' -> {'plc'}: lets spelled-out names match CIF abbreviations."""
    ws = [w for w in name_tokens(text) if len(w) >= 3 and w not in STOP and not w.isdigit()]
    return {"".join(w[0] for w in ws[i:i + n]) for n in (3, 4) for i in range(len(ws) - n + 1)}


def unit_vote(s, name, text, long_doc=False):
    """Score each unit by its distinctive CIF topic words: in the file name (x5) and in the content (up to x2
    each). Content-only evidence must be strong; books and long documents only count their name."""
    kw = s.get("unit_kw") or {}
    if not kw:
        return None
    score, why = defaultdict(float), defaultdict(list)
    name_hit = False
    for t in set(_terms(name.rsplit(".", 1)[0])) | _initialisms(name.rsplit(".", 1)[0]):
        if t in kw:
            score[kw[t]["num"]] += 5
            why[kw[t]["num"]].append(t)
            name_hit = True
    if long_doc and not name_hit:
        return None
    if text and not long_doc:
        counts = Counter(_stem(w) for w in re.findall(r"[a-z][a-z0-9]{2,}", text.lower()))
        for t, u in kw.items():
            c = counts.get(t, 0)
            if c:
                score[u["num"]] += min(c, 2)
                if t not in why[u["num"]]:
                    why[u["num"]].append(t)
    if not score:
        return None
    ranked = sorted(score.items(), key=lambda kv: -kv[1])
    best, sc = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0
    need = 5 if name_hit else 8
    if sc >= need and sc >= (2 if name_hit else 2.5) * second:
        unit = next(u for u in s["units"] if u["num"] == best)
        return unit, why[best][:4]
    return None


def folder_veto(con, progress):
    """A weak (content-only) course match is dropped when most of the file's folder-mates are not in that
    course: the folder knows better than one similarity score."""
    course_nodes = {r[0] for r in con.execute("SELECT id FROM nodes WHERE kind IN ('subject','unit')")}
    rows = con.execute("""SELECT id, rel, node_id, place_conf FROM items WHERE dup_of IS NULL AND kind='file'
                          AND category='document' AND instr(rel, '\\') > 0""").fetchall()
    folders = defaultdict(list)
    for r in rows:
        folders[os.path.dirname(r["rel"])].append(r)
    dropped = 0
    for rs in folders.values():
        low = [r for r in rs if r["node_id"] in course_nodes and r["place_conf"] == "low"]
        strong = [r for r in rs if r["node_id"] in course_nodes and r["place_conf"] in ("high", "medium")]
        if low and not strong and len(rs) - len(low) >= 2 * len(low):
            for r in low:
                con.execute("UPDATE items SET node_id=NULL, place_conf=NULL, place_reason=NULL WHERE id=?", (r["id"],))
                dropped += 1
    con.commit()
    if dropped:
        progress(f"Undid {dropped} weak placements that disagreed with their folder")


EXTRA_ALIASES = {"software engineering": ["SWE", "SE"], "digital signal processing": ["DSP"],
                 "wireless communication": ["WCOM", "WC"]}


def attach_clusters(cfg, con, subjects, progress):
    """Move an auto topic group under a course when its name or overall content clearly points there."""
    if not subjects:
        return
    S = np.stack([s["vec"] for s in subjects]) if all("vec" in s for s in subjects) else None
    moved = 0
    for c in con.execute("SELECT id, name FROM nodes WHERE kind='cluster'").fetchall():
        toks = set(name_tokens(c["name"]))
        target, why = None, ""
        for s in subjects:
            al = [a.lower() for a in s["aliases"] + EXTRA_ALIASES.get(s["name"].lower(), [])]
            if any(a in toks for a in al) or s["name"].lower() in c["name"].lower():
                target, why = s, f"group name '{c['name']}' points to this course"
                break
        if target is None and S is not None:
            vs = [db.from_blob(r[0]) for r in con.execute("SELECT vec FROM items WHERE node_id=? AND vec IS NOT NULL",
                                                         (c["id"],))]
            if vs:
                v = np.mean(vs, axis=0)
                v /= np.linalg.norm(v) or 1
                sims = S @ v
                o = np.argsort(-sims)
                if sims[o[0]] >= cfg["subject_similarity_threshold"] and (
                        len(o) == 1 or sims[o[0]] - sims[o[1]] >= cfg.get("subject_similarity_margin", 0.04)):
                    target, why = subjects[int(o[0])], f"group content matches this course ({sims[o[0]]:.2f})"
        if target and squash(c["name"]) in (squash(target["name"]), squash(target["code"] or "-")):
            # group named just like the course -> its files belong directly to the course
            con.execute("UPDATE items SET node_id=?, place_conf='medium', place_reason=? WHERE node_id=?",
                        (target["id"], why, c["id"]))
            con.execute("DELETE FROM nodes WHERE id=?", (c["id"],))
            moved += 1
        elif target:
            con.execute("UPDATE nodes SET parent=? WHERE id=?", (target["id"], c["id"]))
            con.execute("UPDATE items SET place_conf='medium', place_reason=? WHERE node_id=?", (why, c["id"]))
            moved += 1
    con.commit()
    progress(f"Attached {moved} topic groups to courses")


def cluster_rest(cfg, con, llm, can_chat, progress):
    rows = con.execute("""SELECT id, name, vec, text_chars FROM items WHERE dup_of IS NULL AND node_id IS NULL
                          AND category='document' AND vec IS NOT NULL ORDER BY text_chars DESC""").fetchall()
    thr = cfg["cluster_threshold"]
    cents, members = [], []
    for r in rows:
        v = db.from_blob(r["vec"])
        if cents:
            C = np.stack([c / (np.linalg.norm(c) or 1) for c in cents])
            sims = C @ v
            j = int(np.argmax(sims))
            if sims[j] >= thr:
                members[j].append(r)
                continue
        cents.append(v.copy())
        members.append([r])
    made = 0
    for c, mem in zip(cents, members):
        if len(mem) < 2:
            continue
        names = [m["name"] for m in mem]
        title = None
        if can_chat:
            snippets = "\n".join(f"- {m['name']}: {item_text(con, m['id'], 250)!r}" for m in mem[:4])
            msgs = [{"role": "user", "content": (
                "These files on a student's computer belong together:\n" + "\n".join(f"- {n}" for n in names[:15])
                + f"\n\nSample text:\n{snippets}\n\nGive a short topic title (2-5 words) for this group. "
                  "Reply with the title only.")}]
            try:
                title = llm.chat(msgs, max_tokens=24, temperature=0.0).strip().split("\n")[0].strip(" \"'*#.")[:60]
            except LLMError:
                title = None
        if not title:
            cnt = Counter(t for n in names for t in name_tokens(n) if len(t) > 2 and not t.isdigit()
                          and t not in STOP and t not in {"pdf", "docx", "pptx"})
            title = " ".join(w.capitalize() for w, _ in cnt.most_common(3)) or "Related documents"
        nid = con.execute("INSERT INTO nodes(kind, parent, name, vec) VALUES('cluster', NULL, ?, ?)",
                          (title, db.to_blob(c))).lastrowid
        con.executemany("UPDATE items SET node_id=?, place_conf='low', place_reason=? WHERE id=?",
                        [(nid, "grouped by similar content (no course file matched)", m["id"]) for m in mem])
        made += 1
    con.commit()
    progress(f"Made {made} auto topic groups")
    return made


def similarity_edges(cfg, con, k=3):
    rows = con.execute("""SELECT id, vec FROM items WHERE dup_of IS NULL AND vec IS NOT NULL
                          AND category IN ('document','code-project','game-mod','tool','dataset','folder','code')""").fetchall()
    if len(rows) < 2:
        return 0
    ids = [r["id"] for r in rows]
    M = np.stack([db.from_blob(r["vec"]) for r in rows])
    sims = M @ M.T
    np.fill_diagonal(sims, -1)
    versions = {(r["a"], r["b"]) for r in con.execute("SELECT a, b FROM edges WHERE kind='version'")}
    n = 0
    for i in range(len(ids)):
        for j in np.argsort(-sims[i])[:k]:
            s = float(sims[i, j])
            if s < cfg["similar_edge_threshold"]:
                break
            a, b = sorted((ids[i], ids[int(j)]))
            if (a, b) in versions:
                continue
            cur = con.execute("INSERT OR IGNORE INTO edges(a,b,kind,weight,reason) VALUES(?,?,'similar',?,?)",
                              (a, b, s, f"similar content ({s:.2f})"))
            n += cur.rowcount
    con.commit()
    return n
