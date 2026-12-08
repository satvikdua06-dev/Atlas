"""Read scanned / handwritten PDFs with a local vision model (Gemma 4 in LM Studio).

* Every page is first checked for orientation. Scans of notebooks are often mirrored, upside down or sideways,
  and a vision model reading a mirrored page invents text. So the page is straightened until the model confirms
  it reads normally.
* The model is told never to guess: unreadable parts become [unreadable].
* Results are cached per (file content hash, page), so the job can stop and resume at any time and survives
  renames / moves of the file.
* The 8 GB GPU cannot hold Gemma and the chat model together, so the job unloads the chat model, reads,
  then restores it. Search keeps working meanwhile; Ask AI pauses.
"""
import base64
import io
import json
import re
import time
import urllib.request

import fitz
from PIL import Image, ImageOps

from . import db
from .extract import chunk
from .models import ensure_loaded, find_lms, _run

OCR_SCHEMA = """
CREATE TABLE IF NOT EXISTS ocr_pages(
  sha1 TEXT, page INTEGER, text TEXT, orient TEXT, model TEXT, seconds REAL,
  PRIMARY KEY(sha1, page)
);
"""
ORIENT_Q = ("Look at the handwriting in this image. Is it normal, mirrored (letters reversed left-to-right), "
            "upside_down, or rotated sideways? Answer with one word: normal, mirrored, upside_down, or sideways.")
READ_P = ("Transcribe the handwritten or printed notes on this page, top to bottom. Keep headings, bullet points "
          "and equations (plain text). Describe each diagram in one short line in [brackets]. Write only what you "
          "can actually read; if a word or line is unreadable write [unreadable] - never guess or add content. "
          "Output only the transcription.")
# candidate fixes tried in order when a page does not look normal
FIXES = [("mirrored", ImageOps.mirror), ("rotated_180", lambda im: im.rotate(180, expand=True)),
         ("flipped", ImageOps.flip), ("rotated_90", lambda im: im.rotate(90, expand=True)),
         ("rotated_270", lambda im: im.rotate(270, expand=True))]
LOW_VALUE = re.compile(r"(?i)(ekg|ecg|holter|mri|ct[\s_]|angio|usg|echo|x-?ray|scan_\d|screenshot)")


class VisionError(RuntimeError):
    pass


def _ask(cfg, jpeg, prompt, max_tokens):
    body = {"model": cfg["vision_model"], "temperature": 0, "max_tokens": max_tokens, "repeat_penalty": 1.15,
            "reasoning_effort": "none",
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}]}]}
    req = urllib.request.Request(cfg["llm_base_url"].rstrip("/") + "/chat/completions",
                                 data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            out = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise VisionError(str(e)) from e
    txt = out["choices"][0]["message"].get("content") or ""
    return re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()


def _jpeg(im):
    b = io.BytesIO()
    im.convert("RGB").save(b, "JPEG", quality=85)
    return b.getvalue()


def _render(page, size=1200):
    z = size / max(page.rect.width, page.rect.height)
    pix = page.get_pixmap(matrix=fitz.Matrix(z, z))
    return Image.open(io.BytesIO(pix.tobytes("png")))


def _is_normal(cfg, im):
    return _ask(cfg, _jpeg(im), ORIENT_Q, 5).lower().startswith("normal")


def read_page(cfg, page):
    """Return (text, orientation_fix)."""
    im = _render(page)
    orient = "normal"
    if not _is_normal(cfg, im):
        for name, fix in FIXES:
            cand = fix(im)
            if _is_normal(cfg, cand):
                im, orient = cand, name
                break
        else:
            orient = "unsure"      # nothing confirmed: read the original
    text = _ask(cfg, _jpeg(im), READ_P, 900)
    return text, orient


# ---------------------------------------------------------------- model swap
def _swap_to_vision(cfg, log):
    lms = find_lms()
    if not lms:
        raise VisionError("LM Studio CLI not found")
    _, ps = _run([lms, "ps"], timeout=30)
    if cfg["chat_model"] in ps and cfg["chat_model"] != cfg["vision_model"]:
        log(f"Unloading {cfg['chat_model']} to make room for {cfg['vision_model']} (Ask AI paused while reading)")
        _run([lms, "unload", cfg["chat_model"]], timeout=120)
    if cfg["vision_model"] not in ps:
        log(f"Loading {cfg['vision_model']}...")
        code, out = _run([lms, "load", cfg["vision_model"], "--gpu", "max", "-c", "4096", "-y"], timeout=600)
        if code != 0:
            raise VisionError(f"could not load {cfg['vision_model']}: {out.strip()[-300:]}")


def _swap_back(cfg, log):
    lms = find_lms()
    if lms and cfg["chat_model"] != cfg["vision_model"]:
        _run([lms, "unload", cfg["vision_model"]], timeout=120)
    ensure_loaded(cfg, log)
    log("Chat model restored - Ask AI available again")


# ---------------------------------------------------------------- jobs
def pending(con, cfg):
    """Scanned documents still to read, most useful first (course material, then notes, medical scans last)."""
    rows = con.execute("""SELECT id, name, rel, path, sha1, pages, node_id FROM items
                          WHERE needs_ocr=1 AND dup_of IS NULL AND ext='.pdf'""").fetchall()
    def prio(r):
        if LOW_VALUE.search(r["rel"]):
            return 3
        return 0 if r["node_id"] else 1
    return sorted(rows, key=lambda r: (prio(r), r["pages"] or 0))


def pending_pages(con, cfg):
    cap = cfg.get("ocr_max_pages", 80)
    return sum(min(r["pages"] or 0, cap) for r in pending(con, cfg))


def apply_ocr(con, item_id, sha1, n_pages):
    """Replace an item's (empty) text with its cached transcription. Returns pages applied."""
    rows = con.execute("SELECT page, text FROM ocr_pages WHERE sha1=? ORDER BY page", (sha1,)).fetchall()
    if not rows:
        return 0
    pages = [(r["page"], r["text"]) for r in rows if r["text"] and r["text"].strip()]
    ids = [r[0] for r in con.execute("SELECT id FROM chunks WHERE item_id=? AND seq>0", (item_id,))]
    con.executemany("DELETE FROM chunks_fts WHERE rowid=?", [(i,) for i in ids])
    con.execute("DELETE FROM chunks WHERE item_id=? AND seq>0", (item_id,))
    chunks = chunk(pages)
    for k, (p, t) in enumerate(chunks, 1):
        cid = con.execute("INSERT INTO chunks(item_id, seq, page, text) VALUES(?,?,?,?)", (item_id, k, p, t)).lastrowid
        con.execute("INSERT INTO chunks_fts(rowid, text) VALUES(?, ?)", (cid, t))
    done_all = len(rows) >= n_pages
    note = (f"handwriting read by local vision model ({len(rows)} of {n_pages} pages)"
            + ("" if done_all else " - more pages pending"))
    con.execute("UPDATE items SET text_chars=?, needs_ocr=?, note=?, embedded=0, vec=NULL WHERE id=?",
                (sum(len(t) for _, t in chunks), 2 if done_all else 1, note, item_id))
    con.execute("UPDATE chunks SET vec=NULL WHERE item_id=? AND seq=0", (item_id,))   # re-embed header with the rest
    con.commit()
    return len(rows)


def run_ocr(cfg, con, progress=print, max_docs=None, stop=lambda: False):
    """Read pending scanned documents. Returns number of pages read. Safe to interrupt and resume."""
    from .indexer import compute_item_vectors, embed_pending, rebuild_item_fts
    con.executescript(OCR_SCHEMA)
    docs = pending(con, cfg)[:max_docs] if max_docs else pending(con, cfg)
    if not docs:
        progress("No scanned / handwritten documents waiting to be read")
        return 0
    cap = cfg.get("ocr_max_pages", 80)
    total = sum(min(d["pages"] or 0, cap) for d in docs)
    progress(f"Reading handwriting: {len(docs)} documents, up to {total} pages (about {total * 25 // 60} min)")
    _swap_to_vision(cfg, progress)
    read, t0 = 0, time.time()
    try:
        for d in docs:
            if stop():
                break
            try:
                doc = fitz.open(d["path"])
            except Exception as e:  # noqa: BLE001
                progress(f"Skipping {d['name']}: {e}")
                continue
            n = min(doc.page_count, cap)
            done = {r[0] for r in con.execute("SELECT page FROM ocr_pages WHERE sha1=?", (d["sha1"],))}
            for i in range(n):
                if stop():
                    break
                if i + 1 in done:
                    continue
                ts = time.time()
                try:
                    text, orient = read_page(cfg, doc[i])
                except VisionError as e:
                    progress(f"Vision model error on {d['name']} p.{i + 1}: {e}")
                    raise
                con.execute("INSERT OR REPLACE INTO ocr_pages VALUES(?,?,?,?,?,?)",
                            (d["sha1"], i + 1, text, orient, cfg["vision_model"], time.time() - ts))
                con.commit()
                read += 1
                if read % 5 == 0:
                    rate = (time.time() - t0) / read
                    progress(f"Read {read}/{total} pages ({d['name']} p.{i + 1}{', ' + orient if orient != 'normal' else ''})"
                             f" - about {int(rate * (total - read) / 60)} min left")
            doc.close()
            got = apply_ocr(con, d["id"], d["sha1"], n)
            if got:
                progress(f"Done: {d['name']} ({got} pages)")
    finally:
        _swap_back(cfg, progress)
    embed_pending(cfg, con, progress)
    compute_item_vectors(con)
    rebuild_item_fts(con)
    db.bump_version(con)
    progress(f"Handwriting reading finished: {read} pages in {int((time.time() - t0) / 60)} min")
    return read
