"""The animated edit of a timeline, with made-up words and media and an editor whose answers are written here."""

import json
import subprocess

import pytest

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_projects import _clip, _clips, _import, _new, _save, files  # noqa: F401
from test_sequence import _pixel, _render, _video, _wait
from test_server import client  # noqa: F401

from ink import blocks, helper, motion, projects, recording, stock, style
from ink.reel import find_ffmpeg

HEARD = {"words": [["Pelicans", 0.1], ["carry", 0.4], ["carry", 0.7], ["buckets.", 1.0], ["Gulls", 1.4], ["laugh.", 1.7]], "quiet": []}
BOX = {"css": ".a{position:absolute;left:300px;top:300px;width:480px;height:200px;background:#ff0000;animation:in .1s var(--w1) both}"
              "@keyframes in{from{opacity:0}}", "html": "<div class='a'></div>"}
PLAN = {"say": "A made-up edit.", "theme": {"back": "#0000ff"}, "drop": [[2, 2, "said twice"]],
        "shots": [{"from": 0, "to": 3, "place": "top", "idea": "a red box", "captions": False, **BOX}]}


@pytest.fixture
def editor(monkeypatch):
    """Answers in order, the last one again and again; what it was asked is kept."""
    asked, answers = [], [PLAN]

    def ask(who, prompt, pictures, config, model=""):
        asked.append((prompt, len(pictures), model))
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        return answer if isinstance(answer, tuple) else (json.dumps(answer), {"input": 10, "output": 5, "dollars": 0.1})

    monkeypatch.setattr(helper, "ask", ask)
    monkeypatch.setattr(helper, "installed", lambda config=None: [{"id": "claude", "name": "Claude"}])
    monkeypatch.setattr(recording, "hear", lambda path, info, tell=None: HEARD)
    return asked, answers


def _setup(client, files):
    project = _new(client, ratio="9:16")
    video = _import(client, project, files["video"]).json()
    saved = _save(client, project, ratio="9:16", tracks=_clips(project, _clip(video, 0, 2000, fit="cover"))).json()
    return saved, video, f"/api/projects/{project['id']}"


def _ask(client, url, revision, **more):
    made = client.post(f"{url}/proposals", json={"base_revision": revision, "who": "claude", "animate": True, **more})
    assert made.status_code == 200, made.text
    _wait(client)
    return client.get(f"{url}/proposals/{made.json()['id']}").json()


def test_an_animated_edit_is_a_proposal_of_cuts_captions_and_layers(client, root, files, editor, tmp_path):
    (root / "style.json").write_text(json.dumps({"colors": {"back": "#00ff00"}}))  # the author's style, not the plan's theme
    project, video, url = _setup(client, files)
    made = _ask(client, url, 2)
    assert made["state"] == "ready", made["error"]
    assert client.get(url).json()["revision"] == 2  # nothing changed yet
    clips = made["result"]["tracks"][0]["clips"]
    assert sum(c["out_ms"] - c["in_ms"] for c in clips) == 1700  # the word said twice is gone
    assert all(c["props"]["captions"] == "On" for c in clips)
    [layer] = made["result"]["tracks"][1]["clips"]
    assert layer["place"] == "Top" and layer["captions"] is False and layer["over"]["asset_id"] == video["id"]
    assert made["graphics"][0]["idea"] == "a red box" and made["unsaid"] == [] and made["usage"]["dollars"]
    assert "Pelicans" in editor[0][0][0] and video["name"] not in editor[0][0][0]

    done = client.post(f"{url}/proposals/{made['id']}/apply").json()["project"]
    view = _render(client, done, "preview")
    assert view["state"] == "done", view["error"]
    out = _video(client, view, tmp_path)
    red, green = _pixel(out, 0.5, 270, 200), _pixel(out, 0.5, 40, 200)
    assert red[0] > 200 and red[1] < 60 and green[1] > 200 and green[0] < 60  # the graphic, and the theme behind it
    assert client.get(f"{url}/assets/{layer['asset_id']}/media").status_code == 200

    # asked again, the editor gets its own plan back and may keep what is good
    editor[1][:] = [{"say": "Kept.", "shots": [{"keep": 1, "captions": True}]}]
    again = _ask(client, url, done["revision"], request="Show the captions")
    assert again["state"] == "ready", again["error"]
    assert "Your plan so far" in editor[0][-2][0] and "var(--w1)" in editor[0][-2][0]
    [changed] = again["result"]["tracks"][1]["clips"]
    assert "captions" not in changed and changed["asset_id"] != layer["asset_id"]
    assert client.post(f"{url}/proposals/{again['id']}/reject").status_code == 200
    ids = [a["id"] for a in client.get(url).json()["assets"]]
    assert changed["asset_id"] not in ids and layer["asset_id"] in ids  # a refused graphic leaves nothing behind


def test_a_wrong_plan_is_sent_back_once_and_then_changes_nothing(client, files, editor):
    _, _, url = _setup(client, files)
    editor[1][:] = [{"shots": [{"from": 0, "to": 99, **BOX}]}]
    made = _ask(client, url, 2)
    assert made["state"] == "failed" and made["error"].startswith("Nothing was changed: ") and "no word 99" in made["error"]
    assert len(editor[0]) == 2 and "could not be used" in editor[0][1][0]


def test_code_that_never_ends_is_stopped(client, files, editor):
    _, video, url = _setup(client, files)
    editor[1][:] = [{"shots": [{"from": 0, "to": 3, "html": "<p></p>", "js": "function draw(t) { while (true) {} }"}]}]
    made = _ask(client, url, 2)
    assert made["state"] == "failed" and "does not end" in made["error"]
    assert [a["id"] for a in client.get(url).json()["assets"]] == [video["id"]]


def test_what_cannot_be_animated_says_so(client, files, editor, monkeypatch):
    _, _, url = _setup(client, files)
    monkeypatch.setattr(motion, "MAX_SECONDS", 1)
    assert "minutes of video" in _ask(client, url, 2)["error"]
    monkeypatch.setattr(recording, "hear", lambda *a, **k: {"words": [], "quiet": []})
    _, _, other = _setup(client, files)
    assert "no words were heard" in _ask(client, other, 2)["error"]
    assert client.post(f"{url}/proposals", json={"base_revision": 2, "who": "claude"}).status_code == 400  # a quick change needs a request


def test_words_keep_their_numbers_through_cuts_and_zooms():
    def part(i, a, b):
        return {"id": f"c_{i}", "asset_id": "a", "in_ms": a, "out_ms": b, "props": dict(projects.DEFAULT_PROPS)}

    doc = {"tracks": [{"kind": "sequence", "clips": [part(1, 0, 4000), part(2, 5000, 9000)]}]}
    out = motion._zoomed(doc, [{"zoom": 1.2, "start": 3, "end": 5}], {"a": {"kind": "video"}})
    assert [(c["in_ms"], c["out_ms"], c["props"]["scale"]) for c in out["tracks"][0]["clips"]] == [
        (0, 3000, 100), (3000, 4000, 120), (5000, 6000, 120), (6000, 9000, 100)]
    assert motion._moment(doc, 4.5)[1] == 5500

    plan = motion.clean({"shots": [{"from": 1, "to": 2, **BOX}, {"from": 3, "to": 3, "zoom": 1.2}]}, 5)
    said = [{"key": ["a", i, 0]} for i in range(5)]
    now = [{"key": ["a", i, 0], "at": at} for i, at in ((0, 0.0), (1, 1.0), (3, 2.0), (4, 3.0))]  # word 2 was cut
    one, two = motion._timed(plan, said, now, 4)
    assert (one["start"], one["end"]) == (pytest.approx(0.867, abs=0.01), pytest.approx(1.867, abs=0.02))
    assert list(one["words"]) == ["1"] and two["start"] == one["end"]


def test_a_word_that_was_probably_misheard_is_asked_about(client, root, files, editor):
    _, video, url = _setup(client, files)
    editor[1][:] = [{**PLAN, "misheard": [[1, "marry"], [2, "carried"], [5, "laugh."]]}]
    made = _ask(client, url, 2)
    assert made["state"] == "ready", made["error"]
    ask = [{"asset_id": video["id"], "i": 1, "heard": "carry", "maybe": "marry"}]
    assert made["misheard"] == ask  # not the word that was cut, nor one that was heard as it is
    at = f"{url}/assets/{video['id']}/words"
    assert client.get(at).json()["words"][1]["text"] == "carry"  # only the author changes it
    assert client.put(at, json={"i": 1, "text": "marry"}).status_code == 200
    assert client.get(f"{url}/proposals/{made['id']}").json()["misheard"] == []


def test_a_suggestion_can_be_changed_before_it_is_applied(client, files, editor):
    _, _, url = _setup(client, files)
    first = _ask(client, url, 2)
    editor[1][:] = [{"say": "Kept.", "caption_look": {"size": 150}, "shots": [{"keep": 1}]}]
    second = _ask(client, url, 2, request="Bigger captions", **{"from": first["id"]})
    assert second["state"] == "ready", second["error"]
    length = [sum(c["out_ms"] - c["in_ms"] for c in p["result"]["tracks"][0]["clips"]) for p in (first, second)]
    assert length == [1700, 1700] and {c["props"]["caption_size"] for c in second["result"]["tracks"][0]["clips"]} == {150}
    assert "Bigger captions" in editor[0][-1][0] and client.get(url).json()["revision"] == 2

    editor[1][:] = [{"summary": "Louder.", "ops": [{"op": "set_ratio", "ratio": "1:1"}]}]
    quick = _ask(client, url, 2, animate=False, request="Square", **{"from": second["id"]})
    assert quick["state"] == "ready", quick["error"]
    drawn = quick["result"]["tracks"][1]["clips"][0]["asset_id"]
    assert drawn in second["made"]
    for p in (first, second):  # the graphics of a rejected one stay while another suggestion shows them
        client.post(f"{url}/proposals/{p['id']}/reject")
    assert client.get(f"{url}/assets/{drawn}/media").status_code == 200
    assert client.get(f"{url}/assets/{first['made'][0]}/media").status_code == 404
    gone = client.post(f"{url}/proposals", json={"base_revision": 2, "who": "claude", "animate": True, "request": "x", "from": first["id"]})
    assert gone.status_code == 409
    now = _save(client, client.get(url).json(), name="Renamed since").json()
    use = f"{url}/proposals/{quick['id']}/apply"
    assert [client.post(use, json=j).status_code for j in ({}, {"base_revision": 1}, {"base_revision": "3"})] == [409, 409, 400]
    done = client.post(use, json={"base_revision": now["revision"]}).json()["project"]  # the author agreed to replace it
    assert done["ratio"] == "1:1" and done["revision"] == now["revision"] + 1


def test_captions_go_under_the_chin_and_back_to_low_when_there_is_no_room():
    low = {**projects.DEFAULT_PROPS, "captions": "On"}
    face = {"left": 200, "right": 570, "top": 850, "bottom": 1350}
    moved = motion._below((1080, 1920), low, face)
    assert moved["caption_place"] == "Free" and motion._room((1080, 1920), moved)[1][0] >= 1350
    for other in (None, {**face, "top": 300, "bottom": 800}, {**face, "bottom": 1600}):
        assert motion._below((1080, 1920), low, other) == low


def test_the_editor_is_told_where_the_light_changes(client, root, files, editor, tmp_path):
    path = tmp_path / "light.mp4"
    subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:size=320x320:rate=30:d=1", "-f", "lavfi", "-i",
                    "color=c=0x000030:size=320x320:rate=30:d=1", "-f", "lavfi", "-i", "sine=duration=2", "-filter_complex",
                    "[0][1]concat=n=2:v=1[v]", "-map", "[v]", "-map", "2:a", "-pix_fmt", "yuv420p", path], check=True)
    project = _new(client, ratio="9:16")
    video = _import(client, project, path).json()
    _save(client, project, ratio="9:16", tracks=_clips(project, _clip(video, 0, 2000, fit="cover")))
    made = _ask(client, f"/api/projects/{project['id']}", 2)
    assert made["state"] == "ready", made["error"]
    assert "0.0 to 1.0 s (words 0 to 2): red" in editor[0][0][0] and "1.0 to 2.0 s (words 3 to 5): blue" in editor[0][0][0]


def test_a_small_drawing_on_a_full_canvas_is_sent_back(client, files, editor):
    _, _, url = _setup(client, files)
    editor[1][:] = [{**PLAN, "shots": [{**PLAN["shots"][0], "place": "away"}]}]
    _ask(client, url, 2)
    assert "leaves most of it empty" in editor[0][1][0]


def test_the_saved_style_holds_the_plan_and_its_graphics(root):
    assert style.load(root)["fonts"]["headline"] == "Instrument Serif"
    root.mkdir(parents=True, exist_ok=True)
    (root / "style.json").write_text('{"colors": {"back": "red;}"}}')  # cannot be used: the studio's own stays
    assert style.load(root) == style.load(root / "nowhere")
    ours = style.load(root)
    plan = motion.clean({"theme": {"back": "#123456", "display": "Anton"}, "caption_look": {"color": "#ff0000", "mark": "#FFB83D"},
                         "shots": []}, 5, look=ours)
    assert plan["theme"] == style.theme(ours) and plan["look"] == {"mark": "#FFB83D"}
    assert not style.strays(".a{color:var(--ink);font-family:var(--note);box-shadow:0 0 9px rgba(0,0,0,.4);fill:#F6F1E7}"
                            "#add{left:0}.b{fill:url(#fade)}", ours)
    found = style.strays(".a{color:#f00;font:700 90px Anton;animation:x 1s cubic-bezier(0,0,1,1)}", ours)
    assert len(found) == 3


def test_a_project_keeps_the_style_it_chose(client, files):
    project, _, url = _setup(client, files)
    body = {k: project[k] for k in ("name", "ratio", "tracks")}

    def save(revision, **more):
        return client.put(url, json={**body, "base_revision": revision, **more})

    assert "style" not in project and save(2).json()["revision"] == 2 == save(2, style="calm").json()["revision"]
    chosen = save(2, style="page").json()
    assert (chosen["style"], chosen["revision"]) == ("page", 3)
    assert save(3).json()["style"] == "page"  # a page that does not know of styles keeps it
    assert save(3, style="loud").status_code == 400
    assert [s["id"] for s in projects.capabilities()["styles"]] == list(style.STYLES)


def test_a_ready_made_shot_is_written_by_the_studio(client, root, files, editor, tmp_path):
    project, _, url = _setup(client, files)
    body = {k: project[k] for k in ("name", "ratio", "tracks")}
    revision = client.put(url, json={**body, "base_revision": 2, "style": "page"}).json()["revision"]
    editor[1][:] = [{"say": "A page.", "shots": [{"from": 0, "to": 3, "block": "page", "gold": [1], "place": "top"}]}]
    made = _ask(client, url, revision)
    assert made["state"] == "ready", made["error"]
    assert '"page"' in editor[0][0][0] and len(editor[0]) <= 2
    assert made["graphics"] and made["unsaid"] == []
    [layer] = made["result"]["tracks"][1]["clips"]
    code = projects.graphic_code(root, project["id"], layer["asset_id"])
    assert code["block"] == "page" and "Pelicans" in code["html"] and layer["captions"] is False


@pytest.mark.parametrize("name", list(blocks.BLOCKS))
def test_every_ready_made_shot_shows_the_said_words_in_the_style(name):
    said = [{"word": w} for w in ("Gulls", "<b>laugh</b>", "loudly")]
    shot = motion.clean({"shots": [{"from": 0, "to": 2, "block": name, "gold": [1]}]}, 3,
                        make=lambda s: blocks.build(s, said, (1080, 1920), None, {"left": 70, "right": 940, "top": 200, "bottom": 1500},
                                                    "#ffb83d"))["shots"][0]
    assert "&lt;b&gt;" in shot["html"] and "<b>" not in shot["html"] and shot["block"] == name and not shot["captions"]
    with pytest.raises(ValueError, match="shot 1"):
        motion.clean({"shots": [{"from": 0, "to": 2, "block": "nothing"}]}, 3, make=lambda s: blocks.build(
            s, said, (1080, 1920), None, {}, "#ffb83d"))


def test_a_style_sets_the_captions_unless_the_author_chose():
    props = dict(projects.DEFAULT_PROPS)
    slowed = style.captioned(props, style.STYLES["slowed"])
    assert (slowed["caption_style"], slowed["caption_place"], slowed["caption_y"]) == ("Word", "Free", 72)
    assert style.captioned(slowed, style.STYLES["camcorder"])["caption_style"] == "Clean"  # what a style set gives way
    assert style.captioned({**props, "caption_color": "#00ff00"}, style.STYLES["camcorder"])["caption_color"] == "#00ff00"
    for one in style.STYLES.values():
        projects._props(style.captioned(props, one))


@pytest.mark.parametrize("name", list(style.STYLES))
def test_the_colours_of_every_style_are_kept_and_others_are_not(name):
    chosen = style.STYLES[name]
    look = {"color": chosen["captions"]["color"], "mark": "#123456"}
    motion._keep_colours(look, chosen)
    assert look == {"color": chosen["captions"]["color"]}


def test_a_style_is_made_of_its_own_shots(client, root, files, editor):
    project, _, url = _setup(client, files)
    body = {k: project[k] for k in ("name", "ratio", "tracks")}
    revision = client.put(url, json={**body, "base_revision": 2, "style": "slowed"}).json()["revision"]
    editor[1][:] = [{"shots": [{"from": 0, "to": 3, "place": "top", **BOX}], "caption_look": {"style": "Highlight", "size": 120},
                     "stock": [{"from": 0, "to": 1, "kind": "picture", "words": "sea birds"}]}]
    made = _ask(client, url, revision)
    assert made["state"] == "ready", made["error"]
    assert "ready-made shots" in editor[0][1][0] and "# One good shot" not in editor[0][0][0]
    assert all(pictures for _, pictures, _ in editor[0])  # with no graphics it is shown the edited video
    assert made["graphics"] == [] and made["stock"][0]["words"] == "sea birds" and made["stock"][0]["end_ms"] > 0
    assert {c["props"]["caption_style"] for c in made["result"]["tracks"][0]["clips"]} == {"Word"}
    assert {c["props"]["caption_size"] for c in made["result"]["tracks"][0]["clips"]} == {120}


def test_only_so_many_drawings_of_the_editors_own(root):
    own, block = {"html": "<p></p>"}, {"html": "<p></p>", "block": "page"}
    extra, most = style.owns([block, own, block, own], style.STYLES["page"])
    assert (len(extra), most) == (1, 1) and style.owns([own, own], style.load(root)) == ([], None)


@pytest.mark.parametrize("name", ["big", "paper"])
def test_words_the_speaker_stands_in_front_of(name):
    said = [{"word": "Gulls"}]
    make = lambda s: blocks.build(s, said, (1080, 1920), {"left": 380, "right": 700, "top": 520, "bottom": 900},
                                  {"left": 70, "right": 940, "top": 200, "bottom": 1500}, "#ffb83d")
    shot = motion.clean({"shots": [{"from": 0, "to": 0, "block": name}]}, 1, make=make)["shots"][0]
    assert shot["behind"] and motion.PLACES[shot["place"]] == "Full"


def test_one_huge_word_stays_long_enough_to_read():
    plan = {"shots": [{"from": 0, "to": 0, "block": "big"}, {"from": 2, "to": 2, "zoom": 1.2}]}
    said = [{"key": ["a", i, 0]} for i in range(3)]
    now = [{"key": ["a", i, 0], "at": at} for i, at in enumerate((1.0, 1.3, 2.0))]
    one, two = motion._timed(plan, said, now, 5)
    assert one["length"] == pytest.approx(motion.BIG_LEAST, abs=0.05) and two["start"] == one["end"]


def test_captions_are_dark_only_while_a_page_is_behind_them(client, root, files, editor):
    project, _, url = _setup(client, files)
    body = {k: project[k] for k in ("name", "ratio", "tracks")}
    revision = client.put(url, json={**body, "base_revision": 2, "style": "notebook"}).json()["revision"]
    block = {"from": 0, "to": 1, "block": "notebook"}
    editor[1][:] = [{"shots": [block, {"from": 3, "to": 3, "block": "notebook"}], "caption_look": {"color": "#1B1A17"}}]
    made = _ask(client, url, revision)
    assert made["state"] == "ready", made["error"]
    assert not [t for t in made["result"]["tracks"] if t["kind"] == "captions"]
    assert {c["props"]["caption_color"] for c in made["result"]["tracks"][0]["clips"]} == {"#ffffff"}

    editor[1][:] = [{"shots": [block, {"from": 3, "to": 3, "block": "notebook"}, {"from": 4, "to": 5, "place": "top", **BOX}]}]
    made = _ask(client, url, revision)
    [track] = [t for t in made["result"]["tracks"] if t["kind"] == "captions"]
    assert {p["props"]["caption_color"] for p in track["clips"]} == {"#1b1a17"}


def test_the_camcorder_picture_has_its_recording_light(client, files, tmp_path):
    project, _, url = _setup(client, files)
    body = {k: project[k] for k in ("name", "ratio", "tracks")}
    saved = client.put(url, json={**body, "base_revision": 2, "style": "camcorder"}).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    out = _video(client, view, tmp_path)
    raw = subprocess.run([find_ffmpeg(), "-v", "error", "-ss", "1.5", "-i", str(out), "-frames:v", "1", "-vf",
                          "crop=iw*0.4:ih*0.08:0:ih*0.09,format=rgb24", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    assert any(r > 150 and g < 90 and b < 90 for r, g, b in zip(raw[::3], raw[1::3], raw[2::3]))


@pytest.fixture
def library(monkeypatch, files):
    """A made-up Pixabay. What was searched for is kept."""
    asked = []

    def search(key, kind, text, page=1, wide=False):
        asked.append((kind, text))
        hits = [] if text == "nothing" else [{"id": n, "kind": kind, "preview": "", "alt": "", "seconds": None} for n in (11, 12, 13)]
        return {"hits": hits, "more": False}

    picked = []
    monkeypatch.setattr(stock, "search", search)
    monkeypatch.setattr(stock, "small", lambda hit: files["image"].read_bytes())
    monkeypatch.setattr(stock, "fetch", lambda kind, hit: (picked.append(hit), (files["image"].read_bytes(), "https://pixabay.com/photos/made-up/"))[1])
    return asked, picked


SKY = {"from": 0, "to": 3, "kind": "picture", "words": "city skyline", "behind": True}


def test_the_editor_chooses_a_real_picture_when_it_is_asked_to(client, root, files, editor, library, monkeypatch):
    project, video, url = _setup(client, files)
    monkeypatch.setitem(client.app.state.config, "pixabay_key", "made-up")
    editor[1][:] = [{"shots": [], "pictures": [SKY]}, {"shots": [], "pictures": [{**SKY, "pick": 2}]}]
    made = _ask(client, url, project["revision"], request="put a skyline behind me")
    assert made["state"] == "ready", made["error"]
    assert library == ([("picture", "city skyline")], [12])
    assert "# Real pictures" in editor[0][0][0] and "Choose:" in editor[0][1][0] and editor[0][1][1] > editor[0][0][1]
    assert "Downloading “city skyline” from Pixabay" in made["activity"]
    layer = projects.track(made["result"], "layers")[0]
    assert layer["behind"] and layer["place"] == "Full" and made["pictures"][0]["layer"] == layer["id"]
    assets = {a["id"]: a for a in client.get(url).json()["assets"]}
    assert assets[layer["asset_id"]]["source"]["words"] == "city skyline"

    client.post(f"{url}/proposals/{made['id']}/apply", json={})
    saved = client.get(url).json()
    assert projects.track(saved, "layers")[0]["asset_id"] == layer["asset_id"]
    # another one at that moment takes its place
    editor[1][:] = [{"shots": [], "pictures": [{**SKY, "words": "quiet sea", "behind": False}]}]
    again = _ask(client, url, saved["revision"], request="make it the sea")
    assert '"city skyline", behind the speaker' in "".join(row[0] for row in editor[0])
    layers = projects.track(again["result"], "layers")
    assert [one["words"] for one in again["pictures"]] == ["quiet sea"] and len(layers) == 1 and "behind" not in layers[0]
    # and a suggestion that is rejected leaves nothing behind
    client.post(f"{url}/proposals/{again['id']}/reject", json={})
    assert {a["source"].get("words") for a in client.get(url).json()["assets"]} == {None, "city skyline"}


def test_no_real_picture_without_being_asked_or_when_there_is_none(client, files, editor, library, monkeypatch):
    project, _, url = _setup(client, files)
    monkeypatch.setitem(client.app.state.config, "pixabay_key", "made-up")
    editor[1][:] = [{"shots": [], "pictures": [SKY]}]
    made = _ask(client, url, project["revision"])
    assert made["state"] == "ready" and made["pictures"] == [] and library == ([], [])
    editor[1][:] = [{"shots": [], "pictures": [{**SKY, "words": "nothing"}]}]
    made = _ask(client, url, project["revision"], request="a picture please")
    assert made["state"] == "ready" and made["pictures"] == [] and "nothing was found" in made["summary"]
