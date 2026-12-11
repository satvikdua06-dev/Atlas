import numpy as np

from atlas import db, headings, learning, organise


def unit(*xs):
    v = np.array(xs, dtype=np.float32)
    return v / np.linalg.norm(v)


def put(con, add_item, name, vec=None, auto="images.photos", **kw):
    cols = dict(name=name, auto_kind=auto, auto_reason="model", kind_id=auto, kind_source="kind",
                vec=db.to_blob(vec) if vec is not None else None)
    cols.update(kw)
    return add_item(con, **cols)


def rule(con, target, field, op, value, basis=None, target_type="category"):
    con.execute("INSERT INTO rules(target_type, target, field, op, value, basis, enabled, created) VALUES(?,?,?,?,?,?,1,0)",
                (target_type, target, field, op, value, basis or learning.rule_basis(field)))
    con.commit()


def cat(con, i):
    return tuple(con.execute("SELECT kind_id, kind_source FROM items WHERE id=?", (i,)).fetchone())


def test_manual_category_survives_apply(con, add_item):
    i = put(con, add_item, "a.png")
    organise.set_category(con, i, "images.memes", remember=False)
    rule(con, "images.logos", "name", "starts_with", "a")
    organise.apply_categories(con)
    assert cat(con, i) == ("images.memes", "manual")
    assert con.execute("SELECT 1 FROM labels WHERE item_id=? AND value='manually-placed'", (i,)).fetchone()


def test_content_rule_beats_kind(con, add_item):
    i = put(con, add_item, "x.png", description="Red ONGC logo on white")
    rule(con, "images.logos", "description", "contains", "logo")
    organise.apply_categories(con)
    assert cat(con, i) == ("images.logos", "rule")


def test_name_rule_loses_to_content_and_flags_conflict(con, add_item):
    i = put(con, add_item, "IMG_001.jpg", auto="images.logos", description="ONGC logo")
    rule(con, "images.photos", "name", "starts_with", "IMG")
    organise.apply_categories(con)
    r = con.execute("SELECT kind_id, kind_reason FROM items WHERE id=?", (i,)).fetchone()
    assert r[0] == "images.logos" and "skipped" in r[1]
    labs = {x[0] for x in con.execute("SELECT value FROM labels WHERE item_id=? AND dim='status'", (i,))}
    assert {"rule-conflict", "needs-review"} <= labs


def test_name_rule_applies_when_content_agrees_or_unknown(con, add_item):
    a = put(con, add_item, "IMG_002.jpg", auto="images.photos")
    b = put(con, add_item, "IMG_003.jpg", auto=headings.UNKNOWN)
    c = put(con, add_item, "IMG_004.jpg", auto="images.other")
    rule(con, "images.photos", "name", "starts_with", "IMG")
    organise.apply_categories(con)
    assert cat(con, a)[0] == cat(con, b)[0] == cat(con, c)[0] == "images.photos"
    assert not con.execute("SELECT 1 FROM labels WHERE value='rule-conflict'").fetchone()


def test_strict_name_rule_always_applies(con, add_item):
    i = put(con, add_item, "IMG_9.jpg", auto="images.logos")
    rule(con, "images.photos", "name", "starts_with", "IMG", basis="name-strict")
    organise.apply_categories(con)
    assert cat(con, i) == ("images.photos", "rule")


def test_example_threshold_and_margin():
    t = {"images.logos": (np.stack([unit(1, 0, 0)]), ["l.png"]), "images.memes": (np.stack([unit(0, 1, 0)]), ["m.png"])}
    assert learning.nearest_target(unit(0.86, 0.84, 0), t) is None            # too close to call
    got = learning.nearest_target(unit(0.95, 0.2, 0), t)
    assert got[0] == "images.logos" and got[2] == "l.png"
    assert learning.nearest_target(unit(0.8, 0.0, 0.6), t) is None           # 0.80 < 0.85 with one example


def test_three_examples_lower_threshold():
    ex = np.stack([unit(1, 0, 0)] * 3)
    t = {"images.logos": (ex, ["a", "b", "c"])}
    assert learning.nearest_target(unit(0.82, 0.0, 0.57), t)[0] == "images.logos"


def test_example_places_lookalike(con, add_item):
    ex = put(con, add_item, "club logo.png", vec=unit(1, 0, 0))
    new = put(con, add_item, "badge.png", vec=unit(0.97, 0.1, 0))
    far = put(con, add_item, "beach.png", vec=unit(0, 1, 0))
    organise.set_category(con, ex, "images.logos", remember=True)
    organise.apply_categories(con)
    assert cat(con, new) == ("images.logos", "example")
    assert cat(con, far) == ("images.photos", "kind")
    assert "club logo.png" in con.execute("SELECT kind_reason FROM items WHERE id=?", (new,)).fetchone()[0]


def test_preview_lists_lookalikes(con, add_item):
    ex = put(con, add_item, "club logo.png", vec=unit(1, 0, 0))
    new = put(con, add_item, "badge.png", vec=unit(0.97, 0.1, 0))
    put(con, add_item, "beach.png", vec=unit(0, 1, 0))
    got = learning.preview(con, ex, "category", "images.logos")
    assert [g["id"] for g in got] == [new]


def test_suggest_rule_prefers_description_keyword(con, add_item):
    a = put(con, add_item, "IMG_1.png", description="Blue wordmark logo for a club")
    b = put(con, add_item, "IMG_2.png", description="Gold logo with a crest", kind_id="images.logos")
    con.execute("UPDATE items SET kind_id='images.logos' WHERE id=?", (b,))
    r = learning.suggest_rule(con, a, "category", "images.logos")
    assert (r["field"], r["op"], r["value"], r["basis"]) == ("description", "contains", "logo", "content")


def test_suggest_rule_falls_back_to_name_prefix(con, add_item):
    a = put(con, add_item, "IMG_20260101.jpg")
    put(con, add_item, "IMG_20250505.jpg", kind_id="images.photos")
    r = learning.suggest_rule(con, a, "category", "images.photos")
    assert r["field"] in ("kind", "name") and r["basis"] in ("content", "name")


def test_example_must_be_among_the_files_closest_neighbours(con, add_item):
    # a dense crowd: every file is ~0.9 similar to the example, but each has 5+ closer neighbours of its own
    rng = np.random.default_rng(0)
    base = unit(1, 0, 0, 0, 0, 0)
    ex = put(con, add_item, "example.pdf", vec=unit(1, 0.45, 0, 0, 0, 0))
    crowd = []
    for g in range(4):
        centre = base + 0.35 * np.eye(6)[2 + g]
        for k in range(6):
            v = centre + 0.02 * rng.standard_normal(6)
            crowd.append(put(con, add_item, f"c{g}{k}.pdf", vec=v / np.linalg.norm(v)))
    twin = put(con, add_item, "twin.pdf", vec=unit(1, 0.46, 0.01, 0, 0, 0))
    organise.set_category(con, ex, "work.reports", remember=True)
    got = {g["id"] for g in learning.preview(con, ex, "category", "work.reports")}
    assert twin in got and not (got & set(crowd))
