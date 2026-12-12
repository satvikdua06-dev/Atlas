"""Local web server. Binds to 127.0.0.1 only; rejects foreign Host headers and cross-site API calls."""
import json
import os
import secrets
import shutil
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import commands, config, db, headings, speech
from .config import BASE
from .engine import Engine

WEB = BASE / "web"
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "application/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/graph.js": ("graph.js", "application/javascript; charset=utf-8"),
          "/organiser.js": ("organiser.js", "application/javascript; charset=utf-8"),
          "/fixing.js": ("fixing.js", "application/javascript; charset=utf-8"),
          "/voice.js": ("voice.js", "application/javascript; charset=utf-8"),
          "/tour.js": ("tour.js", "application/javascript; charset=utf-8")}


def serve(cfg, log, open_browser=True):
    server, url = make_server(cfg, log)
    log(f"File Atlas running at {url}  (local only - Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


VIEWABLE = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}   # never .svg/.html: they can run scripts


def ui_version():
    """Changes whenever a file of the interface changes, so an open window can reload itself."""
    return str(int(sum((WEB / f).stat().st_mtime for f, _ in STATIC.values() if (WEB / f).exists())))


def make_server(cfg, log, initial_scan=False):
    """Build the HTTP server (not started). initial_scan: pick up changes made since the last run right away."""
    eng = Engine(cfg)
    port = cfg["port"]
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    file_token = secrets.token_urlsafe(18)       # links to files only work for this run of the app
    state = {"busy": False, "log": [], "last": None, "ocr": False, "stop_ocr": False, "describing": False,
             "stop_describe": False}
    job_lock = threading.Lock()

    def plog(msg):
        log(msg)
        state["log"].append(time.strftime("%H:%M:%S ") + msg)
        del state["log"][:-300]

    from .models import ensure_loaded

    def waiting_for_guide():
        """A brand-new install reads nothing until the welcome guide has asked which folder to organise."""
        return not cfg.get("setup_done") and eng.con.execute("SELECT 1 FROM items LIMIT 1").fetchone() is None

    def boot():
        ensure_loaded(cfg, plog)                # the first read waits for the AI engine to be up
        if initial_scan and not waiting_for_guide():
            run_job()
    threading.Thread(target=boot, daemon=True).start()

    vision_lock = threading.Lock()

    def run_vision(ocr_all=False, describe_all=False):
        """Read scanned pages and describe images in their own thread, so indexing new downloads never waits for
        them. Afterwards the structure and organiser are refreshed (taking the index lock briefly)."""
        if not vision_lock.acquire(blocking=False):
            return False

        def work():
            from .ocr import pending as ocr_pending, run_ocr
            from .structure import build
            from .organise import organise
            from . import describe
            try:
                con = db.connect(cfg["db_path"])
                read_scans, describe_images = ocr_all, describe_all
                while True:
                    did = False
                    if read_scans and not state["stop_ocr"] and ocr_pending(con, cfg):
                        state["ocr"] = True
                        try:
                            if run_ocr(cfg, con, plog, stop=lambda: state["stop_ocr"]):
                                did = True
                                with job_lock:
                                    build(cfg, con, plog)
                                    organise(cfg, con, plog)
                        finally:
                            state["ocr"] = False
                    if describe_images and not state["stop_describe"] and describe.pending(con):
                        state["describing"] = True
                        try:
                            if describe.run_describe(cfg, con, plog, stop=lambda: state["stop_describe"]):
                                did = True
                                with job_lock:
                                    organise(cfg, con, plog)
                        finally:
                            state["describing"] = False
                    # new scans / images may have arrived meanwhile: carry on with them if reading is automatic
                    if not did or not cfg.get("auto_ocr") or state["stop_ocr"] or state["stop_describe"]:
                        break
                    read_scans = bool(ocr_pending(con, cfg)) and read_scans
                    describe_images = bool(describe.pending(con))
                    if not (read_scans or describe_images):
                        break
                con.close()
            except Exception as e:  # keep the server alive
                plog(f"Error while reading scans / images: {type(e).__name__}: {e}")
            finally:
                state["stop_ocr"] = state["stop_describe"] = False
                vision_lock.release()

        threading.Thread(target=work, daemon=True).start()
        return True

    def run_job(force_structure=False, ocr=None, describe_images=None):
        """Index (+ structure) and organise; then hand scanned pages / images to the reading thread.
        ocr=True: read all pending scans; None: only if auto_ocr and the index found new ones.
        describe_images=True: describe all waiting images; None: only if auto_ocr and some are waiting."""
        if not job_lock.acquire(blocking=False):
            return False

        def job():
            from .indexer import index
            from .ocr import pending
            from .structure import build
            from .organise import organise
            from . import describe
            state["busy"] = True
            want = (False, False)
            try:
                con = db.connect(cfg["db_path"])
                before = {r["id"] for r in pending(con, cfg)}
                changed = index(cfg, con, plog)
                if changed or force_structure:
                    build(cfg, con, plog)
                organise(cfg, con, plog)
                new_scans = {r["id"] for r in pending(con, cfg)} - before
                want = (bool(ocr or (ocr is None and cfg.get("auto_ocr") and new_scans)),
                        bool(describe.pending(con)) and bool(describe_images or (describe_images is None
                                                                                 and cfg.get("auto_ocr"))))
                con.close()
            except Exception as e:  # keep the server alive
                plog(f"Error during indexing: {type(e).__name__}: {e}")
            finally:
                state["busy"] = False
                state["last"] = time.time()
                job_lock.release()
            if any(want):
                run_vision(*want)

        threading.Thread(target=job, daemon=True).start()
        return True

    def watcher():
        """New, changed or deleted files are picked up within seconds (once a download has finished);
        a full check still runs every watch_minutes as a safety net."""
        from .watch import FolderWatcher
        if not cfg.get("watch_seconds") and not cfg.get("watch_minutes"):
            return
        w = FolderWatcher(cfg)
        last_full = time.time()
        while True:
            every = cfg.get("watch_seconds") or 0          # read each time: Settings can change it
            full = (cfg.get("watch_minutes") or 0) * 60
            time.sleep(every or 30)
            if waiting_for_guide():
                continue
            if every and w.poll():
                if run_job():
                    plog("New or changed files in the folder - updating the index")
                    w.accept()
                    last_full = time.time()
                continue
            if full and time.time() - last_full >= full and run_job():
                last_full = time.time()

    threading.Thread(target=watcher, daemon=True).start()

    whisper = speech.Whisper(cfg)
    mjob = {"running": False, "set": None, "file": "", "done": 0, "total": 0, "error": "", "stop": False}

    def models_payload():
        from . import modelstore
        builtin = cfg.get("ai_backend") == "builtin"
        return {"backend": cfg.get("ai_backend"), "chosen": cfg.get("model_set"),
                "sets": modelstore.status(cfg["models_dir"]) if builtin else {},
                "recommended": modelstore.recommend(modelstore.detect_devices(cfg)) if builtin else None,
                "job": {k: v for k, v in mjob.items() if k != "stop"}}

    def download_models(set_id):
        from . import localai, modelstore
        from .llm import LLM
        from .models import ensure_loaded
        files = [f for f in modelstore.set_files(set_id) if not modelstore.present(cfg["models_dir"], f)]
        mjob.update(running=True, set=set_id, error="", stop=False, total=sum(f["size"] for f in files), done=0)
        base = 0
        try:
            for f in files:
                mjob["file"] = f["file"]
                modelstore.fetch(f, cfg["models_dir"], lambda d, t, b=base: mjob.update(done=b + d),
                                 lambda: mjob["stop"])
                base += f["size"]
            config.save_settings({"model_set": set_id})
            config.apply_model_set(cfg, set_id)
            localai.stop_all()
            eng.llm = LLM(cfg, eng.con)
            eng._llm_status = None
            ensure_loaded(cfg, plog)
            run_job()
        except modelstore.Cancelled:
            mjob["error"] = "Download paused. Start it again to continue where it stopped."
        except (modelstore.DownloadError, OSError, ValueError) as e:
            mjob["error"] = str(e)
        finally:
            mjob.update(running=False, file="")

    def settings_payload():
        empty = eng.con.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
        return {"values": {k: cfg.get(k) for k in config.SETTINGS}, "needs_restart_keys": ["port"],
                "index_empty": empty, "voice": speech.available(cfg)}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                             "connect-src 'self'")
            self.end_headers()
            self.wfile.write(data)

        def _guard(self, path):
            if self.headers.get("Host") not in allowed_hosts:
                self._send(403, {"error": "bad host"})
                return False
            if path.startswith("/api/") and self.headers.get("X-Atlas") != "1":
                self._send(403, {"error": "missing header"})
                return False
            return True

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}

        def _file(self, path):
            """Stream a PDF or image for the in-app viewer: /file/<token>/<item id>."""
            parts = path.split("/")
            if len(parts) != 4 or not secrets.compare_digest(parts[2], file_token):
                return self._send(403, {"error": "bad link"})
            try:
                item_id = int(parts[3])
            except ValueError:
                return self._send(404, {"error": "not found"})
            with eng.lock:
                r = eng.con.execute("SELECT path, ext, kind, kind_id FROM items WHERE id=?", (item_id,)).fetchone()
            if not r or r["kind"] != "file":
                return self._send(404, {"error": "not found"})
            if r["kind_id"] == headings.PROTECTED:
                return self._send(403, {"error": "protected file"})
            ctype = VIEWABLE.get((r["ext"] or "").lower())
            if not ctype:
                return self._send(415, {"error": "can't be shown in the app"})
            try:
                f = open(r["path"], "rb")
            except OSError:
                return self._send(404, {"error": "file no longer exists"})
            with f:
                size = os.fstat(f.fileno()).st_size
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition", "inline")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                try:
                    shutil.copyfileobj(f, self.wfile, 1024 * 1024)
                except (BrokenPipeError, ConnectionResetError):
                    pass          # the viewer was closed mid-way

        def do_GET(self):
            u = urlparse(self.path)
            if not self._guard(u.path):
                return
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path.startswith("/file/"):
                return self._file(u.path)
            try:
                if u.path in STATIC:
                    fname, ctype = STATIC[u.path]
                    return self._send(200, (WEB / fname).read_bytes(), ctype)
                if u.path == "/api/status":
                    return self._send(200, {**eng.stats(), "busy": state["busy"], "log": state["log"][-40:],
                                            "last": state["last"], "ocr_running": state["ocr"],
                                            "describing": state["describing"], "file_token": file_token,
                                            "ui_version": ui_version()})
                if u.path == "/api/settings":
                    return self._send(200, settings_payload())
                if u.path == "/api/models":
                    return self._send(200, models_payload())
                if u.path == "/api/real":
                    from . import realfolders
                    return self._send(200, {"folders": realfolders.real_folders(eng.con),
                                            "batches": realfolders.batches(eng.con)})
                if u.path == "/api/search":
                    return self._send(200, eng.search(qs.get("q", ""), limit=int(qs.get("limit", 40))))
                if u.path == "/api/tree":
                    return self._send(200, eng.tree())
                if u.path == "/api/smart":
                    return self._send(200, eng.smart(qs.get("key", "")))
                if u.path == "/api/rules":
                    return self._send(200, eng.organiser("rules"))
                if u.path == "/api/headings":
                    return self._send(200, eng.organiser("headings_api"))
                if u.path == "/api/graph":
                    return self._send(200, eng.graph(qs.get("scope", "courses")))
                if u.path == "/api/item":
                    r = eng.item(int(qs.get("id", 0)))
                    return self._send(200 if r else 404, r or {"error": "not found"})
                self._send(404, {"error": "not found"})
            except Exception as e:
                self._send(500, {"error": f"{type(e).__name__}: {e}"})

        def do_POST(self):
            u = urlparse(self.path)
            if not self._guard(u.path):
                return
            try:
                if u.path == "/api/voice":           # raw WAV from the microphone, kept in memory only
                    n = int(self.headers.get("Content-Length") or 0)
                    if not 0 < n <= 8_000_000:
                        return self._send(400, {"error": "Recording too long or empty."})
                    wav = self.rfile.read(n)
                    if not speech.available(cfg):
                        return self._send(200, {"error": "Voice isn't set up on this computer yet."})
                    try:
                        return self._send(200, {"text": whisper.transcribe(wav)})
                    except (ValueError, RuntimeError, OSError) as e:
                        return self._send(200, {"error": f"Couldn't hear that ({e})."})
                body = self._body()
                if u.path == "/api/command":
                    if body.get("do"):
                        try:
                            return self._send(200, commands.do(eng, body.get("action"), body.get("items") or [],
                                                               body.get("target") or {}))
                        except ValueError as e:
                            return self._send(200, {"error": str(e)})
                    return self._send(200, commands.interpret(eng, str(body.get("text", ""))))
                if u.path == "/api/ask":
                    return self._send(200, eng.ask(str(body.get("q", ""))))
                if u.path == "/api/ask_stream":
                    # newline-delimited JSON: results first, then answer pieces as they are generated
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    try:
                        for ev in eng.ask_stream(str(body.get("q", ""))):
                            self.wfile.write((json.dumps(ev) + "\n").encode("utf-8"))
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    self.close_connection = True
                    return
                if u.path in ("/api/open", "/api/reveal"):
                    ok = eng.open(int(body.get("id", 0)), reveal=u.path.endswith("reveal"))
                    return self._send(200 if ok else 404, {"ok": ok})
                if u.path == "/api/ocr":
                    if body.get("stop"):
                        if state["ocr"] or state["busy"] or vision_lock.locked():
                            state["stop_ocr"] = True
                        return self._send(200, {"stopping": True})
                    return self._send(200, {"started": run_job(ocr=True)})
                if u.path == "/api/category":
                    return self._send(200, eng.organiser("set_category", int(body["item"]), body["kind_id"],
                                                         remember=bool(body.get("remember")), rule=body.get("rule"),
                                                         exclude=[int(x) for x in body.get("exclude") or []]))
                if u.path == "/api/order":
                    return self._send(200, eng.organiser("set_order", str(body["container"]),
                                                         [int(x) for x in body.get("items") or []]))
                if u.path == "/api/course":
                    unit = body.get("unit")
                    return self._send(200, eng.organiser("set_course", int(body["item"]),
                                                         int(body["subject"]) if body.get("subject") else None,
                                                         int(unit) if unit not in (None, "") else None,
                                                         remember=bool(body.get("remember"))))
                if u.path == "/api/topics":
                    return self._send(200, eng.organiser("set_topics", int(body["item"]), body.get("add") or [],
                                                         [int(x) for x in body.get("remove") or []],
                                                         remember=bool(body.get("remember")), rule=body.get("rule")))
                if u.path == "/api/propose_rule":
                    from .learning import suggest_rule
                    with eng.lock:
                        return self._send(200, {"rule": suggest_rule(eng.con, int(body["item"]), body["target_type"],
                                                                     str(body["target"]))})
                if u.path == "/api/preview":
                    from .learning import preview
                    with eng.lock:
                        target = str(body["target"])
                        if body["target_type"] == "course":       # 'subject node id|unit' -> stable 'key|unit'
                            from .courses import subject_key
                            sid, _, unit = target.partition("|")
                            node = eng.con.execute("SELECT name, code FROM nodes WHERE id=?", (int(sid),)).fetchone()
                            target = f"{subject_key(node)}|{unit}" if node else target
                        return self._send(200, {"items": preview(eng.con, int(body["item"]), body["target_type"],
                                                                 target)})
                if u.path == "/api/rules":
                    return self._send(200, eng.organiser("rules", body))
                if u.path == "/api/headings":
                    return self._send(200, eng.organiser("headings_api", body))
                if u.path == "/api/suggestion":
                    return self._send(200, eng.organiser("suggestion", int(body["id"]), body["action"], body.get("name")))
                if u.path == "/api/conflict":
                    return self._send(200, eng.organiser("conflict", int(body["item"]), body["action"]))
                if u.path == "/api/describe":
                    if body.get("stop"):
                        if state["describing"] or state["busy"] or vision_lock.locked():
                            state["stop_describe"] = True
                        return self._send(200, {"stopping": True})
                    return self._send(200, {"started": run_job(describe_images=True)})
                if u.path == "/api/settings":
                    try:
                        new = config.save_settings(body.get("changes") or {})
                    except ValueError as e:
                        return self._send(200, {"error": str(e)})
                    changed = {k for k in body["changes"] if cfg.get(k) != new.get(k)}
                    for k in body["changes"]:                 # only what was changed: engine ports stay as they are
                        cfg[k] = new[k]
                    if changed & {"llm_base_url", "chat_model", "embed_model", "vision_model"}:
                        from .llm import LLM
                        eng.llm = LLM(cfg, eng.con)
                        eng._llm_status = None
                    if changed & {"root", "max_read_mb", "private_words"}:
                        run_job()
                    return self._send(200, {"ok": True, **settings_payload()})
                if u.path == "/api/models":
                    from . import modelstore
                    if body.get("action") == "cancel":
                        mjob["stop"] = True
                        return self._send(200, {"ok": True})
                    if body.get("action") == "download" and body.get("set") in modelstore.SETS:
                        if not mjob["running"] and cfg.get("ai_backend") == "builtin":
                            threading.Thread(target=download_models, args=(body["set"],), daemon=True).start()
                            mjob["running"] = True
                        return self._send(200, models_payload())
                    return self._send(400, {"error": "unknown action"})
                if u.path == "/api/real":
                    from . import realfolders
                    act = body.get("action")
                    try:
                        if act == "plan":
                            return self._send(200, realfolders.plan(eng, body["container"], body.get("dest")))
                        if state["busy"]:
                            return self._send(200, {"error": "Atlas is updating its list right now. Try again in a moment."})
                        with eng.lock:
                            if act == "run":
                                return self._send(200, realfolders.run(eng, body["container"], body["dest"],
                                                                       body.get("choices") or {}))
                            if act == "undo":
                                return self._send(200, realfolders.undo(eng, int(body["batch"])))
                    except ValueError as e:
                        return self._send(200, {"error": str(e)})
                    return self._send(400, {"error": "unknown action"})
                if u.path == "/api/reindex":
                    started = run_job(force_structure=bool(body.get("structure")))
                    return self._send(200, {"started": started})
                self._send(404, {"error": "not found"})
            except Exception as e:
                self._send(500, {"error": f"{type(e).__name__}: {e}"})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return server, f"http://127.0.0.1:{port}/"
