import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from atlas import db  # noqa: E402


@pytest.fixture
def con(tmp_path):
    c = db.connect(str(tmp_path / "t.db"))
    yield c
    c.close()


_n = [0]


def _add_item(c, **cols):
    _n[0] += 1
    name = cols.get("name", f"file{_n[0]}.pdf")
    row = {"path": f"C:/dl/{_n[0]}/{name}", "rel": name, "name": name, "kind": "file",
           "ext": "." + name.rsplit(".", 1)[-1].lower() if "." in name else "", "size": 1000,
           "mtime": time.time(), "sha1": f"sha{_n[0]}", "category": "document"}
    row.update(cols)
    keys = ",".join(row)
    cur = c.execute(f"INSERT INTO items({keys}) VALUES({','.join('?' * len(row))})", list(row.values()))
    c.commit()
    return cur.lastrowid


@pytest.fixture
def add_item():
    return _add_item
