import io
import json

import pytest
from PIL import Image

from atlas import describe, headings, vision


@pytest.fixture(autouse=True)
def no_swap(monkeypatch):
    calls = {"to": 0, "back": 0}
    monkeypatch.setattr(vision, "swap_to_vision", lambda cfg, log: calls.__setitem__("to", calls["to"] + 1))
    monkeypatch.setattr(vision, "swap_back", lambda cfg, log: calls.__setitem__("back", calls["back"] + 1))
    return calls


CFG = {"vision_model": "g", "llm_base_url": "http://127.0.0.1:1234/v1", "chat_model": "q", "embed_model": "e",
       "allow_remote_llm": False}


def fake_embed(texts):
    return [[1.0, 0.0, 0.0] for _ in texts]


def img(tmp_path, name, size=(300, 200), fmt=None):
    p = tmp_path / name
    Image.new("RGB", size, (200, 30, 30)).save(p, format=fmt)
    return str(p)


def test_prepare_handles_gif_svg_corrupt_huge(tmp_path, monkeypatch):
    gif = tmp_path / "a.gif"
    frames = [Image.new("P", (2000, 1000), i) for i in range(3)]
    frames[0].save(gif, save_all=True, append_images=frames[1:])
    svg = tmp_path / "b.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50"><rect width="100" height="50" fill="red"/></svg>')
    bad = tmp_path / "c.png"
    bad.write_bytes(b"garbage")
    big = img(tmp_path, "d.png", size=(400, 400))
    for p in (gif, svg):
        out = describe.prepare_image(str(p))
        assert out and max(Image.open(io.BytesIO(out)).size) <= 1024
    assert describe.prepare_image(str(bad)) is None
    monkeypatch.setattr(describe, "MAX_PIXELS", 1000)
    assert describe.prepare_image(big) is None


def test_describe_image_parses_and_drops_bad_kind(tmp_path, monkeypatch, con):
    p = img(tmp_path, "logo.png")
    cands = headings.candidates(con, "image")
    monkeypatch.setattr(vision, "ask_image", lambda cfg, j, pr, mt: '```json\n{"caption": "Red ONGC logo", '
                        '"visible_text": "ONGC", "main_subject": "ONGC", "kind": "media.music", "is_document_photo": false}```')
    d = describe.describe_image(CFG, p, cands)
    assert d["caption"] == "Red ONGC logo" and d["main_subject"] == "ONGC" and d["kind"] is None


def test_junk_json_marks_failed_and_continues(tmp_path, monkeypatch, con, add_item):
    a = add_item(con, name="a.png", category="image", path=img(tmp_path, "a.png"), mtime=2)
    b = add_item(con, name="b.png", category="image", path=img(tmp_path, "b.png"), mtime=1)
    answers = iter(["not json at all", json.dumps({"caption": "A cat", "visible_text": "", "main_subject": "cat",
                                                   "kind": "images.photos", "is_document_photo": False})])
    monkeypatch.setattr(vision, "ask_image", lambda *a, **k: next(answers))
    n = describe.run_describe(CFG, con, progress=lambda m: None, embed=fake_embed)
    assert n == 2
    st = dict(con.execute("SELECT id, describe_status FROM items").fetchall())
    assert st[a] == "failed" and st[b] == "done"
    r = con.execute("SELECT kind_id, kind_reason, description, main_subject FROM items WHERE id=?", (b,)).fetchone()
    assert r[0] == "images.photos" and r[1].startswith("image shows") and "A cat" in r[2] and r[3] == "cat"


def test_manual_category_kept(tmp_path, monkeypatch, con, add_item):
    a = add_item(con, name="a.png", category="image", path=img(tmp_path, "a.png"), kind_id="images.memes",
                 kind_source="manual")
    monkeypatch.setattr(vision, "ask_image", lambda *a, **k: json.dumps(
        {"caption": "x", "visible_text": "", "main_subject": "", "kind": "images.photos", "is_document_photo": False}))
    describe.run_describe(CFG, con, progress=lambda m: None, embed=fake_embed)
    assert con.execute("SELECT kind_id FROM items WHERE id=?", (a,)).fetchone()[0] == "images.memes"


def test_description_becomes_searchable(tmp_path, monkeypatch, con, add_item):
    a = add_item(con, name="ChatGPT Image.png", category="image", path=img(tmp_path, "x.png"))
    monkeypatch.setattr(vision, "ask_image", lambda *a, **k: json.dumps(
        {"caption": "Wordmark logo for Oilfieldcorp", "visible_text": "", "main_subject": "Oilfieldcorp",
         "kind": "images.logos", "is_document_photo": False}))
    describe.run_describe(CFG, con, progress=lambda m: None, embed=fake_embed)
    hit = con.execute("SELECT c.item_id FROM chunks_fts f JOIN chunks c ON c.id=f.rowid "
                      "WHERE chunks_fts MATCH 'oilfieldcorp'").fetchall()
    assert [h[0] for h in hit] == [a]
    assert con.execute("SELECT vec IS NOT NULL FROM items WHERE id=?", (a,)).fetchone()[0] == 1


def test_cached_result_skips_model(tmp_path, monkeypatch, con, add_item):
    p = img(tmp_path, "x.png")
    a = add_item(con, name="x.png", category="image", path=p, sha1="same")
    good = json.dumps({"caption": "A dog", "visible_text": "", "main_subject": "dog", "kind": "images.photos",
                       "is_document_photo": False})
    calls = []
    monkeypatch.setattr(vision, "ask_image", lambda *a, **k: calls.append(1) or good)
    describe.run_describe(CFG, con, progress=lambda m: None, embed=fake_embed)
    con.execute("UPDATE items SET describe_status=NULL WHERE id=?", (a,))
    describe.run_describe(CFG, con, progress=lambda m: None, embed=fake_embed)
    assert len(calls) == 1


def test_stop_swaps_back(tmp_path, monkeypatch, con, add_item, no_swap):
    for n in range(3):
        add_item(con, name=f"{n}.png", category="image", path=img(tmp_path, f"{n}.png"))
    monkeypatch.setattr(vision, "ask_image", lambda *a, **k: json.dumps(
        {"caption": "x", "visible_text": "", "main_subject": "", "kind": "images.photos", "is_document_photo": False}))
    seen = []
    n = describe.run_describe(CFG, con, progress=lambda m: None, stop=lambda: len(seen) > 0 or seen.append(1),
                              embed=fake_embed)
    assert n == 1 and no_swap["back"] == 1


def test_protected_and_icons_not_pending(tmp_path, con, add_item):
    add_item(con, name="k.png", category="image", path=img(tmp_path, "k.png"), kind_id=headings.PROTECTED)
    add_item(con, name="i.png", category="image", path=img(tmp_path, "i.png"), kind_id="images.icons")
    ok = add_item(con, name="ok.png", category="image", path=img(tmp_path, "ok.png"))
    assert [r["id"] for r in describe.pending(con)] == [ok]
