"""Text extraction for each file type, plus chunking. Everything runs locally."""
import html
import json
import os
import re
import zipfile

from . import preflight

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None

TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".py", ".js", ".mjs", ".cjs", ".ts",
            ".tsx", ".jsx", ".java", ".c", ".cpp", ".cc", ".h", ".hpp", ".cs", ".m", ".css",
            ".scss", ".xml", ".yml", ".yaml", ".ini", ".cfg", ".toml", ".sql", ".sh", ".bat",
            ".ps1", ".r", ".go", ".rs", ".kt", ".swift", ".php", ".rb", ".lua", ".ino", ".vue",
            ".svelte", ".glsl", ".reds", ".log"}
# Never read likely secrets, even though everything stays local.
SECRET_NAMES = re.compile(r"(?i)(^\.env|\.pem$|\.key$|\.pfx$|\.p12$|\.kdbx$|id_rsa|id_ed25519|credential|secret|token|"
                          r"recovery|backup[-_ ]?codes|password|passwd|api[-_ ]?key|(^|[-_ ])keys?[-_ .(]|rzp)")
XML_TEXT = re.compile(r"<(?:a:|w:)?t[^>]*>(.*?)</(?:a:|w:)?t>", re.S)


def _read_text(path, limit):
    with open(path, "rb") as f:
        raw = f.read(limit)
    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def _strip_html(s):
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return html.unescape(s)


def _pdf(path, cfg):
    doc = fitz.open(path)
    try:
        if doc.needs_pass:
            return [], {"pages": doc.page_count, "note": "password-protected"}
        n = doc.page_count
        maxp = min(n, cfg["max_pdf_pages"])
        pages, total = [], 0
        for i in range(maxp):
            t = doc[i].get_text("text")
            pages.append((i + 1, t))
            total += len(t.strip())
            if total > cfg["max_text_chars"]:
                break
        info = {"pages": n}
        if n and total / max(1, len(pages)) < 60:
            info["needs_ocr"] = 1
            info["note"] = "scanned or handwritten - no text layer"
        if maxp < n:
            info["note"] = f"only first {maxp} of {n} pages indexed"
        return pages, info
    finally:
        doc.close()


def _docx(path):
    try:
        import docx  # python-docx
        d = docx.Document(path)
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return [(1, "\n".join(parts))], {}
    except Exception:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = xml.replace("</w:p>", "\n")
        return [(1, html.unescape(" ".join(XML_TEXT.findall(xml))))], {}


def _pptx(path):
    try:
        from pptx import Presentation
        pres = Presentation(path)
        pages = []
        for i, slide in enumerate(pres.slides, 1):
            parts = []
            for sh in slide.shapes:
                if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                    parts.append(sh.text_frame.text)
                if getattr(sh, "has_table", False) and sh.has_table:
                    for row in sh.table.rows:
                        parts.append(" | ".join(c.text for c in row.cells))
            pages.append((i, "\n".join(parts)))
        return pages, {"pages": len(pages)}
    except Exception:
        pages = []
        with zipfile.ZipFile(path) as z:
            names = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                           key=lambda n: int(re.findall(r"\d+", n)[-1]))
            for i, n in enumerate(names, 1):
                xml = z.read(n).decode("utf-8", "ignore")
                pages.append((i, html.unescape(" ".join(XML_TEXT.findall(xml)))))
        return pages, {"pages": len(pages)}


def _xlsx(path):
    with zipfile.ZipFile(path) as z:
        parts = []
        if "xl/workbook.xml" in z.namelist():
            wb = z.read("xl/workbook.xml").decode("utf-8", "ignore")
            parts.append("Sheets: " + ", ".join(re.findall(r'<sheet [^>]*name="([^"]+)"', wb)))
        if "xl/sharedStrings.xml" in z.namelist():
            xml = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
            parts.append("\n".join(html.unescape(t) for t in re.findall(r"<t[^>]*>(.*?)</t>", xml, re.S)))
    return [(1, "\n".join(parts))], {}


def _ipynb(path, limit):
    nb = json.loads(_read_text(path, limit))
    parts = []
    for c in nb.get("cells", []):
        src = c.get("source", "")
        parts.append("".join(src) if isinstance(src, list) else src)
    return [(1, "\n\n".join(parts))], {}


def _archive(path):
    if not zipfile.is_zipfile(path):
        return [], {}
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
    shown = names[:300]
    txt = f"Archive containing {len(names)} entries:\n" + "\n".join(shown)
    return [(1, txt)], {}


def _bundle(entry):
    s = entry["survey"]
    top = ", ".join(f"{e or '(none)'} x{n}" for e, n in s["exts"].most_common(12))
    lines = [
        f"Folder: {entry['name']}",
        f"Kind: {entry['category'].replace('-', ' ')}",
        f"Contains {s['total']}{'+' if s['truncated'] else ''} files ({top})",
        "Top-level files: " + ", ".join(sorted(s["names"])[:60]),
        "Sub-folders: " + ", ".join(sorted(s["dirs"])[:60]),
    ]
    for r in s["readmes"][:3]:
        try:
            lines.append(f"\n--- {os.path.basename(r)} ---\n" + _read_text(r, 12000))
        except OSError:
            pass
    return [(1, "\n".join(lines))], {}


def extract(entry, cfg):
    """Return (pages, info). pages = [(page_no, text)]. Never raises."""
    path, ext = entry["path"], entry["ext"]
    try:
        if entry["kind"] == "bundle":
            return _bundle(entry)
        pre = preflight.check(path, entry["name"], deep=True)
        if pre == "protected":
            return [], {"note": "skipped (looks like a secret/credential file)"}
        if pre == "incomplete":
            return [], {"note": "incomplete download"}
        limit = cfg["max_text_chars"]
        if ext == ".pdf" and fitz:
            return _pdf(path, cfg)
        if ext == ".docx":
            return _docx(path)
        if ext == ".pptx":
            return _pptx(path)
        if ext == ".xlsx":
            return _xlsx(path)
        if ext == ".ipynb":
            return _ipynb(path, limit)
        if ext in (".html", ".htm"):
            return [(1, _strip_html(_read_text(path, limit)))], {}
        if ext in (".zip", ".jar"):
            return _archive(path)
        if ext in TEXT_EXT:
            if entry["size"] > 20_000_000:
                return [], {"note": "text file too large, name-only"}
            return [(1, _read_text(path, limit))], {}
    except Exception as e:  # corrupt / locked files
        return [], {"note": f"could not read: {type(e).__name__}"}
    return [], {}


def _clean(t):
    t = t.replace("\x00", " ")
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n\n", t)
    return t.strip()


def chunk(pages, size=1200, overlap=200, min_len=400):
    """Split page texts into ~size char chunks; merge tiny pages (slides) together."""
    segs = []
    for pno, t in pages:
        t = _clean(t)
        if not t:
            continue
        start = 0
        while start < len(t):
            end = min(len(t), start + size)
            if end < len(t):
                cut = max(t.rfind("\n", start + size // 2, end), t.rfind(" ", start + size // 2, end))
                if cut > start:
                    end = cut
            segs.append([pno, t[start:end].strip()])
            if end >= len(t):
                break
            start = max(end - overlap, start + 1)
    merged = []
    for pno, t in segs:
        if merged and len(merged[-1][1]) < min_len and len(merged[-1][1]) + len(t) < size:
            merged[-1][1] += "\n" + t
        else:
            merged.append([pno, t])
    return [(p, t) for p, t in merged if len(t) > 20]
