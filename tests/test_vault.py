import json

import pytest

from test_jobs import POEM, cfg, fakes, make, make_card, root  # noqa: F401  (fixtures)

from ink import vault
from ink.jobs import approve, run_job, update_options


def approved(root, title="Quiet Room", fixes=None):
    job = make(root, title=title, fixes=fixes or {"wrod": "word"})
    run_job(job, cfg())
    approve(job, cfg())
    return job


def test_add_copies_an_approved_job(fakes, root, tmp_path):
    job = approved(root)
    folder = vault.add(job, cfg(), today="2026-12-21")
    assert folder == tmp_path / "vault" / "2026-12-21_quiet-room"
    names = sorted(p.name for p in (folder / "slides").iterdir())
    assert names == sorted(p.name for p in (job / "slides").glob("*.png")) and names[0] == "01.png"
    post = json.loads((folder / "post.json").read_text(encoding="utf-8"))
    assert post["id"] == folder.name and post["slides"] == len(names) and post["posted"] is False
    assert (post["content_type"], post["template"]) == ("post.carousel.text", "ivory") and "account" not in post
    assert {"from": "teh", "to": "the"} in post["fixes_applied"]
    assert "carry the nights" in (folder / "poem.txt").read_text(encoding="utf-8")
    assert (folder / "caption.txt").read_text(encoding="utf-8")
    assert not list((tmp_path / "vault").glob("*.partial"))
    index = vault.list_items(tmp_path / "vault")
    assert [i["id"] for i in index] == [folder.name] and index[0]["cover"] == "01.png"
    listed = tmp_path / "vault" / vault.INDEX
    listed.write_text(json.dumps([{k: v for k, v in index[0].items() if k != "source_job"}]), encoding="utf-8")
    assert vault.list_items(tmp_path / "vault")[0]["source_job"] == job.name  # an older index is made again


def test_add_refuses_unapproved_or_stale_jobs(fakes, root):
    job = make(root)
    run_job(job, cfg())
    with pytest.raises(ValueError, match="not approved"):
        vault.add(job, cfg())
    approve(job, cfg())
    data = json.loads((job / "storyboard.json").read_text(encoding="utf-8"))
    data["slides"] = data["slides"][:1]
    (job / "storyboard.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="changed since"):
        vault.add(job, cfg())


def test_same_day_twice_gets_a_new_folder(fakes, root):
    job = approved(root)
    first = vault.add(job, cfg(), today="2026-12-21")
    second = vault.add(job, cfg(), today="2026-12-21")
    assert first.name == "2026-12-21_quiet-room" and second.name == "2026-12-21_quiet-room-2"


def test_mark_posted_and_back(fakes, root, tmp_path):
    folder = vault.add(approved(root), cfg(), today="2026-12-21")
    vroot = tmp_path / "vault"
    post = vault.mark_posted(vroot, folder.name)
    assert post["posted"] is True and post["posted_at"]
    assert vault.list_items(vroot)[0]["posted"] is True
    post = vault.mark_posted(vroot, folder.name, posted=False)
    assert post["posted"] is False and post["posted_at"] is None


@pytest.mark.parametrize("bad", ["../etc", "2026-12-21_x/../y", "", "nope", "2026-12-21_UPPER"])
def test_item_folder_rejects_bad_ids(tmp_path, bad):
    with pytest.raises(ValueError):
        vault.item_folder(tmp_path, bad)


def test_vault_dir_setting(monkeypatch, tmp_path):
    monkeypatch.delenv("INK_VAULT_DIR", raising=False)
    monkeypatch.setattr(vault.jobs, "ROOT", tmp_path)
    assert vault.vault_dir(cfg(vault_dir="v")) == tmp_path / "v"
    monkeypatch.setenv("INK_VAULT_DIR", str(tmp_path / "env"))
    assert vault.vault_dir(cfg(vault_dir="v")) == tmp_path / "env"


def test_vault_keeps_retyped_slides(fakes, root):
    from ink import jobs as j
    job = make(root, fixes={"wrod": "word"})
    run_job(job, cfg())
    j.request_changes(job, slide_text={"0": "Line one\nline two"})
    run_job(job, cfg())
    approve(job, cfg())
    folder = vault.add(job, cfg(), today="2026-12-21")
    assert (folder / "poem.txt").read_text(encoding="utf-8").startswith("Line one\nline two\n\n")


def test_a_card_keeps_its_type_paper_and_account(fakes, root):
    job = make_card(root, template="midnight", account="ab12")
    run_job(job, cfg())
    approve(job, cfg())
    folder = vault.add(job, cfg(), today="2026-12-21")
    post = vault.read_item(vault.item_folder(folder.parent, "2026-12-21_quiet-room-card"))
    assert (post["content_type"], post["template"], post["account"]) == ("post.single", "midnight", "ab12")
    assert post["number"] == 0 and post["slide_files"] == ["01.png"]
