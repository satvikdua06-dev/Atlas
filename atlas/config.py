"""Configuration loading. Refuses non-local AI endpoints so nothing leaves the machine."""
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

FROZEN = bool(getattr(sys, "frozen", False))          # running as the installed app (PyInstaller build)
# BASE: the program's own files (web pages, engines). DATA: the person's settings, index and models.
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FileAtlas" if FROZEN else BASE
SHARED = False          # the shared profile (python app.py --shared): its own folder, index and settings


def use_shared():
    global SHARED
    SHARED = True


def shared_dir():
    return DATA / "shared"


def mode_path():
    """Which Atlas (personal or shared) was used last, so the app reopens as that one."""
    return DATA / "data" / "last_mode.txt"


def remember_mode(mode):
    mode_path().parent.mkdir(parents=True, exist_ok=True)
    mode_path().write_text("shared" if mode == "shared" else "personal", encoding="utf-8")


def choose_mode(argv):
    """--shared / --personal always win; otherwise the one used last; the personal Atlas the first time."""
    if "--shared" in argv:
        return "shared"
    if "--personal" in argv:
        return "personal"
    try:
        return "shared" if mode_path().read_text(encoding="utf-8").strip() == "shared" else "personal"
    except OSError:
        return "personal"


SHARED_DEFAULTS = {"port": 8781, "root": "~/Documents/AtlasShared", "ai_backend": "builtin", "shared": True,
                   "parallel_answers": 4, "setup_done": True}   # its folder and AI are already set: no welcome guide

DEFAULTS = {
    "root": "~/Downloads",
    "data_dir": "data",
    "llm_base_url": "http://127.0.0.1:1234/v1",
    "chat_model": "qwen2.5-7b-instruct-1m",
    "embed_model": "text-embedding-nomic-embed-text-v1.5",
    "port": 8765,
    "watch_minutes": 10,
    "watch_seconds": 8,
    "max_read_mb": 300,          # bigger files (games, disk images) are listed by name and size only
    "max_pdf_pages": 800,
    "max_text_chars": 400000,
    "bundle_file_threshold": 150,
    "subject_similarity_threshold": 0.79,
    "subject_similarity_margin": 0.04,
    "unit_similarity_threshold": 0.8,
    "cluster_threshold": 0.84,
    "similar_edge_threshold": 0.82,
    "vision_model": "google/gemma-4-12b-qat",
    "ocr_max_pages": 80,
    "auto_ocr": True,
    "allow_remote_llm": False,
    "private_words": [],
    "whisper_server": "tools/whisper/whisper-server.exe",   # speech to text (relative paths: inside this folder)
    "whisper_model": "models/ggml-base.bin",
    "voice_language": "en",
    "ai_backend": "lmstudio",            # "builtin": Atlas runs its own engine (the installed app); "lmstudio"
    "model_set": "standard",
    "setup_done": False,
    "tour_done": False,                  # the guided tour was finished, skipped or declined
    "share_enabled": True,               # shared profile: other devices on the network may sign in
    "lan_port": 8780,
    "auto_accept_uploads": False,        # shared profile: uploads go in at once instead of waiting for the admin
    "upload_max_mb": 500,
    "parallel_answers": 1,               # questions the AI works on together (the shared profile uses 4)
}

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def apply_model_set(cfg, set_id):
    """Point the built-in engine at a model set (keeps the engine ports)."""
    from . import modelstore
    mp = modelstore.paths(cfg["models_dir"], set_id)
    cfg.update(model_set=set_id, model_paths=mp, chat_model=mp["chat_name"], embed_model=mp["embed_name"],
               vision_model=mp["vision_name"], whisper_model=mp["whisper"])


def _builtin(cfg):
    """Atlas's own engine: model files from the chosen set, engine programs shipped with Atlas, free local ports."""
    from . import localai, modelstore
    models_dir = cfg.get("models_dir") or str(DATA / "models")
    set_id = cfg.get("model_set") if cfg.get("model_set") in modelstore.SETS else "standard"
    cfg.update(models_dir=models_dir, llama_server=str(BASE / "tools" / "llama" / "llama-server.exe"),
               whisper_server=str(BASE / "tools" / "whisper" / "whisper-server.exe"),
               chat_port=localai.free_port(), embed_port=localai.free_port())
    apply_model_set(cfg, set_id)
    while cfg["embed_port"] == cfg["chat_port"]:
        cfg["embed_port"] = localai.free_port()
    cfg["llm_base_url"] = f"http://127.0.0.1:{cfg['chat_port']}/v1"
    cfg["embed_base_url"] = f"http://127.0.0.1:{cfg['embed_port']}/v1"


def _int_between(lo, hi):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            return f"must be a whole number from {lo} to {hi}"
    return check


def _folder(v):
    if not isinstance(v, str) or not os.path.isdir(os.path.expandvars(os.path.expanduser(v))):
        return "must be a folder that exists on this computer"


def _local_url(v):
    if not isinstance(v, str) or urlparse(v).hostname not in LOCAL_HOSTS:
        return "must be an address on this computer (127.0.0.1 or localhost)"


def _words(v):
    if not isinstance(v, list) or not all(isinstance(w, str) and 2 <= len(w.strip()) <= 40 for w in v):
        return "must be a list of words, each 2 to 40 letters long"


def _text(v):
    if not isinstance(v, str) or not v.strip():
        return "must not be empty"


def _bool(v):
    if not isinstance(v, bool):
        return "must be on or off"


# What the Settings screen may change, each with its check (returns a message when the value is wrong).
SETTINGS = {
    "root": _folder, "max_read_mb": _int_between(10, 100000), "watch_seconds": _int_between(3, 3600),
    "auto_ocr": _bool, "private_words": _words, "llm_base_url": _local_url, "chat_model": _text,
    "embed_model": _text, "vision_model": _text, "setup_done": _bool, "tour_done": _bool,
    "ai_backend": lambda v: None if v in ("builtin", "lmstudio") else "must be 'builtin' or 'lmstudio'",
    "model_set": lambda v: None if v in ("standard", "best") else "must be Standard or Best quality",
    "share_enabled": _bool, "lan_port": _int_between(1024, 65535), "auto_accept_uploads": _bool,
    "upload_max_mb": _int_between(1, 4000), "parallel_answers": _int_between(1, 8),
}
LABELS = {"root": "Folder to organise", "max_read_mb": "Large-file limit", "watch_seconds": "Check for new files",
          "auto_ocr": "Read scans automatically", "private_words": "Private words", "llm_base_url": "AI server address",
          "chat_model": "Chat model", "embed_model": "Search model", "vision_model": "Image model",
          "setup_done": "Welcome guide", "tour_done": "Guided tour", "share_enabled": "Share on the network",
          "lan_port": "Network port", "auto_accept_uploads": "Accept uploads automatically",
          "upload_max_mb": "Largest upload", "ai_backend": "AI engine", "model_set": "AI quality",
          "parallel_answers": "Questions answered at once"}


def settings_path():
    if SHARED:
        return shared_dir() / "settings.json"
    return DATA / "settings.json" if FROZEN else BASE / "config.local.json"


def save_settings(changes):
    """Check every change first; write nothing if any is wrong. Keeps keys the screen doesn't know about."""
    for k, v in changes.items():
        if k not in SETTINGS:
            raise ValueError(f"'{k}' can't be changed here")
        msg = SETTINGS[k](v)
        if msg:
            raise ValueError(f"{LABELS[k]} {msg}")
    if "private_words" in changes:
        changes = {**changes, "private_words": [w.strip() for w in changes["private_words"]]}
    p = settings_path()
    saved = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    saved.update(changes)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(saved, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return load()


def load():
    cfg = dict(DEFAULTS)
    if FROZEN:
        cfg.update(ai_backend="builtin", port=8770)
    # a checkout reads config.json then config.local.json; the installed app only its own settings.json
    if not FROZEN and (BASE / "config.json").exists():
        cfg.update(json.loads((BASE / "config.json").read_text(encoding="utf-8")))
    if SHARED:
        cfg.update(SHARED_DEFAULTS)
        shared_dir().mkdir(parents=True, exist_ok=True)
        own = DATA / "settings.json" if FROZEN else BASE / "config.local.json"
        try:                                    # same AI quality as the personal Atlas: those models are downloaded
            mine = json.loads(own.read_text(encoding="utf-8"))
            if mine.get("model_set") in ("standard", "best"):
                cfg["model_set"] = mine["model_set"]
        except (OSError, ValueError):
            pass
    if settings_path().exists():
        cfg.update(json.loads(settings_path().read_text(encoding="utf-8")))
    cfg["root"] = os.path.abspath(os.path.expandvars(os.path.expanduser(cfg["root"])))
    if SHARED:
        os.makedirs(cfg["root"], exist_ok=True)
    for k in ("whisper_server", "whisper_model"):
        if cfg.get(k) and not os.path.isabs(cfg[k]):
            cfg[k] = str(BASE / cfg[k])
    data = shared_dir() / "data" if SHARED else DATA / "data" if FROZEN else BASE / cfg["data_dir"]
    data.mkdir(parents=True, exist_ok=True)
    cfg["data_path"] = str(data)
    cfg["db_path"] = str(data / "atlas.db")
    if cfg.get("ai_backend") == "builtin":
        _builtin(cfg)
    from . import preflight
    preflight.set_private_words(cfg.get("private_words") or [])
    host = urlparse(cfg["llm_base_url"]).hostname
    if host not in LOCAL_HOSTS and not cfg.get("allow_remote_llm"):
        raise SystemExit(
            f"Refusing to use non-local AI server '{host}'. File Atlas only talks to "
            "models on this machine (LM Studio / Ollama on 127.0.0.1)."
        )
    return cfg
