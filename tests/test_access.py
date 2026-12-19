import pytest

from atlas import access


@pytest.fixture
def acon(con):
    access.ensure_schema(con)
    return con


def test_password_is_stored_scrambled_and_checks(acon):
    uid = access.create_user(acon, "anna", "Anna", "secret-pass-1", level_id=None, admin=False)
    row = acon.execute("SELECT pw_hash FROM users WHERE id=?", (uid,)).fetchone()
    assert "secret-pass-1" not in row[0]
    assert access.check_password(acon, "anna", "secret-pass-1")["id"] == uid
    assert access.check_password(acon, "anna", "wrong") is None
    assert access.check_password(acon, "nobody", "x") is None


def test_short_password_refused(acon):
    with pytest.raises(ValueError):
        access.create_user(acon, "bob", "Bob", "short", level_id=None)


def test_duplicate_username_refused(acon):
    access.create_user(acon, "anna", "Anna", "secret-pass-1", level_id=None)
    with pytest.raises(ValueError):
        access.create_user(acon, "ANNA", "Anna 2", "secret-pass-1", level_id=None)


def test_lockout_after_five_wrong_tries(acon):
    access.create_user(acon, "anna", "Anna", "secret-pass-1", level_id=None)
    lim = access.Limiter()
    for _ in range(5):
        assert lim.allowed("anna")
        lim.failed("anna")
    assert not lim.allowed("anna")


def test_session_roundtrip_and_logout(acon):
    uid = access.create_user(acon, "anna", "Anna", "secret-pass-1", level_id=None)
    tok = access.new_session(acon, uid)
    assert access.session_user(acon, tok)["username"] == "anna"
    access.end_session(acon, tok)
    assert access.session_user(acon, tok) is None


def test_disabled_user_has_no_session(acon):
    uid = access.create_user(acon, "anna", "Anna", "secret-pass-1", level_id=None)
    tok = access.new_session(acon, uid)
    access.update_user(acon, uid, disabled=True)
    assert access.session_user(acon, tok) is None


def test_folder_grants_cover_subfolders_and_stronger_wins(acon, add_item):
    a = add_item(acon, rel="Finance/q1.pdf", name="q1.pdf")
    b = add_item(acon, rel="Finance/Payroll/may.pdf", name="may.pdf")
    c = add_item(acon, rel="Engineering/spec.pdf", name="spec.pdf")
    d = add_item(acon, rel="Finance2/other.pdf", name="other.pdf")      # not inside "Finance"
    e = add_item(acon, rel="top.pdf", name="top.pdf")
    lvl = access.add_level(acon, "Staff")
    access.set_grants(acon, lvl, [{"folder": "Finance", "mode": "view"},
                                  {"folder": "Finance/Payroll", "mode": "edit"}])
    uid = access.create_user(acon, "anna", "Anna", "secret-pass-1", level_id=lvl)
    sc = access.scope(acon, access.get_user(acon, uid))
    assert sc.visible == {a, b}
    assert sc.editable == {b}
    assert c not in sc.visible and d not in sc.visible and e not in sc.visible


def test_whole_folder_grant_and_admin(acon, add_item):
    a = add_item(acon, rel="x/a.pdf", name="a.pdf")
    lvl = access.add_level(acon, "All")
    access.set_grants(acon, lvl, [{"folder": "", "mode": "view"}])
    uid = access.create_user(acon, "anna", "Anna", "secret-pass-1", level_id=lvl)
    assert a in access.scope(acon, access.get_user(acon, uid)).visible
    boss = access.create_user(acon, "boss", "Boss", "secret-pass-1", level_id=None, admin=True)
    assert access.scope(acon, access.get_user(acon, boss)).visible is None      # None = everything


def test_no_level_sees_nothing(acon, add_item):
    add_item(acon, rel="x/a.pdf", name="a.pdf")
    uid = access.create_user(acon, "anna", "Anna", "secret-pass-1", level_id=None)
    assert access.scope(acon, access.get_user(acon, uid)).visible == set()


def test_bad_grant_folder_refused(acon):
    lvl = access.add_level(acon, "Staff")
    for bad in ("../secret", "C:/Windows", "a/../../b"):
        with pytest.raises(ValueError):
            access.set_grants(acon, lvl, [{"folder": bad, "mode": "view"}])
    with pytest.raises(ValueError):
        access.set_grants(acon, lvl, [{"folder": "x", "mode": "owner"}])


def test_folder_list_and_editable_folders(acon, tmp_path):
    (tmp_path / "Finance" / "Payroll").mkdir(parents=True)
    (tmp_path / "Engineering").mkdir()
    (tmp_path / ".hidden").mkdir()
    assert access.list_folders(str(tmp_path)) == ["", "Engineering", "Finance", "Finance/Payroll"]
    lvl = access.add_level(acon, "Staff")
    access.set_grants(acon, lvl, [{"folder": "Finance", "mode": "edit"}, {"folder": "Engineering", "mode": "view"}])
    uid = access.create_user(acon, "anna", "Anna", "secret-pass-1", level_id=lvl)
    u = access.get_user(acon, uid)
    assert access.edit_folders(acon, u, str(tmp_path)) == ["Finance", "Finance/Payroll"]
    assert access.can_edit_folder(acon, u, "Finance/Payroll") and not access.can_edit_folder(acon, u, "Engineering")


def test_audit_records(acon):
    access.audit(acon, {"id": 3, "username": "anna"}, "search", "ONGC")
    rows = access.audit_log(acon, 10)
    assert rows[0]["username"] == "anna" and rows[0]["action"] == "search" and rows[0]["detail"] == "ONGC"
