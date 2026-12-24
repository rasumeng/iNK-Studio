import importlib
import json
import re
import sys
import types
from pathlib import Path

import pytest


def _stub_missing_modules():
    """Other agents are still writing poem, llm and render; stub only what is not there yet."""
    specs = {"poem": ["fix_spelling", "split_units", "break_by_rules"],
             "llm": ["break_by_model"],
             "render": ["render_slides"]}
    for name, funcs in specs.items():
        full = f"ink.{name}"
        try:
            importlib.import_module(full)
            continue
        except ImportError:
            pass
        mod = types.ModuleType(full)
        for f in funcs:
            setattr(mod, f, None)
        sys.modules[full] = mod
        setattr(importlib.import_module("ink"), name, mod)


_stub_missing_modules()

from ink import cli, jobs  # noqa: E402
from ink.jobs import (approve, create_job, job_folder, read_job, run_job,  # noqa: E402
                      status, title_from, update_options)

POEM = (
    "I wonder what the quiet mirror keeps.\n"
    "I am tired of the weight I carry teh nights.\n"
    "\n"
    "The map is lost in pieces, and the page is blank.\n"
    "Wrod by wrod I start again.\n"
)
OTHER = "Another poem about the sea.\nWith three lines of it.\nAnd a fourth.\n"
STAGES = ["analysis", "storyboard", "slides", "caption", "songs"]


def fake_fix(text, fixes):
    fixed, unsure = [], []
    for wrong, default in (("teh", "the"), ("wrod", None)):
        if not re.search(rf"\b{wrong}\b", text):
            continue
        right = fixes.get(wrong, default)
        if right is None:
            unsure.append({"word": wrong, "suggestion": "word"})
            continue
        if right != wrong:
            text = re.sub(rf"\b{wrong}\b", right, text)
            fixed.append({"from": wrong, "to": right})
    return text, fixed, unsure


def fake_split(text):
    units, gap = [], False
    for line in text.split("\n"):
        if not line.strip():
            gap = True
            continue
        units.append({"text": line, "gap": gap})
        gap = False
    return units


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    state = {"calls": [], "rendered": [], "model_ok": True, "fail_render": False,
             "line": "Some rooms only make sense after we leave them."}
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(jobs, "ROOT", repo)
    monkeypatch.setenv("INK_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("INK_VAULT_DIR", str(tmp_path / "vault"))

    def fix_spelling(text, fixes):
        state["calls"].append("fix")
        return fake_fix(text, fixes)

    def split_units(text):
        return fake_split(text)

    def break_by_rules(units):
        state["calls"].append("rules")
        return list(range(0, len(units), 2))

    def break_by_model(units, model):
        state["calls"].append("model")
        if not state["model_ok"]:
            return None
        return list(range(0, len(units), 3))

    def render_slides(title, slides, out_dir, signature="", signature_image=None):
        state["calls"].append("render")
        if state["fail_render"]:
            raise OSError("browser missing")
        state["rendered"].append(slides)
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for i in range(len(slides)):
            path = out_dir / f"{i + 1:02d}.png"
            path.write_bytes(b"png")
            paths.append(path)
        return paths

    def render_card(units, out_dir, template="ivory", signature="", signature_image=None):
        state["template"] = template
        return render_slides("", [units], out_dir, signature, signature_image)

    def caption_line(text, model):
        state["calls"].append("line")
        return state["line"]

    monkeypatch.setattr(jobs.card, "render_card", render_card)
    monkeypatch.setattr(jobs.llm, "caption_line", caption_line)
    monkeypatch.setattr(jobs.poem, "fix_spelling", fix_spelling)
    monkeypatch.setattr(jobs.poem, "split_units", split_units)
    monkeypatch.setattr(jobs.poem, "break_by_rules", break_by_rules)
    monkeypatch.setattr(jobs.llm, "break_by_model", break_by_model)
    monkeypatch.setattr(jobs.render, "render_slides", render_slides)
    return state


@pytest.fixture
def root(tmp_path):
    return tmp_path / "jobs"


def cfg(**kw):
    return dict(jobs.DEFAULTS, **kw)


def make(root, text=POEM, title="Quiet Room", model="", fixes=None, number=None):
    return create_job(root, text, title, model, fixes or {}, number)


def run(job, **kw):
    return run_job(job, cfg(**kw))


def test_second_run_is_all_cached(fakes, root):
    job = make(root)
    assert run(job)["ran"] == STAGES
    fakes["calls"].clear()
    assert run(job)["ran"] == []
    assert fakes["calls"] == []


def test_model_change_reruns_storyboard_slides_and_caption_only(fakes, root):
    job = make(root)
    run(job)
    update_options(job, model="llama")
    fakes["calls"].clear()
    assert run(job)["ran"] == ["storyboard", "slides", "caption"]
    assert "model" in fakes["calls"]


def test_signature_change_reruns_slides_and_caption_only(fakes, root):
    job = make(root)
    run(job)
    assert run(job, signature="Ink")["ran"] == ["slides", "caption"]


def test_design_file_change_reruns_slides_only(fakes, root, tmp_path, monkeypatch):
    design = tmp_path / "ivory.html"
    design.write_text("v1", encoding="utf-8")
    monkeypatch.setattr(jobs, "DESIGN_FILES", [design])
    job = make(root)
    run(job)
    design.write_text("v2", encoding="utf-8")
    assert run(job)["ran"] == ["slides"]


def test_poem_edit_reruns_downstream_stages(fakes, root):
    job = make(root)
    run(job)
    (job / "original.txt").write_text(OTHER, encoding="utf-8")
    ran = run(job)["ran"]
    assert ran[:3] == ["analysis", "storyboard", "slides"]


def test_hand_edited_storyboard_flows_into_slides_and_is_kept_then_backed_up(fakes, root):
    job = make(root)
    run(job)
    sb = job / "storyboard.json"
    data = json.loads(sb.read_text(encoding="utf-8"))
    data["slides"] = [[u for s in data["slides"] for u in s]]
    sb.write_text(json.dumps(data), encoding="utf-8")

    fakes["calls"].clear()
    assert run(job)["ran"] == ["slides"]
    assert len(fakes["rendered"][-1]) == 1
    assert len(json.loads(sb.read_text(encoding="utf-8"))["slides"]) == 1
    assert not (job / "storyboard.edited.json").exists()

    (job / "original.txt").write_text(OTHER, encoding="utf-8")
    run(job)
    backup = json.loads((job / "storyboard.edited.json").read_text(encoding="utf-8"))
    assert len(backup["slides"]) == 1
    assert len(json.loads(sb.read_text(encoding="utf-8"))["slides"]) > 1


def test_second_backup_gets_a_numbered_name(fakes, root):
    job = make(root)
    run(job)
    (job / "caption.txt").write_text("mine 1", encoding="utf-8")
    (job / "original.txt").write_text(OTHER, encoding="utf-8")
    run(job)
    (job / "caption.txt").write_text("mine 2", encoding="utf-8")
    (job / "original.txt").write_text(POEM, encoding="utf-8")
    run(job)
    assert (job / "caption.edited.txt").read_text(encoding="utf-8") == "mine 1"
    assert (job / "caption.edited2.txt").read_text(encoding="utf-8") == "mine 2"


def test_invalid_hand_edit_raises_before_anything_is_written(fakes, root):
    job = make(root)
    run(job)
    before = (job / "analysis.json").read_bytes()
    (job / "storyboard.json").write_text("{not json", encoding="utf-8")
    (job / "original.txt").write_text(OTHER, encoding="utf-8")
    with pytest.raises(ValueError, match="storyboard.json"):
        run(job)
    assert (job / "analysis.json").read_bytes() == before


def test_failed_model_falls_back_and_is_retried_next_run(fakes, root):
    job = make(root, model="llama")
    fakes["model_ok"] = False
    first = run(job)
    assert "storyboard" in first["ran"]
    assert first["splitter"] == "rules"
    assert read_job(job)["done"]["storyboard"]["retry"] is True
    approve(job, cfg())  # it works with no model

    fakes["model_ok"] = True
    fakes["calls"].clear()
    second = run(job)
    assert "storyboard" in second["ran"] and "model" in fakes["calls"]
    assert second["splitter"] == "llama"
    assert "retry" not in read_job(job)["done"]["storyboard"]
    assert read_job(job)["approved"] is False
    assert not (job / "storyboard.edited.json").exists()


def test_still_failing_model_is_asked_again_each_run(fakes, root):
    job = make(root, model="llama")
    fakes["model_ok"] = False
    run(job)
    fakes["calls"].clear()
    assert run(job)["splitter"] == "rules"
    assert "model" in fakes["calls"]
    assert not (job / "storyboard.edited.json").exists()


def test_a_retry_that_fails_again_keeps_the_approval(fakes, root):
    job = make(root, model="llama")
    fakes["model_ok"], fakes["line"] = False, None
    run(job)
    approve(job, cfg())
    fakes["calls"].clear()
    assert run(job)["ran"] == ["storyboard", "caption"]
    assert "model" in fakes["calls"] and "line" in fakes["calls"]
    assert read_job(job)["approved"] is True
    assert status(root, cfg())[0]["state"] == "approved"


def test_a_retry_never_undoes_the_authors_edits(fakes, root):
    job = make(root, model="llama")
    fakes["model_ok"], fakes["line"] = False, None
    run(job)
    (job / "caption.txt").write_text("mine", encoding="utf-8")
    jobs.request_changes(job, slide_text={"1": "typed by hand"})
    fakes["model_ok"], fakes["line"] = True, "A line that would replace the caption."
    assert run(job)["ran"] == ["slides"]  # new breaks would move the retyped slide
    assert (job / "caption.txt").read_text(encoding="utf-8") == "mine"


def test_approve_needs_a_finished_run_and_resets_after_rerun(fakes, root):
    job = make(root)
    with pytest.raises(ValueError, match="ink run"):
        approve(job, cfg())
    run(job)
    approve(job, cfg())
    assert read_job(job)["approved"] is True

    update_options(job, fixes={"wrod": "word"})
    run(job)
    assert read_job(job)["approved"] is False


def test_approve_refuses_hand_edit_that_makes_slides_stale(fakes, root):
    job = make(root)
    run(job)
    approve(job, cfg())
    data = json.loads((job / "storyboard.json").read_text(encoding="utf-8"))
    data["slides"] = data["slides"][:1]
    (job / "storyboard.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="out of date"):
        approve(job, cfg())


@pytest.mark.parametrize("slug", ["../escape", "..", "a/b", "a\\b", ""])
def test_slug_traversal_is_rejected(fakes, root, capsys, slug):
    assert cli.main(["run", slug]) == 1
    assert "not a job name" in capsys.readouterr().err
    with pytest.raises(ValueError):
        job_folder(root, slug)


def test_unknown_slug_is_a_clean_error(fakes, root, capsys):
    assert cli.main(["approve", "nope"]) == 1
    assert "no job named 'nope'" in capsys.readouterr().err


def test_duplicate_title_is_refused(root):
    make(root, title="Quiet Room")
    with pytest.raises(FileExistsError, match="ink run quiet-room"):
        make(root, title="Quiet Room")


def test_numbers_follow_the_highest_existing(root):
    a = make(root, title="A one")
    b = make(root, title="B two")
    c = make(root, title="C seven", number=7)
    d = make(root, title="D eight")
    assert [read_job(j)["number"] for j in (a, b, c, d)] == [1, 2, 7, 8]


def test_broken_job_shows_in_status_without_crashing(fakes, root):
    good = make(root, title="Good One")
    make(root, title="Bad One")
    make(root, title="Not Run")
    (root / "bad-one" / "job.json").write_text("{not json", encoding="utf-8")
    run(good)
    rows = status(root, cfg())
    by_slug = {r["slug"]: r for r in rows}
    assert by_slug["bad-one"]["state"] == "broken"
    assert by_slug["good-one"]["state"] == "ready"
    assert by_slug["not-run"]["state"] == "needs run"
    assert rows[-1]["slug"] == "bad-one"


def test_status_lists_approved_jobs(fakes, root):
    job = make(root)
    run(job)
    approve(job, cfg())
    assert status(root, cfg())[0]["state"] == "approved"


def test_original_text_is_stored_once_and_never_changed(fakes, root):
    job = create_job(root, "\ufeffFirst line here.\r\nSecond line here.\r\n", "Bom Test", "", {})
    original = (job / "original.txt").read_bytes()
    assert original == b"First line here.\nSecond line here.\n"
    run(job)
    update_options(job, fixes={"teh": "the"})
    run(job, signature="Ink")
    assert (job / "original.txt").read_bytes() == original


def test_title_from_file_name():
    assert title_from(Path("quiet-room_of-the-sea.txt")) == "Quiet Room of the Sea"
    assert title_from(Path("Quiet Poem.txt")) == "Quiet Poem"
    assert title_from(Path("the end.txt")) == "The End"


def test_slug_falls_back_and_avoids_reserved_names(root):
    assert create_job(root, POEM, "Con", "", {}).name == "con-poem"
    assert create_job(root, POEM, "!!!", "", {}).name == "untitled"


def test_empty_poem_is_refused(root):
    with pytest.raises(ValueError):
        create_job(root, " \n\t", "Blank", "", {})


def test_config_errors_are_clear(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "ROOT", tmp_path)
    (tmp_path / "config.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        jobs.load_config()
    (tmp_path / "config.json").write_text('{"modle": "x"}', encoding="utf-8")
    with pytest.raises(ValueError, match="unknown key"):
        jobs.load_config()
    (tmp_path / "config.json").write_text('{"model": "llama"}', encoding="utf-8")
    assert jobs.load_config()["model"] == "llama"


def test_onedrive_jobs_folder_warns(fakes, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("INK_JOBS_DIR", str(tmp_path / "OneDrive" / "ink-jobs"))
    assert cli.main(["status"]) == 0
    assert "OneDrive" in capsys.readouterr().err


def test_cli_new_reports_fixes_unsure_and_commands(fakes, root, tmp_path, capsys):
    poem_file = tmp_path / "poem.txt"
    poem_file.write_text(POEM, encoding="utf-8")
    assert cli.main(["new", str(poem_file), "--title", "Quiet Room"]) == 0
    out = capsys.readouterr().out
    assert "fixed: teh -> the" in out
    assert "unsure: wrod (left as written), maybe word?" in out
    assert "ink run quiet-room --fix wrod=word" in out
    assert "ink run quiet-room --fix wrod=wrod" in out
    assert "slides:" in out and "songs:" in out

    assert cli.main(["run", "quiet-room", "--fix", "wrod=word"]) == 0
    out = capsys.readouterr().out
    assert "fixed: wrod -> word" in out
    assert "unsure" not in out

    assert cli.main(["approve", "quiet-room"]) == 0
    assert read_job(job_folder(root, "quiet-room"))["approved"] is True


def test_new_keeps_job_when_run_fails(fakes, root, tmp_path, capsys):
    poem_file = tmp_path / "poem.txt"
    poem_file.write_text(POEM, encoding="utf-8")
    fakes["fail_render"] = True
    assert cli.main(["new", str(poem_file), "--title", "Quiet Room"]) == 1
    err = capsys.readouterr().err
    assert "browser missing" in err and "ink run quiet-room" in err
    assert "Traceback" not in err
    assert (root / "quiet-room" / "job.json").exists()


def test_author_breaks_title_and_caption(fakes, root):
    job = make(root, fixes={"wrod": "word"})
    run(job)
    approve(job, cfg())
    jobs.request_changes(job, title="New Name", breaks=[2, 0], caption="My own words.\n#poetry")
    assert read_job(job)["approved"] is False
    fakes["calls"].clear()
    result = run(job)
    assert "rules" not in fakes["calls"] and "fix" not in fakes["calls"]  # analysis is untouched
    board = json.loads((job / "storyboard.json").read_text(encoding="utf-8"))
    assert board["splitter"] == "author" and [len(s) for s in board["slides"]] == [2, 2]
    assert (job / "caption.txt").read_text(encoding="utf-8") == "My own words.\n#poetry\n"
    assert read_job(job)["title"] == "New Name" and "slides" in result["ran"]
    assert len(read_job(job)["requests"]) == 1

    jobs.request_changes(job, caption="")  # empty: written again by the studio
    run(job)
    assert "My own words" not in (job / "caption.txt").read_text(encoding="utf-8")
    jobs.request_changes(job, reset_breaks=True)
    run(job)
    board = json.loads((job / "storyboard.json").read_text(encoding="utf-8"))
    assert board["splitter"] == "rules"


def test_a_note_goes_to_the_model(fakes, root, monkeypatch):
    seen = {}

    def model(units, model, note=""):
        seen["note"] = note
        return [0, 1]

    monkeypatch.setattr(jobs.llm, "break_by_model", model)
    job = make(root, model="m", fixes={"wrod": "word"})
    run(job)
    jobs.request_changes(job, breaks=[0, 3])
    run(job)
    jobs.request_changes(job, note="give the last line room")
    run(job)
    assert seen["note"] == "give the last line room"
    board = json.loads((job / "storyboard.json").read_text(encoding="utf-8"))
    assert board["splitter"] == "m"  # the note cleared the hand-made breaks


@pytest.mark.parametrize("kw", [{"title": ""}, {"title": "x" * 81}, {"breaks": [99]}, {"breaks": ["1"]},
                                {"caption": "x" * 2201}, {"note": "x" * 501}, {}])
def test_bad_change_requests(fakes, root, kw):
    job = make(root, fixes={"wrod": "word"})
    run(job)
    with pytest.raises(ValueError):
        jobs.request_changes(job, **kw)


def test_old_jobs_stay_current(fakes, root):
    job = make(root, fixes={"wrod": "word"})
    run(job)
    assert status(root, cfg())[0]["state"] == "ready"  # no change keys, same hashes as before


def test_retyped_slide_only_redraws(fakes, root):
    job = make(root, fixes={"wrod": "word"})
    run(job)
    jobs.request_changes(job, slide_text={"0": "I wonder what\nthe quiet mirror keeps.\n\nI am tired."})
    fakes["calls"].clear()
    result = run(job)
    assert result["ran"] == ["slides"]  # no spelling, breaks or model step
    first = fakes["rendered"][-1][0]
    assert [u["text"] for u in first] == ["I wonder what", "the quiet mirror keeps.", "I am tired."]
    assert [u["gap"] for u in first] == [False, False, True] and all(u["verse"] for u in first)
    assert jobs.units_text(first) == "I wonder what\nthe quiet mirror keeps.\n\nI am tired."

    jobs.request_changes(job, slide_text={"0": ""})  # back to the poem's text
    assert "slide_text" not in read_job(job)
    run(job)
    assert fakes["rendered"][-1][0][0]["text"] == "I wonder what the quiet mirror keeps."


def test_moving_breaks_clears_retyped_slides(fakes, root):
    job = make(root, fixes={"wrod": "word"})
    run(job)
    jobs.request_changes(job, slide_text={"1": "x\ny"})
    req = jobs.request_changes(job, breaks=[0, 1])
    assert "slide_text" not in read_job(job) and req["slide_text"].startswith("cleared")
    with pytest.raises(ValueError, match="two separate"):
        jobs.request_changes(job, breaks=[0, 2], slide_text={"0": "x"})
    with pytest.raises(ValueError, match="no slide"):
        jobs.request_changes(job, slide_text={"9": "x"})


def test_retyped_slide_keeps_prose_style():
    board = {"slides": [[{"text": "One long prose sentence.", "gap": False, "verse": False}]]}
    out = jobs.final_slides(board, {"slide_text": {"0": "One long\nprose sentence."}})[0]
    assert all(u["verse"] is False and u["typed"] for u in out)


LINE = "Some rooms only make sense after we leave them."


def make_card(root, text="A lamp is a small promise.", template="ivory", **kw):
    return create_job(root, text, "Quiet Room", kw.pop("model", ""), {}, content_type="post.single",
                      template=template, **kw)


def caption_of(job):
    return (job / "caption.txt").read_text(encoding="utf-8")


def test_caption_uses_the_model_line_else_the_quote(fakes, root):
    job = make(root, model="llama")
    run(job, signature="Ink")
    assert caption_of(job) == f"001. Quiet Room\n\n{LINE}\n\n— Ink\n"
    assert read_job(job)["caption_by"] == "model"
    fakes["calls"].clear()
    assert run(job, signature="Ink")["ran"] == [] and fakes["calls"] == []

    jobs.request_changes(job, caption="Mine.")
    run(job)
    assert caption_of(job) == "Mine.\n" and read_job(job)["caption_by"] == "author"
    assert "line" not in fakes["calls"]

    fakes["line"] = None
    jobs.request_changes(job, caption="")
    run(job)
    assert LINE not in caption_of(job) and read_job(job)["caption_by"] == "template"
    fakes["line"] = LINE
    assert run(job)["ran"] == ["caption"] and LINE in caption_of(job)  # asked again

    jobs.request_changes(job, caption="")  # not happy with the model's own line either
    assert run(job)["ran"] == ["caption"]


def test_job_without_the_new_keys_keeps_its_hashes(fakes, root):
    job = make(root, model="llama")
    data = read_job(job)
    del data["content_type"], data["template"]
    jobs._save(job, data)
    run(job)
    assert "line" not in fakes["calls"]
    data = read_job(job)
    analysis = json.loads((job / "analysis.json").read_text(encoding="utf-8"))
    board = json.loads((job / "storyboard.json").read_text(encoding="utf-8"))
    old = {
        "analysis": {"text": POEM, "fixes": {}},
        "storyboard": {"units": analysis["units"], "model": "llama"},
        "slides": {"slides": board["slides"], "title": "Quiet Room", "signature": "", "image": None,
                   "design": [jobs._file_sha(jobs.PKG / "render.py"),
                              jobs._file_sha(jobs.PKG / "templates" / "ivory.html")]},
        "caption": {"number": 1, "title": "Quiet Room", "quote": analysis["quote"], "signature": ""},
        "songs": {"moods": analysis["moods"], "songs": jobs._file_sha(jobs.SONGS)},
    }
    assert {s: r["in"] for s, r in data["done"].items()} == {s: jobs._json_hash(v) for s, v in old.items()}


def test_a_card_is_one_unnumbered_image(fakes, root):
    poem_job = make(root)
    job = make_card(root, POEM, template="midnight", model="llama", account="ab12")
    assert job.name == "quiet-room-card"
    data = read_job(job)
    assert (data["number"], data["content_type"], data["template"], data["account"]) == (
        0, "post.single", "midnight", "ab12")
    assert "account" not in read_job(poem_job)
    fakes["calls"].clear()
    result = run(job, signature="Ink")
    assert result["ran"] == STAGES and result["splitter"] == "rules"
    assert "model" not in fakes["calls"] and "rules" not in fakes["calls"]
    assert "retry" not in read_job(job)["done"]["storyboard"]
    assert len(fakes["rendered"][-1]) == 1 and len(fakes["rendered"][-1][0]) == 4
    assert fakes["template"] == "midnight"
    assert caption_of(job) == f"{LINE}\n\n— Ink\n"
    assert read_job(make(root, title="Next"))["number"] == 2


def test_card_caption_falls_back_to_the_title(fakes, root):
    job = make_card(root)
    run(job)
    assert caption_of(job) == "Quiet Room\n"


def test_card_design_only_touches_cards(fakes, root, tmp_path, monkeypatch):
    design = tmp_path / "card.py"
    design.write_text("v1", encoding="utf-8")
    monkeypatch.setattr(jobs, "CARD_FILES", [design])
    carousel, single = make(root), make_card(root)
    run(carousel), run(single)
    design.write_text("v2", encoding="utf-8")
    assert run(carousel)["ran"] == [] and run(single)["ran"] == ["slides"]


def test_card_changes(fakes, root):
    job = make_card(root)
    run(job)
    jobs.request_changes(job, template="midnight", slide_text={"0": "Typed  by hand."})
    assert run(job)["ran"] == ["slides"]
    assert fakes["template"] == "midnight" and fakes["rendered"][-1][0][0]["text"] == "Typed  by hand."
    jobs.request_changes(job, slide_text={"0": ""})
    run(job)
    assert fakes["rendered"][-1][0][0]["text"] == "A lamp is a small promise."
    for bad in ({"breaks": [0]}, {"reset_breaks": True}, {"note": "x"}, {"template": "neon"}):
        with pytest.raises(ValueError):
            jobs.request_changes(job, **bad)
    with pytest.raises(ValueError, match="the card is longer than 400"):
        jobs.request_changes(job, slide_text={"0": "x" * 401})


@pytest.mark.parametrize("kw", [{"content_type": "post.reel"}, {"template": "midnight"},
                                {"content_type": "post.single", "template": "neon"}])
def test_bad_content_type_or_template(root, kw):
    with pytest.raises(ValueError):
        create_job(root, "A line.", "T", "", {}, **kw)
    assert not root.exists()


def test_card_length_limit(root):
    make_card(root, "x" * 400)
    with pytest.raises(ValueError, match="400"):
        create_job(root, "x" * 401, "Long", "", {}, content_type="post.single")


def test_cli_reports_a_card(fakes, root, capsys):
    make_card(root, template="midnight")
    assert cli.main(["run", "quiet-room-card"]) == 0
    out = capsys.readouterr().out
    assert "card: midnight paper" in out and "breaks" not in out
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.startswith("---")
    assert cli.main(["approve", "quiet-room-card"]) == 0
    assert cli.main(["vault"]) == 0
    assert "  card  Quiet Room" in capsys.readouterr().out


def test_a_file_being_read_does_not_fail_the_write(tmp_path, monkeypatch):
    real, refusals = jobs.os.replace, [PermissionError(), PermissionError()]

    def busy(src, dst):
        if refusals:
            raise refusals.pop()
        real(src, dst)

    monkeypatch.setattr(jobs.os, "replace", busy)
    jobs._write(tmp_path / "job.json", "new")
    assert (tmp_path / "job.json").read_text(encoding="utf-8") == "new"


def test_a_long_paragraph_in_a_mixed_poem_turns_off_the_wrapped_line_indent():
    short = [{"text": "Morning comes in sideways,", "gap": False}, {"text": "a stripe across the tiles.", "gap": False}]
    long = {"text": "The kettle hums before the street is up " * 3, "gap": True}
    assert all(u["verse"] and "typed" not in u for u in jobs._group(short, [0], True)[0])
    mixed = [u for slide in jobs._group([*short, long], [0, 2], True) for u in slide]
    assert all(not u["verse"] and u["typed"] for u in mixed)
    assert [u["gap"] for u in mixed] == [False, False, True]
