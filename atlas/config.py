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
}

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def load():
    cfg = dict(DEFAULTS)
    for name in ("config.json", "config.local.json"):   # config.local.json = your private overrides (git-ignored)
        p = BASE / name
        if p.exists():
            cfg.update(json.loads(p.read_text(encoding="utf-8")))
    cfg["root"] = os.path.abspath(os.path.expandvars(os.path.expanduser(cfg["root"])))
    data = BASE / cfg["data_dir"]
    data.mkdir(parents=True, exist_ok=True)
    cfg["db_path"] = str(data / "atlas.db")
    host = urlparse(cfg["llm_base_url"]).hostname
    if host not in LOCAL_HOSTS and not cfg.get("allow_remote_llm"):
        raise SystemExit(
            f"Refusing to use non-local AI server '{host}'. File Atlas only talks to "
            "models on this machine (LM Studio / Ollama on 127.0.0.1)."
        )
    return cfg
