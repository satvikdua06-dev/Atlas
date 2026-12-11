from atlas import db, links


def f(con, add_item, name, folder="", mtime=1000.0, vec=None, **kw):
    return add_item(con, name=name, rel=(folder + "/" if folder else "") + name, mtime=mtime,
                    vec=db.to_blob(vec) if vec is not None else None, **kw)


def edges(con, kind):
    return {(r[0], r[1]) for r in con.execute("SELECT a, b FROM edges WHERE kind=?", (kind,))}


def linked(con, kind, a, b):
    return (min(a, b), max(a, b)) in edges(con, kind)


def test_series_april_tags(con, add_item):
    ids = [f(con, add_item, f"april_36h11-{k}.png", mtime=k * 1e5) for k in range(7)]
    dup = f(con, add_item, "april_36h11-5 (1).png", dup_of=ids[5])
    other = f(con, add_item, "holiday.png")
    links.build_links(con)
    assert linked(con, "series", ids[0], ids[6]) and linked(con, "series", ids[2], ids[3])
    assert not any(dup in e or other in e for e in edges(con, "series"))
    r = con.execute("SELECT reason FROM edges WHERE kind='series' LIMIT 1").fetchone()[0]
    assert "april_36h11" in r


def test_series_bob_views(con, add_item):
    a = f(con, add_item, "bob_front.png", mtime=1)
    b = f(con, add_item, "bob_profile.png", mtime=1e6)
    c = f(con, add_item, "bob_hero.png", mtime=2e6)
    links.build_links(con)
    assert linked(con, "series", a, b) and linked(con, "series", b, c)


def test_series_needs_same_folder(con, add_item):
    a = f(con, add_item, "bob_front.png", folder="x", mtime=1)
    b = f(con, add_item, "bob_profile.png", folder="y", mtime=1e6)
    links.build_links(con)
    assert not linked(con, "series", a, b)


def test_mentions_topic_subject(con, add_item):
    t = con.execute("INSERT INTO nodes(kind, name, code) VALUES('topic', 'RigVision', 'topic:rigvision')").lastrowid
    m = f(con, add_item, "deck.pptx", mtime=1)
    con.execute("INSERT INTO item_topics VALUES(?, ?, 'entity', 'about RigVision')", (m, t))
    a = f(con, add_item, "email.pdf", mtime=1e6, description="Meeting about the rigvision demo next week")
    links.build_links(con)
    assert linked(con, "mentions", a, m)
    assert "rigvision" in con.execute("SELECT reason FROM edges WHERE kind='mentions'").fetchone()[0].lower()


def test_mentions_distinctive_file_name(con, add_item):
    b = f(con, add_item, "Kalman_tutorial.pdf", mtime=1)
    a = f(con, add_item, "notes.txt", mtime=1e6)
    con.execute("INSERT INTO chunks(item_id, seq, page, text) VALUES(?, 1, 1, 'see kalman_tutorial for details')", (a,))
    links.build_links(con)
    assert linked(con, "mentions", a, b)


def test_together_requires_similarity(con, add_item):
    a = f(con, add_item, "a.pdf", mtime=1000, vec=[1, 0, 0])
    b = f(con, add_item, "b.pdf", mtime=1060, vec=[0.9, 0.43, 0])
    c = f(con, add_item, "c.pdf", mtime=1070, vec=[0, 1, 0])
    d = f(con, add_item, "d.pdf", mtime=5000, vec=[1, 0, 0])
    links.build_links(con)
    assert linked(con, "together", a, b)
    assert not linked(con, "together", a, c) and not linked(con, "together", a, d)


def test_connections_sorted_and_limited(con, add_item):
    a = f(con, add_item, "a.pdf")
    others = [f(con, add_item, f"o{k}.pdf") for k in range(15)]
    for k, o in enumerate(others):
        con.execute("INSERT INTO edges(a, b, kind, weight, reason) VALUES(?, ?, 'similar', ?, 'similar content')",
                    (a, o, 0.8 + k / 100))
    copy = f(con, add_item, "a (1).pdf", dup_of=a)
    got = links.connections(con, a)
    assert len(got) == 10 and got[0]["id"] == copy and got[0]["reason"] == "same file (a copy)"
    assert got[1]["id"] == others[-1]


def test_single_word_names_are_not_mentions(con, add_item):
    b = f(con, add_item, "react.csv", mtime=1)
    a = f(con, add_item, "notes.txt", mtime=1e6, description="Built with react and a table component")
    links.build_links(con)
    assert not linked(con, "mentions", a, b)


def test_bulk_extraction_is_not_together(con, add_item):
    ids = [f(con, add_item, f"comp{k}.tsx", mtime=1000 + k, vec=[1, 0, 0]) for k in range(12)]
    links.build_links(con)
    assert not edges(con, "together")


def test_camera_numbering_is_not_a_series(con, add_item):
    a = f(con, add_item, "IMG_1234.jpg", mtime=1)
    b = f(con, add_item, "IMG_1240.jpg", mtime=1e6)
    links.build_links(con)
    assert not linked(con, "series", a, b)


def test_topic_named_in_many_files_is_background_not_mention(con, add_item):
    t = con.execute("INSERT INTO nodes(kind, name, code) VALUES('topic', 'LNMIIT', 'topic:lnmiit')").lastrowid
    m = f(con, add_item, "about.pdf", mtime=1)
    con.execute("INSERT INTO item_topics VALUES(?, ?, 'entity', 'about LNMIIT')", (m, t))
    for k in range(40):
        f(con, add_item, f"doc{k}.pdf", mtime=1e6 + k * 1e4, description="Assignment submitted at LNMIIT Jaipur")
    links.build_links(con)
    assert not edges(con, "mentions")
