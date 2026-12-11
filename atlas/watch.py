"""Notice new, changed and deleted files in the watched folder within seconds.

Every few seconds the folder is listed (names, sizes and times only; about half a second for ~1,000 items).
A change is handed over once the changed files have stopped changing between two looks, so a file that is still
downloading isn't read half-finished. This is judged per file: a game that keeps growing for hours doesn't hold up
the PDF saved next to it. Browser partial-download files are ignored entirely.
"""
from .preflight import INCOMPLETE_EXT
from .scan import scan


def snapshot(cfg):
    return {e["path"]: (e["size"], round(e["mtime"], 1)) for e in scan(cfg["root"], cfg)
            if not e["name"].lower().endswith(INCOMPLETE_EXT)}


class FolderWatcher:
    def __init__(self, cfg):
        self.cfg = cfg
        self.base = None        # the folder as it was last handed over (or first seen)
        self.seen = None        # what the previous look saw, while changes settle

    def poll(self):
        """True when the folder differs from the last handed-over state and has been still since the previous
        look. Call accept() once a job has actually started; otherwise the change is offered again."""
        try:
            cur = snapshot(self.cfg)
        except OSError:
            return False
        if self.base is None:
            self.base, self.seen = dict(cur), cur
            return False
        prev, self.seen = self.seen, cur
        if prev is None:
            return False
        changed = {p for p in set(cur) | set(self.base) if cur.get(p) != self.base.get(p)}
        # settled: changed files that look the same as on the previous look (a deleted file stays None)
        self.ready = {p for p in changed if cur.get(p) == prev.get(p)}
        return bool(self.ready)

    def accept(self):
        """A job started: the settled changes are now part of the known state; still-growing files are not."""
        for p in getattr(self, "ready", ()):
            if p in self.seen:
                self.base[p] = self.seen[p]
            else:
                self.base.pop(p, None)
        self.ready = set()
