from types import SimpleNamespace

from atlas import commands, topics
from test_course_pins import make_course


class FakeLLM:
    def __init__(self, answer):
        self.answer = answer

    def chat_json(self, messages, schema, max_tokens=1500):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def eng_with(con, answer, hits=()):
    def search(q, limit=30, want_context=False):
        return {"results": [{"id": i, "name": n} for i, n in hits]}
    return SimpleNamespace(con=con, llm=FakeLLM(answer), search=search, cfg={"root": "C:/dl"})


def test_search_and_ask_run_without_confirming(con):
    out = commands.interpret(eng_with(con, {"action": "search", "files": "ONGC logo", "target_name": ""}), "find the ONGC logo")
    assert out["action"] == "search" and out["query"] == "ONGC logo" and not out["confirm"]
    out = commands.interpret(eng_with(con, {"action": "ask", "files": "", "target_name": ""}), "what is in DSP unit 2?")
    assert out["action"] == "ask" and out["query"] == "what is in DSP unit 2?"


def test_set_category_names_files_and_target(con, add_item):
    a = add_item(con, name="pay1.png")
    b = add_item(con, name="pay2.png")
    eng = eng_with(con, {"action": "set_category", "files": "payment screenshots", "target_name": "Cheques & payment proofs"},
                   hits=[(a, "pay1.png"), (b, "pay2.png")])
    out = commands.interpret(eng, "put payment screenshots in payment proofs")
    assert out["confirm"] and out["target"] == {"type": "category", "id": "records.payments", "name": "Cheques & payment proofs"}
    assert [f["id"] for f in out["files"]] == [a, b]
    assert "2 files" in out["summary"]


def test_exact_file_name_wins(con, add_item):
    a = add_item(con, name="Coping.pdf")
    other = add_item(con, name="Coping notes.pdf")
    make_course(con, name="Psychology", code="PTS")
    eng = eng_with(con, {"action": "set_course", "files": "Coping.pdf", "target_name": "PTS › Unit 4"},
                   hits=[(other, "Coping notes.pdf"), (a, "Coping.pdf")])
    out = commands.interpret(eng, "move coping.pdf to PTS unit 4")
    assert [f["id"] for f in out["files"]] == [a]
    assert out["target"]["type"] == "course" and out["target"]["id"] == "pts|4"


def test_make_real_gives_container(con):
    t = topics.get_or_create_topic(con, "ONGC")
    out = commands.interpret(eng_with(con, {"action": "make_real", "files": "", "target_name": "ONGC"}), "make ONGC a real folder")
    code = con.execute("SELECT code FROM nodes WHERE id=?", (t,)).fetchone()[0]
    assert out["container"] == f"topic:{code or t}" and out["confirm"]


def test_new_topic_allowed_for_add_topic(con, add_item):
    a = add_item(con, name="rig.pdf")
    eng = eng_with(con, {"action": "add_topic", "files": "rig.pdf", "target_name": "RigVision"}, hits=[(a, "rig.pdf")])
    out = commands.interpret(eng, "add rig.pdf to a new topic RigVision")
    assert out["target"] == {"type": "topic", "id": None, "name": "RigVision"}


def test_not_understood(con):
    out = commands.interpret(eng_with(con, OSError("down")), "blah")
    assert out["action"] == "unknown" and out["query"] == "blah"
    out = commands.interpret(eng_with(con, {"action": "set_category", "files": "x", "target_name": "Nope"}), "x to nope")
    assert out["action"] == "unknown"


def test_do_applies_confirmed_changes(con, add_item):
    a = add_item(con, name="pay1.png")
    b = add_item(con, name="Coping.pdf")
    sid, uids = make_course(con, name="Psychology", code="PTS")
    eng = SimpleNamespace(con=con)
    commands.do(eng, "set_category", [a], {"type": "category", "id": "records.payments"})
    assert con.execute("SELECT kind_id, kind_source FROM items WHERE id=?", (a,)).fetchone()[:] == ("records.payments", "manual")
    commands.do(eng, "set_course", [b], {"type": "course", "id": "pts|4"})
    assert con.execute("SELECT node_id FROM items WHERE id=?", (b,)).fetchone()[0] == uids[4]
    commands.do(eng, "add_topic", [a, b], {"type": "topic", "id": None, "name": "RigVision"})
    t = con.execute("SELECT id FROM nodes WHERE kind='topic' AND name='RigVision'").fetchone()[0]
    assert {r[0] for r in con.execute("SELECT item_id FROM item_topics WHERE node_id=?", (t,))} == {a, b}


def test_close_name_matches_existing_category_not_new_topic(con, add_item):
    a = add_item(con, name="pay1.png")
    eng = eng_with(con, {"action": "add_topic", "files": "payment screenshots", "target_name": "Payment Proofs"},
                   hits=[(a, "pay1.png")])
    out = commands.interpret(eng, "put payment screenshots in payment proofs")
    assert out["action"] == "set_category" and out["target"]["id"] == "records.payments"


def test_question_words_mean_ask(con):
    out = commands.interpret(eng_with(con, {"action": "search", "files": "DSP unit 2", "target_name": ""}),
                             "what do I need to study for DSP unit 2")
    assert out["action"] == "ask"
