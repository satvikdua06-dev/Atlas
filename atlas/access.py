"""Shared Atlas: accounts, access levels, folder grants, sessions, change requests, uploads and the activity log.

Used only by the shared profile (python app.py --shared). A person has one access level; a level has View or Edit
on folders inside the shared folder (subfolders included, the stronger grant wins). Admins see everything.
"""
import hashlib
import json
import os
import posixpath
import secrets
import shutil
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS levels(id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS grants(level_id INTEGER, folder TEXT, mode TEXT, PRIMARY KEY(level_id, folder));
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE, name TEXT,
  pw_hash TEXT, level_id INTEGER, is_admin INTEGER DEFAULT 0, must_change INTEGER DEFAULT 0,
  disabled INTEGER DEFAULT 0, tour_done INTEGER DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER, expires REAL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts REAL, user_id INTEGER, username TEXT, action TEXT,
  detail TEXT);
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, user_id INTEGER, kind TEXT, payload TEXT,
  summary TEXT, status TEXT DEFAULT 'pending', created REAL, decided_by INTEGER, decided_at REAL, note TEXT);
CREATE TABLE IF NOT EXISTS uploads(id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, stored TEXT, folder TEXT,
  size INTEGER, status TEXT DEFAULT 'pending', created REAL, decided_by INTEGER, decided_at REAL, final TEXT);
"""

SESSION_HOURS = 12
MIN_PASSWORD = 8
MODES = ("view", "edit")


def ensure_schema(con):
    con.executescript(SCHEMA)
    con.commit()


# ---------------------------------------------------------------- passwords and accounts
def _hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def _verify(password, stored):
    try:
        _, salt, h = stored.split("$")
    except (AttributeError, ValueError):
        return False
    return secrets.compare_digest(_hash(password, bytes.fromhex(salt)).split("$")[2], h)


def _check_password_rules(pw):
    if not isinstance(pw, str) or len(pw) < MIN_PASSWORD:
        raise ValueError(f"Passwords need at least {MIN_PASSWORD} characters.")


def user_count(con):
    return con.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def create_user(con, username, name, password, level_id=None, admin=False, must_change=False):
    username = (username or "").strip()
    if not username or len(username) > 40 or any(c.isspace() for c in username):
        raise ValueError("A user name needs 1-40 characters and no spaces.")
    _check_password_rules(password)
    if con.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        raise ValueError(f"There is already someone called “{username}”.")
    if level_id is not None and not con.execute("SELECT 1 FROM levels WHERE id=?", (level_id,)).fetchone():
        raise ValueError("That access level doesn't exist.")
    cur = con.execute("INSERT INTO users(username, name, pw_hash, level_id, is_admin, must_change, created) "
                      "VALUES(?,?,?,?,?,?,?)", (username, (name or username).strip()[:80], _hash(password),
                                                level_id, int(bool(admin)), int(bool(must_change)), time.time()))
    con.commit()
    return cur.lastrowid


def get_user(con, uid):
    r = con.execute("SELECT u.*, l.name AS level_name FROM users u LEFT JOIN levels l ON l.id=u.level_id "
                    "WHERE u.id=?", (uid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d.pop("pw_hash", None)
    d["admin"] = bool(d["is_admin"])
    return d


def users(con):
    return [get_user(con, r[0]) for r in con.execute("SELECT id FROM users ORDER BY username COLLATE NOCASE")]


def check_password(con, username, password):
    r = con.execute("SELECT id, pw_hash, disabled FROM users WHERE username=?", ((username or "").strip(),)).fetchone()
    if not r:
        _hash(password or "")                  # same time either way: don't reveal who exists
        return None
    if not _verify(password or "", r["pw_hash"]) or r["disabled"]:
        return None
    return get_user(con, r["id"])


def set_password(con, uid, password, must_change=False):
    _check_password_rules(password)
    con.execute("UPDATE users SET pw_hash=?, must_change=? WHERE id=?", (_hash(password), int(must_change), uid))
    con.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    con.commit()


def update_user(con, uid, **ch):
    allowed = {"name": str, "level_id": lambda v: v, "is_admin": int, "disabled": int, "tour_done": int}
    if "admin" in ch:
        ch["is_admin"] = ch.pop("admin")
    for k, v in ch.items():
        if k not in allowed:
            raise ValueError(f"can't change {k}")
        if k == "level_id" and v is not None and not con.execute("SELECT 1 FROM levels WHERE id=?", (v,)).fetchone():
            raise ValueError("That access level doesn't exist.")
        con.execute(f"UPDATE users SET {k}=? WHERE id=?", (allowed[k](v) if v is not None else None, uid))
    if ch.get("disabled"):
        con.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    con.commit()


def delete_user(con, uid):
    con.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    con.execute("DELETE FROM users WHERE id=?", (uid,))
    con.commit()


def admin_count(con):
    return con.execute("SELECT COUNT(*) FROM users WHERE is_admin=1 AND disabled=0").fetchone()[0]


# ---------------------------------------------------------------- sign-in limits and sessions
class Limiter:
    """5 wrong tries for a name (or from one address) in 10 minutes -> wait 5 minutes."""

    def __init__(self, tries=5, window=600, wait=300):
        self.tries, self.window, self.wait = tries, window, wait
        self.fails, self.until = {}, {}

    def allowed(self, key):
        return time.time() >= self.until.get(key, 0)

    def failed(self, key):
        now = time.time()
        recent = [t for t in self.fails.get(key, []) if now - t < self.window] + [now]
        self.fails[key] = recent
        if len(recent) >= self.tries:
            self.until[key] = now + self.wait
            self.fails[key] = []

    def ok(self, key):
        self.fails.pop(key, None)


def _th(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_session(con, uid):
    tok = secrets.token_urlsafe(32)
    con.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
    con.execute("INSERT INTO sessions VALUES(?,?,?)", (_th(tok), uid, time.time() + SESSION_HOURS * 3600))
    con.commit()
    return tok


def session_user(con, token):
    if not token:
        return None
    r = con.execute("SELECT user_id, expires FROM sessions WHERE token_hash=?", (_th(token),)).fetchone()
    if not r or r["expires"] < time.time():
        return None
    u = get_user(con, r["user_id"])
    return u if u and not u["disabled"] else None


def end_session(con, token):
    con.execute("DELETE FROM sessions WHERE token_hash=?", (_th(token or ""),))
    con.commit()


# ---------------------------------------------------------------- levels and folder grants
def clean_folder(folder):
    """'Finance\\Payroll/' -> 'Finance/Payroll'; '' is the whole shared folder. Refuses anything leaving it."""
    f = (folder or "").replace("\\", "/").strip().strip("/")
    if not f:
        return ""
    if ":" in f or f.startswith("/") or any(p in ("..", ".") for p in f.split("/")):
        raise ValueError(f"“{folder}” isn't a folder inside the shared folder.")
    return posixpath.normpath(f)


def add_level(con, name):
    name = (name or "").strip()
    if not name or len(name) > 40:
        raise ValueError("A level needs a name (up to 40 characters).")
    if con.execute("SELECT 1 FROM levels WHERE name=?", (name,)).fetchone():
        raise ValueError(f"There is already a level called “{name}”.")
    cur = con.execute("INSERT INTO levels(name) VALUES(?)", (name,))
    con.commit()
    return cur.lastrowid


def rename_level(con, lid, name):
    name = (name or "").strip()
    if not name:
        raise ValueError("A level needs a name.")
    con.execute("UPDATE levels SET name=? WHERE id=?", (name, lid))
    con.commit()


def delete_level(con, lid):
    n = con.execute("SELECT COUNT(*) FROM users WHERE level_id=?", (lid,)).fetchone()[0]
    if n:
        raise ValueError(f"{n} {'person has' if n == 1 else 'people have'} this level. Give them another level first.")
    con.execute("DELETE FROM grants WHERE level_id=?", (lid,))
    con.execute("DELETE FROM levels WHERE id=?", (lid,))
    con.commit()


def set_grants(con, lid, grants):
    rows = {}
    for g in grants:
        mode = g.get("mode")
        if mode not in MODES:
            raise ValueError("Access must be View or Edit.")
        f = clean_folder(g.get("folder"))
        rows[f] = "edit" if "edit" in (mode, rows.get(f)) else "view"
    con.execute("DELETE FROM grants WHERE level_id=?", (lid,))
    con.executemany("INSERT INTO grants VALUES(?,?,?)", [(lid, f, m) for f, m in rows.items()])
    con.commit()


def levels(con):
    out = []
    for r in con.execute("SELECT id, name FROM levels ORDER BY name COLLATE NOCASE"):
        gs = [{"folder": g[0], "mode": g[1]} for g in
              con.execute("SELECT folder, mode FROM grants WHERE level_id=? ORDER BY folder", (r[0],))]
        n = con.execute("SELECT COUNT(*) FROM users WHERE level_id=?", (r[0],)).fetchone()[0]
        out.append({"id": r[0], "name": r[1], "grants": gs, "people": n})
    return out


def _grants_of(con, user):
    if not user.get("level_id"):
        return []
    return [(r[0], r[1]) for r in con.execute("SELECT folder, mode FROM grants WHERE level_id=?", (user["level_id"],))]


def _inside(rel, folder):
    rel = (rel or "").replace("\\", "/")
    return folder == "" or rel == folder or rel.startswith(folder + "/")


def folder_mode(con, user, rel):
    """'edit', 'view' or None for a path (relative to the shared folder)."""
    if user.get("admin"):
        return "edit"
    best = None
    for f, m in _grants_of(con, user):
        if _inside(rel, f):
            best = "edit" if "edit" in (m, best) else "view"
    return best


class Scope:
    """What one person may see and change. visible / editable are sets of item ids, or None for everything."""

    def __init__(self, visible, editable):
        self.visible, self.editable = visible, editable

    def sees(self, item_id):
        return self.visible is None or item_id in self.visible

    def edits(self, item_id):
        return self.editable is None or item_id in self.editable


_cache = {}


def scope(con, user):
    if user.get("admin"):
        return Scope(None, None)
    grants = tuple(sorted(_grants_of(con, user)))
    ver = con.execute("SELECT value FROM meta WHERE key='version'").fetchone()
    count = con.execute("SELECT COUNT(*), MAX(id) FROM items").fetchone()
    key = (grants, ver[0] if ver else None, tuple(count))
    if key in _cache:
        return _cache[key]
    vis, ed = set(), set()
    if grants:
        for r in con.execute("SELECT id, rel FROM items"):
            mode = None
            for f, m in grants:
                if _inside(r["rel"], f):
                    mode = "edit" if "edit" in (m, mode) else "view"
            if mode:
                vis.add(r["id"])
                if mode == "edit":
                    ed.add(r["id"])
    if len(_cache) > 64:
        _cache.clear()
    _cache[key] = Scope(vis, ed)
    return _cache[key]


def list_folders(root, depth=4, limit=500):
    """'' (the whole shared folder) and every subfolder down to `depth` levels, as 'a/b' paths."""
    out = [""]
    root = os.path.abspath(root)
    for cur, dirs, _ in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith((".", "$")))
        rel = os.path.relpath(cur, root).replace("\\", "/")
        if rel != ".":
            out.append(rel)
        if rel != "." and rel.count("/") + 1 >= depth:
            dirs[:] = []
        if len(out) >= limit:
            break
    return out


def edit_folders(con, user, root):
    return [f for f in list_folders(root) if folder_mode(con, user, f) == "edit"]


def can_edit_folder(con, user, folder):
    return folder_mode(con, user, clean_folder(folder)) == "edit"


# ---------------------------------------------------------------- activity log
def audit(con, user, action, detail=""):
    con.execute("INSERT INTO audit(ts, user_id, username, action, detail) VALUES(?,?,?,?,?)",
                (time.time(), (user or {}).get("id"), (user or {}).get("username", "-"), action, str(detail)[:500]))
    con.commit()


def audit_log(con, limit=200):
    return [dict(r) for r in con.execute("SELECT ts, username, action, detail FROM audit ORDER BY id DESC LIMIT ?",
                                         (limit,))]


# ---------------------------------------------------------------- change requests
def add_request(con, user, kind, payload, summary):
    cur = con.execute("INSERT INTO requests(user_id, kind, payload, summary, created) VALUES(?,?,?,?,?)",
                      (user["id"], kind, json.dumps(payload), summary, time.time()))
    con.commit()
    return cur.lastrowid


def requests(con, status="pending", user_id=None, limit=200):
    q, args = "SELECT r.*, u.username, u.name FROM requests r LEFT JOIN users u ON u.id=r.user_id WHERE 1=1", []
    if status:
        q += " AND r.status=?"
        args.append(status)
    if user_id is not None:
        q += " AND r.user_id=?"
        args.append(user_id)
    out = []
    for r in con.execute(q + " ORDER BY r.id DESC LIMIT ?", args + [limit]):
        d = dict(r)
        d["payload"] = json.loads(d["payload"] or "{}")
        out.append(d)
    return out


def get_request(con, rid):
    got = [r for r in requests(con, status=None) if r["id"] == rid]
    return got[0] if got else None


def decide_request(con, rid, admin, approve, note=""):
    con.execute("UPDATE requests SET status=?, decided_by=?, decided_at=?, note=? WHERE id=? AND status='pending'",
                ("approved" if approve else "rejected", admin["id"], time.time(), note, rid))
    con.commit()


# ---------------------------------------------------------------- uploads
def safe_name(name):
    name = os.path.basename((name or "").replace("\\", "/")).strip()
    name = "".join(c for c in name if c not in '<>:"/\\|?*' and ord(c) >= 32).strip(" .")
    if not name:
        raise ValueError("That file needs a name.")
    return name[:150]


def unique_path(folder, name):
    base, ext = os.path.splitext(name)
    p, n = os.path.join(folder, name), 2
    while os.path.exists(p):
        p = os.path.join(folder, f"{base} ({n}){ext}")
        n += 1
    return p


def place_upload(root, folder, name, src):
    """Move a file into root/folder (made if missing); returns its final path."""
    dest_dir = os.path.join(os.path.abspath(root), *clean_folder(folder).split("/")) if folder else os.path.abspath(root)
    os.makedirs(dest_dir, exist_ok=True)
    dest = unique_path(dest_dir, name)
    shutil.move(src, dest)
    return dest


def add_upload(con, user, name, stored, folder, size):
    cur = con.execute("INSERT INTO uploads(user_id, name, stored, folder, size, created) VALUES(?,?,?,?,?,?)",
                      (user["id"], name, stored, folder, size, time.time()))
    con.commit()
    return cur.lastrowid


def uploads(con, status="pending", user_id=None):
    q, args = "SELECT p.*, u.username, u.name AS who FROM uploads p LEFT JOIN users u ON u.id=p.user_id WHERE 1=1", []
    if status:
        q += " AND p.status=?"
        args.append(status)
    if user_id is not None:
        q += " AND p.user_id=?"
        args.append(user_id)
    return [dict(r) for r in con.execute(q + " ORDER BY p.id DESC LIMIT 200", args)]


def get_upload(con, uid):
    r = con.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    return dict(r) if r else None


def decide_upload(con, upid, admin, approve, root):
    up = get_upload(con, upid)
    if not up or up["status"] != "pending":
        raise ValueError("That upload was already handled.")
    final = None
    if approve:
        final = place_upload(root, up["folder"], up["name"], up["stored"])
    else:
        try:
            os.remove(up["stored"])
        except OSError:
            pass
    con.execute("UPDATE uploads SET status=?, decided_by=?, decided_at=?, final=? WHERE id=?",
                ("approved" if approve else "rejected", admin["id"], time.time(), final, upid))
    con.commit()
    return final
