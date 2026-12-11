import json

from PIL import Image

from atlas import describe, headings, organise, vision


class FakeLLM:
    def status(self):
        return {"chat": True, "embed": True}

    def chat_json(self, messages, schema, max_tokens=1500):
        text = messages[-1]["content"]
        if "ONGC_proposal" in text:
            return {"kind": "work.reports", "reason": "a proposal", "main_subject": "ONGC"}
        return {"kind": "work.general", "reason": "general", "main_subject": ""}


CFG = {"vision_model": "g", "llm_base_url": "http://127.0.0.1:1234/v1", "chat_model": "q", "embed_model": "e"}


def real(tmp_path, name, data=b"x"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def test_organise_end_to_end(tmp_path, monkeypatch, con, add_item):
    png = tmp_path / "ChatGPT Image Jul 22.png"
    Image.new("RGB", (400, 300), (200, 0, 0)).save(png)
    logo = add_item(con, name=png.name, path=str(png), category="image")
    prop = add_item(con, name="ONGC_proposal.pdf", path=real(tmp_path, "ONGC_proposal.pdf"))
    con.execute("INSERT INTO chunks(item_id, seq, page, text) VALUES(?, 1, 1, 'Proposal for ONGC drilling safety')", (prop,))
    font = add_item(con, name="Inter.ttf", path=real(tmp_path, "Inter.ttf"), category="other")
    part = add_item(con, name="setup.exe.crdownload", path=real(tmp_path, "setup.exe.crdownload"), category="other")
    key = add_item(con, name="id_rsa", path=real(tmp_path, "id_rsa", b"-----BEGIN OPENSSH PRIVATE KEY-----"),
                   category="other", ext="")
    for k in range(30):
        add_item(con, name=f"misc{k}.pdf", path=real(tmp_path, f"misc{k}.pdf"), main_subject=f"thing {k}")
    monkeypatch.setattr(vision, "swap_to_vision", lambda c, l: None)
    monkeypatch.setattr(vision, "swap_back", lambda c, l: None)
    monkeypatch.setattr(vision, "ask_image", lambda *a, **k: json.dumps(
        {"caption": "Red ONGC logo wordmark", "visible_text": "ONGC", "main_subject": "ONGC", "kind": "images.logos",
         "is_document_photo": False}))
    describe.run_describe(CFG, con, progress=lambda m: None, embed=lambda t: [[1.0, 0, 0] for _ in t])
    out = organise.organise(CFG, con, progress=lambda m: None, llm=FakeLLM())
    cat = dict(con.execute("SELECT id, kind_id FROM items").fetchall())
    assert cat[logo] == "images.logos" and cat[prop] == "work.reports" and cat[font] == "design.fonts"
    assert cat[part] == headings.INCOMPLETE and cat[key] == headings.PROTECTED
    t = con.execute("SELECT id FROM nodes WHERE kind='topic' AND name='ONGC'").fetchone()[0]
    assert {r[0] for r in con.execute("SELECT item_id FROM item_topics WHERE node_id=?", (t,))} == {logo, prop}
    k = con.execute("SELECT description, vec, (SELECT count(*) FROM chunks WHERE item_id=items.id AND seq>0) "
                    "FROM items WHERE id=?", (key,)).fetchone()
    assert k[0] is None and k[1] is None and k[2] == 0
    labs = {r[0] for r in con.execute("SELECT value FROM labels WHERE item_id=?", (logo,))}
    assert {"png", "ai-generated"} <= labs
    assert out["categories"]["kind"] >= 5 and out["topics"]["topics"] == 1


def test_organise_without_chat_model_leaves_picks_for_later(tmp_path, con, add_item):
    class Down(FakeLLM):
        def status(self):
            return {"chat": False, "embed": False}

        def chat_json(self, *a, **k):
            raise AssertionError("must not be called")
    d = add_item(con, name="report.pdf", path=real(tmp_path, "report.pdf"))
    organise.organise(CFG, con, progress=lambda m: None, llm=Down())
    r = con.execute("SELECT kind_id, auto_kind FROM items WHERE id=?", (d,)).fetchone()
    assert r[0] == headings.UNKNOWN and r[1] is None
