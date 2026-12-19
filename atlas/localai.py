"""The built-in AI engine: llama.cpp's llama-server, started and stopped by Atlas on 127.0.0.1.

Two engine processes run: one for chat (sorting, Ask AI) and one for search embeddings. Image work swaps the chat
process for the vision model and swaps back afterwards. The processes are tied to Atlas with a Windows job object,
so they close when Atlas closes, even if it crashes.
"""
import os
import socket
import subprocess
import threading
import time
import urllib.request

_lock = threading.Lock()
_procs = {}            # role -> Popen
_job = [None]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _tie_to_atlas(proc):
    """Windows: put the engine in a job object that is closed (and the engine killed) when Atlas exits."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        if _job[0] is None:
            job = k32.CreateJobObjectW(None, None)

            class Limits(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class IoCounters(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

            class Extended(ctypes.Structure):
                _fields_ = [("Basic", Limits), ("Io", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]
            info = Extended()
            info.Basic.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            _job[0] = job
        h = k32.OpenProcess(0x1F0FFF, False, proc.pid)
        k32.AssignProcessToJobObject(_job[0], h)
        k32.CloseHandle(h)
    except Exception:
        pass


def args_for(cfg, role):
    """Command line for one engine process. role: 'chat', 'embed' or 'vision'."""
    m = cfg["model_paths"]
    exe = cfg["llama_server"]
    n = int(cfg.get("parallel_answers", 1))
    common = ["--host", "127.0.0.1", "--no-webui", "-ngl", "99"]
    if role == "embed":         # with several people, a search doesn't wait behind Atlas reading new files
        k = 2 if n > 1 else 1
        return [exe, "-m", m["embed"], "--port", str(cfg["embed_port"]), "-a", cfg["embed_model"], "--embeddings",
                "--pooling", "mean", "-c", str(2048 * k), "-b", "2048", "-ub", "2048", "-np", str(k), *common]
    if role == "vision":
        return [exe, "-m", m["vision"], "--mmproj", m["mmproj"], "--port", str(cfg["chat_port"]), "-a",
                cfg["vision_model"], "-c", "4096", "-np", "1", *common]
    ctx = int(cfg.get("chat_context", 8192))
    if n == 1:
        return [exe, "-m", m["chat"], "--port", str(cfg["chat_port"]), "-a", cfg["chat_model"],
                "-c", str(ctx), "-np", "1", *common]
    # One copy of the model works on everyone's questions together: a slot per person plus one for Atlas's own
    # sorting, all drawing on one shared memory pool so a long question can use what a short one leaves free.
    return [exe, "-m", m["chat"], "--port", str(cfg["chat_port"]), "-a", cfg["chat_model"],
            "-c", str(ctx + 2048 * n), "-np", str(n + 1), "--kv-unified", *common]


def _healthy(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def _start(cfg, role, log):
    port = cfg["embed_port"] if role == "embed" else cfg["chat_port"]
    if not all(os.path.exists(p) for p in [cfg["llama_server"]] + [cfg["model_paths"].get(k, "") for k in
                                                                    (("vision", "mmproj") if role == "vision" else (role,))]):
        log("The AI models aren't downloaded yet - open Settings to get them.")
        return False
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    logf = open(os.path.join(cfg["data_path"], f"engine-{role}.log"), "ab")
    p = subprocess.Popen(args_for(cfg, role), stdout=logf, stderr=subprocess.STDOUT, creationflags=flags)
    _tie_to_atlas(p)
    _procs[role] = p
    for _ in range(600):                      # a big model can take a minute to load
        if p.poll() is not None:
            log(f"The {role} engine stopped while starting (see engine-{role}.log).")
            return False
        if _healthy(port):
            return True
        time.sleep(0.25)
    log(f"The {role} engine is taking too long to start.")
    return False


def _stop(role):
    p = _procs.pop(role, None)
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            p.kill()


def ensure(cfg, log=print):
    """Start the chat and search engines if they aren't running (safe to call again)."""
    with _lock:
        for role in ("embed", "chat"):
            p = _procs.get(role)
            if p is None or p.poll() is not None:
                if role == "chat" and "vision" in _procs:
                    continue
                if _start(cfg, role, log):
                    log(f"Built-in AI {role} engine ready")


def to_vision(cfg, log=print):
    with _lock:
        if "vision" in _procs and _procs["vision"].poll() is None:
            return True
        _stop("chat")
        log("Loading the image model (Ask AI pauses while images are read)")
        return _start(cfg, "vision", log)


def back_to_chat(cfg, log=print):
    with _lock:
        _stop("vision")
        ok = _start(cfg, "chat", log)
    if ok:
        log("Chat model back - Ask AI available again")
    return ok


def stop_all():
    with _lock:
        for role in list(_procs):
            _stop(role)
