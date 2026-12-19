"""Local web server. Binds to 127.0.0.1 only; rejects foreign Host headers and cross-site API calls.

The shared profile (cfg["shared"]) adds sign-in, access levels and, when sharing is on, an HTTPS listener for
other devices on the network. Everything a non-admin may call is listed in USER_GET / USER_POST; the rest is refused."""
import json
import os
import secrets
import shutil
import ssl
import threading
import time
import webbrowser
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import access, commands, config, db, headings, speech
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
          "/tour.js": ("tour.js", "application/javascript; charset=utf-8"),
          "/people.js": ("people.js", "application/javascript; charset=utf-8"),
          "/login.js": ("login.js", "application/javascript; charset=utf-8")}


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
    threading.Thread(target=boot, daemon=True).start()       # after run_job exists: boot may need it at once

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

    # ------------------------------------------------------------ shared profile: who is asking, what they may see
    shared = bool(cfg.get("shared"))
    OWNER = {"id": 0, "username": "owner", "name": "Owner", "admin": True, "level_id": None}
    EVERYTHING = access.Scope(None, None)
    limiter = access.Limiter()
    upload_dir = Path(cfg["db_path"]).parent / "uploads"
    if shared:
        with eng.lock:
            access.ensure_schema(eng.con)
        upload_dir.mkdir(parents=True, exist_ok=True)

    def A(fn, *a, **k):
        """Run an access function on the index database (one connection, so under the engine's lock)."""
        with eng.lock:
            return fn(eng.con, *a, **k)

    def audit(user, action, detail=""):
        if shared:
            A(access.audit, user, action, detail)

    def item_names(ids):
        with eng.lock:
            return [r[0] for r in eng.con.execute(
                f"SELECT name FROM items WHERE id IN ({','.join('?' * len(ids))})", list(ids))] if ids else []

    def heading_name(kid):
        with eng.lock:
            return headings.by_id(eng.con).get(kid, {}).get("name", kid)

    def node_name(nid):
        if nid in (None, ""):
            return None
        with eng.lock:
            r = eng.con.execute("SELECT name FROM nodes WHERE id=?", (int(nid),)).fetchone()
        return r[0] if r else str(nid)

    ORGANISER_FNS = {"set_category", "set_course", "set_topics"}

    def describe_change(fn, args, kw):
        name = ", ".join(item_names([args[0]])) or "a file"
        extra = " (and remember it for similar files)" if kw.get("remember") else ""
        if kw.get("rule"):
            extra += f" — and make a rule: {kw['rule'].get('field')} {kw['rule'].get('op', '').replace('_', ' ')} " \
                     f"“{kw['rule'].get('value')}”"
        if fn == "set_category":
            return f"Put “{name}” in the category “{heading_name(args[1])}”{extra}"
        if fn == "set_course":
            if not args[1]:
                return f"Take “{name}” out of its course"
            unit = f", unit {args[2]}" if args[2] is not None else ""
            return f"Put “{name}” in the course “{node_name(args[1])}”{unit}{extra}"
        add = [a if isinstance(a, str) else node_name(a) for a in args[1]]
        rem = [node_name(a) for a in args[2]]
        parts = ([f"add it to the topic “{', '.join(add)}”"] if add else []) + \
                ([f"take it out of “{', '.join(rem)}”"] if rem else [])
        return f"For “{name}”: " + " and ".join(parts) + extra

    def run_request(req):
        """Carry out an approved change request."""
        pl = req["payload"]
        if req["kind"] == "organiser" and pl.get("fn") in ORGANISER_FNS:
            return eng.organiser(pl["fn"], *pl["args"], **pl["kw"])
        if req["kind"] == "command":
            with eng.lock:
                return commands.do(eng, pl["action"], pl["items"], pl["target"])
        raise ValueError("unknown request")

    lan = {"server": None, "error": "", "port": None}

    def lan_status():
        from . import tls
        return {"enabled": bool(cfg.get("share_enabled")), "running": lan["server"] is not None,
                "port": cfg.get("lan_port"), "error": lan["error"],
                "addresses": [f"https://{a}:{cfg.get('lan_port')}/" for a in tls.lan_addresses()]}

    def start_lan():
        """Let other devices on the network reach Atlas over HTTPS (shared profile only)."""
        from . import tls
        if lan["server"] or not shared:
            return
        try:
            cert, key = tls.ensure_cert(str(Path(cfg["db_path"]).parent / "tls"))
            ctx = tls.server_context(cert, key)
            srv = TLSServer(("0.0.0.0", int(cfg.get("lan_port") or 8780)), Handler, ctx)
        except ImportError:
            lan["error"] = "HTTPS needs the 'cryptography' package (pip install cryptography)."
            return
        except OSError as e:
            lan["error"] = f"Couldn't open network port {cfg.get('lan_port')}: {e.strerror or e}"
            return
        lan.update(server=srv, error="")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        plog(f"Sharing on the network: {', '.join(lan_status()['addresses']) or 'no network address found'}")

    def stop_lan():
        srv, lan["server"] = lan["server"], None
        if srv:
            srv.shutdown()
            srv.server_close()
            plog("Stopped sharing on the network")

    USER_GET = {"/api/status", "/api/me", "/api/settings", "/api/search", "/api/tree", "/api/smart", "/api/graph",
                "/api/item", "/api/headings", "/api/folders", "/api/mine"}
    USER_POST = {"/api/voice", "/api/command", "/api/ask", "/api/ask_stream", "/api/category", "/api/course",
                 "/api/topics", "/api/propose_rule", "/api/preview", "/api/settings", "/api/upload", "/api/logout",
                 "/api/password"}
    COOKIE = "atlas_s"

    class Handler(BaseHTTPRequestHandler):
        timeout = 120

        def log_message(self, *a):
            pass

        def setup(self):
            super().setup()
            if getattr(self.server, "tls", False):
                self.connection.settimeout(30)
                self.connection.do_handshake()          # in this connection's own thread, not the accept loop

        def _send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                             "connect-src 'self'")
            if shared:
                self.send_header("X-Frame-Options", "SAMEORIGIN")
                self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _guard(self, path):
            if not shared and self.headers.get("Host") not in allowed_hosts:
                self._send(403, {"error": "bad host"})
                return False
            if path.startswith("/api/") and self.headers.get("X-Atlas") != "1":
                self._send(403, {"error": "missing header"})
                return False
            return True

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_JSON:                        # never hold a huge request in memory (anyone on the network can send one)
                raise _TooBig()
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n > 0 else {}

        # -------------------------------------------------------- sign-in
        def _cookie(self):
            c = cookies.SimpleCookie()
            try:
                c.load(self.headers.get("Cookie") or "")
            except cookies.CookieError:
                return None
            m = c.get(COOKIE)
            return m.value if m else None

        def _set_cookie(self, token, max_age):
            secure = "; Secure" if getattr(self.server, "tls", False) else ""
            return {"Set-Cookie": f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}{secure}"}

        def _local(self):
            return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        def _can_switch(self):
            """Only the app window on this computer can close and reopen as the other Atlas."""
            return self._local() and callable(getattr(self.server, "on_switch", None))

        def _who(self, path):
            """The signed-in person (the owner when not shared); None after sending the sign-in page or a 401."""
            if not shared:
                return OWNER
            u = A(access.session_user, self._cookie())
            if u:
                return u
            if path == "/":
                self._send(200, (WEB / "login.html").read_bytes(), "text/html; charset=utf-8")
            else:
                self._send(401, {"error": "Please sign in.", "signin": True})
            return None

        def _scope(self, user):
            return EVERYTHING if user["admin"] else A(access.scope, user)

        def _sign_in(self, user):
            tok = A(access.new_session, user["id"])
            audit(user, "signed in", self.client_address[0])
            self._send(200, {"ok": True}, headers=self._set_cookie(tok, access.SESSION_HOURS * 3600))

        def _public_post(self, path):
            """Sign-in and first-time setup: the only things that work without an account."""
            if path == "/api/login":
                b = self._body()
                name, ip = str(b.get("username", "")).strip().lower(), "ip:" + self.client_address[0]
                if not limiter.allowed(name) or not limiter.allowed(ip):
                    return self._send(429, {"error": "Too many wrong tries. Wait 5 minutes and try again."})
                usr = A(access.check_password, name, str(b.get("password", "")))
                if not usr:
                    limiter.failed(name)
                    limiter.failed(ip)
                    audit({"username": name or "-"}, "sign-in failed", self.client_address[0])
                    return self._send(200, {"error": "That name and password don't match."})
                limiter.ok(name)
                if usr["must_change"]:
                    new = b.get("new_password")
                    if not new:
                        return self._send(200, {"must_change": True})
                    if new == b.get("password"):
                        return self._send(200, {"must_change": True, "error": "Choose a password different "
                                                "from the temporary one."})
                    try:
                        A(access.set_password, usr["id"], str(new))
                    except ValueError as e:
                        return self._send(200, {"must_change": True, "error": str(e)})
                return self._sign_in(usr)
            if path == "/api/setup":
                if A(access.user_count):
                    return self._send(403, {"error": "Atlas already has an admin."})
                if not self._local():
                    return self._send(403, {"error": "The admin account can only be made on the computer running "
                                                     "Atlas."})
                b = self._body()
                try:
                    uid = A(access.create_user, str(b.get("username", "")), str(b.get("name", "")),
                            str(b.get("password", "")), None, True)
                except ValueError as e:
                    return self._send(200, {"error": str(e)})
                return self._sign_in(A(access.get_user, uid))
            return None

        # -------------------------------------------------------- files
        def _item_for(self, path, user, prefix):
            parts = path.split("/")
            if prefix == "file" and (len(parts) != 4 or not secrets.compare_digest(parts[2], file_token)):
                return None, self._send(403, {"error": "bad link"})
            try:
                item_id = int(parts[-1])
            except ValueError:
                return None, self._send(404, {"error": "not found"})
            if not self._scope(user).sees(item_id):
                return None, self._send(404, {"error": "not found"})
            with eng.lock:
                r = eng.con.execute("SELECT id, name, path, ext, kind, kind_id FROM items WHERE id=?",
                                    (item_id,)).fetchone()
            if not r or r["kind"] != "file":
                return None, self._send(404, {"error": "not found"})
            if r["kind_id"] == headings.PROTECTED:
                return None, self._send(403, {"error": "protected file"})
            return r, None

        def _stream(self, fpath, ctype, disposition):
            try:
                f = open(fpath, "rb")
            except OSError:
                return self._send(404, {"error": "file no longer exists"})
            with f:
                size = os.fstat(f.fileno()).st_size
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition", disposition)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                try:
                    shutil.copyfileobj(f, self.wfile, 1024 * 1024)
                except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
                    pass          # the viewer was closed mid-way

        def _file(self, path, user):
            """Stream a PDF or image for the in-app viewer: /file/<token>/<item id>."""
            r, _ = self._item_for(path, user, "file")
            if not r:
                return
            ctype = VIEWABLE.get((r["ext"] or "").lower())
            if not ctype:
                return self._send(415, {"error": "can't be shown in the app"})
            if not user["admin"]:
                audit(user, "viewed", r["name"])
            return self._stream(r["path"], ctype, "inline")

        def _download(self, path, user):
            """/download/<item id>: the file itself, as an attachment."""
            r, _ = self._item_for(path, user, "download")
            if not r:
                return
            audit(user, "downloaded", r["name"])
            return self._stream(r["path"], "application/octet-stream", _attachment(r["name"]))

        # -------------------------------------------------------- GET
        def do_GET(self):
            u = urlparse(self.path)
            if not self._guard(u.path):
                return
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            if shared and u.path in ("/login.js", "/style.css"):
                fname, ctype = STATIC[u.path]
                return self._send(200, (WEB / fname).read_bytes(), ctype)
            if shared and u.path == "/api/auth":
                n = A(access.user_count)
                return self._send(200, {"setup_needed": n == 0, "can_setup": n == 0 and self._local()})
            user = self._who(u.path)
            if not user:
                return
            if u.path.startswith("/file/"):
                return self._file(u.path, user)
            if u.path.startswith("/download/"):
                return self._download(u.path, user)
            if u.path.startswith("/api/") and not user["admin"] and u.path not in USER_GET:
                return self._send(403, {"error": "Only the admin can do that."})
            vis = self._scope(user).visible
            try:
                if u.path in STATIC:
                    fname, ctype = STATIC[u.path]
                    return self._send(200, (WEB / fname).read_bytes(), ctype)
                if u.path == "/api/status":
                    base = {"busy": state["busy"], "file_token": file_token, "ui_version": ui_version()}
                    if not user["admin"]:
                        with eng.lock:
                            ver = db.get_meta(eng.con, "version", "0")
                        return self._send(200, {**base, "items": len(vis), "subjects": len(
                            [s for s in eng.visible_subjects(vis) if s]), "topics": 0, "review_count": 0, "unknown": 0,
                            "describe_pending": 0, "ocr_pages": 0, "version": ver, "log": [], "last": None,
                            "ocr_running": False, "describing": False, "llm": eng.llm_status(fresh=True)})
                    extra = {}
                    if shared:
                        extra["pending"] = len(A(access.requests)) + len(A(access.uploads))
                    return self._send(200, {**eng.stats(), **base, "log": state["log"][-40:],
                                            "last": state["last"], "ocr_running": state["ocr"],
                                            "describing": state["describing"], **extra})
                if u.path == "/api/me":
                    out = {"shared": shared, "local": self._local(),
                           "user": {k: user.get(k) for k in ("id", "username", "name", "admin", "level_name")}}
                    if shared and not user["admin"]:
                        sc = self._scope(user)
                        out["editable"] = sorted(sc.editable)
                        out["edit_folders"] = A(access.edit_folders, user, cfg["root"])
                    if shared and user["admin"]:
                        out["edit_folders"] = access.list_folders(cfg["root"])
                    return self._send(200, out)
                if u.path == "/api/settings":
                    if not user["admin"]:
                        return self._send(200, {"values": {"setup_done": True, "tour_done": bool(user["tour_done"])},
                                                "index_empty": False, "voice": speech.available(cfg),
                                                "limited": True})
                    return self._send(200, {**settings_payload(), "can_switch": self._can_switch()})
                if u.path == "/api/models":
                    return self._send(200, models_payload())
                if u.path == "/api/real":
                    from . import realfolders
                    return self._send(200, {"folders": realfolders.real_folders(eng.con),
                                            "batches": realfolders.batches(eng.con)})
                if u.path == "/api/search":
                    q = qs.get("q", "")
                    if not user["admin"] and q.strip():
                        audit(user, "searched", q)
                    return self._send(200, eng.search(q, limit=int(qs.get("limit", 40)), allowed=vis))
                if u.path == "/api/tree":
                    return self._send(200, eng.tree(vis))
                if u.path == "/api/smart":
                    return self._send(200, eng.smart(qs.get("key", ""), vis))
                if u.path == "/api/rules":
                    return self._send(200, eng.organiser("rules"))
                if u.path == "/api/headings":
                    return self._send(200, eng.organiser("headings_api"))
                if u.path == "/api/graph":
                    return self._send(200, eng.graph(qs.get("scope", "courses"), vis))
                if u.path == "/api/item":
                    r = eng.item(int(qs.get("id", 0)), vis)
                    if r and not user["admin"]:
                        r["path"] = r["rel"]          # where it sits in the shared folder, not on this computer
                    return self._send(200 if r else 404, r or {"error": "not found"})
                if u.path == "/api/folders":
                    if user["admin"]:
                        return self._send(200, {"folders": access.list_folders(cfg["root"]), "edit": True})
                    return self._send(200, {"folders": A(access.edit_folders, user, cfg["root"]), "edit": True})
                if u.path == "/api/mine":
                    return self._send(200, {"requests": A(access.requests, None, user["id"], 50),
                                            "uploads": A(access.uploads, None, user["id"])})
                if u.path == "/api/admin":
                    return self._send(200, {**admin_payload(), "can_switch": self._can_switch()})
                if u.path == "/api/audit":
                    return self._send(200, {"log": A(access.audit_log, int(qs.get("limit", 300)))})
                if u.path == "/api/upload_file":           # admin looks at a waiting upload before deciding
                    up = A(access.get_upload, int(qs.get("id", 0)))
                    if not up or up["status"] != "pending":
                        return self._send(404, {"error": "not found"})
                    return self._stream(up["stored"], "application/octet-stream", _attachment(up["name"]))
                self._send(404, {"error": "not found"})
            except Exception as e:
                self._send(500, {"error": f"{type(e).__name__}: {e}"})

        # -------------------------------------------------------- POST
        def _upload(self, user, qs):
            """Raw file body. Edit access on the folder needed; waits for the admin unless auto-accept is on."""
            if not shared:
                return self._send(400, {"error": "Uploads are only for the shared Atlas."})
            n = int(self.headers.get("Content-Length") or 0)
            limit = int(cfg.get("upload_max_mb") or 500) * 1024 * 1024
            if not 0 < n <= limit:
                return self._send(413, {"error": f"Files up to {cfg.get('upload_max_mb')} MB can be uploaded."})
            try:
                folder = access.clean_folder(qs.get("folder", ""))
                name = access.safe_name(qs.get("name", ""))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            if not (user["admin"] or A(access.can_edit_folder, user, folder)):
                return self._send(403, {"error": "You can't add files to that folder."})
            tmp = upload_dir / f"{secrets.token_hex(8)}.part"
            left = n
            with open(tmp, "wb") as f:
                while left:
                    chunk = self.rfile.read(min(left, 1024 * 1024))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left:
                tmp.unlink(missing_ok=True)
                return self._send(400, {"error": "The upload was cut off."})
            if user["admin"] or cfg.get("auto_accept_uploads"):
                final = access.place_upload(cfg["root"], folder, name, str(tmp))
                audit(user, "uploaded", f"{name} → {folder or '(shared folder)'}")
                run_job()
                return self._send(200, {"ok": True, "added": True, "name": os.path.basename(final)})
            A(access.add_upload, user, name, str(tmp), folder, n)
            audit(user, "uploaded (waiting for approval)", f"{name} → {folder or '(shared folder)'}")
            return self._send(200, {"ok": True, "requested": True})

        def _change(self, user, fn, args, kw):
            """A sorting change: the admin's happens now; someone with Edit access asks the admin."""
            if user["admin"]:
                return self._send(200, eng.organiser(fn, *args, **kw))
            if not self._scope(user).edits(args[0]):
                return self._send(403, {"error": "You can only ask for changes to files in folders you can edit."})
            summary = describe_change(fn, args, kw)
            A(access.add_request, user, "organiser", {"fn": fn, "args": args, "kw": kw}, summary)
            audit(user, "asked for a change", summary)
            return self._send(200, {"ok": True, "requested": True,
                                    "message": "Sent to the admin. It changes once they approve it."})

        def do_POST(self):
            u = urlparse(self.path)
            if not self._guard(u.path):
                return
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if shared and u.path in ("/api/login", "/api/setup"):
                    return self._public_post(u.path)
                user = self._who(u.path)
                if not user:
                    return
                if not user["admin"] and u.path not in USER_POST:
                    return self._send(403, {"error": "Only the admin can do that."})
                sc = self._scope(user)
                vis = sc.visible
                if u.path == "/api/upload":
                    return self._upload(user, qs)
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
                if u.path == "/api/logout":
                    A(access.end_session, self._cookie())
                    audit(user, "signed out")
                    return self._send(200, {"ok": True}, headers=self._set_cookie("", 0))
                if u.path == "/api/password":
                    if not shared or not A(access.check_password, user["username"], str(body.get("old", ""))):
                        return self._send(200, {"error": "Your current password isn't right."})
                    try:
                        A(access.set_password, user["id"], str(body.get("new", "")))
                    except ValueError as e:
                        return self._send(200, {"error": str(e)})
                    audit(user, "changed their password")
                    tok = A(access.new_session, user["id"])
                    return self._send(200, {"ok": True}, headers=self._set_cookie(tok, access.SESSION_HOURS * 3600))
                if u.path == "/api/command":
                    if body.get("do"):
                        items = [int(i) for i in body.get("items") or []]
                        if not user["admin"]:
                            act = body.get("action")
                            if act not in ("set_category", "set_course", "add_topic") or not items or \
                                    not all(sc.edits(i) for i in items):
                                return self._send(200, {"error": "You can only ask for changes to files in "
                                                                 "folders you can edit."})
                            tgt = body.get("target") or {}
                            summary = f"{', '.join(item_names(items))} → {tgt.get('name')} ({act.replace('_', ' ')})"
                            A(access.add_request, user, "command", {"action": act, "items": items, "target": tgt},
                              summary)
                            audit(user, "asked for a change", summary)
                            return self._send(200, {"ok": True, "requested": True, "count": len(items),
                                                    "message": "Sent to the admin. It changes once they approve it."})
                        try:
                            return self._send(200, commands.do(eng, body.get("action"), items,
                                                               body.get("target") or {}))
                        except ValueError as e:
                            return self._send(200, {"error": str(e)})
                    return self._send(200, commands.interpret(eng, str(body.get("text", "")), allowed=vis))
                if u.path == "/api/ask":
                    if not user["admin"]:
                        audit(user, "asked", body.get("q", ""))
                    return self._send(200, eng.ask(str(body.get("q", "")), allowed=vis))
                if u.path == "/api/ask_stream":
                    if not user["admin"]:
                        audit(user, "asked", body.get("q", ""))
                    # newline-delimited JSON: results first, then answer pieces as they are generated
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    try:
                        for ev in eng.ask_stream(str(body.get("q", "")), allowed=vis):
                            self.wfile.write((json.dumps(ev) + "\n").encode("utf-8"))
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
                        pass
                    self.close_connection = True
                    return
                if u.path in ("/api/open", "/api/reveal"):
                    if not self._local():
                        return self._send(403, {"error": "Open and Show in folder only work on the computer "
                                                         "running Atlas. Use Download instead."})
                    ok = eng.open(int(body.get("id", 0)), reveal=u.path.endswith("reveal"))
                    return self._send(200 if ok else 404, {"ok": ok})
                if u.path == "/api/ocr":
                    if body.get("stop"):
                        if state["ocr"] or state["busy"] or vision_lock.locked():
                            state["stop_ocr"] = True
                        return self._send(200, {"stopping": True})
                    return self._send(200, {"started": run_job(ocr=True)})
                if u.path == "/api/category":
                    return self._change(user, "set_category", [int(body["item"]), body["kind_id"]],
                                        {"remember": bool(body.get("remember")), "rule": body.get("rule"),
                                         "exclude": [int(x) for x in body.get("exclude") or []]})
                if u.path == "/api/order":
                    return self._send(200, eng.organiser("set_order", str(body["container"]),
                                                         [int(x) for x in body.get("items") or []]))
                if u.path == "/api/course":
                    unit = body.get("unit")
                    return self._change(user, "set_course",
                                        [int(body["item"]), int(body["subject"]) if body.get("subject") else None,
                                         int(unit) if unit not in (None, "") else None],
                                        {"remember": bool(body.get("remember"))})
                if u.path == "/api/topics":
                    return self._change(user, "set_topics",
                                        [int(body["item"]), body.get("add") or [],
                                         [int(x) for x in body.get("remove") or []]],
                                        {"remember": bool(body.get("remember")), "rule": body.get("rule")})
                if u.path == "/api/propose_rule":
                    from .learning import suggest_rule
                    if not sc.sees(int(body["item"])):
                        return self._send(404, {"error": "not found"})
                    with eng.lock:
                        return self._send(200, {"rule": suggest_rule(eng.con, int(body["item"]), body["target_type"],
                                                                     str(body["target"]))})
                if u.path == "/api/preview":
                    from .learning import preview
                    if not sc.sees(int(body["item"])):
                        return self._send(404, {"error": "not found"})
                    with eng.lock:
                        target = str(body["target"])
                        if body["target_type"] == "course":       # 'subject node id|unit' -> stable 'key|unit'
                            from .courses import subject_key
                            sid, _, unit = target.partition("|")
                            node = eng.con.execute("SELECT name, code FROM nodes WHERE id=?", (int(sid),)).fetchone()
                            target = f"{subject_key(node)}|{unit}" if node else target
                        items = preview(eng.con, int(body["item"]), body["target_type"], target)
                        return self._send(200, {"items": [i for i in items if sc.sees(i["id"])]})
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
                    if not user["admin"]:
                        ch = body.get("changes") or {}
                        if set(ch) - {"tour_done"} or not isinstance(ch.get("tour_done", False), bool):
                            return self._send(403, {"error": "Only the admin can change settings."})
                        A(access.update_user, user["id"], tour_done=ch.get("tour_done", False))
                        return self._send(200, {"ok": True})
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
                    if "parallel_answers" in changed:
                        eng.set_parallel(cfg["parallel_answers"])
                        if cfg.get("ai_backend") == "builtin":     # the engine is restarted with the new number of slots
                            def restart():
                                from . import localai
                                from .models import ensure_loaded
                                localai.stop_all()
                                eng._llm_status = None
                                ensure_loaded(cfg, plog)
                            threading.Thread(target=restart, daemon=True).start()
                    if shared and changed & {"share_enabled", "lan_port"}:
                        stop_lan()
                        if cfg.get("share_enabled"):
                            start_lan()
                    if shared and changed:
                        audit(user, "changed settings", ", ".join(sorted(changed)))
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
                if u.path == "/api/switch_mode":
                    to = body.get("to")
                    if to not in ("shared", "personal"):
                        return self._send(200, {"error": "Choose the personal or the shared Atlas."})
                    if (to == "shared") == shared:
                        return self._send(200, {"error": f"This is already the {to} Atlas."})
                    if not self._can_switch():
                        return self._send(200, {"error": "Switch from the File Atlas window on this computer."})
                    if shared:
                        audit(user, "switched to the personal Atlas", "")
                    self.server.on_switch(to)
                    return self._send(200, {"ok": True})
                if u.path == "/api/admin":
                    try:
                        return self._send(200, admin_action(user, body))
                    except ValueError as e:
                        return self._send(200, {"error": str(e)})
                self._send(404, {"error": "not found"})
            except _TooBig:
                self.close_connection = True
                self._send(413, {"error": "That request is too large."})
            except Exception as e:
                self._send(500, {"error": f"{type(e).__name__}: {e}"})

    # ------------------------------------------------------------ admin: people, levels, approvals, sharing
    def admin_payload():
        if not shared:
            return {"error": "People and access are part of the shared Atlas."}
        return {"users": A(access.users), "levels": A(access.levels), "folders": access.list_folders(cfg["root"]),
                "requests": A(access.requests), "uploads": A(access.uploads), "share": lan_status(),
                "auto_accept_uploads": bool(cfg.get("auto_accept_uploads")), "root": cfg["root"],
                "upload_max_mb": cfg.get("upload_max_mb"), "parallel_answers": cfg.get("parallel_answers", 1)}

    def admin_action(admin, b):
        if not shared:
            raise ValueError("People and access are part of the shared Atlas.")
        act = b.get("action")
        lid = lambda v: int(v) if v not in (None, "", "none") else None  # noqa: E731
        if act == "add_user":
            uid = A(access.create_user, str(b.get("username", "")), str(b.get("name", "")),
                    str(b.get("password", "")), lid(b.get("level_id")), bool(b.get("admin")), True)
            audit(admin, "added a person", b.get("username"))
        elif act == "update_user":
            uid = int(b["id"])
            ch = {k: b[k] for k in ("name", "disabled", "admin") if k in b}
            if "level_id" in b:
                ch["level_id"] = lid(b["level_id"])
            if uid == admin["id"] and (ch.get("disabled") or ch.get("admin") is False):
                raise ValueError("You can't take away your own admin access or turn off your own account.")
            if ch.get("admin") is False or ch.get("disabled"):
                target = A(access.get_user, uid)
                if target and target["admin"] and A(access.admin_count) <= 1:
                    raise ValueError("Atlas needs at least one admin.")
            A(access.update_user, uid, **ch)
            audit(admin, "changed a person", f"{b.get('id')}: {', '.join(ch)}")
        elif act == "reset_password":
            A(access.set_password, int(b["id"]), str(b.get("password", "")), True)
            audit(admin, "reset a password", str(b.get("id")))
        elif act == "delete_user":
            if int(b["id"]) == admin["id"]:
                raise ValueError("You can't remove your own account.")
            A(access.delete_user, int(b["id"]))
            audit(admin, "removed a person", str(b.get("id")))
        elif act == "add_level":
            A(access.add_level, str(b.get("name", "")))
            audit(admin, "added a level", b.get("name"))
        elif act == "rename_level":
            A(access.rename_level, int(b["id"]), str(b.get("name", "")))
            audit(admin, "renamed a level", b.get("name"))
        elif act == "delete_level":
            A(access.delete_level, int(b["id"]))
            audit(admin, "removed a level", str(b.get("id")))
        elif act == "set_grants":
            A(access.set_grants, int(b["id"]), b.get("grants") or [])
            audit(admin, "changed a level's folders", ", ".join(
                f"{(g.get('folder') or 'whole shared folder').replace('/', ' › ')} ({g.get('mode')})"
                for g in b.get("grants") or []) or "no folders")
        elif act == "decide":
            req = A(access.get_request, int(b["id"]))
            if not req or req["status"] != "pending":
                raise ValueError("That request was already handled.")
            if b.get("approve"):
                run_request(req)
            A(access.decide_request, req["id"], admin, bool(b.get("approve")))
            audit(admin, "approved a change" if b.get("approve") else "turned down a change", req["summary"])
        elif act == "decide_upload":
            up = A(access.get_upload, int(b["id"]))
            A(access.decide_upload, int(b["id"]), admin, bool(b.get("approve")), cfg["root"])
            audit(admin, "approved an upload" if b.get("approve") else "turned down an upload",
                  (up or {}).get("name"))
            if b.get("approve"):
                run_job()
        else:
            raise ValueError("unknown action")
        return {"ok": True, **admin_payload()}

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.lan_status = lan_status
    server.stop_lan = stop_lan
    if shared and cfg.get("share_enabled"):
        start_lan()
    return server, f"http://127.0.0.1:{port}/"


MAX_JSON = 1_000_000


class _TooBig(Exception):
    pass


def _attachment(name):
    from urllib.parse import quote
    ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in name)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


class TLSServer(ThreadingHTTPServer):
    """HTTPS for other devices. The TLS handshake runs in each connection's thread, so a slow or broken client
    can't hold up everyone else."""
    tls = True
    daemon_threads = True

    def __init__(self, addr, handler, ctx):
        self.ctx = ctx
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = self.socket.accept()
        return self.ctx.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), addr

    def handle_error(self, request, client_address):
        pass                      # a device that refused the certificate, or a dropped connection: not an error
