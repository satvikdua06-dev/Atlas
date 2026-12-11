"""Notice new, changed and deleted files in the watched folder within seconds.

Every few seconds the folder is listed (names, sizes and times only; about half a second for ~1,000 items).
A change is handed over only once the folder has stopped changing between two looks, so a file that is still
downloading isn't read half-finished; browser partial-download files are ignored entirely.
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
            self.base = cur
            return False
        if cur == self.base:
            self.seen = None
            return False
        settled = cur == self.seen
        self.seen = cur
        return settled

    def accept(self):
        if self.seen is not None:
            self.base, self.seen = self.seen, None
