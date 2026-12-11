from atlas import headings, kinds


class FakeLLM:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def chat_json(self, messages, schema, max_tokens=1500):
        self.calls.append((messages, schema))
        return self.answer(messages, schema) if callable(self.answer) else self.answer


def doc(con, add_item, name="Quarterly report.pdf", text="Revenue grew in Q3 across all regions.", **kw):
    i = add_item(con, name=name, **kw)
    con.execute("INSERT INTO chunks(item_id, seq, page, text) VALUES(?,0,0,'File name: x')", (i,))
    con.execute("INSERT INTO chunks(item_id, seq, page, text) VALUES(?,1,1,?)", (i, text))
    con.commit()
    return dict(con.execute("SELECT * FROM items WHERE id=?", (i,)).fetchone())


def test_model_choice_must_be_candidate(con, add_item):
    it = doc(con, add_item)
    llm = FakeLLM({"kind": "media.music", "reason": "x", "main_subject": "y"})
    assert kinds.model_kind(llm, con, it, "desc") is None


def test_schema_enum_is_candidates(con, add_item):
    it = doc(con, add_item)
    llm = FakeLLM({"kind": "work.reports", "reason": "a report", "main_subject": "Q3 revenue"})
    assert kinds.model_kind(llm, con, it, "desc") == ("work.reports", "a report", "Q3 revenue")
    enum = llm.calls[0][1]["properties"]["kind"]["enum"]
    assert "work.reports" in enum and "media.music" not in enum


def test_prompt_changes_with_list_version(con, add_item):
    it = doc(con, add_item)
    llm = FakeLLM({"kind": "work.reports", "reason": "r", "main_subject": "s"})
    kinds.model_kind(llm, con, it, "desc")
    headings.set_override(con, "work.reports", description="Something else entirely")
    kinds.model_kind(llm, con, it, "desc")
    assert llm.calls[0][0] != llm.calls[1][0]


def test_doc_description_uses_text_not_header(con, add_item):
    it = doc(con, add_item, text="Binary exponential backoff in Ethernet. " * 40)
    d = kinds.doc_description(con, it["id"])
    assert "Binary exponential backoff" in d and "File name: x" not in d and len(d) < 900


def test_run_kinds_stores_and_falls_back_to_unknown(con, add_item):
    a = doc(con, add_item, name="a.pdf")
    b = doc(con, add_item, name="b.pdf")
    llm = FakeLLM(lambda m, s: {"kind": "work.reports", "reason": "r", "main_subject": "ONGC"}
                  if "a.pdf" in m[-1]["content"] else None)
    assert kinds.run_kinds({}, con, llm, progress=lambda m: None) == 2
    ra = con.execute("SELECT kind_id, kind_source, main_subject FROM items WHERE id=?", (a["id"],)).fetchone()
    rb = con.execute("SELECT kind_id, kind_reason FROM items WHERE id=?", (b["id"],)).fetchone()
    assert tuple(ra) == ("work.reports", "kind", "ONGC")
    assert rb[0] == headings.UNKNOWN and "no heading" in rb[1]


def test_run_kinds_rule_first_and_skips_model_for_protected(con, add_item):
    f = add_item(con, name="font.ttf", category="other")
    k = add_item(con, name="id_rsa", category="other", ext="")
    llm = FakeLLM(None)
    kinds.run_kinds({}, con, llm, progress=lambda m: None)
    assert con.execute("SELECT kind_id FROM items WHERE id=?", (f,)).fetchone()[0] == "design.fonts"
    assert con.execute("SELECT kind_id FROM items WHERE id=?", (k,)).fetchone()[0] == headings.PROTECTED
    assert llm.calls == []


def test_run_kinds_undescribed_image_is_provisional(con, add_item):
    i = add_item(con, name="pic.jpg", category="image", path="C:/none/pic.jpg")
    kinds.run_kinds({}, con, FakeLLM(None), progress=lambda m: None)
    r = con.execute("SELECT kind_id, kind_reason FROM items WHERE id=?", (i,)).fetchone()
    assert r[0] == "images.other" and "waiting" in r[1]


def test_run_kinds_keeps_manual(con, add_item):
    i = add_item(con, name="a.pdf", kind_id="images.logos", kind_source="manual")
    kinds.run_kinds({}, con, FakeLLM({"kind": "work.reports", "reason": "r", "main_subject": ""}), progress=lambda m: None)
    assert con.execute("SELECT kind_id FROM items WHERE id=?", (i,)).fetchone()[0] == "images.logos"


def test_run_kinds_respects_stop(con, add_item):
    for n in range(3):
        doc(con, add_item, name=f"d{n}.pdf")
    llm = FakeLLM({"kind": "work.reports", "reason": "r", "main_subject": ""})
    assert kinds.run_kinds({}, con, llm, progress=lambda m: None, stop=lambda: True) == 0


def test_repick_replaces_old_subject(con, add_item):
    it = doc(con, add_item, name="a.pdf")
    con.execute("UPDATE items SET main_subject='Satvik Dua' WHERE id=?", (it["id"],))
    con.commit()
    kinds.run_kinds({}, con, FakeLLM({"kind": "work.reports", "reason": "r", "main_subject": ""}), progress=lambda m: None)
    assert con.execute("SELECT main_subject FROM items WHERE id=?", (it["id"],)).fetchone()[0] is None


def test_model_cannot_pick_syllabus_but_name_can(con, add_item):
    it = doc(con, add_item, name="Lab-5.pdf")
    llm = FakeLLM({"kind": "work.reports", "reason": "r", "main_subject": ""})
    kinds.model_kind(llm, con, it, "desc")
    assert "study.syllabus" not in llm.calls[0][1]["properties"]["kind"]["enum"]
    assert kinds.rule_kind({"name": "DSP Syllabus 2026.pdf", "ext": ".pdf", "category": "document", "kind": "file",
                            "is_anchor": 0, "path": "x", "size": 1}, None)[0] == "study.syllabus"


def test_unrelated_heading_change_keeps_document_prompt(con, add_item):
    it = doc(con, add_item)
    llm = FakeLLM({"kind": "work.reports", "reason": "r", "main_subject": ""})
    kinds.model_kind(llm, con, it, "desc")
    headings.set_override(con, "images.memes", hidden=True)     # not a document heading
    kinds.model_kind(llm, con, it, "desc")
    assert llm.calls[0][0] == llm.calls[1][0]                    # same prompt -> answer comes from the cache
