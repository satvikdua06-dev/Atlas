from types import SimpleNamespace

from atlas import topics, views
from test_course_pins import make_course


class FakeLLM:
    def __init__(self, answer=None, boom=False):
        self.answer, self.boom, self.seen = answer, boom, None

    def chat_json(self, messages, schema, max_tokens=1500):
        self.seen = messages
        if self.boom:
            raise OSError("model not running")
        return self.answer


def parse(con, answer=None, boom=False, text="payment screenshots go in payment proofs"):
    eng = SimpleNamespace(con=con, llm=FakeLLM(answer, boom))
    return views.parse_rule(eng, text), eng


def test_parse_maps_heading_name_to_id(con):
    out, eng = parse(con, {"field": "description", "op": "contains", "value": "payment",
                           "target_type": "category", "target_name": "Cheques & payment proofs"})
    assert out["rule"]["target"] == "records.payments" and out["rule"]["field"] == "description"
    assert "Cheques & payment proofs" in eng.llm.seen[-1]["content"] + eng.llm.seen[0]["content"]


def test_parse_maps_topic_and_course(con):
    t = topics.get_or_create_topic(con, "ONGC")
    out, _ = parse(con, {"field": "name", "op": "contains", "value": "ongc", "target_type": "topic", "target_name": "ongc"})
    assert out["rule"]["target"] == t
    make_course(con, name="Psychology", code="PTS")
    out, _ = parse(con, {"field": "name", "op": "contains", "value": "stress", "target_type": "course",
                         "target_name": "Psychology › Unit 4"})
    assert out["rule"]["target"] == "pts|4"


def test_parse_unknown_target_is_error(con):
    out, _ = parse(con, {"field": "name", "op": "contains", "value": "x", "target_type": "category", "target_name": "Nope"})
    assert "error" in out


def test_parse_llm_down_is_error(con):
    out, _ = parse(con, boom=True)
    assert "error" in out
    out, _ = parse(con, None)
    assert "error" in out


def test_parse_never_saves(con):
    parse(con, {"field": "description", "op": "contains", "value": "payment",
                "target_type": "category", "target_name": "Cheques & payment proofs"})
    assert con.execute("SELECT COUNT(*) FROM rules").fetchone()[0] == 0


def test_parse_course_by_alias_and_loose_wording(con):
    make_course(con, name="Psychology, Technology, & Society", code="", aliases=("PTS",))
    out, _ = parse(con, {"field": "description", "op": "contains", "value": "stress", "target_type": "course",
                         "target_name": "PTS unit 4"})
    assert out["rule"]["target"].endswith("|4")


def test_parse_finds_target_under_another_type(con):
    make_course(con, name="Psychology", code="PTS")
    out, _ = parse(con, {"field": "description", "op": "contains", "value": "stress", "target_type": "category",
                         "target_name": "PTS › Unit 4"})
    assert out["rule"]["target_type"] == "course" and out["rule"]["target"] == "pts|4"
