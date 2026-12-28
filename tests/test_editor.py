import json
import sys

import pytest

from test_clip import HEARD
from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_reel import _has_ffmpeg
from test_server import client, settle  # noqa: F401  (fixture)

from ink import clip, editor, helper, jobs, paint, voice

# 0 So 1 um, 2 here 3 is 4 is 5 my 6 tip. 7 Plant 8 them 9 deep. 10 I 11 went 12 I 13 went 14 home. 15 Very 16 very 17 happy.
SHOT = {"from": 7, "to": 9, "layout": "split", "html": "<p>deep roots</p>", "css": "p{position:absolute;top:300px;left:90px;font-size:90px}"}
PLAN = {"say": "I kept it short.", "style": "clean", "drop": [[10, 14, "a detour"]], "strong": [9], "shots": [SHOT]}


def film(plan=PLAN, choices=None):
    return editor.film(HEARD, choices or {}, editor.clean(plan, HEARD))


def test_the_answer_is_read_with_words_around_it_and_real_line_breaks_in_code():
    assert editor.read_answer('Here it is:\n{"say": "a\nb"}\nEnjoy') == {"say": "a\nb"}
    for bad in ("no plan", '{"say": '):
        with pytest.raises(ValueError):
            editor.read_answer(bad)


@pytest.mark.parametrize("change", [
    {"drop": [[5, 99, ""]]}, {"drop": [[5, 3]]}, {"strong": [True]}, {"theme": {"back": "red;}"}}, {"theme": {"body": "Arial"}},
    {"look": "neon"}, {"shots": [{**SHOT, "layout": "moon"}]}, {"shots": [{**SHOT, "html": ""}]},
    {"shots": [{**SHOT, "zoom": 9}]}, {"shots": [SHOT, {**SHOT, "from": 9, "to": 11}]}, {"shots": [{"keep": 1}]}, {"shots": "x"}])
def test_a_plan_that_does_not_fit_the_video_is_refused(change):
    with pytest.raises(ValueError):
        editor.clean({**PLAN, **change}, HEARD)


def test_a_corrected_plan_can_keep_shots():
    before = editor.clean(PLAN, HEARD)
    now = editor.clean({"shots": [{"keep": 1, "layout": "corner"}]}, HEARD, before)
    assert now["shots"][0] == {**before["shots"][0], "layout": "corner"} and now["drop"] == before["drop"]


def test_the_film_follows_the_words_after_the_cuts():
    out = film()
    said = [w for c in out["captions"] for w in c["words"]]
    assert " ".join(said) == "So here is my tip. Plant them deep. Very very happy."
    assert [c["words"][k] for c in out["captions"] for k in c["strong"]] == ["deep."]
    shot, plant = out["shots"][0], next(t for c in out["captions"] for w, t in zip(c["words"], c["times"]) if w == "Plant")
    assert shot["start"] == pytest.approx(plant - editor.LEAD, abs=0.01) and shot["words"]["7"] == pytest.approx(editor.LEAD, abs=0.01)
    assert shot["end"] <= out["seconds"]


def test_a_passage_the_editor_took_out_can_be_put_back_and_the_authors_style_wins():
    cut = next(c for c in film()["cuts"] if c["kind"] == "editor")
    assert cut["on"] and cut["text"].startswith("I went")
    back = film(choices={"keep": [cut["id"]], "style": "story"})
    assert "home." in [w for c in back["captions"] for w in c["words"]] and back["style"] == "story"


def test_two_sentences_do_not_run_together_where_a_passage_was():
    lines = film({**PLAN, "drop": [[9, 14, ""]], "shots": []})["captions"]
    assert [c["words"][0] for c in lines][-1] == "Very" and lines[-2]["words"][-1] == "them"


def test_a_shot_about_words_that_were_cut_is_left_out():
    out = film({**PLAN, "shots": [SHOT, {**SHOT, "from": 11, "to": 13}, {**SHOT, "from": 15, "to": 17}]})
    assert [s["n"] for s in out["shots"]] == [1, 3]


def test_the_idea_of_a_graphic_is_kept_with_it():
    before = editor.clean({**PLAN, "shots": [{**SHOT, "idea": "roots\n that grow"}]}, HEARD)
    assert editor.clean({"shots": [{"keep": 1}]}, HEARD, before)["shots"][0]["idea"] == "roots that grow"
    assert editor.clean(PLAN, HEARD)["shots"][0]["idea"] == ""


def test_the_editor_hears_when_a_graphic_ends_too_soon():
    shot = {"n": 2, "start": 3, "end": 6, "words": {"7": 0.1, "9": 2.6}, "html": "", "css": "p{animation:a 1s var(--w7)}", "js": ""}
    assert editor._rushed(shot) is None and editor._rushed({**shot, "css": ""}) is None
    assert "0.4 s after its change on word 9" in editor._rushed({**shot, "js": "at(9)"})


def test_what_is_sent_and_how_answers_are_read(tmp_path, monkeypatch):
    fake = tmp_path / "fake.py"
    fake.write_text("import sys, json, os\nsent = json.loads(sys.stdin.readline())\n"
                    "kinds = [c['type'] for c in sent['message']['content']]\n"
                    "print('noise')\nprint(json.dumps({'type': 'result', 'is_error': False, 'total_cost_usd': 0.2, 'usage': "
                    "{'input_tokens': 5, 'cache_read_input_tokens': 2, 'output_tokens': 3}, 'result': "
                    "json.dumps([kinds, os.environ.get('ANTHROPIC_API_KEY'), 'CLAUDECODE' in os.environ, os.listdir('.')])}))\n")
    real = helper._claude
    seen = []

    def command(program, *rest):
        args, given = real(program, *rest)
        seen.append(args)
        return [sys.executable, str(fake)], given
    monkeypatch.setattr(helper, "_program", lambda who: "claude")
    monkeypatch.setattr(helper, "_claude", command)
    monkeypatch.setenv("CLAUDECODE", "1")
    text, usage = helper.ask("claude", "Hello", [b"jpeg"], {"claude_key": "k"})
    assert json.loads(text) == [["image", "text"], "k", False, []]
    assert usage == {"input": 7, "output": 3, "dollars": 0.2}
    assert seen[0][seen[0].index("--tools") + 1] == ""  # it can read and run nothing on the laptop


def test_the_author_picks_the_model():
    listed, usual = helper.models("claude", {})
    assert usual in [m["id"] for m in listed]
    more, own = helper.models("claude", {"editor_model": "claude-other"})
    assert own == "claude-other" and more[:-1] == listed and more[-1]["id"] == own
    assert helper.models("codex", {"editor_model": "claude-other"}) == ([], "")


def test_captions_keep_off_the_mouth_and_the_editor_knows_where_they_are():
    assert editor.caption_height({}, [0.5, 0.36, 0.3]) == 1170  # room under the chin
    low_face = [0.5, 0.547, 0.26]
    assert editor.caption_height({}, low_face) == 360  # above a face that is low in the picture
    assert editor.caption_height({"place": "low"}, low_face) == 1170  # the author chose this
    brief = editor._brief(HEARD, {}, [], low_face, 360)
    assert "the captions take y = 245 to 475" in brief and "x = 400 to 680" in brief
    made = {**editor.clean(PLAN, HEARD), "caption": 360}
    assert editor.film(HEARD, {}, made)["caption"] == 360 and editor.film(HEARD, {}, made)["place"] == "high"
    assert editor.film(HEARD, {"place": "low"}, made)["caption"] == 1170


def test_a_missing_sign_in_says_what_to_do(monkeypatch):
    assert "run `claude`" in helper._plain("claude", "Authentication error")
    assert "limit" in helper._plain("codex", "You've hit your usage limit")
    events = [{"type": "turn.failed", "error": {"message": "nope"}}]
    assert helper._read_codex(events) == ("", {}, "nope")
    done = [{"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}},
            {"type": "turn.completed", "usage": {"input_tokens": 4, "output_tokens": 2}}]
    assert helper._read_codex(done) == ("{}", {"input": 4, "output": 2, "dollars": None}, "")


def page_film(**shot):
    plan = film({**PLAN, "shots": [{**SHOT, **shot}]})
    return editor.page(plan, [0.5, 0.4, 0.3], speaker=False), plan["shots"][0]["start"]


def test_a_graphic_reaches_nothing_and_cannot_hang():
    from playwright.sync_api import sync_playwright
    data, at = page_film(html="<p id=x>waiting</p><img src='http://127.0.0.1:9/a.png'>",
                         js="const p = root.querySelector('#x'); let got = 'blocked';"
                            "fetch('/').then(() => { got = 'reached' }, () => {}); function draw(t) { p.textContent = got; }")
    with sync_playwright() as p:
        browser = paint._launch(p)
        asked = []
        page = paint.Page(browser, data, lambda n: None)
        page.page.on("requestfinished", lambda r: asked.append(r.url))
        page.frame(round(at * 30) + 5, False)
        page.page.wait_for_timeout(200)
        page.frame(round(at * 30) + 6, False)
        assert page.run("arts[0].root.querySelector('#x').textContent") == "blocked"
        assert asked == []
        browser.close()
    data, at = page_film(js="function draw(t) { while (true) {} }")
    with pytest.raises(ValueError, match="stopped working"):
        paint.inspect(data, None, [(0, at + 0.2)])


def test_the_studio_notices_what_is_wrong_with_a_graphic():
    data, at = page_film(css="p{position:absolute;left:900px;top:300px;font-size:90px;white-space:nowrap}")
    _, wrong, said = paint.inspect(data, None, [(0, at + 0.6)])
    assert any("runs off the picture" in w for w in wrong) and said == [{"deep roots"}]
    data, at = page_film(js="function draw() { nothing.here = 1 }")
    assert any("nothing is not defined" in w for w in paint.inspect(data, None, [(0, at + 0.6)])[1])


def test_the_example_the_editor_learns_from_works():
    said = [w.partition(":")[2] for w in editor.EXAMPLE_SAID.split()]
    heard = {**HEARD, "words": [["x", 0]] * 40 + [[w, 1 + i * 0.35] for i, w in enumerate(said)], "seconds": 8}
    plan = editor.clean({**PLAN, "drop": [], "strong": [], "shots": [editor.EXAMPLE]}, heard)
    shot = {**plan["shots"][0], "n": 1, "start": 0, "end": 5, "words": {str(n): (n - 40) * 0.35 for n in range(40, 53)}}
    data = {**page_film()[0], "seconds": 5, "captions": [], "shots": [shot]}
    data["spans"] = [{"layout": "split", "zoom": 1, "start": 0}]
    pictures, wrong, _ = paint.inspect(data, None, [(0, 0.2), (0, 2), (0, 4.6)])
    assert not wrong and editor._rushed(shot) is None and len(set(pictures)) == 3


def noticed(face=(0.5, 0.4, 0.3), **shot):
    plan = film({**PLAN, "shots": [{**SHOT, **shot}]})
    return " | ".join(paint.inspect(editor.page(plan, list(face)), None, [(0, plan["shots"][0]["start"] + 0.6)])[1])


def test_drawings_keep_off_the_face_and_the_phones_own_buttons():
    svg = "<svg viewBox='0 0 1080 1920' style='position:absolute;inset:0'><circle cx='%d' cy='%d' r='120' fill='red'/></svg>"
    assert "face" in noticed(layout="full", html=svg % (540, 760))
    assert "buttons" in noticed(layout="full", html=svg % (540, 1700)) and "buttons" in noticed(layout="full", html=svg % (1060, 400))
    clean = noticed(layout="full", html=svg % (300, 340))
    assert "face" not in clean and "buttons" not in clean and "only words" not in clean


def test_words_on_words_and_words_twice_are_noticed():
    css = "p{position:absolute;left:90px;top:300px;font-size:90px}"
    assert "on top of each other" in noticed(html="<p>deep</p><p>roots</p>", css=css)
    twice = noticed(html="<p>Plant them deep</p>", css=css)
    assert "same words as the caption" in twice and "only words" in twice
    assert "same words" not in noticed(html="<p>Plant them deep</p>", css=css, captions=False)


def test_big_type_near_the_top_is_not_said_to_run_off():
    big = "h1{position:absolute;left:80px;top:%dpx;font:800 300px var(--display);line-height:1}"
    wrong = []
    for top in (70, -60):
        data, at = page_film(html="<h1>nose</h1>", css=big % top)
        wrong.append(paint.inspect(data, None, [(0, at + 0.6)])[1])
    assert not any("runs off" in w for w in wrong[0]) and any("runs off" in w for w in wrong[1])


def test_a_graphic_that_opens_the_video_is_there_from_the_first_frame():
    from playwright.sync_api import sync_playwright
    moved = []
    with sync_playwright() as p:
        browser = paint._launch(p)
        for first, last in ((0, 4), (7, 9)):
            data, at = page_film(**{"from": first, "to": last})
            page = paint.Page(browser, data, lambda n: None)
            page.frame(round(at * 30) + 1, False)
            moved.append(page.run("arts[0].host.style.transform"))
        browser.close()
    assert moved[0] == "" and moved[1].startswith("translateY(-")  # a later one comes down with the speaker


def test_the_screen_is_never_empty_after_a_graphic():
    from playwright.sync_api import sync_playwright
    data, _ = page_film(layout="away")
    end = data["shots"][0]["end"]
    assert end < data["seconds"] - 0.1
    with sync_playwright() as p:
        browser = paint._launch(p)
        page = paint.Page(browser, data, lambda n: None)
        page.run(f"seek({end} - 0.02)")
        assert page.run("arts[0].host.style.opacity") == "1"
        assert page.run(f"layout({end} + 0.01).rect.join()") == "0,0,1080,1920,0"
        browser.close()


def test_the_same_moment_always_looks_the_same():
    moving = {"html": "<p>deep</p><b></b>", "css": "p{animation:a 1s both var(--w8)}@keyframes a{from{opacity:0}}b{position:absolute;"
              "width:200px;height:200px;background:red}", "js": "function draw(t) { root.querySelector('b').style.left = Math.random() * 500 + 'px' }"}
    data, at = page_film(**moving)
    one = paint.inspect(data, None, [(0, at + 0.7)])[0][0]
    after = paint.inspect(data, None, [(0, at + 0.9), (0, at + 0.1), (0, at + 0.7)])[0]
    assert after[2] == one and after[1] != one


@pytest.fixture
def recorded(fakes, root, tmp_path, monkeypatch):
    """A recorded video that has been listened to, and an editor that answers from a list."""
    if not _has_ffmpeg():
        pytest.skip("ffmpeg is not installed")
    monkeypatch.setattr(clip, "hear", lambda base, info: {k: HEARD[k] for k in ("words", "quiet")})
    video = tmp_path / "in.mp4"
    clip._ffmpeg("-f", "lavfi", "-i", "testsrc2=s=270x480:r=30:d=12", "-f", "lavfi", "-i", "sine=d=12", "-shortest", video)
    job = jobs.create_clip(root, video, "Garden", "")
    jobs.run_job(job, cfg())
    answers, prompts = [], []

    def ask(who, prompt, pictures, config, model):
        prompts.append(prompt)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer), {"input": 1, "output": 1, "dollars": 0.1}
    monkeypatch.setattr(helper, "ask", ask)
    return job, answers, prompts


def test_an_edit_is_made_changed_and_taken_away(recorded):
    job, answers, prompts = recorded
    plain = jobs.clip_film(jobs.clip_heard(job), jobs.read_job(job))["seconds"]
    keep = {"shots": [{"keep": 1}]}
    answers += [{"drop": [[0, 99]]}, PLAN, keep]
    jobs.ask_editor(job, "claude", "Make it calm", "claude-haiku-5-5")
    jobs.run_job(job, cfg())
    assert "Make it calm" in prompts[0] and "there is no word 99" in prompts[1] and "9:deep." in prompts[0]
    edit = json.loads((job / "edit.json").read_text("utf-8"))
    assert edit["unsaid"] == ["roots"] and edit["by"] == "claude" and edit["spent"]["input"] == 3
    assert jobs.is_current(job, cfg()) and clip.probe(job / "slides" / "reel.mp4")["seconds"] < plain - 1
    assert jobs.run_job(job, cfg())["ran"] == []
    assert "shots" not in jobs.preview(job, cfg())["film"]  # the model's code never goes to the phone

    answers.append(ValueError("Claude says you have reached a limit"))
    jobs.ask_editor(job, "codex", "Bigger words")
    with pytest.raises(ValueError, match="limit"):
        jobs.run_job(job, cfg())
    assert jobs.is_current(job, cfg()) and jobs.read_job(job)["edit"] == {
        "who": "claude", "model": "claude-haiku-5-5", "asks": ["Make it calm"]}

    jobs.drop_edit(job)
    assert jobs.is_planned(job, cfg())
    assert jobs.clip_film(jobs.clip_heard(job), jobs.read_job(job))["seconds"] == plain


def test_one_model_can_direct_and_another_draw(recorded, monkeypatch):
    job, answers, prompts = recorded
    answers += [PLAN, {"shots": [{"keep": 1}]}]
    fake, used = helper.ask, []

    def ask(who, prompt, pictures, config, model):
        used.append(model)
        if model == "big":
            prompts.append(prompt)
            return "A root that grows down.", {"input": 1, "output": 1, "dollars": 0.1}
        return fake(who, prompt, pictures, config, model)
    monkeypatch.setattr(helper, "ask", ask)
    jobs.ask_editor(job, "claude", "", "big+small")
    jobs.run_job(job, cfg())
    assert used == ["big", "small", "small"]
    assert "leave out the JSON" in prompts[0] and all("A root that grows down." in p for p in prompts[1:])
    assert json.loads((job / "edit.json").read_text("utf-8"))["spent"]["input"] == 3


def test_an_edit_that_fails_leaves_the_video_as_it_was(recorded):
    job, answers, _ = recorded
    answers.append(ValueError("Claude is not signed in"))
    jobs.ask_editor(job, "claude")
    with pytest.raises(ValueError, match="signed in"):
        jobs.run_job(job, cfg())
    assert jobs.is_planned(job, cfg()) and "edit" not in jobs.read_job(job)


def test_the_phone_asks_for_an_edit(client, root, monkeypatch):
    monkeypatch.setattr(helper, "_program", lambda who: "x" if who == "claude" else None)
    (one,) = client.get("/api/editors").json()["editors"]
    assert one["id"] == "claude" and one["model"] in [m["id"] for m in one["models"]]
    slug = client.post("/api/jobs", json={"title": "A", "text": "one\ntwo"}).json()["slug"]
    settle(client)
    assert client.post(f"/api/jobs/{slug}/edit", json={"who": "codex"}).status_code == 400
    refused = client.post(f"/api/jobs/{slug}/edit", json={"who": "claude"})
    assert refused.status_code == 400 and "recorded video" in refused.json()["detail"]
