import pytest

from ink import profile


def ids(data):
    return [a["id"] for a in data["accounts"]]


def test_no_file_is_an_empty_profile(tmp_path):
    assert profile.load(tmp_path) == {"accounts": [], "default": None}
    assert not (tmp_path / profile.FILE).exists()


def test_default_follows_the_accounts(tmp_path):
    first = profile.add_account(tmp_path / "new", "Page one", "instagram", "@made.up")
    root = tmp_path / "new"
    assert first["accounts"][0]["handle"] == "made.up"
    a, b = ids(profile.add_account(root, "Page two", "tiktok"))
    assert profile.load(root)["default"] == a
    assert profile.set_default(root, b)["default"] == b
    assert profile.remove_account(root, b)["default"] == a
    assert profile.remove_account(root, a) == {"accounts": [], "default": None}


def test_removing_another_account_keeps_the_default(tmp_path):
    profile.add_account(tmp_path, "One", "instagram")
    a, b = ids(profile.add_account(tmp_path, "Two", "instagram"))
    assert profile.remove_account(tmp_path, b)["default"] == a


@pytest.mark.parametrize("name, platform, handle", [
    ("", "instagram", ""), ("  ", "instagram", ""), ("x" * 41, "instagram", ""), (None, "instagram", ""),
    ("PAGE one", "tiktok", ""), ("New", "myspace", ""), ("New", ["instagram"], ""),
    ("New", "instagram", "two words"), ("New", "instagram", "x" * 61), ("New", "instagram", 5)])
def test_bad_accounts_are_refused(tmp_path, name, platform, handle):
    before = profile.add_account(tmp_path, "Page One", "instagram")
    with pytest.raises(ValueError):
        profile.add_account(tmp_path, name, platform, handle)
    assert profile.load(tmp_path) == before


def test_update(tmp_path):
    profile.add_account(tmp_path, "One", "instagram", "first")
    a, b = ids(profile.add_account(tmp_path, "Two", "tiktok"))
    assert profile.update_account(tmp_path, a, name="ONE")["accounts"][0] == {
        "id": a, "name": "ONE", "platform": "instagram", "handle": "first"}
    assert profile.update_account(tmp_path, a, handle="")["accounts"][0]["handle"] == ""
    for bad in ({"name": "two"}, {"id": "x"}, {}):
        with pytest.raises(ValueError):
            profile.update_account(tmp_path, a, **bad)
    assert ids(profile.load(tmp_path)) == [a, b]


def test_unknown_ids(tmp_path):
    profile.add_account(tmp_path, "One", "instagram")
    for call in (profile.remove_account, profile.set_default, lambda r, i: profile.update_account(r, i, name="X")):
        with pytest.raises(profile.UnknownAccount):
            call(tmp_path, "nope")
    assert profile.account_name(tmp_path, "nope") == "" == profile.account_name(tmp_path, None)


def test_at_most_twenty_accounts(tmp_path):
    for n in range(profile.MAX_ACCOUNTS):
        profile.add_account(tmp_path, f"Page {n}", "instagram")
    with pytest.raises(ValueError, match="at most 20"):
        profile.add_account(tmp_path, "One more", "instagram")


@pytest.mark.parametrize("raw", [b"{not json", b"\xff\xfe", b"[]", b'{"accounts": []}',
                                 b'{"accounts": [{"id": "a"}], "default": null}',
                                 b'{"accounts": [], "default": "gone"}'])
def test_a_damaged_file_is_never_overwritten(tmp_path, raw):
    path = tmp_path / profile.FILE
    path.write_bytes(raw)
    for call in (lambda: profile.load(tmp_path), lambda: profile.add_account(tmp_path, "One", "instagram"),
                 lambda: profile.remove_account(tmp_path, "a"), lambda: profile.set_default(tmp_path, "a")):
        with pytest.raises(ValueError, match="damaged"):
            call()
    assert path.read_bytes() == raw
    assert profile.account_name(tmp_path, "a") == ""
