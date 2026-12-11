import json

from atlas import db, topics


def file(con, add_item, name, subject=None, **kw):
    return add_item(con, name=name, main_subject=subject, kind_id="work.reports", **kw)


def members(con, node):
    return {r[0] for r in con.execute("SELECT item_id FROM item_topics WHERE node_id=?", (node,))}


def topic_named(con, name):
    r = con.execute("SELECT id FROM nodes WHERE kind='topic' AND lower(name)=lower(?)", (name,)).fetchone()
    return r[0] if r else None


def pad(con, add_item, n=30):
    for k in range(n):                      # unrelated files so no subject crosses the 8% "generic" line
        file(con, add_item, f"misc{k}.pdf", f"subject {k}")


def test_two_files_same_subject_make_topic(con, add_item):
    pad(con, add_item)
    a = file(con, add_item, "ChatGPT Image.png", "ONGC", category="image")
    b = file(con, add_item, "proposal.pdf", "ONGC Ltd")
    topics.build_topics(con)
    t = topic_named(con, "ONGC")
    assert t and members(con, t) == {a, b}


def test_versions_only_do_not_make_topic(con, add_item):
    pad(con, add_item)
    file(con, add_item, "pitch_v1.pdf", "Acme pitch")
    file(con, add_item, "pitch_v2.pdf", "Acme pitch")
    topics.build_topics(con)
    assert topic_named(con, "Acme pitch") is None


def test_generic_subject_ignored(con, add_item):
    pad(con, add_item)
    file(con, add_item, "a.pdf", "Lab report")
    file(con, add_item, "b.pdf", "lab reports")
    topics.build_topics(con)
    assert not con.execute("SELECT 1 FROM nodes WHERE kind='topic'").fetchone()


def test_over_40_becomes_suggestion(con, add_item):
    for k in range(45):
        file(con, add_item, f"scada{k}.pdf", "SCADA systems")
    pad(con, add_item, 600)
    topics.build_topics(con)
    assert topic_named(con, "SCADA systems") is None
    s = con.execute("SELECT payload FROM suggestions WHERE kind='topic' AND status='open'").fetchone()
    assert s and len(json.loads(s[0])["items"]) == 45


def test_file_in_two_topics(con, add_item):
    pad(con, add_item)
    x = file(con, add_item, "compare.pdf", "ONGC")
    file(con, add_item, "o.pdf", "ONGC")
    file(con, add_item, "i.pdf", "IOCL")
    file(con, add_item, "i2.pdf", "IOCL")
    topics.build_topics(con)
    topics.set_topics(con, x, add=[topic_named(con, "IOCL")], remove=[], remember=False)
    topics.build_topics(con)
    assert x in members(con, topic_named(con, "ONGC")) and x in members(con, topic_named(con, "IOCL"))


def test_blocked_topic_not_readded_after_rebuild(con, add_item):
    pad(con, add_item)
    a = file(con, add_item, "a.pdf", "ONGC")
    file(con, add_item, "b.pdf", "ONGC")
    file(con, add_item, "c.pdf", "ONGC")
    topics.build_topics(con)
    t = topic_named(con, "ONGC")
    topics.set_topics(con, a, add=[], remove=[t], remember=False)
    topics.build_topics(con)
    assert a not in members(con, t)


def test_manual_topic_kept_after_rebuild(con, add_item):
    pad(con, add_item)
    a = file(con, add_item, "holiday.jpg", None, category="image")
    topics.set_topics(con, a, add=["Goa trip"], remove=[], remember=False)
    topics.build_topics(con)
    t = topic_named(con, "Goa trip")
    assert t and members(con, t) == {a}
    assert con.execute("SELECT source FROM item_topics WHERE item_id=?", (a,)).fetchone()[0] == "manual"


def test_accept_and_dismiss_suggestion(con, add_item):
    a, b = file(con, add_item, "x.pdf"), file(con, add_item, "y.pdf")
    topics.add_cluster_suggestions(con, [("RigVision Materials", [a, b]), ("Misc", [a])])
    rows = con.execute("SELECT id FROM suggestions ORDER BY id").fetchall()
    assert len(rows) == 1                               # single-file groups are not suggested
    topics.add_cluster_suggestions(con, [("RigVision stuff", [a, b])])
    assert con.execute("SELECT count(*) FROM suggestions").fetchone()[0] == 1   # same files: not suggested twice
    t = topics.accept_suggestion(con, rows[0][0], name="RigVision")
    assert members(con, t) == {a, b}
    c, d = file(con, add_item, "p.pdf"), file(con, add_item, "q.pdf")
    topics.add_cluster_suggestions(con, [("Other", [c, d])])
    sid = con.execute("SELECT id FROM suggestions WHERE status='open'").fetchone()[0]
    topics.dismiss_suggestion(con, sid)
    topics.add_cluster_suggestions(con, [("Other again", [c, d])])
    assert con.execute("SELECT count(*) FROM suggestions WHERE status='open'").fetchone()[0] == 0


def test_root_clusters_become_suggestions(con, add_item):
    course = con.execute("INSERT INTO nodes(kind, name) VALUES('subject', 'DSP')").lastrowid
    root = con.execute("INSERT INTO nodes(kind, name) VALUES('cluster', 'Engineering Docs')").lastrowid
    under = con.execute("INSERT INTO nodes(kind, parent, name) VALUES('cluster', ?, 'DSP Lab Tasks')", (course,)).lastrowid
    a = file(con, add_item, "a.pdf", node_id=root)
    b = file(con, add_item, "b.pdf", node_id=root)
    c = file(con, add_item, "c.pdf", node_id=under)
    topics.suggest_root_clusters(con)
    assert con.execute("SELECT count(*) FROM nodes WHERE id=?", (root,)).fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM nodes WHERE id=?", (under,)).fetchone()[0] == 1
    assert con.execute("SELECT node_id FROM items WHERE id=?", (a,)).fetchone()[0] is None
    assert con.execute("SELECT node_id FROM items WHERE id=?", (c,)).fetchone()[0] == under
    p = json.loads(con.execute("SELECT payload FROM suggestions").fetchone()[0])
    assert p["name"] == "Engineering Docs" and set(p["items"]) == {a, b}


def test_topic_rule_and_example(con, add_item):
    pad(con, add_item)
    t = topics.get_or_create_topic(con, "ONGC")
    a = file(con, add_item, "deck.pptx", "pitch", description="Pitch deck for ONGC drilling")
    con.execute("INSERT INTO rules(target_type, target, field, op, value, basis, enabled, created) "
                "VALUES('topic', ?, 'description', 'contains', 'ongc', 'content', 1, 0)", (str(t),))
    v = db.to_blob([1.0, 0.0, 0.0])
    ex = file(con, add_item, "ex.png", vec=v)
    near = file(con, add_item, "near.png", vec=db.to_blob([0.99, 0.1, 0.0]))
    topics.set_topics(con, ex, add=[t], remove=[], remember=True)
    topics.apply_topic_rules_and_examples(con)
    src = dict(con.execute("SELECT item_id, source FROM item_topics WHERE node_id=?", (t,)).fetchall())
    assert src[a] == "rule" and src[near] == "example" and src[ex] == "manual"


def test_subjects_inside_a_course_name_make_no_topic(con, add_item):
    con.execute("INSERT INTO nodes(kind, name, code, aliases) VALUES('subject', 'Digital Signal Processing', 'CC312', '[\"DSP\"]')")
    con.execute("INSERT INTO nodes(kind, name, code, aliases) VALUES('subject', 'Cloud and Edge Computing', '', '[\"CEC\"]')")
    pad(con, add_item)
    for s in ("DSP LAB", "DSP Lab Task", "signal processing", "cloud computing"):
        file(con, add_item, f"{s} a.pdf", s)
        file(con, add_item, f"{s} b.pdf", s)
    topics.build_topics(con)
    assert not con.execute("SELECT 1 FROM nodes WHERE kind='topic'").fetchone()


def test_everyday_words_make_no_topic(con, add_item):
    pad(con, add_item)
    for s in ("event", "song", "cover letter"):
        file(con, add_item, f"{s}1.pdf", s)
        file(con, add_item, f"{s}2.pdf", s)
    topics.build_topics(con)
    assert not con.execute("SELECT 1 FROM nodes WHERE kind='topic'").fetchone()


def test_recordings_make_no_topic(con, add_item):
    pad(con, add_item)
    for s in ("Recording", "sound effects"):
        file(con, add_item, f"{s}1.mp3", s)
        file(con, add_item, f"{s}2.mp3", s)
    topics.build_topics(con)
    assert not con.execute("SELECT 1 FROM nodes WHERE kind='topic'").fetchone()


def test_person_named_by_resumes_is_never_a_topic(con, add_item):
    pad(con, add_item, 80)                  # keep 4 files well under the 8% "too common" line
    add_item(con, name="Res (1).pdf", main_subject="Jane Doe", kind_id="work.resumes")
    add_item(con, name="cv_final.pdf", main_subject="Jane Doe", kind_id="work.resumes")
    add_item(con, name="Lab 3.pdf", main_subject="Jane Doe", kind_id="study.assignments")
    add_item(con, name="Lab 4.pdf", main_subject="Jane Doe", kind_id="study.assignments")
    topics.build_topics(con)
    assert not con.execute("SELECT 1 FROM nodes WHERE kind='topic'").fetchone()


def test_visual_description_of_images_is_not_a_topic(con, add_item):
    pad(con, add_item, 80)
    for k in range(3):
        file(con, add_item, f"april_{k}.png", "chessboard", category="image")
        file(con, add_item, f"WhatsApp Image {k}.jpeg", "Restaurant scene", category="image")
    topics.build_topics(con)
    assert not con.execute("SELECT 1 FROM nodes WHERE kind='topic'").fetchone()


def test_image_subject_that_names_something_is_a_topic(con, add_item):
    pad(con, add_item, 80)
    for s in ("ONGC", "RigVision", "United Nations"):
        file(con, add_item, f"{s} a.png", s, category="image")
        file(con, add_item, f"{s} b.png", s, category="image")
    topics.build_topics(con)
    names = {r[0] for r in con.execute("SELECT name FROM nodes WHERE kind='topic'")}
    assert names == {"ONGC", "RigVision", "United Nations"}


def test_image_subject_backed_by_a_document_is_a_topic(con, add_item):
    pad(con, add_item, 80)
    file(con, add_item, "shot1.png", "chess engine", category="image")
    file(con, add_item, "shot2.png", "chess engine", category="image")
    file(con, add_item, "Building a chess engine.pdf", "chess engine")
    topics.build_topics(con)
    assert con.execute("SELECT count(*) FROM item_topics").fetchone()[0] == 3


def test_near_duplicate_subjects_merge(con, add_item):
    pad(con, add_item, 80)
    for n, s in (("a.pdf", "physics notes"), ("b.pdf", "physics study notes"), ("c.pdf", "Physics notes"),
                 ("d.pdf", "physics study notes")):
        file(con, add_item, n, s)
    topics.build_topics(con)
    assert con.execute("SELECT count(*) FROM nodes WHERE kind='topic'").fetchone()[0] == 1
