import fitz
import pytest
from PIL import Image

from atlas import db, ocr, winocr

PRINTED = ("Coping strategies vary in their adaptive value. In everyday terms, when we say that someone coped with "
           "her problems, we imply that she handled them effectively. In reality, however, coping processes range "
           "from the helpful to the counterproductive, and we will distinguish between helpful patterns.")


def test_looks_printed():
    assert winocr.looks_printed(PRINTED)
    assert not winocr.looks_printed("l1 ,, ~ ;' Iu rn 7 / .. ~~ ii | l . - ' a 1 ( )")
    assert not winocr.looks_printed("Unit 5 OFDM")          # too little to trust
    assert not winocr.looks_printed("")


def make_pdf(tmp_path, pages):
    """pages: list of 'text' strings (a text layer) or None (an image-only page, like a scan)."""
    png = tmp_path / "scan.png"
    Image.new("RGB", (400, 500), (240, 240, 240)).save(png)
    doc = fitz.open()
    for p in pages:
        page = doc.new_page()
        if p:
            page.insert_textbox(fitz.Rect(40, 40, 560, 800), p, fontsize=10)
        else:
            page.insert_image(page.rect, filename=str(png))
    path = tmp_path / "doc.pdf"
    doc.save(path)
    return str(path)


@pytest.fixture
def scanned(tmp_path, con, add_item):
    def make(pages):
        path = make_pdf(tmp_path, pages)
        return add_item(con, name="doc.pdf", path=path, ext=".pdf", sha1="docsha", pages=len(pages), needs_ocr=1)
    return make


CFG = {"vision_model": "gemma", "chat_model": "qwen", "ocr_max_pages": 80, "llm_base_url": "http://127.0.0.1:1234/v1",
       "embed_model": "e"}


@pytest.fixture
def no_models(monkeypatch):
    calls = {"swap": 0, "gemma": 0}
    monkeypatch.setattr(ocr, "_swap_to_vision", lambda c, l: calls.__setitem__("swap", calls["swap"] + 1))
    monkeypatch.setattr(ocr, "_swap_back", lambda c, l: None)

    def gemma(cfg, page):
        calls["gemma"] += 1
        return "handwritten notes about OFDM", "normal"
    monkeypatch.setattr(ocr, "read_page", gemma)
    import atlas.indexer as ix
    monkeypatch.setattr(ix, "embed_pending", lambda *a, **k: 0)
    return calls


def models_used(con):
    return dict(con.execute("SELECT page, model FROM ocr_pages WHERE sha1='docsha'").fetchall())


def test_printed_scans_are_read_without_gemma(con, scanned, no_models, monkeypatch):
    scanned([None, None])
    monkeypatch.setattr(winocr, "available", lambda: True)
    monkeypatch.setattr(winocr, "read_images", lambda paths: [PRINTED for _ in paths])
    ocr.run_ocr(CFG, con, progress=lambda m: None)
    assert models_used(con) == {1: "windows-ocr", 2: "windows-ocr"}
    assert no_models["swap"] == 0 and no_models["gemma"] == 0          # Ask AI never paused
    assert con.execute("SELECT needs_ocr FROM items").fetchone()[0] == 2


def test_handwriting_still_goes_to_gemma(con, scanned, no_models, monkeypatch):
    scanned([None, None])
    monkeypatch.setattr(winocr, "available", lambda: True)
    monkeypatch.setattr(winocr, "read_images", lambda paths: [PRINTED, "l1 ,, ~ ;' Iu rn 7 / .. ~~"])
    ocr.run_ocr(CFG, con, progress=lambda m: None)
    assert models_used(con) == {1: "windows-ocr", 2: "gemma"}
    assert no_models["gemma"] == 1


def test_pages_with_text_are_never_sent_to_a_model(con, scanned, no_models, monkeypatch):
    scanned([PRINTED, None])
    sent = []
    monkeypatch.setattr(winocr, "available", lambda: True)
    monkeypatch.setattr(winocr, "read_images", lambda paths: sent.extend(paths) or [PRINTED for _ in paths])
    ocr.run_ocr(CFG, con, progress=lambda m: None)
    assert len(sent) == 1
    assert models_used(con) == {1: "text-layer", 2: "windows-ocr"}


def test_without_windows_ocr_everything_goes_to_gemma(con, scanned, no_models, monkeypatch):
    scanned([None])
    monkeypatch.setattr(winocr, "available", lambda: False)
    ocr.run_ocr(CFG, con, progress=lambda m: None)
    assert models_used(con) == {1: "gemma"}
