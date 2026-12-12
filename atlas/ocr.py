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
import os
import re
import time
import urllib.request

import fitz
from PIL import Image, ImageOps

from . import db
from .extract import chunk
from .vision import VisionError, ask_image as _ask, swap_back as _swap_back, swap_to_vision as _swap_to_vision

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
    note = (f"scanned pages read ({len(rows)} of {n_pages} pages)"
            + ("" if done_all else " - more pages pending"))
    con.execute("UPDATE items SET text_chars=?, needs_ocr=?, note=?, embedded=0, vec=NULL WHERE id=?",
                (sum(len(t) for _, t in chunks), 2 if done_all else 1, note, item_id))
    con.execute("UPDATE chunks SET vec=NULL WHERE item_id=? AND seq=0", (item_id,))   # re-embed header with the rest
    con.commit()
    return len(rows)


def _render_png(page, path, size=2000):
    z = size / max(page.rect.width, page.rect.height)
    page.get_pixmap(matrix=fitz.Matrix(z, z)).save(path)


def _store(con, sha1, page, text, orient, model, seconds):
    con.execute("INSERT OR REPLACE INTO ocr_pages VALUES(?,?,?,?,?,?)", (sha1, page, text, orient, model, seconds))
    con.commit()


def run_ocr(cfg, con, progress=print, max_docs=None, stop=lambda: False):
    """Read pending scanned documents. Returns number of pages read. Safe to interrupt and resume.

    Pages that already have a text layer are kept as they are (never sent to a model). Printed scans are read
    by Windows' built-in recogniser (about a second a page); only what it can't read, i.e. handwriting, goes to
    the local vision model, which is loaded only if needed."""
    import tempfile
    from . import winocr
    from .indexer import compute_item_vectors, embed_pending, rebuild_item_fts
    con.executescript(OCR_SCHEMA)
    docs = pending(con, cfg)[:max_docs] if max_docs else pending(con, cfg)
    if not docs:
        progress("No scanned / handwritten documents waiting to be read")
        return 0
    cap = cfg.get("ocr_max_pages", 80)
    total = sum(min(d["pages"] or 0, cap) for d in docs)
    fast = winocr.available()
    progress(f"Reading scanned pages: {len(docs)} documents, up to {total} pages"
             + (" (printed pages first, with Windows text recognition)" if fast else f" (about {total * 25 // 60} min)"))
    read, t0, swapped = 0, time.time(), False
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
            todo = []
            for i in range(n):
                if i + 1 in done:
                    continue
                layer = doc[i].get_text("text").strip()
                if len(layer) >= 60:          # this page already has text: keep it, no model needed
                    _store(con, d["sha1"], i + 1, layer, "normal", "text-layer", 0.0)
                else:
                    todo.append(i)
            if todo and fast and not stop():
                ts = time.time()
                with tempfile.TemporaryDirectory() as tmp:
                    paths = []
                    for i in todo:
                        pth = os.path.join(tmp, f"p{i + 1}.png")
                        _render_png(doc[i], pth)
                        paths.append(pth)
                    texts = winocr.read_images(paths)
                each = (time.time() - ts) / max(1, len(todo))
                left = []
                for i, t in zip(todo, texts):
                    if winocr.looks_printed(t):
                        _store(con, d["sha1"], i + 1, t.strip(), "normal", "windows-ocr", each)
                        read += 1
                    else:
                        left.append(i)
                if len(left) < len(todo):
                    progress(f"{d['name']}: {len(todo) - len(left)} printed pages read in {time.time() - ts:.0f}s")
                todo = left
            for i in todo:                    # handwriting (or anything Windows couldn't read): the vision model
                if stop():
                    break
                if not swapped:
                    swapped = True
                    _swap_to_vision(cfg, progress)
                ts = time.time()
                try:
                    text, orient = read_page(cfg, doc[i])
                except VisionError as e:
                    progress(f"Vision model error on {d['name']} p.{i + 1}: {e}")
                    raise
                _store(con, d["sha1"], i + 1, text, orient, cfg["vision_model"], time.time() - ts)
                read += 1
                if read % 5 == 0:
                    progress(f"Read {read}/{total} pages ({d['name']} p.{i + 1}{', ' + orient if orient != 'normal' else ''})")
            doc.close()
            got = apply_ocr(con, d["id"], d["sha1"], n)
            if got:
                progress(f"Done: {d['name']} ({got} pages)")
    finally:
        if swapped:
            _swap_back(cfg, progress)
    embed_pending(cfg, con, progress)
    compute_item_vectors(con)
    rebuild_item_fts(con)
    db.bump_version(con)
    progress(f"Scanned pages finished: {read} pages in {int(time.time() - t0)}s")
    return read
