"""Secondary labels for a file: format, origin, characteristics (status labels are set by the organiser).

Origin labels are only given on evidence (name patterns, metadata written into the file), never guessed.
"""
import re

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

AI_NAME = re.compile(r"(?i)^(chatgpt image|dall[·.\-]?e|midjourney|firefly|gemini_generated|leonardo|"
                     r"stable.?diffusion|sd_|ideogram|copilot.?image|image.?creator)")
AI_META = re.compile(r"(?i)stable diffusion|dall|midjourney|comfyui|novelai|automatic1111|invokeai|firefly")
SCREENSHOT_NAME = re.compile(r"(?i)screen ?shot|screen[_ -]?capture|\bsnip|capture[_ -]\d")
WHATSAPP_NAME = re.compile(r"(?i)whatsapp (image|video|audio|ptt)|IMG-\d{8}-WA|VID-\d{8}-WA|PTT-\d{8}-WA")
SCREEN_SIZES = {(1920, 1080), (2560, 1440), (1366, 768), (1280, 720), (1440, 900), (1536, 864), (3840, 2160),
                (1600, 900), (2880, 1800), (2560, 1600), (1920, 1200), (1080, 2400), (1080, 2340), (1170, 2532),
                (1179, 2556), (1284, 2778), (720, 1600)}
EDITABLE_EXT = {".psd", ".ai", ".fig", ".xd", ".sketch", ".blend", ".kicad_pcb", ".kicad_sch", ".afdesign",
                ".afphoto", ".xcf", ".kra", ".eps", ".indd", ".prproj", ".aep", ".drp"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic"}


def _image_probe(path):
    """(info dict, exif camera?, size, has alpha) from the image header; None if unreadable."""
    if Image is None:
        return None
    try:
        with Image.open(path) as im:
            exif = im.getexif()
            camera = bool(exif.get(0x010F) or exif.get(0x0110))
            alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
            return dict(im.info), camera, im.size, alpha
    except Exception:
        return None


def compute(item, path):
    """[(dim, value)] for one file. Never raises."""
    name, ext = item["name"], (item.get("ext") or "").lower()
    out = []
    if ext:
        out.append(("format", ext.lstrip(".")))
    if AI_NAME.search(name):
        out.append(("origin", "ai-generated"))
    if SCREENSHOT_NAME.search(name):
        out.append(("origin", "screenshot"))
    if WHATSAPP_NAME.search(name):
        out.append(("origin", "whatsapp"))
    if item.get("handwritten"):
        out.append(("origin", "handwritten"))
    if item.get("needs_ocr"):
        out.append(("origin", "scanned"))
    if ext in EDITABLE_EXT:
        out.append(("characteristic", "editable-source"))
    if ext in IMAGE_EXT:
        probe = _image_probe(path)
        if probe:
            info, camera, size, alpha = probe
            meta = " ".join(str(v) for k, v in info.items() if isinstance(v, (str, bytes)) and
                            k.lower() in ("parameters", "software", "prompt", "workflow", "description", "comment"))
            if (AI_META.search(meta) or "c2pa" in " ".join(map(str, info)).lower()) and \
                    ("origin", "ai-generated") not in out:
                out.append(("origin", "ai-generated"))
            if camera:
                out.append(("origin", "camera"))
            elif size in SCREEN_SIZES and ("origin", "screenshot") not in out:
                out.append(("origin", "screenshot"))
            if alpha:
                out.append(("characteristic", "transparent"))
    return out


def store(con, item_id, pairs, source="auto"):
    """Replace this item's labels from `source`; labels from other sources (manual, organiser) are kept."""
    con.execute("DELETE FROM labels WHERE item_id=? AND source=?", (item_id, source))
    con.executemany("INSERT OR IGNORE INTO labels(item_id, dim, value, source) VALUES(?,?,?,?)",
                    [(item_id, d, v, source) for d, v in pairs])
