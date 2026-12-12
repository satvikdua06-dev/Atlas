"""The AI model files the built-in engine uses, and downloading them once (with the person's OK).

Two sets: Standard runs on most laptops; Best quality wants a graphics card with about 8 GB of memory. Every file
is checked against its SHA-256 before it is used. Downloads can be resumed and cancelled. After this, Atlas never
uses the network.
"""
import hashlib
import os
import re
import urllib.request

HF = "https://huggingface.co/"

FILES = {
    "qwen3b": ("chat", "qwen2.5-3b-instruct", "Qwen2.5-3B-Instruct-Q4_K_M.gguf",
               "bartowski/Qwen2.5-3B-Instruct-GGUF/resolve/main/Qwen2.5-3B-Instruct-Q4_K_M.gguf", 1929903264,
               "9c9f56a391a3abbd5b89d0245bf6106081bcc3173119d4229235dd9d23253f94"),
    "qwen7b": ("chat", "qwen2.5-7b-instruct", "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
               "bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf", 4683074240,
               "65b8fcd92af6b4fefa935c625d1ac27ea29dcb6ee14589c55a8f115ceaaa1423"),
    "nomic": ("embed", "text-embedding-nomic-embed-text-v1.5", "nomic-embed-text-v1.5.Q8_0.gguf",
              "nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.Q8_0.gguf", 146146432,
              "3e24342164b3d94991ba9692fdc0dd08e3fd7362e0aacc396a9a5c54a544c3b7"),
    "gemma4b": ("vision", "gemma-3-4b-it", "gemma-3-4b-it-Q4_K_M.gguf",
                "ggml-org/gemma-3-4b-it-GGUF/resolve/main/gemma-3-4b-it-Q4_K_M.gguf", 2489757856,
                "882e8d2db44dc554fb0ea5077cb7e4bc49e7342a1f0da57901c0802ea21a0863"),
    "gemma4b-mm": ("mmproj", "", "gemma-3-4b-mmproj-f16.gguf",
                   "ggml-org/gemma-3-4b-it-GGUF/resolve/main/mmproj-model-f16.gguf", 851251104,
                   "8c0fb064b019a6972856aaae2c7e4792858af3ca4561be2dbf649123ba6c40cb"),
    "gemma12b": ("vision", "gemma-3-12b-it", "gemma-3-12b-it-Q4_K_M.gguf",
                 "ggml-org/gemma-3-12b-it-GGUF/resolve/main/gemma-3-12b-it-Q4_K_M.gguf", 7300574976,
                 "7bb69bff3f48a7b642355d64a90e481182a7794707b3133890646b1efa778ff5"),
    "gemma12b-mm": ("mmproj", "", "gemma-3-12b-mmproj-f16.gguf",
                    "ggml-org/gemma-3-12b-it-GGUF/resolve/main/mmproj-model-f16.gguf", 854200224,
                    "30c02d056410848227001830866e0a269fcc28aaf8ca971bded494003de9f5a5"),
    "whisper-base": ("whisper", "", "ggml-base.bin", "ggerganov/whisper.cpp/resolve/main/ggml-base.bin", 147951465,
                     "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"),
    "whisper-small": ("whisper", "", "ggml-small.bin", "ggerganov/whisper.cpp/resolve/main/ggml-small.bin", 487601967,
                      "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b"),
}
SETS = {
    "standard": {"label": "Standard", "about": "Works on most laptops.",
                 "files": ["qwen3b", "nomic", "gemma4b", "gemma4b-mm", "whisper-base"]},
    "best": {"label": "Best quality", "about": "Better sorting and answers. Needs a graphics card with 8 GB or more.",
             "files": ["qwen7b", "nomic", "gemma12b", "gemma12b-mm", "whisper-small"]},
}
DISCRETE = re.compile(r"(?i)nvidia|geforce|rtx|radeon|amd|\barc\b")


def _ssl_context():
    """Checks the download server's certificate against Windows' list and the bundled certifi list. A fresh Windows
    only fetches some root certificates when its own programs ask, so Windows' list alone can be missing them."""
    import ssl
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(cafile=certifi.where())
    except (ImportError, OSError):
        pass
    return ctx


class DownloadError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


def spec(fid):
    role, name, fname, path, size, sha = FILES[fid]
    return {"id": fid, "key": role, "name": name, "file": fname, "url": HF + path, "size": size, "sha256": sha}


def set_files(set_id):
    return [spec(f) for f in SETS[set_id]["files"]]


def present(models_dir, s):
    p = os.path.join(models_dir, s["file"])
    return os.path.exists(p) and os.path.getsize(p) == s["size"]


def status(models_dir):
    out = {}
    for sid, st in SETS.items():
        files = set_files(sid)
        missing = [f for f in files if not present(models_dir, f)]
        out[sid] = {"label": st["label"], "about": st["about"], "size": sum(f["size"] for f in files),
                    "to_download": sum(f["size"] for f in missing), "ready": not missing}
    return out


def paths(models_dir, set_id):
    """{'chat': path, 'embed': path, 'vision': path, 'mmproj': path, 'whisper': path} and model names."""
    out = {}
    for f in set_files(set_id):
        out[f["key"]] = os.path.join(models_dir, f["file"])
        if f["name"]:
            out[f["key"] + "_name"] = f["name"]
    return out


def parse_devices(text):
    return [(m.group(1).strip(), int(m.group(2))) for m in re.finditer(r"^\s*\w+\d+:\s*(.+?)\s*\((\d+) MiB", text, re.M)]


def recommend(devices):
    return "best" if any(DISCRETE.search(n) and mib >= 7000 for n, mib in devices) else "standard"


def fetch(s, models_dir, progress, cancelled, chunk=1 << 20):
    """Download one file to models_dir, resuming a .part file, and check its SHA-256 before keeping it."""
    os.makedirs(models_dir, exist_ok=True)
    final = os.path.join(models_dir, s["file"])
    part = final + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if have > s["size"]:
        os.remove(part)
        have = 0
    h = hashlib.sha256()
    if have:
        with open(part, "rb") as f:
            for b in iter(lambda: f.read(chunk), b""):
                h.update(b)
    if have < s["size"]:
        req = urllib.request.Request(s["url"], headers={"Range": f"bytes={have}-", "User-Agent": "FileAtlas"})
        try:
            r = urllib.request.urlopen(req, timeout=60, context=_ssl_context() if s["url"].startswith("https") else None)
        except OSError as e:
            raise DownloadError(f"Couldn't reach the download server ({e}).") from e
        with r, open(part, "ab" if r.status == 206 else "wb") as out:
            if r.status != 206 and have:
                have, h = 0, hashlib.sha256()
            while True:
                if cancelled():
                    raise Cancelled()
                b = r.read(chunk)
                if not b:
                    break
                out.write(b)
                h.update(b)
                have += len(b)
                progress(have, s["size"])
    if h.hexdigest() != s["sha256"]:
        os.remove(part)
        raise DownloadError(f"{s['file']} didn't download correctly (checksum mismatch). Please try again.")
    os.replace(part, final)
    progress(s["size"], s["size"])


_devices = [None]


def detect_devices(cfg):
    """Graphics devices the engine can use, as (name, MiB). Asked once from the bundled llama-server."""
    if _devices[0] is None:
        import subprocess
        try:
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            out = subprocess.run([cfg["llama_server"], "--list-devices"], capture_output=True, text=True,
                                 timeout=60, creationflags=flags)
            _devices[0] = parse_devices((out.stdout or "") + (out.stderr or ""))
        except (OSError, subprocess.SubprocessError, KeyError):
            _devices[0] = []
    return _devices[0]
