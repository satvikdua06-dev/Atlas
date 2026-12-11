import os
import time

from atlas import config, watch


def make(tmp_path):
    cfg = config.load()
    cfg["root"] = str(tmp_path)
    return watch.FolderWatcher(cfg)


def test_new_file_triggers_once_after_it_settles(tmp_path):
    w = make(tmp_path)
    assert w.poll() is False                      # first look: just learns the folder
    (tmp_path / "new.pdf").write_bytes(b"x" * 100)
    assert w.poll() is False                      # seen, but may still be downloading
    assert w.poll() is True                       # unchanged since last look: ready
    w.accept()
    assert w.poll() is False


def test_growing_file_waits(tmp_path):
    w = make(tmp_path)
    w.poll()
    p = tmp_path / "big.zip"
    p.write_bytes(b"x" * 100)
    assert w.poll() is False
    p.write_bytes(b"x" * 5000)
    os.utime(p, (time.time() + 5, time.time() + 5))
    assert w.poll() is False                      # still changing
    assert w.poll() is True


def test_unfinished_download_is_ignored(tmp_path):
    w = make(tmp_path)
    w.poll()
    (tmp_path / "setup.exe.crdownload").write_bytes(b"x")
    assert w.poll() is False and w.poll() is False


def test_busy_job_retries_later(tmp_path):
    w = make(tmp_path)
    w.poll()
    (tmp_path / "a.txt").write_text("hi")
    w.poll()
    assert w.poll() is True                        # caller couldn't start a job: no accept()
    assert w.poll() is True                        # so it is offered again


def test_deleted_file_counts_as_change(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("hi")
    w = make(tmp_path)
    w.poll()
    p.unlink()
    w.poll()
    assert w.poll() is True
