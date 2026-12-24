"""Editing the slides as a list of texts, and typing on the slide itself."""

import json

import pytest
from playwright.sync_api import sync_playwright

from ink import jobs, look, reel, server, vault
from test_jobs import cfg, fakes, make, make_card, read_job, root, run  # noqa: F401  (fixtures)

PROSE = [{"text": "The lamp was low.", "gap": False, "verse": False},
         {"text": "Rain kept it's own time.", "gap": False, "verse": False},
         {"text": "Nobody came", "gap": True, "verse": False}]


def texts(job, **changes):
    return jobs.preview(job, cfg(), **changes)["slide_texts"]


@pytest.fixture
def job(fakes, root):
    job = make(root, fixes={"wrod": "word"})
    run(job)
    return job


def test_split_join_add_and_restore(job, fakes):
    first, second = texts(job)
    before = read_job(job)["done"]["slides"]["in"]
    lines = first.split("\n")
    jobs.request_changes(job, slides=[lines[0], lines[1], "A new thought.", second])
    assert run(job)["ran"] == ["slides"]
    drawn = fakes["rendered"][-1]
    assert [s[0]["text"] for s in drawn] == [lines[0], lines[1], "A new thought.", second.split("\n")[0]]
    assert ["typed" in s[0] for s in drawn] == [False, False, True, False]  # untouched lines keep the studio's layout
    jobs.request_changes(job, slides=[f"{first}\n{second}"])
    run(job)
    assert len(fakes["rendered"][-1]) == 1
    jobs.request_changes(job, slides=[first, second])
    assert "own_slides" not in read_job(job)
    run(job)
    assert read_job(job)["done"]["slides"]["in"] == before


def test_blank_lines_show_the_space_the_slide_shows():
    text = jobs.edit_text(PROSE)
    assert text == "The lamp was low.\n\nRain kept it's own time.\n\nNobody came"
    board = {"slides": [PROSE]}
    assert jobs.final_slides(board, {"own_slides": [text]}) == [PROSE]
    closed = jobs.final_slides(board, {"own_slides": [text.replace("\n\n", "\n")]})[0]
    assert [u["gap"] for u in closed] == [False] * 3 and all(u["typed"] for u in closed)
    changed = jobs.final_slides(board, {"own_slides": [text + "!"]})[0]
    assert jobs.edit_text(changed) == text + "!"  # one new letter moves nothing else
    assert jobs.edit_text(PROSE, on_reel=True) == "The lamp was low.\nRain kept it's own time.\n\nNobody came"


@pytest.mark.parametrize("bad, why", [([], "list"), (["a", 3], "list"), (["a", " \n"], "slide 3 is empty"),
                                      (["x" * 1201], "slide 2 is longer"), (["a"] * 20, "20 slides")])
def test_bad_slides_are_refused(job, bad, why):
    with pytest.raises(ValueError, match=why):
        jobs.request_changes(job, slides=bad)


def test_slides_with_other_changes(job):
    with pytest.raises(ValueError, match="two separate"):
        jobs.request_changes(job, slides=["a"], breaks=[0])
    jobs.request_changes(job, slides=["a", "b", "c"], look_changes={"3": {"text": {"x": 5}}})
    assert read_job(job)["look"] == {"3": {"text": {"x": 5}}}
    with pytest.raises(ValueError, match="send slides"):
        jobs.request_changes(job, slide_text={"0": "x"})
    jobs.request_changes(job, slides=["a", "b"])
    assert "look" not in read_job(job)  # that slide is gone
    jobs.request_changes(job, reset_breaks=True)
    assert "own_slides" not in read_job(job) and len(texts(job)) == 2


def test_a_spelling_answer_reaches_typed_slides(fakes, root):
    job = make(root)
    run(job)
    jobs.request_changes(job, slides=["Wrod by wrod, mine"])
    jobs.update_options(job, fixes={"wrod": "word"})
    assert read_job(job)["own_slides"] == ["Word by word, mine"]


def test_a_card_has_one_text_and_the_vault_keeps_it(fakes, root):
    job = make_card(root)
    run(job)
    with pytest.raises(ValueError, match="one text"):
        jobs.request_changes(job, slides=["a", "b"])
    jobs.request_changes(job, slides=["My line\n\nand another"])
    run(job)
    jobs.approve(job, cfg())
    assert (vault.add(job, cfg()) / "poem.txt").read_text(encoding="utf-8") == "My line\n\nand another\n"


def test_a_shorter_reel_drops_what_named_a_missing_screen(fakes, root, monkeypatch):
    monkeypatch.setattr(jobs.reel, "render_reel", lambda *a, **k: None)
    job = jobs.create_job(root, "One.\nTwo.\nThree.\n", "R", "", {}, content_type=jobs.REEL)
    run(job)
    jobs.request_changes(job, reel_options={"pauses": [0, 2], "cover": 2, "emphasis": 1, "pace": "slow"})
    jobs.request_changes(job, slides=["One.", "Two."])
    assert read_job(job)["reel"] == {"pauses": [0], "emphasis": 1, "pace": "slow"}


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    from fastapi.testclient import TestClient

    config = {**jobs.DEFAULTS, "jobs_dir": str(tmp_path_factory.mktemp("jobs"))}
    client = TestClient(server.create_app(config, token="t" * 43))
    fonts = "http://ink.test/fonts/"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1920})
        page.route("http://ink.test/**", lambda route: route.fulfill(
            body=client.get(route.request.url.removeprefix("http://ink.test")).content,
            content_type="font/ttf" if route.request.url.startswith(fonts) else "text/html"))
        yield page
        browser.close()


def open_slide(page, name, slide, size=54, arranged=None):
    page.goto(f"http://ink.test/template/{name}.html")
    page.evaluate("Promise.all([...document.fonts].map((f) => f.load()))")
    page.evaluate("([d, s, l]) => drawSlide(d, s, l)", [slide, size, arranged])
    page.evaluate("window.said = []; window.done = 0")


def start(page, slide):
    page.evaluate("d => startTyping(d, {onText: (t) => said.push(t), onDone: () => done++})", slide)


HEIGHTS = """() => [...document.querySelectorAll('#frame p')].filter((p) => p.textContent.trim())
    .map((p) => Math.round(p.getBoundingClientRect().top))"""


@pytest.mark.parametrize("name, units", [("slide", PROSE), ("slide", [{**u, "verse": True} for u in PROSE]),
                                         ("reel", PROSE)])
def test_typing_on_the_slide_keeps_everything_in_place(page, name, units):
    if name == "reel":
        slide = reel.pages("T", [units], "x.y.")[0]
    else:
        slide = look.pages("T", [units], "x.y.")[1]
    open_slide(page, name, slide)
    before = page.evaluate(HEIGHTS)
    start(page, slide)
    assert max(abs(a - b) for a, b in zip(before, page.evaluate(HEIGHTS))) <= 1  # nothing jumps
    page.keyboard.type(" at all")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    page.keyboard.type("<b>new</b>")
    text = page.evaluate("said.at(-1)")
    assert text == jobs.edit_text(units, name == "reel") + " at all\n\n<b>new</b>"  # "it's" is as the author wrote it
    typed = page.evaluate(HEIGHTS)
    assert page.evaluate("stopTyping()") == text and page.evaluate("stopTyping()") is None
    page.evaluate("([d, s]) => drawSlide(d, s)", [{**slide, "units": jobs.text_units(text, units[0]["verse"])}, 54])
    if name == "slide":  # a reel screen also picks a new size
        assert max(abs(a - b) for a, b in zip(typed, page.evaluate(HEIGHTS))) <= 1


def test_deleting_everything_and_pasting(page):
    slide = look.pages("T", [PROSE])[1]
    open_slide(page, "slide", slide)
    start(page, slide)
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")
    assert page.evaluate("said.at(-1)").strip() == ""
    page.keyboard.type("Fresh")
    page.evaluate("""() => { const data = new DataTransfer(); data.setData("text/plain", " start\\r\\nsecond");
        data.setData("text/html", "<b>no</b>"); document.activeElement.dispatchEvent(
        new ClipboardEvent("paste", {clipboardData: data, bubbles: true, cancelable: true})); }""")
    assert page.evaluate("said.at(-1)") == "Fresh start\nsecond"
    page.keyboard.press("Escape")
    assert page.evaluate("done") == 1


def test_the_cover_title_is_typed_on_the_cover(page):
    slide = look.pages("My day", [PROSE], "x.y.")[0]
    open_slide(page, "slide", slide)
    start(page, slide)
    page.keyboard.type("s")
    page.keyboard.press("Enter")
    assert (page.evaluate("said"), page.evaluate("done")) == (["My days"], 1)


def test_dragging_moves_only_the_element(page):
    slide = look.pages("T", [PROSE])[1]
    open_slide(page, "slide", slide)
    page.evaluate("window.kept = document.querySelector('#frame p')")
    page.evaluate("moveElement('text', 30, -20)")
    dragged = page.evaluate("slideBoxes()")
    assert page.evaluate("kept.isConnected")
    page.evaluate("([d, l]) => drawSlide(d, 54, l)", [slide, {"text": {"x": 30, "y": -20}}])
    assert page.evaluate("slideBoxes()") == dragged


def test_slides_through_the_api(fakes, root):
    from fastapi.testclient import TestClient
    job = make(root, fixes={"wrod": "word"})
    run(job)
    with TestClient(server.create_app(cfg(), token="t" * 43), headers={"Authorization": "Bearer " + "t" * 43}) as c:
        url = f"/api/jobs/{job.name}"
        assert c.post(f"{url}/preview", json={"slides": ["one", "two\nthree"]}).json()["slide_texts"] == ["one", "two\nthree"]
        assert c.get(url).json()["own_text"] is False
        assert c.post(f"{url}/changes", json={"slides": "one"}).status_code == 400
        assert c.post(f"{url}/changes", json={"slides": ["one"]}).json()["own_text"] is True
    assert json.loads((job / "job.json").read_text(encoding="utf-8"))["own_slides"] == ["one"]
