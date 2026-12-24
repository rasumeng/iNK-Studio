import json
import math
import struct
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_llm import server as ollama  # noqa: F401  (fixture)
from test_reel import _has_ffmpeg
from test_server import TOKEN, settle

from ink import cli, jobs, llm, reel, scene, server, voice

TEXT = "The storm was loud\nthen the wall broke\nand the wind took it"
LINES = TEXT.split("\n")


def _lines(*texts, name="rain", move="holds"):
    return [{"text": t, "scene": name, "move": move, "strong": scene.strong_word(t)} for t in texts]


def test_rules_plan_from_the_prompt_first_and_then_the_text():
    plan = scene.plan_by_rules(LINES, "like floating through space")
    assert plan == {"scene": "stars", "pace": "natural", "moves": ["holds", "breaks", "scatters"]}
    assert scene.plan_by_rules(LINES)["scene"] == "rain"
    assert scene.plan_by_rules(["Plain words here."], "zzz")["scene"] == "drift"
    assert scene.strong_word("The wall is broken, now") == 3 and scene.strong_word("it is") is None


def test_a_new_line_follows_on_and_the_others_keep_their_plan():
    old = scene.make_lines(["one", "two", "three"], {"scene": "map", "moves": ["draws", "closer", "breaks"]})
    new = scene.fit_lines(old, ["one", "fresh words", "three"])
    assert new[0] == old[0] and new[2] == old[2]
    assert (new[1]["text"], new[1]["scene"], new[1]["move"], new[1]["strong"]) == ("fresh words", "map", "holds", 1)


def test_the_film_keeps_every_word_and_leaves_time_to_read():
    film = scene.film(_lines("One two\nthree", "four"), "slow")
    assert [[w["w"] for w in line["words"]] for line in film["lines"]] == [["One", "two", "three"], ["four"]]
    assert [w.get("br") for w in film["lines"][0]["words"]] == [None, True, None]
    assert film["lines"][1]["at"] >= reel.MIN_SECONDS
    for bad in ([], _lines(*["word"] * 61), _lines(*["many words " * 15] * 20)):
        with pytest.raises(ValueError):
            scene.film(bad)


def test_heard_words_only_set_times():
    heard = [("the", 0.4), ("Storm!", 0.8), ("is", 1.0), ("loud", 1.4), ("wall", 3.0), ("broke", 3.5), ("took", 5.0)]
    timed = voice.match(LINES, heard, 6.0)
    assert timed["starts"][0][:2] == [0.4, 0.8] and timed["starts"][1][2:] == [3.0, 3.5]
    assert 1.4 < timed["starts"][1][0] < timed["starts"][1][1] < 3.0  # not heard, so put between its neighbours
    flat = [s for line in timed["starts"] for s in line]
    assert flat == sorted(flat) and flat[-1] < 6 and [len(s) for s in timed["starts"]] == [4, 4, 5]
    assert timed["matched"] == round(7 / 13, 2) or timed["matched"] > 0.4
    even = voice.match(LINES, None, 6.0)  # the speech model is not installed
    assert even["matched"] is None and len(set(s for line in even["starts"] for s in line)) == 13
    assert voice.match(LINES, [], 6.0)["matched"] == 0


def _plan_replies(name="map", moves=("draws", "breaks", "scatters")):
    return [json.dumps({"picture": "a map", "scene": name, "pace": "slow"}), json.dumps({"moves": list(moves)})]


def test_the_model_only_picks_from_the_menu(ollama):
    calls, replies = ollama
    replies += _plan_replies()
    assert llm.scene_plan(LINES, "a lost map", "m") == {"scene": "map", "pace": "slow",
                                                        "moves": ["draws", "breaks", "scatters"]}
    assert calls[0]["body"]["format"]["properties"]["scene"]["enum"] == list(scene.SCENES)
    assert "a lost map" in calls[0]["body"]["messages"][0]["content"]
    replies += _plan_replies("alert(1)")
    assert llm.scene_plan(LINES, "", "m") is None
    replies.clear()
    replies += _plan_replies(moves=["draws"])  # too few: the rules fill in
    assert llm.scene_plan(LINES, "", "m")["moves"] == ["holds", "breaks", "scatters"]
    replies += _plan_replies(moves=["scatters", "breaks", "closer"])  # nothing blows away in the first line
    assert llm.scene_plan(LINES, "", "m")["moves"] == ["holds", "breaks", "closer"]
    for bad in ("nonsense", "[]", OSError("down")):
        replies.append(bad)
        assert llm.scene_plan(LINES, "", "m") is None


@pytest.fixture
def made(fakes, monkeypatch):
    state = {"films": [], "plans": [], "plan": {"scene": "rain", "pace": "natural", "moves": ["holds"] * 3},
             "heard": None}

    def render(film, out_dir, sound=None):
        state["films"].append({**film, "sound": sound})
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "01.png").write_bytes(b"cover")
        (out_dir / "reel.mp4").write_bytes(b"0123456789")

    def plan(texts, feel, model, seed=0):
        state["plans"].append((texts, feel, seed))
        return state["plan"] and {**state["plan"], "moves": (state["plan"]["moves"] * 9)[:len(texts)]}

    monkeypatch.setattr(jobs.scene, "render", render)
    monkeypatch.setattr(jobs.llm, "scene_plan", plan)
    monkeypatch.setattr(jobs.voice, "listen", lambda path: state["heard"])
    monkeypatch.setattr(jobs.voice, "save", lambda data, path: path.write_bytes(b"x" * 44 + data))
    return state


def _make(root, feel="a rainy night"):
    return jobs.create_job(root, TEXT, "Any Text", "llama", {}, content_type=jobs.SCENE, feel=feel)


def test_a_generated_reel_waits_at_its_plan(made, root):
    job = _make(root)
    jobs.run_job(job, cfg())
    assert job.name == "any-text-scene" and made["plans"] == [(LINES, "a rainy night", 0)]
    assert not made["films"] and jobs.is_planned(job, cfg())
    assert jobs.status(root, cfg())[0]["state"] == "planned"
    with pytest.raises(ValueError):
        jobs.approve(job, cfg())

    jobs.make_video(job)
    assert jobs.run_job(job, cfg())["ran"] == ["slides"]
    assert [" ".join(w["w"] for w in line["words"]) for line in made["films"][0]["lines"]] == LINES
    assert jobs.run_job(job, cfg())["ran"] == []
    jobs.approve(job, cfg())
    assert jobs.is_current(job, cfg())


def test_the_authors_choices_survive_a_new_plan(made, root):
    job = _make(root)
    jobs.run_job(job, cfg())
    jobs.request_changes(job, scene_options={"lines": {"1": {"scene": "stars", "strong": 2}}, "pace": "quick"})
    made["plan"] = {**made["plan"], "scene": "drift"}
    jobs.request_changes(job, scene_options={"feel": "calm", "again": True})
    jobs.run_job(job, cfg())
    assert made["plans"][-1] == (LINES, "calm", 1)
    data = jobs.read_job(job)
    assert [(line["scene"], line["strong"]) for line in jobs.scene_lines(job, data, LINES)][1] == ("stars", 2)
    assert [line["scene"] for line in jobs.scene_lines(job, data, LINES)] == ["drift", "stars", "drift"]

    asked = len(made["plans"])  # new wording moves the choice with its line and does not ask for a new plan
    jobs.request_changes(job, slides=["An opening", *LINES])
    jobs.run_job(job, cfg())
    data = jobs.read_job(job)
    assert len(made["plans"]) == asked and data["scene"]["lines"] == {"2": {"scene": "stars", "strong": 2}}
    assert [line["scene"] for line in jobs.scene_lines(job, data, ["An opening", *LINES])] == [
        "drift", "drift", "stars", "drift"]
    jobs.request_changes(job, scene_options={"lines": {"2": {}}})
    assert jobs.read_job(job)["scene"]["lines"] == {}


def test_a_failed_model_is_asked_again_until_the_author_accepts_the_plan(made, root):
    made["plan"] = None
    job = _make(root)
    jobs.run_job(job, cfg())
    assert json.loads((job / "plan.json").read_text())["by"] == "rules"
    jobs.run_job(job, cfg())
    assert len(made["plans"]) == 2
    jobs.make_video(job)
    jobs.run_job(job, cfg())
    assert len(made["plans"]) == 2 and len(made["films"]) == 1


@pytest.mark.parametrize("bad", [
    {"lines": {"9": {}}}, {"lines": {"0": {"scene": "x"}}}, {"lines": {"0": {"scene": []}}}, {"lines": {"0": {"strong": 44}}},
    {"lines": {"0": {"strong": True}}}, {"lines": {"0": {"code": "x"}}}, {"lines": {"0": None}}, {"lines": []},
    {"pace": "warp"}, {"pace": []}, {"feel": 3}, {"feel": "x" * 301}, {"draw": "code"}])
def test_bad_choices_change_nothing(made, root, bad):
    job = _make(root)
    jobs.run_job(job, cfg())
    before = (job / "job.json").read_bytes()
    with pytest.raises(ValueError):
        jobs.request_changes(job, scene_options=bad)
    assert (job / "job.json").read_bytes() == before


def test_scenes_belong_to_generated_reels(made, root):
    job = _make(root)
    jobs.run_job(job, cfg())
    for bad in ({"template": "midnight"}, {"look_changes": {"0": {}}, "title": "x"}, {"reel_options": {"pace": "slow"}}):
        if bad.get("look_changes"):
            bad = {"look_changes": {"0": {"title": {"hide": True}}}}
        with pytest.raises(ValueError, match="through its scenes"):
            jobs.request_changes(job, **bad)
    other = jobs.create_job(root, TEXT, "Plain", "", {}, content_type=jobs.REEL)
    with pytest.raises(ValueError, match="only a generated reel"):
        jobs.request_changes(other, scene_options={"pace": "slow"})
    with pytest.raises(ValueError, match="takes a prompt"):
        jobs.create_job(root, TEXT, "Other", "", {}, feel="calm")
    with pytest.raises(ValueError):
        jobs.set_recording(other, b"x")


def test_generated_reels_over_the_api_and_into_the_vault(made, root):
    with TestClient(server.create_app(cfg(), token=TOKEN)) as c:
        assert c.post("/api/jobs/any-text-scene/voice", content=b"x").status_code == 401
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        c.worker = c.app.state.worker
        made_ = c.post("/api/jobs", json={"text": TEXT, "title": "Any Text", "content_type": "post.reel.scene",
                                          "feel": "a rainy night"})
        assert made_.status_code == 200
        settle(c)
        url = "/api/jobs/any-text-scene"
        view = c.get(url).json()
        assert (view["state"], view["video"], view["scene"]["voice"]) == ("planned", "", None)
        assert [line["text"] for line in view["scene"]["lines"]] == LINES and view["scene"]["feel"] == "a rainy night"
        assert {s["id"] for s in c.get("/api/scenes").json()["scenes"]} == set(scene.SCENES)

        change = {"scene": {"lines": {"0": {"move": "closer"}}}}
        seen = c.post(url + "/preview", json=change).json()  # saves nothing
        assert seen["film"]["lines"][0]["move"] == "closer" and c.get(url).json()["scene"]["lines"][0]["move"] == "holds"
        assert c.post(url + "/changes", json=change).status_code == 200
        settle(c)
        assert c.get(url).json()["scene"]["lines"][0]["kept"] is True

        made["heard"] = [(w, i / 2) for i, w in enumerate(TEXT.split())]
        assert c.post(url + "/voice", content=b"\0" * 96000 * 8).status_code == 200
        settle(c)
        spoken = c.get(url).json()["scene"]
        assert spoken["voice"] == {"seconds": 8.0, "matched": 1.0, "poor": False} and spoken["lines"][1]["at"] == 2.0
        assert c.get(url + "/voice").headers["content-type"] == "audio/wav"

        assert c.post(url + "/make").status_code == 200
        settle(c)
        view = c.get(url).json()
        assert (view["state"], view["video"]) == ("ready", "reel.mp4") and made["films"][-1]["sound"]
        assert c.post(url + "/make").status_code == 409
        item = c.post(url + "/approve").json()
        assert item["video"] == "reel.mp4" and item["content_type"] == "post.reel.scene"
        folder = Path(jobs.os.environ["INK_VAULT_DIR"]) / item["id"]
        assert item["voice"] is True and not list(folder.rglob("*.wav")) and "rainy" not in (folder / "post.json").read_text()

        assert c.delete(url + "/voice").status_code == 200
        settle(c)
        view = c.get(url).json()
        assert (view["state"], view["video"], view["scene"]["voice"]) == ("planned", "", None)
        assert c.get(url + "/voice").status_code == 404


def test_a_computer_voice_reads_the_text_and_reads_again_when_it_changes(made, root, monkeypatch):
    read = []

    def speaks(texts, who, path):
        read.append((who, texts))
        path.write_bytes(b"x" * 44 + b"\0" * 96000 * 8)

    monkeypatch.setattr(jobs.speak, "read", speaks)
    monkeypatch.setattr(jobs.speak, "installed", lambda: True)
    with TestClient(server.create_app(cfg(), token=TOKEN)) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        c.worker = c.app.state.worker
        c.post("/api/jobs", json={"text": TEXT, "title": "Any Text", "content_type": jobs.SCENE})
        settle(c)
        url = "/api/jobs/any-text-scene"
        assert [v["id"] for v in c.get("/api/scenes").json()["voices"]] == list(jobs.speak.VOICES)
        assert c.post(url + "/speak", json={"voice": "../nobody"}).status_code == 400
        made["heard"] = [(w, i / 2) for i, w in enumerate(TEXT.split())]
        assert c.post(url + "/speak", json={"voice": "eponine"}).status_code == 200
        settle(c)
        assert read == [("eponine", LINES)]
        assert c.get(url).json()["scene"]["voice"]["seconds"] == 8.0 and c.get(url).json()["scene"]["speaker"] == "eponine"

        c.post(url + "/changes", json={"scene": {"lines": {"0": {"move": "closer"}}}})  # the reading still fits
        settle(c)
        assert len(read) == 1
        c.post(url + "/changes", json={"slides": ["New words here.", *LINES[1:]]})
        settle(c)
        assert read[1:] == [("eponine", ["New words here.", *LINES[1:]])]
        c.post(url + "/make")
        settle(c)
        assert made["films"][-1]["sound"] and c.post(url + "/approve").json()["voice"] == "computer"
        assert len(read) == 2

        monkeypatch.setattr(jobs.speak, "read", lambda *a: 1 / 0)  # it breaks: the reel goes on without a voice
        c.post(url + "/speak", json={"voice": "azelma"})
        settle(c)
        view = c.get(url).json()
        assert (view["state"], view["scene"]["voice"], view["scene"]["speaker"]) == ("planned", None, "azelma")
        assert c.post(url + "/voice", content=b"\0" * 96000 * 8).status_code == 200  # the author's own takes over
        settle(c)
        assert c.get(url).json()["scene"]["speaker"] is None and c.get(url).json()["scene"]["voice"]


def test_ink_new_scene(made, root, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "load_config", cfg)
    source = tmp_path / "words.txt"
    source.write_text(TEXT, encoding="utf-8")
    assert cli.main(["new", str(source), "--scene", "--feel", "calm sea"]) == 0
    assert len(made["films"]) == 1 and jobs.read_job(root / "words-scene")["scene"] == {"feel": "calm sea"}


def _tone(seconds, quiet=0.6):
    rate = 8000
    n = [0] * int(rate * quiet)
    body = [int(9000 * math.sin(i / 5)) for i in range(int(rate * seconds))]
    data = struct.pack(f"<{len(n) * 2 + len(body)}h", *n, *body, *n)
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", len(data)) + data)


@pytest.mark.skipif(not _has_ffmpeg(), reason="ffmpeg is not installed")
def test_a_real_generated_reel_has_picture_and_voice_and_no_metadata(tmp_path):
    sound = tmp_path / "voice.wav"
    voice.save(_tone(2), sound)
    assert 2 <= voice.seconds(sound) < 2.9 and [p.name for p in tmp_path.iterdir()] == ["voice.wav"]
    for bad in (b"", b"not sound", b"ffconcat version 1.0\nfile voice.wav\n", _tone(0)):
        with pytest.raises(ValueError, match="no speech"):
            voice.save(bad, sound)
    assert voice.seconds(sound) >= 2

    texts = ["A small start.", "It fell to pieces."]
    timed = voice.match(texts, None, voice.seconds(sound))
    lines = [{**_lines(t)[0], "scene": s, "move": m} for t, s, m in zip(texts, ("map", "stars"), ("draws", "breaks"))]
    out = tmp_path / "slides"
    film = scene.film(lines, voice=timed, signature="x.y.")
    files = scene.render(film, out, sound)
    assert files == [out / "01.png", out / "reel.mp4"] == sorted(out.iterdir())
    exe = reel.find_ffmpeg()
    probe = Path(exe).with_name("ffprobe.exe" if exe.lower().endswith("exe") else "ffprobe")
    info = json.loads(subprocess.run([str(probe), "-v", "error", "-show_streams", "-of", "json", str(files[1])],
                                     capture_output=True, check=True).stdout)["streams"]
    assert [(s["codec_name"], s.get("width"), s.get("height")) for s in info] == [("h264", 1080, 1920), ("aac", None, None)]
    assert int(info[0]["nb_frames"]) == round(film["total"] * 30)
    data = files[1].read_bytes()
    assert not any(tag in data for tag in (b"x264", b"Lavc", b"Lavf", b"small start"))

    with pytest.raises(ValueError, match="line 2 of the reel is too long"):
        scene.render(scene.film(_lines("Fine.", "word " * 150)), out)
    assert files[1].read_bytes() == data and sorted(out.iterdir()) == files
