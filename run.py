"""File Atlas - offline map + search for a folder of downloads.

Usage:
  python run.py index        read new/changed files, build search index + embeddings
  python run.py structure    find CIF/syllabus files, build subject/unit trees, place files
  python run.py serve        open the app at http://127.0.0.1:8765 (re-indexes every N minutes)
  python run.py ocr          read scanned / handwritten PDFs with the local vision model (Gemma 4)
  python run.py organise     categories, topics, labels and links (after index/structure)
  python run.py describe     describe images with the local vision model (Gemma 4)
  python run.py all          index + structure + organise + serve
  python run.py search "query"
"""
import sys
import time


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    from atlas import config, db
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    cfg = config.load()
    con = db.connect(cfg["db_path"])

    if cmd in ("index", "all"):
        from atlas.indexer import index
        index(cfg, con, progress=log)
    if cmd in ("structure", "all"):
        from atlas.structure import build
        build(cfg, con, progress=log)
    if cmd in ("organise", "organize", "all"):
        from atlas.organise import organise
        organise(cfg, con, progress=log)
    if cmd == "describe":
        from atlas.describe import run_describe
        from atlas.organise import organise
        if run_describe(cfg, con, progress=log):
            organise(cfg, con, progress=log)
    if cmd == "ocr":
        from atlas.ocr import run_ocr
        from atlas.structure import build
        if run_ocr(cfg, con, progress=log):
            build(cfg, con, progress=log)
    if cmd == "search":
        from atlas.engine import Engine
        eng = Engine(cfg)
        for r in eng.search(" ".join(sys.argv[2:]), limit=15)["results"]:
            print(f"{r['score']:.2f}  {r['name']}  [{r['place'] or r['category']}]")
            if r.get("snippet"):
                print("       ", r["snippet"][:160].replace("\n", " "))
    if cmd in ("serve", "all"):
        from atlas.server import serve
        serve(cfg, log, open_browser="--no-browser" not in sys.argv)


if __name__ == "__main__":
    main()
