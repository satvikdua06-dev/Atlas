from types import SimpleNamespace

from atlas import courses, learning, views
from test_course_pins import make_course


def eng_for(con):
    return SimpleNamespace(con=con)


def test_describe_rule_plain_words():
    d = learning.describe_rule
    assert d({"field": "description", "op": "contains", "value": "logo"}) == 'what it\'s about mentions "logo"'
    assert d({"field": "name", "op": "starts_with", "value": "IMG"}) == 'file name starts with "IMG"'
    assert d({"field": "extension", "op": "equals", "value": "pdf"}) == 'file type is "pdf"'


def test_rule_preview_counts_without_saving(con, add_item):
    add_item(con, name="IMG_1.jpg")
    add_item(con, name="IMG_2.jpg")
    add_item(con, name="notes.pdf")
    out = views.rules(eng_for(con), {"action": "preview", "rule": {
        "field": "name", "op": "starts_with", "value": "img", "target_type": "category", "target": "images.photos"}})
    assert out["count"] == 2 and sorted(out["sample"]) == ["IMG_1.jpg", "IMG_2.jpg"]
    assert con.execute("SELECT COUNT(*) FROM rules").fetchone()[0] == 0


def _course_rule(con):
    views.save_rule(eng_for(con), {"field": "name", "op": "contains", "value": "stress",
                                   "target_type": "course", "target": "pts|4"}, reapply=False)


def test_course_rule_places_unpinned_file(con, add_item):
    sid, uids = make_course(con, code="PTS")
    f = add_item(con, name="Culture and Stress.pdf")
    _course_rule(con)
    courses.apply_course_pins(con)
    node, why = con.execute("SELECT node_id, place_reason FROM items WHERE id=?", (f,)).fetchone()
    assert node == uids[4] and why.startswith("your rule")


def test_course_rule_loses_to_pin(con, add_item):
    sid, uids = make_course(con, code="PTS")
    f = add_item(con, name="Culture and Stress.pdf")
    courses.set_course(con, f, sid, 3)
    _course_rule(con)
    courses.apply_course_pins(con)
    assert con.execute("SELECT node_id FROM items WHERE id=?", (f,)).fetchone()[0] == uids[3]


def test_update_rule_recomputes_basis(con):
    e = eng_for(con)
    rid = views.save_rule(e, {"field": "name", "op": "contains", "value": "logo",
                              "target_type": "category", "target": "images.logos"}, reapply=False)
    views.rules(e, {"action": "update", "rule": {"id": rid, "field": "description", "op": "contains",
                                                  "value": "logo", "target": "images.logos"}})
    assert con.execute("SELECT basis FROM rules WHERE id=?", (rid,)).fetchone()[0] == "content"


def test_course_rule_target_name(con):
    make_course(con, name="Psychology", code="PTS")
    e = eng_for(con)
    views.save_rule(e, {"field": "name", "op": "contains", "value": "x", "target_type": "course",
                        "target": "pts|4"}, reapply=False)
    r = views.rules(e)["rules"][0]
    assert r["target_name"] == "Psychology › Unit 4"


def test_rules_lists_targets_for_the_builder(con):
    make_course(con, name="Psychology", code="PTS", units=(1, 2))
    tg = views.rules(eng_for(con))["targets"]
    assert {"target": "pts|2", "name": "Psychology › Unit 2"} in tg["course"]
    assert {"target": "pts|", "name": "Psychology"} in tg["course"]
    assert any(c["id"] == "records.payments" for c in tg["category"])
