"""Keep the chat + embedding models resident in LM Studio.

LM Studio's JIT loading keeps only one auto-loaded model at a time, so alternating between the
embedding model (to read your question) and the chat model (to answer) reloads ~5 GB on every
question. Loading both explicitly with the `lms` CLI keeps them in memory together.
"""
import os
import shutil
import subprocess
from urllib.parse import urlparse


def find_lms():
    p = shutil.which("lms")
    if p:
        return p
    cand = os.path.join(os.path.expanduser("~"), ".lmstudio", "bin", "lms.exe" if os.name == "nt" else "lms")
    return cand if os.path.exists(cand) else None


def _run(args, timeout=300):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=flags)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def ensure_loaded(cfg, log=print):
    """Load chat + embedding models with no idle timeout. Safe to call repeatedly."""
    if cfg.get("ai_backend") == "builtin":
        from . import localai
        return localai.ensure(cfg, log)
    if urlparse(cfg["llm_base_url"]).port != 1234:
        return  # Ollama: set OLLAMA_KEEP_ALIVE=-1 and OLLAMA_MAX_LOADED_MODELS=2 instead
    lms = find_lms()
    if not lms:
        log("LM Studio CLI (lms) not found - load the chat and embedding models manually in LM Studio.")
        return
    try:
        _, ps = _run([lms, "ps"], timeout=30)
        wanted = [(cfg["embed_model"], []), (cfg["chat_model"], ["-c", str(cfg.get("chat_context", 8192))])]
        for model, extra in wanted:
            if model in ps:
                continue
            log(f"Loading {model} into LM Studio (kept in memory for fast answers)...")
            code, out = _run([lms, "load", model, "--gpu", "max", "-y", *extra])
            if code != 0:
                log(f"Could not load {model}: {out.strip()[-300:]}")
    except (OSError, subprocess.SubprocessError) as e:
        log(f"Could not talk to LM Studio CLI: {e}")
