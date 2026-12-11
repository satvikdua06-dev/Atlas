"""Which category heading a file falls under: fixed rules for unambiguous formats, the local model otherwise."""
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


def rule_kind(item, preflight):
    """(heading_id, reason) when the format alone decides, else None."""
    if preflight == "protected":
        return headings.PROTECTED, "looks like a password, key or credential file"
    if preflight == "incomplete":
        return headings.INCOMPLETE, "download didn't finish"
    if item.get("kind") == "bundle" and item.get("category") in BUNDLE_KIND:
        return BUNDLE_KIND[item["category"]], f"folder detected as {item['category'].replace('-', ' ')}"
    if item.get("is_anchor"):
        return "study.syllabus", "defines a course's units"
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
