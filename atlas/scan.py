"""Walk the root folder. Loose files become items; project / mod / tool folders become one
'bundle' item each instead of thousands of individual files."""
import os
from collections import Counter

DOC_EXT = {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".odt", ".odp", ".ods",
           ".rtf", ".txt", ".md", ".tex", ".csv", ".tsv", ".epub", ".ipynb"}
CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp", ".cc", ".h",
            ".hpp", ".cs", ".go", ".rs", ".kt", ".swift", ".php", ".rb", ".lua", ".m", ".r", ".sql",
            ".sh", ".bat", ".ps1", ".html", ".htm", ".css", ".scss", ".vue", ".svelte", ".ino",
            ".json", ".xml", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".glsl", ".vsh", ".fsh",
            ".reds", ".schem"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".heic", ".tif", ".tiff", ".ico"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".opus"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".wmv"}
ARCHIVE_EXT = {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".jar", ".iso"}
INSTALLER_EXT = {".exe", ".msi", ".apk", ".msix", ".appx", ".dmg"}

SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", ".idea", ".vs", ".next",
             ".cache", ".gradle", "target", "dist", "build"}
SKIP_FILES = {"desktop.ini", "thumbs.db", ".ds_store"}
PROJECT_MARKERS = {"package.json", "pyproject.toml", "requirements.txt", "setup.py", "pom.xml",
                   "build.gradle", "cargo.toml", "go.mod", "cmakelists.txt", "makefile", "gradlew",
                   "composer.json", "gemfile", "manage.py", "dockerfile", "tsconfig.json",
                   "vite.config.ts", "vite.config.js", "next.config.js", "skill.md", ".gitignore"}
GAME_DIR_MARKERS = {"shaders", "region", "r6", "red4ext", "mods", "saves", "datapacks",
                    "resourcepacks", "playerdata"}
GAME_FILE_MARKERS = {"pack.mcmeta", "level.dat", "shaders.properties"}
STRONG_GAME_DIRS = {"r6", "red4ext", "cyber_engine_tweaks", "shaderpacks", "datapacks"}
GAME_EXT = {".mca", ".reds", ".archive", ".esp", ".esm", ".mcmeta", ".vsh", ".fsh"}


def ext_category(ext):
    if ext in DOC_EXT:
        return "document"
    if ext in CODE_EXT:
        return "code"
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in VIDEO_EXT:
        return "video"
    if ext in ARCHIVE_EXT:
        return "archive"
    if ext in INSTALLER_EXT:
        return "installer"
    return "other"


def survey(path, limit=6000):
    total, size, mtime = 0, 0, 0.0
    exts, names, dirs, readmes = Counter(), set(), set(), []
    has_skip = set()
    truncated = False
    base_depth = path.rstrip("\\/").count(os.sep)
    for root, ds, fs in os.walk(path):
        depth = root.count(os.sep) - base_depth
        for d in ds:
            if d.lower() in SKIP_DIRS:
                has_skip.add(d.lower())
            dirs.add(d.lower())
        ds[:] = [d for d in ds if d.lower() not in SKIP_DIRS]
        for f in fs:
            total += 1
            fl = f.lower()
            exts[os.path.splitext(fl)[1]] += 1
            if depth <= 1:
                names.add(fl)
                if fl.startswith("readme") or fl in ("skill.md", "description.txt", "info.txt"):
                    readmes.append(os.path.join(root, f))
            try:
                st = os.stat(os.path.join(root, f))
                size += st.st_size
                mtime = max(mtime, st.st_mtime)
            except OSError:
                pass
        if total >= limit:
            truncated = True
            break
    return {"total": total, "size": size, "mtime": mtime, "exts": exts, "names": names,
            "dirs": dirs, "readmes": readmes, "skip": has_skip, "truncated": truncated}


def classify_dir(s, threshold):
    exts, names, dirs = s["exts"], s["names"], s["dirs"]
    code = sum(n for e, n in exts.items() if e in CODE_EXT)
    docs = sum(n for e, n in exts.items() if e in DOC_EXT)
    bins = exts[".exe"] + exts[".dll"] + exts[".msi"] + exts[".sys"]
    game = (bool(dirs & GAME_DIR_MARKERS) and (sum(exts[e] for e in GAME_EXT) > 0 or names & GAME_FILE_MARKERS)) \
        or bool(names & GAME_FILE_MARKERS) or sum(exts[e] for e in GAME_EXT) >= 5         or bool(dirs & STRONG_GAME_DIRS)
    project = bool(names & PROJECT_MARKERS) or bool(s["skip"] & {"node_modules", ".git", ".venv", "venv"})
    data = exts[".csv"] + exts[".parquet"] + exts[".npy"] + exts[".h5"] + exts[".las"] + exts[".mat"]

    if game:
        return True, "game-mod"
    if bins and bins >= code / 4 and bins >= docs:
        return True, "tool"
    if project or code >= 3 and code > docs:
        return True, "code-project"
    if data >= 20 and data > docs:
        return True, "dataset"
    if s["total"] > threshold or s["truncated"]:
        return True, "folder"
    return False, None


def scan(root, cfg):
    """Return a list of entry dicts (files and bundles)."""
    entries = []
    threshold = cfg["bundle_file_threshold"]

    def add_file(path):
        name = os.path.basename(path)
        if name.lower() in SKIP_FILES or name.startswith("~$"):
            return
        try:
            st = os.stat(path)
        except OSError:
            return
        ext = os.path.splitext(name)[1].lower()
        entries.append({
            "path": path, "rel": os.path.relpath(path, root), "name": name, "kind": "file",
            "ext": ext, "size": st.st_size, "mtime": st.st_mtime, "category": ext_category(ext),
        })

    def handle_dir(path):
        s = survey(path)
        if s["total"] == 0:
            return
        bundle, cat = classify_dir(s, threshold)
        if bundle:
            entries.append({
                "path": path, "rel": os.path.relpath(path, root), "name": os.path.basename(path),
                "kind": "bundle", "ext": "", "size": s["size"], "mtime": s["mtime"] + s["total"],
                "category": cat, "survey": s,
            })
            return
        try:
            children = sorted(os.scandir(path), key=lambda e: e.name.lower())
        except OSError:
            return
        for e in children:
            if e.is_symlink():
                continue
            if e.is_file():
                add_file(e.path)
            elif e.is_dir() and e.name.lower() not in SKIP_DIRS:
                handle_dir(e.path)

    for e in sorted(os.scandir(root), key=lambda e: e.name.lower()):
        if e.is_symlink():
            continue
        if e.is_file():
            add_file(e.path)
        elif e.is_dir():
            handle_dir(e.path)
    return entries
