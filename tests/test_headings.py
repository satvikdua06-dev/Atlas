from atlas import headings

USED_IDS = ("study.syllabus work.reports records.identity images.photos images.logos images.icons design.sources "
            "design.fonts design.3d media.companion code.projects code.scripts code.notebooks code.datasets "
            "code.ai_models code.databases code.config code.engineering code.circuits games.games games.mods "
            "games.saves software.apps software.disk_images software.logs software.links communication.emails "
            "communication.contacts protected.credentials other.archives other.unknown other.incomplete").split()


def test_every_heading_unique_and_grouped(con):
    hs = headings.load(con)
    ids = [h["id"] for h in hs]
    assert len(ids) == len(set(ids))
    assert len({h["group"] for h in hs}) == 12
    assert len(hs) >= 80
    assert set(USED_IDS) <= set(ids)


def test_override_renames_but_keeps_id(con):
    headings.set_override(con, "images.logos", name="Logos")
    h = headings.by_id(con)["images.logos"]
    assert h["name"] == "Logos" and h["group"] == "images"


def test_hidden_heading_excluded_from_candidates(con):
    headings.set_override(con, "images.memes", hidden=True)
    assert "images.memes" not in [h["id"] for h in headings.candidates(con, "image")]
    assert headings.by_id(con)["images.memes"]["hidden"]


def test_add_heading_appears_in_candidates(con):
    hid = headings.add_heading(con, "images", "Car photos", "Photos of cars")
    assert hid == "user.car-photos"
    assert hid in [h["id"] for h in headings.candidates(con, "image")]


def test_list_version_changes_when_overridden(con):
    v1 = headings.list_version(con)
    headings.set_override(con, "images.logos", description="Brand marks")
    assert headings.list_version(con) != v1


def test_candidates_by_broad(con):
    ids = [h["id"] for h in headings.candidates(con, "image")]
    assert "images.logos" in ids and "media.music" not in ids
