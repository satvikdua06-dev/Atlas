"""Which category heading a file falls under: fixed rules for unambiguous formats, the local model otherwise."""
import re

from . import headings
from .scan import CODE_EXT

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def _ext_map(spec):
    return {e: k for k, exts in spec.items() for e in exts.split()}


EXT_KIND = _ext_map({
    "design.fonts": ".ttf .otf .woff .woff2",
    "software.disk_images": ".iso .img .vhd .vhdx .vmdk",
    "software.links": ".torrent .url .webloc .lnk",
    "media.companion": ".srt .vtt .ass .m3u .m3u8",
    "code.ai_models": ".gguf .safetensors .onnx .pt .pth .ckpt",
    "code.notebooks": ".ipynb",
    "software.apps": ".exe .msi .apk .msix .appx .dmg",
    "code.databases": ".sqlite .sqlite3 .db .sql",
    "code.engineering": ".pkt .m .slx .mlx .mat .ino .ttt .ned .step .stp .dwg .dxf .iges .igs",
    "code.circuits": ".kicad_pcb .kicad_sch .sch .brd .asc",
    "design.sources": ".psd .ai .fig .xd .sketch .afdesign .xcf .kra",
    "design.3d": ".blend .fbx .obj .stl .glb .gltf .3ds",
    "code.scripts": ".patch .diff",
    "communication.emails": ".eml .msg",
    "communication.contacts": ".vcf .ics",
    "code.datasets": ".kml .kmz .gpx .geojson .csv .tsv .parquet .jsonl .ndjson",
    "software.logs": ".log .dmp",
    "games.games": ".gba .nds .nes .sfc .gb .gbc .n64 .z64 .3ds_rom",
    "games.saves": ".mca .mcworld .sav",
})
CONFIG_EXT = {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".xml", ".properties", ".env.example"}
SCRIPT_EXT = CODE_EXT - CONFIG_EXT - {".html", ".htm"}   # saved web pages are decided by content
BUNDLE_KIND = {"code-project": "code.projects", "game-mod": "games.mods", "tool": "software.apps",
               "dataset": "code.datasets"}
DATASET_BYTES = 1_000_000
RULE_ONLY = {"study.syllabus"}       # found by the course-file detector or by name, never guessed by the model
SYLLABUS_NAME = re.compile(r"(?i)(syllabus|course[ _-]?outline|(^|[^a-z])cif([^a-z]|$))")


def rule_kind(item, preflight):
    """(heading_id, reason) when the format alone decides, else None."""
    note = item.get("note") or ""
    if preflight == "protected" or note.startswith(("skipped (looks like a secret", "not read (looks like a secret")):
        return headings.PROTECTED, "looks like a password, key or credential file"
    if preflight == "incomplete":
        return headings.INCOMPLETE, "download didn't finish"
    if note.startswith("too large to read"):
        return headings.LARGE, note
    if item.get("kind") == "bundle" and item.get("category") in BUNDLE_KIND:
        return BUNDLE_KIND[item["category"]], f"folder detected as {item['category'].replace('-', ' ')}"
    if item.get("is_anchor"):
        return "study.syllabus", "defines a course's units"
    if SYLLABUS_NAME.search(item.get("name") or ""):
        return "study.syllabus", "named as a syllabus / course outline"
    ext = (item.get("ext") or "").lower()
    if ext in EXT_KIND:
        return EXT_KIND[ext], f"{ext} file"
    if ext in CONFIG_EXT:
        if (item.get("size") or 0) > DATASET_BYTES:
            return "code.datasets", f"large {ext} data file"
        return "code.config", f"{ext} settings file"
    if ext in SCRIPT_EXT:
        return "code.scripts", f"{ext} source file"
    if ext in {".png", ".ico", ".gif", ".webp", ".bmp"} and Image is not None:
        try:
            with Image.open(item["path"]) as im:
                if max(im.size) <= 64:
                    return "images.icons", f"tiny {im.size[0]}x{im.size[1]} image"
        except Exception:
            pass
    return None


# ---------------------------------------------------------------- the local model picks a heading
BROAD = {"code-project": "code", "game-mod": "other", "tool": "other", "dataset": "other", "folder": "other"}
SYSTEM = ("You sort files into a fixed list of headings. Choose by what the file is USED FOR; its format "
          "and how it was made do not decide. Use the includes/excludes notes. Answer with one heading id from "
          "the list, a short reason, and the file's main subject as a short noun phrase (a brand, project, "
          "organisation, course or topic, e.g. 'ONGC', 'binary exponential backoff'; never a person's name, so not "
          "the author or student); empty if none.")


def broad_of(item):
    return BROAD.get(item.get("category"), item.get("category") or "other")


def doc_description(con, item_id, limit=600):
    """What the file says or is, without a model call: folder, size, and the start of its extracted text."""
    it = con.execute("SELECT name, rel, size, category FROM items WHERE id=?", (item_id,)).fetchone()
    folder = "/".join(it["rel"].replace("\\", "/").split("/")[:-1]) or "(top level)"
    text = " ".join(r[0] for r in con.execute(
        "SELECT text FROM chunks WHERE item_id=? AND seq>0 ORDER BY seq LIMIT 3", (item_id,)))
    text = " ".join(text.split())[:limit]
    size = f"{(it['size'] or 0) / 1e6:.1f} MB" if (it["size"] or 0) >= 1e6 else f"{(it['size'] or 0) // 1000} KB"
    return f"Folder: {folder}. Size: {size}." + (f" Text: {text}" if text else " (no readable text)")


def model_kind(llm, con, item, description):
    """(heading_id, reason, main_subject) chosen by the local model from the allowed headings, or None."""
    cands = [h for h in headings.candidates(con, broad_of(item)) if h["id"] not in RULE_ONLY]
    if not cands:
        return None
    ids = [h["id"] for h in cands]
    lines = []
    for h in cands:
        extra = "; ".join(x for x in (("includes " + ", ".join(h["includes"])) if h["includes"] else "",
                                      ("not " + ", ".join(h["excludes"])) if h["excludes"] else "") if x)
        lines.append(f"{h['id']}: {h['name']} - {h['description']}" + (f" ({extra})" if extra else ""))
    schema = {"type": "object", "additionalProperties": False, "required": ["kind", "reason", "main_subject"],
              "properties": {"kind": {"type": "string", "enum": ids}, "reason": {"type": "string"},
                             "main_subject": {"type": "string"}}}
    msgs = [{"role": "system", "content": SYSTEM},   # the headings below are the prompt: edits to them re-ask
            {"role": "user", "content": "Headings:\n" + "\n".join(lines) +
             f"\n\nFile: {item['name']}\n{description}"}]
    try:
        out = llm.chat_json(msgs, schema, max_tokens=200)
    except Exception:
        return None
    if not isinstance(out, dict) or out.get("kind") not in ids:
        return None
    return out["kind"], str(out.get("reason") or "")[:200], str(out.get("main_subject") or "").strip()[:80]


def set_auto_kind(con, item_id, kind_id, reason, subject=None):
    """Record the automatic pick; it becomes the category unless the owner, a rule or an example decided."""
    con.execute("UPDATE items SET auto_kind=?, auto_reason=? WHERE id=?", (kind_id, reason, item_id))
    if subject is not None:            # a model pick replaces the subject ('' clears it); fixed rules leave it
        con.execute("UPDATE items SET main_subject=NULLIF(?, '') WHERE id=?", (subject, item_id))
    con.execute("UPDATE items SET kind_id=?, kind_source='kind', kind_reason=? WHERE id=? "
                "AND COALESCE(kind_source, 'kind') NOT IN ('manual', 'rule', 'example')", (kind_id, reason, item_id))


def run_kinds(cfg, con, llm=None, progress=print, stop=lambda: False):
    """Give every file without a category one: fixed rules first, then the local model, else Unknown.
    Hand-set categories are never touched; images waiting for their description get a provisional one."""
    from . import preflight as pf
    if llm is None:
        from .llm import LLM
        llm = LLM(cfg, con)
    from .db import get_meta, set_meta
    ver = headings.list_version(con)
    if get_meta(con, "kinds_list_version") != ver:   # heading list changed: re-pick model choices
        con.execute("UPDATE items SET auto_kind=NULL WHERE COALESCE(auto_reason, '') NOT LIKE 'image shows%'")
        set_meta(con, "kinds_list_version", ver)
        con.commit()
    rows = con.execute("SELECT * FROM items WHERE auto_kind IS NULL AND dup_of IS NULL ORDER BY id").fetchall()
    try:
        model_ok = llm.status()["chat"] if hasattr(llm, "status") else True
    except Exception:
        model_ok = False
    done = 0
    for r in rows:
        if stop():
            break
        it = dict(r)
        got = rule_kind(it, pf.check(it["path"], it["name"]) if it["kind"] == "file" else None)
        subject = None
        if not got and it["category"] == "image":
            got = ("images.other", "waiting for the image description")
        if not got and not model_ok:          # try again when the local AI is back; Unknown meanwhile
            con.execute("UPDATE items SET kind_id=?, kind_source='kind', kind_reason='waiting for the local AI' "
                        "WHERE id=? AND COALESCE(kind_source, 'kind') NOT IN ('manual', 'rule', 'example')",
                        (headings.UNKNOWN, it["id"]))
            con.commit()
            continue
        if not got:
            mk = model_kind(llm, con, it, doc_description(con, it["id"]))
            if mk:
                got, subject = (mk[0], mk[1]), mk[2] or ""
        if not got:
            got = (headings.UNKNOWN, "no heading fits")
        set_auto_kind(con, it["id"], got[0], got[1], subject)   # subject is None unless the model answered
        con.commit()                     # never hold the write lock while waiting for the next model answer
        done += 1
        if done % 25 == 0:
            progress(f"Categorised {done}/{len(rows)} files")
    con.commit()
    return done
