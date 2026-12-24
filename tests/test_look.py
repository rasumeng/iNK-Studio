import pytest

from ink import card, jobs, look, render
from test_jobs import cfg, fakes, make, make_card, read_job, root, run  # noqa: F401  (fixtures)
from test_render import PAGE_SLIDES

VERSE = [{"text": "The kettle hums before the street is awake,", "gap": False, "verse": True},
         {"text": "and I let the window hold the weather.", "gap": True, "verse": True}]


def files(folder):
    return {p.name: p.read_bytes() for p in folder.glob("*.png")}


def test_without_a_look_it_draws_what_the_standard_renderers_draw(tmp_path):
    long = [{"text": "word " * 140, "gap": False, "verse": False}]
    slides = [*PAGE_SLIDES, long]
    render.render_slides("Sample Title", slides, tmp_path / "a", signature="x.y.")
    look.render_look(look.pages("Sample Title", slides, "x.y."), tmp_path / "b")
    assert files(tmp_path / "a") == files(tmp_path / "b") and len(files(tmp_path / "a")) == 5
    for units in (VERSE, VERSE * 4, PAGE_SLIDES[0]):
        for paper in ("ivory", "midnight"):
            card.render_card(units, tmp_path / "c", paper, "x.y.")
            look.render_look(look.pages("", [units], "x.y.", single=True), tmp_path / "d", None, paper, single=True)
            assert files(tmp_path / "c") == files(tmp_path / "d")


def test_a_look_changes_only_its_own_slide(tmp_path):
    pages = look.pages("Sample Title", PAGE_SLIDES, "x.y.")
    look.render_look(pages, tmp_path / "a")
    looks = {"0": {"text": {"y": -200, "size": 80, "align": "center"}, "rule": {"hide": True}},
             "2": {"text": {"align": "right"}, "number": {"hide": True}}}
    look.render_look(pages, tmp_path / "b", looks)
    a, b = files(tmp_path / "a"), files(tmp_path / "b")
    assert [n for n in sorted(a) if a[n] != b[n]] == ["01.png", "03.png"]
    look.render_look(pages, tmp_path / "c", None, "midnight")
    assert all(files(tmp_path / "c")[n] != a[n] for n in a)


def test_an_element_off_the_slide_is_a_clear_error(tmp_path):
    pages = look.pages("Sample Title", PAGE_SLIDES, "x.y.")
    with pytest.raises(ValueError, match="the text runs off the edge of slide 2"):
        look.render_look(pages, tmp_path, {"1": {"text": {"y": 700}}})
    with pytest.raises(ValueError, match="the number runs off the edge of slide 3"):
        look.render_look(pages, tmp_path, {"2": {"number": {"x": 200}}})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("bad", [{"photo": {"x": 1}}, {"text": {"hide": True}}, {"text": {"size": 500}},
                                 {"text": {"x": 1.5}}, {"text": {"x": True}}, {"text": {"align": "justify"}},
                                 {"rule": {"size": 120}}, {"text": 3}, []])
def test_bad_looks_are_refused(bad):
    with pytest.raises(ValueError):
        look.clean(bad)


def test_defaults_are_dropped():
    assert look.clean({"text": {"x": 0, "size": 100, "align": "left"}, "number": {"hide": True}}) == {
        "number": {"hide": True}}


@pytest.fixture
def drawn(monkeypatch):
    seen = []

    def render_look(pages, out_dir, look=None, template="ivory", single=False):
        seen.append({"pages": pages, "look": look, "template": template, "single": single})

    monkeypatch.setattr(jobs.look, "render_look", render_look)
    return seen


def test_arranging_only_redraws_and_undoing_it_restores_the_hashes(fakes, root, drawn):
    job = make(root, fixes={"wrod": "word"})
    run(job)
    before = read_job(job)["done"]["slides"]["in"]
    jobs.approve(job, cfg())
    jobs.request_changes(job, look_changes={"1": {"text": {"x": 40}}}, template="midnight")
    assert not read_job(job)["approved"]
    assert run(job)["ran"] == ["slides"]
    assert drawn[-1]["look"] == {"1": {"text": {"x": 40}}} and drawn[-1]["template"] == "midnight"
    jobs.request_changes(job, look_changes={"1": {}}, template="ivory")
    assert "look" not in read_job(job)
    run(job)
    assert len(drawn) == 1 and read_job(job)["done"]["slides"]["in"] == before


def test_moving_breaks_keeps_only_the_cover_arranged(fakes, root, drawn):
    job = make(root, fixes={"wrod": "word"})
    run(job)
    jobs.request_changes(job, look_changes={"0": {"rule": {"hide": True}}, "1": {"text": {"x": 40}}})
    jobs.request_changes(job, breaks=[0, 1])
    assert read_job(job)["look"] == {"0": {"rule": {"hide": True}}}
    with pytest.raises(ValueError, match="two separate"):
        jobs.request_changes(job, breaks=[0, 2], look_changes={"1": {"text": {"x": 1}}})
    with pytest.raises(ValueError, match="no slide"):
        jobs.request_changes(job, look_changes={"9": {}})


def test_look_design_only_touches_arranged_posts(fakes, root, drawn, tmp_path, monkeypatch):
    design = tmp_path / "look.js"
    design.write_text("v1", encoding="utf-8")
    monkeypatch.setattr(jobs, "LOOK_FILES", [design])
    plain, arranged = make_card(root), make(root)
    run(plain), run(arranged)
    jobs.request_changes(arranged, look_changes={"0": {"text": {"y": 10}}})
    run(arranged)
    design.write_text("v2", encoding="utf-8")
    assert run(plain)["ran"] == [] and run(arranged)["ran"] == ["slides"]


def test_a_preview_shows_unsaved_edits_and_saves_nothing(fakes, root):
    job = make(root, fixes={"wrod": "word"})
    run(job)
    before = (job / "job.json").read_bytes()
    out = jobs.preview(job, cfg(signature="x.y."), title="New  name", slide_text={"0": "My line"})
    assert out["pages"][0]["title"] == "New name" and out["pages"][1]["units"][0]["text"] == "My line"
    assert out["pages"][0]["signature"] == "x.y." and out["slide_texts"][0] == "My line"
    assert len(jobs.preview(job, cfg(), breaks=[0, 1, 2])["pages"]) == 4
    assert (job / "job.json").read_bytes() == before
