"""Describe images with the local vision model, so they can be found by what they show.

One call per image returns a caption, any visible text, the main subject and a category from the image headings.
Results are cached by file content, the job can stop and resume, and it shares the model swap with handwriting
reading (Ask AI pauses while Gemma is loaded; search keeps working).
"""
import io
import json
import re

from PIL import Image, ImageSequence

from . import db, headings, kinds, vision

try:
    import fitz
except ImportError:  # pragma: no cover
    fitz = None

MAX_PIXELS = 200_000_000
MAX_SIDE = 1024
PROMPT = ("Describe this image for a personal file organiser. Reply with JSON only, no other text:\n"
          '{"caption": one or two plain sentences saying what the image is and shows,\n'
          ' "visible_text": the main readable text in the image (short), or "",\n'
          ' "main_subject": the brand, organisation, project, course or topic it is about as a short noun '
          'phrase, or "" (never name or describe people\'s identity),\n'
          ' "kind": one id from this list that fits what the image is used for,\n'
          ' "is_document_photo": true if it is a photo or scan of a paper document}\n'
          "Ids:\n")


def prepare_image(path):
    """JPEG bytes no larger than 1024 px (first frame; SVG rendered), or None if unreadable or enormous."""
    try:
        if path.lower().endswith(".svg"):
            if fitz is None:
                return None
            doc = fitz.open(path)
            page = doc[0]
            z = MAX_SIDE / max(page.rect.width, page.rect.height, 1)
            im = Image.open(io.BytesIO(page.get_pixmap(matrix=fitz.Matrix(z, z)).tobytes("png")))
        else:
            im = Image.open(path)
            if im.size[0] * im.size[1] > MAX_PIXELS:
                return None
            im = next(ImageSequence.Iterator(im))
        im.thumbnail((MAX_SIDE, MAX_SIDE))
        if im.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            rgba = im.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            im = bg
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=85)
        return out.getvalue()
    except Exception:
        return None


def _parse(txt):
    m = re.search(r"\{.*\}", txt or "", flags=re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return d if isinstance(d, dict) and str(d.get("caption") or "").strip() else None


def describe_image(cfg, path, candidates):
    """{caption, visible_text, main_subject, kind (a candidate id or None), is_document_photo} or None."""
    jpeg = prepare_image(path)
    if jpeg is None:
        return None
    ids = [h["id"] for h in candidates]
    lines = "\n".join(f"{h['id']}: {h['name']} - {h['description']}"
                      + (f" (e.g. {', '.join(h['includes'][:4])})" if h["includes"] else "") for h in candidates)
    d = _parse(vision.ask_image(cfg, jpeg, PROMPT + lines, 300))   # VisionError (model down) goes to the caller
    if not d:
        return None
    kind = d.get("kind")
    return {"caption": str(d.get("caption")).strip()[:400], "visible_text": str(d.get("visible_text") or "").strip()[:300],
            "main_subject": str(d.get("main_subject") or "").strip()[:80], "kind": kind if kind in ids else None,
            "is_document_photo": bool(d.get("is_document_photo"))}


def pending(con):
    from . import preflight
    rows = con.execute(
        "SELECT * FROM items WHERE category='image' AND kind='file' AND dup_of IS NULL "
        "AND (describe_status IS NULL OR describe_status='pending') "
        "AND COALESCE(kind_id, '') NOT IN (?, 'images.icons', ?) AND COALESCE(auto_kind, '') NOT IN (?, ?) "
        "ORDER BY mtime DESC", (headings.PROTECTED, headings.LARGE, headings.PROTECTED, headings.LARGE)).fetchall()
    return [r for r in rows if preflight.check(r["path"], r["name"]) != "protected"]


def _store(con, item, d, vec):
    desc = d["caption"] + (f" Text in image: {d['visible_text']}" if d["visible_text"] else "")
    con.execute("UPDATE items SET description=?, main_subject=COALESCE(NULLIF(?, ''), main_subject), "
                "describe_status='done' WHERE id=?", (desc, d["main_subject"], item["id"]))
    if d["kind"]:
        kinds.set_auto_kind(con, item["id"], d["kind"], "image shows: " + d["caption"][:120])
    for r in con.execute("SELECT id FROM chunks WHERE item_id=? AND seq>0", (item["id"],)).fetchall():
        con.execute("DELETE FROM chunks_fts WHERE rowid=?", (r[0],))
        con.execute("DELETE FROM chunks WHERE id=?", (r[0],))
    blob = db.to_blob(vec) if vec is not None else None
    cid = con.execute("INSERT INTO chunks(item_id, seq, page, text, vec) VALUES(?,1,1,?,?)",
                      (item["id"], desc, blob)).lastrowid
    con.execute("INSERT INTO chunks_fts(rowid, text) VALUES(?, ?)", (cid, desc))
    if blob is not None:
        con.execute("UPDATE items SET vec=?, embedded=1 WHERE id=?", (blob, item["id"]))


def run_describe(cfg, con, progress=print, stop=lambda: False, embed=None):
    """Describe every image still waiting. Returns how many were processed (done or failed)."""
    rows = pending(con)
    if not rows:
        return 0
    if embed is None:
        from .llm import LLM
        llm = LLM(cfg, con)
        embed = llm.embed
    cands = headings.candidates(con, "image")
    ver = headings.list_version(con)
    progress(f"Describing {len(rows)} images with {cfg.get('vision_model')} (about {len(rows) * 15 // 60 + 1} min)")
    n = 0
    swapped = False
    try:
        for r in rows:
            if stop():
                break
            item = dict(r)
            key = f"img:{item['sha1']}:{ver}"
            hit = con.execute("SELECT value FROM llm_cache WHERE key=?", (key,)).fetchone()
            d = json.loads(hit[0]) if hit else None
            if d is None:
                try:
                    if not swapped:
                        swapped = True                 # restore the chat model even if loading Gemma fails
                        vision.swap_to_vision(cfg, progress)
                    d = describe_image(cfg, item["path"], cands)
                except vision.VisionError as e:
                    progress(f"Vision model unavailable ({e}); the remaining images stay waiting and will be tried later")
                    break
                if d:
                    con.execute("INSERT OR REPLACE INTO llm_cache(key, value) VALUES(?, ?)", (key, json.dumps(d)))
            if d:
                try:
                    vec = embed([d["caption"] + " " + d["visible_text"]])[0]
                except Exception:
                    vec = None
                _store(con, item, d, vec)
            else:
                con.execute("UPDATE items SET describe_status='failed' WHERE id=?", (item["id"],))
            con.commit()
            n += 1
            if n % 10 == 0:
                progress(f"Described {n}/{len(rows)} images")
    finally:
        if swapped:
            vision.swap_back(cfg, progress)
    progress(f"Image descriptions done: {n} processed")
    return n
