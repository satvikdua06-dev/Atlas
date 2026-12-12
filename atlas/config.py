"""Configuration loading. Refuses non-local AI endpoints so nothing leaves the machine."""
import json
import os
from pathlib import Path
from urllib.parse import urlparse

BASE = Path(__file__).resolve().parent.parent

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
    "setup_done": False,
}

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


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
    "embed_model": _text, "vision_model": _text, "setup_done": _bool,
}
LABELS = {"root": "Folder to organise", "max_read_mb": "Large-file limit", "watch_seconds": "Check for new files",
          "auto_ocr": "Read scans automatically", "private_words": "Private words", "llm_base_url": "AI server address",
          "chat_model": "Chat model", "embed_model": "Search model", "vision_model": "Image model",
          "setup_done": "Welcome guide"}


def settings_path():
    return BASE / "config.local.json"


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
    for name in ("config.json", "config.local.json"):   # config.local.json = your private overrides (git-ignored)
        p = BASE / name
        if p.exists():
            cfg.update(json.loads(p.read_text(encoding="utf-8")))
    cfg["root"] = os.path.abspath(os.path.expandvars(os.path.expanduser(cfg["root"])))
    for k in ("whisper_server", "whisper_model"):
        if cfg.get(k) and not os.path.isabs(cfg[k]):
            cfg[k] = str(BASE / cfg[k])
    data = BASE / cfg["data_dir"]
    data.mkdir(parents=True, exist_ok=True)
    cfg["db_path"] = str(data / "atlas.db")
    from . import preflight
    preflight.set_private_words(cfg.get("private_words") or [])
    host = urlparse(cfg["llm_base_url"]).hostname
    if host not in LOCAL_HOSTS and not cfg.get("allow_remote_llm"):
        raise SystemExit(
            f"Refusing to use non-local AI server '{host}'. File Atlas only talks to "
            "models on this machine (LM Studio / Ollama on 127.0.0.1)."
        )
    return cfg
