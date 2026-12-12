import json

from atlas import courses, db, topics


def make_course(con, name="Psychology, Technology, & Society", code="", aliases=("PTS",), units=(1, 2, 3, 4)):
    sid = con.execute("INSERT INTO nodes(kind, name, code, aliases) VALUES('subject', ?, ?, ?)",
                      (name, code, json.dumps(list(aliases)))).lastrowid
    uids = {n: con.execute("INSERT INTO nodes(kind, parent, name, num) VALUES('unit', ?, ?, ?)",
                           (sid, f"Unit title {n}", n)).lastrowid for n in units}
    con.commit()
    return sid, uids


def test_pin_places_file_and_survives_rebuild(con, add_item):
    sid, uids = make_course(con)
    i = add_item(con, name="Culture and Stress.pdf")
    courses.set_course(con, i, sid, 4)
    assert con.execute("SELECT node_id, place_reason FROM items WHERE id=?", (i,)).fetchone()[:] == (uids[4], "set by you")
    # a structure rebuild deletes and recreates every course node with new ids
    con.execute("DELETE FROM nodes WHERE kind IN ('subject', 'unit')")
    con.execute("INSERT INTO nodes(kind, name) VALUES('subject', 'Something else')")
    con.execute("UPDATE items SET node_id=NULL")
    sid2, uids2 = make_course(con)
    courses.apply_course_pins(con)
    assert con.execute("SELECT node_id FROM items WHERE id=?", (i,)).fetchone()[0] == uids2[4] != uids[4]


def test_whole_course_and_no_course(con, add_item):
    sid, uids = make_course(con)
    a = add_item(con, name="a.pdf")
    b = add_item(con, name="b.pdf", node_id=uids[2])
    courses.set_course(con, a, sid, None)
    courses.set_course(con, b, None, None)          # "not in a course"
    courses.apply_course_pins(con)
    assert con.execute("SELECT node_id FROM items WHERE id=?", (a,)).fetchone()[0] == sid
    assert con.execute("SELECT node_id FROM items WHERE id=?", (b,)).fetchone()[0] is None


def test_course_example_places_unplaced_lookalike(con, add_item):
    sid, uids = make_course(con)
    ex = add_item(con, name="Coping.pdf", vec=db.to_blob([1, 0, 0]))
    near = add_item(con, name="Stress management.pdf", vec=db.to_blob([0.99, 0.1, 0]))
    placed = add_item(con, name="Group.pdf", vec=db.to_blob([0.98, 0.15, 0]), node_id=uids[3])
    far = add_item(con, name="DSP lab.pdf", vec=db.to_blob([0, 1, 0]))
    courses.set_course(con, ex, sid, 4, remember=True)
    courses.apply_course_pins(con)
    node = dict(con.execute("SELECT id, node_id FROM items").fetchall())
    assert node[near] == uids[4] and node[placed] == uids[3] and node[far] is None


def test_course_name_matches(con):
    sid, _ = make_course(con)
    assert courses.find_course(con, "PTS") == sid
    assert courses.find_course(con, "pts") == sid
    assert courses.find_course(con, "Psychology, Technology, & Society") == sid
    assert courses.find_course(con, "COURSES") is None
    assert courses.find_course(con, "ONGC") is None


def test_rename_carries_course_pin(con, add_item):
    from atlas import indexer
    sid, uids = make_course(con)
    a = add_item(con, name="a.pdf", sha1="same")
    courses.set_course(con, a, sid, 3)
    b = add_item(con, name="b.pdf", sha1="same")
    old = con.execute("SELECT sha1, kind_id, kind_source, kind_reason FROM items WHERE id=?", (a,)).fetchone()
    indexer.carry_corrections(con, a, b, old)
    indexer.forget_owner_rows(con, a)
    assert con.execute("SELECT count(*) FROM course_pins WHERE item_id=?", (a,)).fetchone()[0] == 0
    courses.apply_course_pins(con)
    assert con.execute("SELECT node_id FROM items WHERE id=?", (b,)).fetchone()[0] == uids[3]
