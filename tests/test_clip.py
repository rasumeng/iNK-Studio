import json
import subprocess

import pytest

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_reel import _has_ffmpeg
from test_server import client, settle  # noqa: F401  (fixture)

from ink import cli, clip, jobs, llm, reel, stock, vault, voice

SAID = "So um, here is is my tip. Plant them deep. I went I went home. Very very happy."
# One word every 0.4 seconds, with a 2-second silence before "Plant" (word 7).
WORDS = [[w, round(1 + i * 0.4 + (2 if i >= 7 else 0), 2)] for i, w in enumerate(SAID.split())]
HEARD = {"words": WORDS, "quiet": [[0.0, 1.0], [3.8, 5.8], [10.0, 12.0]], "seconds": 12.0, "sound": True,
         "kind": "talking", "style": "clean", "why": "you talk at an everyday pace"}


def test_cuts_are_pauses_fillers_and_restarts_but_not_meant_repeats():
    cuts = clip.find_cuts(HEARD, 12.0, "clean")
    assert [(c["kind"], c["text"]) for c in cuts] == [
        ("start", ""), ("filler", "um,"), ("repeat", "is"), ("pause", ""), ("repeat", "I went"), ("end", "")]
    assert [c["kind"] for c in clip.find_cuts(HEARD, 12.0, "story")] == ["start", "pause", "end"]
    assert clip.find_cuts(HEARD, 12.0, "scenes") == []
    # the same moment has the same id in every style, so a cut the author refused stays refused
    assert {c["id"] for c in clip.find_cuts(HEARD, 12.0, "story")} <= {c["id"] for c in cuts}


def test_a_long_talk_is_cut_calmly():
    words = [["One", 1.0], ["two.", 2.0], ["Um,", 5.0], ["three", 6.0], ["four.", 7.0], ["Five", 9.0], ["six.", 10.5]]
    quiet = [[2.4, 4.9], [5.3, 5.95], [6.3, 6.95], [7.3, 8.9], [9.3, 10.45]]
    heard = {"words": words, "quiet": quiet, "style": "punchy", "seconds": 130.0}
    tight, calm = clip.find_cuts(heard, 130.0, "punchy"), clip.find_cuts(heard, 130.0, "punchy", True)
    assert [c["kind"] for c in tight] == ["start", "pause", "filler", "pause", "pause", "pause", "pause"]
    # Short pauses stay, the pause and the um beside it are one cut, and "Five" is not left alone between two cuts.
    assert [(c["kind"], c["start"], c["end"]) for c in calm] == [
        ("start", 0, 0.8), ("pause", 2.62, 4.96), ("filler", 4.96, 5.96), ("pause", 7.52, 8.68)]
    assert [c["id"] for c in clip.plan(heard, {})["cuts"]] == [c["id"] for c in calm]
    assert len(clip.plan(heard, {"part": [0, 60]})["cuts"]) == len(tight)  # a short piece keeps its quick pace


def test_a_zoom_stays_a_while():
    assert clip._zooms([(0, 60), (90, 120), (150, 165), (200, 290), (300, 400)]) == [(90, 195)]
    assert clip._zooms([(0, 100), (200, 210)]) == [(100, 110)] and clip._zooms([(0, 60), (90, 120)]) == []


@pytest.mark.skipif(not _has_ffmpeg(), reason="ffmpeg is not installed")
def test_the_sound_of_the_room_does_not_drop_at_a_join(tmp_path):
    import wave
    np = pytest.importorskip("numpy")
    clip._ffmpeg("-f", "lavfi", "-i", "anoisesrc=amplitude=0.2:duration=4:seed=1:sample_rate=48000", tmp_path / "in.wav")
    clip._cut_sound(tmp_path / "in.wav", [(0, 30), (60, 90), (100, 125)], tmp_path / "out.wav")
    with wave.open(str(tmp_path / "out.wav")) as f:
        sound = np.frombuffer(f.readframes(f.getnframes()), "<i2").reshape(-1, 2).astype(float)
    assert len(sound) == 85 * 1600
    usual = sound[10000:40000].std()
    assert all(0.8 < sound[at - 240:at + 240].std() / usual < 1.2 for at in (48000, 96000))


def test_only_the_chosen_part_is_in_the_video():
    card = {"kind": "card", "text": "Hi", "mark": "", "seconds": 1}
    choices = clip.clean_choices({}, {"part": [3.9, 6.9], "shows": [{**card, "at": 1}, {**card, "at": 6.2}]}, HEARD)
    film = clip.plan(HEARD, choices)
    assert [w for c in film["captions"] for w in c["words"]] == ["Plant", "them", "deep."]
    assert film["part"] == [5.6, 6.9] and film["seconds"] < 1.4 and [s["at"] for s in film["shows"]] == [6.2]
    assert clip.transcript(HEARD, choices) == "Plant them deep."
    whole = clip.clean_choices(choices, {"part": None}, HEARD)
    assert clip.plan(HEARD, whole)["part"] == [0, 12.0]


def test_moments_are_whole_sentences_of_a_watchable_length():
    words = [[w, i * 1.0] for i, w in enumerate(["a", "b", "c", "d."] * 50)]  # 50 sentences of 4 seconds
    assert clip.moments([(5, 11), (10, 14), (20, 20), (30, 49), (60, 70), (4, 2)], words, 200.0) == [
        [19.9, 47.9], [79.9, 95.9], [119.9, 200.0]]


def test_a_long_video_gets_moments_from_the_model(studio, root, tmp_path, monkeypatch):
    long = [[w, i * 1.0] for i, w in enumerate(["a", "b", "c", "d."] * 50)]
    monkeypatch.setattr(clip, "make_base", lambda s, o: o.write_bytes(b"x") and {"seconds": 200.0, "sound": True})
    monkeypatch.setattr(clip, "hear", lambda base, info: {"words": long, "quiet": []})
    monkeypatch.setattr(llm, "_chat", lambda *a, **k: '{"moments": [{"about": "x", "first": 6, "last": 12}]}')
    (tmp_path / "v").write_bytes(b"a video")
    job = jobs.create_clip(root, tmp_path / "v", "Long", "m")
    jobs.run_job(job, cfg())
    assert jobs.clip_heard(job)["moments"] == [[19.9, 47.9]]
    monkeypatch.setattr(llm, "_chat", lambda *a, **k: "not json")
    assert llm.video_moments(["Hello."] * 9, "m") == []


def test_a_word_said_twice_on_purpose_stays():
    said = "I know you, you know me. How calm do you have to be to be happy? And and I went."
    heard = {"words": [[w, i * 0.4] for i, w in enumerate(said.split())], "quiet": []}
    assert [c["text"] for c in clip.find_cuts(heard, 9, "clean")] == ["And"]


def test_captions_follow_the_edited_clock():
    film = clip.plan(HEARD, {"style": "clean"})
    shown = [w for line in film["captions"] for w in line["words"]]
    assert " ".join(shown) == "So here is my tip. Plant them deep. I went home. Very very happy."
    times = [t for line in film["captions"] for t in line["times"]]
    assert times == sorted(times) and times[0] < 0.4 and times[-1] < film["seconds"] < 9
    assert all(a["end"] <= b["times"][0] for a, b in zip(film["captions"], film["captions"][1:]))
    everything = clip.plan(HEARD, {"style": "clean", "keep": [c["id"] for c in film["cuts"]]})
    assert everything["seconds"] == 12.0 and not any(c["on"] for c in everything["cuts"])


def test_no_word_is_left_alone_on_the_last_line():
    words = [[w, i * 0.3] for i, w in enumerate("one two three four five six seven eight nine.".split())]
    assert [len(c["words"]) for c in clip.captions(words, [(0, 300)], "clean")] == [4, 5]


def test_the_style_fits_the_video():
    def many(n):
        return [["word", 0.0]] * n
    assert clip.suggest("talking", many(200), 60)[0] == "punchy"
    assert clip.suggest("talking", many(140), 60)[0] == "clean"
    assert clip.suggest("talking", many(80), 60)[0] == "story"
    assert clip.suggest("screen", many(200), 60)[0] == clip.suggest("doing", [], 60)[0] == "walkthrough"
    assert clip.suggest("scenery", [], 60)[0] == "scenes"
    assert clip.suggest(None, many(140), 60)[0] == "clean"  # no model


@pytest.mark.parametrize("bad", [{"style": "loud"}, {"keep": "all"}, {"words": {"99": "x"}}, {"words": {"0": 5}},
                                 {"captions": "yes"}, {"speed": 2}, {"part": [5, 3]}, {"part": [0, 99]}, {"part": [0]},
                                 {"place": "left"}])
def test_bad_choices_are_refused(bad):
    with pytest.raises(ValueError):
        clip.clean_choices({}, bad, HEARD)


LIST = "Here are three. First, plant them deep. Second, water the um soil and not the leaves. And um, third, pick them early and wait."


def test_a_spoken_list_becomes_cards_in_the_authors_own_words():
    words = [[w, i * 0.4] for i, w in enumerate(LIST.split())]
    cards = clip.ideas(words)
    assert [(c["mark"], c["text"]) for c in cards] == [
        ("1", "Plant them deep"), ("2", "Water the soil"), ("3", "Pick them early")]
    assert cards[0]["at"] == words[3][1] and all(2 <= c["seconds"] <= 4 for c in cards)
    for card in cards:
        clip.clean_choices({}, {"shows": [card]}, {**HEARD, "seconds": 20})
    said = "Step one, dig a hole. Step two, fill it."
    assert [c["text"] for c in clip.ideas([[w, i] for i, w in enumerate(said.split())])] == ["Dig a hole", "Fill it"]
    for no_list in ("First, I went home.", "Wait one second. The second time was better.", ""):
        assert clip.ideas([[w, i] for i, w in enumerate(no_list.split())]) == []


def test_cards_and_pictures_follow_the_cuts():
    card = {"kind": "card", "text": "Hi", "mark": ""}
    shows = [{**card, "at": 5.0, "seconds": 3}, {**card, "at": 1.0, "seconds": 3}, {**card, "at": 1.5, "seconds": 8},
             {**card, "at": 11.0, "seconds": 2}]
    out = clip.shown(shows, [(0, 60), (180, 300)])  # 2 to 6 seconds is cut, and all after 10
    assert [(s["start"], s["end"]) for s in out] == [(1.0, 1.5), (1.5, 2.0), (2.0, 5.0)]


@pytest.mark.parametrize("bad", [
    {"kind": "card", "at": 1, "text": " "}, {"kind": "card", "at": 99, "text": "x"}, {"kind": "video", "at": 1, "text": "x"},
    {"kind": "card", "at": 1, "text": "x", "seconds": 60}, {"kind": "card", "at": True, "text": "x"}, "card",
    {"kind": "picture", "at": 1, "picture": "../source.video"}, {"kind": "card", "at": float("nan"), "text": "x"}])
def test_bad_cards_and_pictures_are_refused(bad):
    with pytest.raises(ValueError):
        clip.clean_choices({}, {"shows": [bad]}, HEARD)


def test_corrected_words_can_be_taken_back():
    once = clip.clean_choices({}, {"words": {"6": "trick.", "0": ""}}, HEARD)
    assert clip.transcript(HEARD, once).startswith("um, here is is my trick.")
    assert clip.clean_choices(once, {"words": {"6": None, "0": None}}, HEARD)["words"] == {}


def test_a_word_put_inside_the_silence_before_it_moves_to_its_sound():
    assert clip.settle([["so", 3.0], ["Then", 5.5]], [(3.8, 5.8)]) == ([["so", 3.0], ["Then", 5.8]], [(3.8, 5.8)])
    # Marked just after it ended: it belongs before the silence, not after it.
    assert clip.settle([["the", 3.4], ["end.", 3.9]], [(3.8, 5.8)])[0] == [["the", 3.4], ["end.", 3.6]]
    # A click inside the silence is not the start of a word.
    assert clip.settle([["yes", 4.9]], [(3.8, 5.0), (5.04, 5.3)])[0] == [["yes", 5.3]]


def test_soft_talking_is_not_silence():
    words, quiet = clip.settle([["loud.", 1.0], ["it's", 3.0], ["okay.", 3.3]], [(1.5, 6.0)])
    assert words == [["loud.", 1.0], ["it's", 3.0], ["okay.", 3.3]] and quiet == [(1.5, 2.7), (3.9, 6.0)]


def test_an_um_is_cut_from_where_it_starts():
    import numpy as np
    rate, clock = 16000, np.arange(16000 * 4) / 16000
    sound = np.random.default_rng(1).normal(0, 0.001, len(clock)).astype("float32")
    for a, b, tone in ((0.5, 1.0, 500), (1.0, 1.6, 900), (1.6, 2.2, 1500), (2.2, 2.8, 700)):  # we, um, went, home
        sound[int(a * rate):int(b * rate)] += 0.2 * np.sin(2 * np.pi * tone * clock[int(a * rate):int(b * rate)])

    def understand(part):  # hears a word for each tone that lasts
        size = rate // 20
        tones = [round(np.abs(np.fft.rfft(part[k:k + size])).argmax() * 20 / 100) * 100
                 for k in range(0, len(part) - size, size) if np.abs(part[k:k + size]).mean() > 0.05]
        return " ".join(w for f, w in ((500, "we"), (900, "um"), (1500, "went"), (700, "home")) if tones.count(f) > 1)

    heard = [["we", 0.5], ["um", 1.2], ["went", 1.45], ["home", 2.2]]  # marked late, and the next word early
    words = clip.sharpen(heard, [], sound, rate, understand)
    assert abs(words[1][1] - 1.0) < 0.05 and abs(words[2][1] - 1.6) < 0.05
    assert heard[1][1] == 1.2 and [w for w, _ in words] == ["we", "um", "went", "home"]


@pytest.fixture
def studio(fakes, monkeypatch):
    """Everything but ffmpeg, the speech model and the browser."""
    state = {"kind": "talking", "made": []}

    def render(base, film, sound, out_dir):
        out_dir.mkdir(exist_ok=True)
        (out_dir / "01.png").write_bytes(b"png")
        (out_dir / "reel.mp4").write_bytes(b"mp4")
        state["made"].append(film)

    def make_base(source, out):
        out.write_bytes(b"base")
        return {"seconds": 12.0, "sound": True, "hdr": False}

    def probe(path):
        if path.read_bytes() != b"a video":
            raise ValueError("that file is not a video the studio can read")

    monkeypatch.setattr(clip, "probe", probe)
    monkeypatch.setattr(clip, "make_base", make_base)
    monkeypatch.setattr(clip, "hear", lambda base, info: {"words": WORDS, "quiet": HEARD["quiet"]})
    monkeypatch.setattr(clip, "contact_sheet", lambda source, seconds: b"jpeg")
    monkeypatch.setattr(clip, "render", render)
    monkeypatch.setattr(llm, "video_kind", lambda picture, model: state["kind"])
    return state


def test_an_uploaded_video_from_plan_to_vault(client, studio, root):
    assert client.post("/api/clips", content=b"not one").status_code == 400
    view = client.post("/api/clips?title=My tip", content=b"a video").json()
    assert client.post("/api/clips?title=My tip", content=b"a video").json()["slug"] == "my-tip-clip-2"
    settle(client)
    url = f"/api/jobs/{view['slug']}"
    view = client.get(url).json()
    assert view["state"] == "planned" and view["video"] == "" and studio["made"] == []  # nothing is made unasked
    assert view["clip"]["suggested"] == "story" and "slowly" in view["clip"]["why"] and len(view["clip"]["cuts"]) == 3
    client.post(f"{url}/changes", json={"clip": {"style": "clean"}})
    settle(client)
    view = client.get(url).json()
    assert view["clip"]["suggested"] == "story" and len(view["clip"]["cuts"]) == 6
    assert (root / view["slug"] / jobs.SOURCE).read_bytes() == b"a video"
    assert not list(root.glob(".upload-*"))

    um = next(c["id"] for c in view["clip"]["cuts"] if c["kind"] == "filler")
    assert client.post(f"{url}/preview", json={"clip": {"keep": [um]}}).json()["film"]["seconds"] > view["clip"]["seconds"]
    assert client.post(f"{url}/changes", json={"template": "midnight"}).status_code == 400
    client.post(f"{url}/changes", json={"clip": {"keep": [um], "words": {"6": "trick."}}})
    settle(client)
    assert client.post(f"{url}/make").status_code == 200
    settle(client)
    assert client.get(url).json()["state"] == "ready"
    assert "um," in [w for c in studio["made"][0]["captions"] for w in c["words"]]

    item = client.post(f"{url}/approve").json()
    folder = vault.vault_dir({}) / item["id"]
    assert item["video"] == "reel.mp4"
    assert "trick." in (folder / "poem.txt").read_text("utf-8")
    assert not [f for f in folder.rglob("*") if f.name in (jobs.SOURCE, jobs.BASE)]  # the recording stays home


def test_a_picture_is_kept_with_the_job_and_shown(client, studio, root):
    slug = client.post("/api/clips?title=My tip", content=b"a video").json()["slug"]
    settle(client)
    url, png = f"/api/jobs/{slug}", b"\x89PNG\r\n\x1a\n made up"
    assert client.post(f"{url}/pictures", content=b"<svg onload=x>").status_code == 400
    name = client.post(f"{url}/pictures", content=png).json()["picture"]
    got = client.get(f"{url}/pictures/{name}")
    assert got.content == png and got.headers["content-type"] == "image/png"
    assert client.get(f"{url}/pictures/..%2Fjob.json").status_code == 404
    show = {"kind": "picture", "at": 2, "seconds": 3, "picture": name}
    film = client.post(f"{url}/preview", json={"clip": {"shows": [show]}}).json()["film"]
    assert film["shows"][0]["picture"] == name
    gone = {**show, "picture": "0" * 16 + ".png"}
    assert client.post(f"{url}/changes", json={"clip": {"shows": [gone]}}).status_code == 400
    assert client.post(f"{url}/changes", json={"clip": {"shows": [show]}}).status_code == 200
    settle(client)
    assert client.get(url).json()["clip"]["chosen"] == [show]


def test_without_an_answer_from_the_model_it_is_asked_again_until_the_author_edits(studio, root, tmp_path):
    video = tmp_path / "v"
    video.write_bytes(b"a video")
    studio["kind"] = None
    job = jobs.create_clip(root, video, "Walk", "m")
    jobs.run_job(job, cfg())
    studio["kind"] = "screen"
    assert "look" in jobs.run_job(job, cfg())["ran"]
    assert jobs.clip_heard(job)["style"] == "walkthrough"


@pytest.mark.skipif(not _has_ffmpeg(), reason="ffmpeg is not installed")
@pytest.mark.parametrize("size", ["320x240", "270x480"])
def test_a_real_edit_is_cut_to_the_frame_and_carries_no_metadata(tmp_path, monkeypatch, size):
    pytest.importorskip("numpy")
    source, base = tmp_path / "in.mov", tmp_path / "base.mp4"
    clip._ffmpeg("-f", "lavfi", "-i", f"testsrc=size={size}:rate=25:duration=4", "-f", "lavfi", "-i",
                 "sine=440:duration=4", "-metadata", "title=secret place", "-shortest", source)
    before = source.read_bytes()
    info = clip.make_base(source, base)
    heard = {"words": [["Hello", 0.5], ["there.", 0.9], ["Bye.", 3.0]], "quiet": [[1.3, 3.0]], "style": "punchy",
             "seconds": info["seconds"]}
    (tmp_path / "pictures").mkdir()
    clip._ffmpeg("-f", "lavfi", "-i", "color=red:size=200x400", "-frames:v", 1, tmp_path / "pictures" / "red.png")
    clip._ffmpeg("-f", "lavfi", "-i", "color=lime:size=320x240:duration=2:rate=25", tmp_path / "film.mp4")
    clip.make_insert(tmp_path / "film.mp4", tmp_path / "pictures" / "green.mp4")
    film = clip.plan(heard, {"shows": [
        {"kind": "picture", "at": 0.5, "seconds": 0.8, "picture": "red.png"},
        {"kind": "clip", "at": 0.9, "seconds": 0.5, "picture": "green.mp4"},
        {"kind": "card", "at": 3.0, "seconds": 1, "text": "Bye", "mark": ""}]})
    clip.render(base, film, True, tmp_path / "slides")
    video = tmp_path / "slides" / "reel.mp4"
    probe = reel.find_ffmpeg().replace("ffmpeg", "ffprobe")
    streams = json.loads(subprocess.run([probe, "-v", "error", "-show_streams", "-of", "json", str(video)],
                                        capture_output=True, check=True).stdout)["streams"]
    frames = sum(b - a for a, b in film["parts"])
    assert [(s["codec_type"], s.get("width"), s.get("height")) for s in streams] == [
        ("video", 1080, 1920), ("audio", None, None)]
    assert int(streams[0]["nb_frames"]) == frames < 90
    assert abs(float(streams[1]["duration"]) - frames / 30) < 0.05
    assert not any(tag in video.read_bytes() for tag in (b"secret", b"x264", b"Lavc", b"Lavf"))
    assert source.read_bytes() == before

    def corner(at):  # the average colour of the top left, where no caption is
        return tuple(clip._ffmpeg("-ss", at, "-i", video, "-frames:v", 1, "-vf", "crop=100:100:0:0,scale=1:1",
                                  "-f", "rawvideo", "-pix_fmt", "rgb24", "-"))
    picture, moving, card = film["shows"]
    red, green, paper = (corner(s["start"] + 0.2) for s in (picture, moving, card))
    assert green[1] > 200 and green[0] < 60
    assert red[0] > 200 and red[1] < 60 and max(paper) < 60  # punchy cards are dark
    (tmp_path / "pictures" / "red.png").write_bytes(b"broken")
    with pytest.raises(RuntimeError, match="could not be opened"):
        clip.render(base, film, True, tmp_path / "slides")
    assert video.is_file()


CDN = "https://cdn.pixabay.com/"
FOUND = {"totalHits": 30, "hits": [
    {"id": 7, "pageURL": "https://pixabay.com/photos/x-7/", "tags": "rain", "largeImageURL": "https://pixabay.com/get/7.png",
     "webformatURL": CDN + "7_640.png"},
    {"id": 8, "pageURL": "p", "tags": "", "largeImageURL": "https://elsewhere.test/8.png", "webformatURL": CDN + "8.png"}]}


@pytest.fixture
def pixabay(monkeypatch):
    asked = []

    def get(url, limit):
        asked.append(url)
        return json.dumps(FOUND).encode() if url.startswith("https://pixabay.com/api/") else b"\x89PNG\r\n\x1a\n free"
    monkeypatch.setattr(stock, "_get", get)
    monkeypatch.setattr(stock, "_answers", {})
    monkeypatch.setattr(stock, "_hits", {})
    return asked


def test_a_free_picture_is_searched_picked_and_its_page_saved(studio, root, pixabay):
    from fastapi.testclient import TestClient

    from ink.server import create_app
    token = "t" * 43
    app = create_app(cfg(pixabay_key="k3y"), token=token)
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as client:
        client.worker = app.state.worker
        slug = client.post("/api/clips?title=Rain", content=b"a video").json()["slug"]
        settle(client)
        url = f"/api/jobs/{slug}"
        assert client.post(f"{url}/stock", json={"kind": "picture", "id": 7}).status_code == 400  # nothing searched yet
        ask = {"kind": "picture", "words": "soft rain"}
        found = client.post("/api/stock/search", json=ask).json()
        assert [h["id"] for h in found["hits"]] == [7] and found["more"]  # only files Pixabay itself serves
        assert "k3y" not in json.dumps(found) and "safesearch=true" in pixabay[0]
        client.post("/api/stock/search", json=ask)
        assert len(pixabay) == 1  # the same search is not sent twice
        name = client.post(f"{url}/stock", json={"kind": "picture", "id": 7}).json()["picture"]
        show = {"kind": "picture", "at": 2, "seconds": 3, "picture": name}
        client.post(f"{url}/changes", json={"clip": {"shows": [show]}})
        settle(client)
        client.post(f"{url}/make")
        settle(client)
        item = client.post(f"{url}/approve").json()
        assert item["sources"] == ["https://pixabay.com/photos/x-7/"]


def test_a_refused_key_is_not_saved_or_shown(pixabay, monkeypatch, tmp_path, capsys):
    import io
    import urllib.error
    monkeypatch.setattr(jobs, "ROOT", tmp_path)
    monkeypatch.setattr("getpass.getpass", lambda prompt: "s3cret")
    (tmp_path / "config.json").write_text('{"signature": "x"}')
    works = stock._get

    def refuse(url, limit):
        raise urllib.error.HTTPError(url, 400, "no", {}, io.BytesIO())
    monkeypatch.setattr(stock, "_get", refuse)
    assert cli.main(["pixabay"]) == 1
    assert "s3cret" not in "".join(capsys.readouterr()) and "s3cret" not in (tmp_path / "config.json").read_text()
    monkeypatch.setattr(stock, "_get", works)
    assert cli.main(["pixabay"]) == 0
    assert json.loads((tmp_path / "config.json").read_text()) == {"signature": "x", "pixabay_key": "s3cret"}


@pytest.mark.skipif(not _has_ffmpeg(), reason="ffmpeg is not installed")
def test_a_long_talk_with_hundreds_of_cuts_can_be_made(tmp_path):
    base = tmp_path / "base.mp4"
    clip._ffmpeg("-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=30:duration=40", "-c:v", "libx264", "-preset",
                 "ultrafast", "-g", 30, base)
    parts = [(i * 4, i * 4 + 1) for i in range(300)]
    film = {"style": "punchy", "zoom": True, "parts": parts, "captions": [], "shows": [], "seconds": 10.0, "place": "low"}
    clip.render(base, film, False, tmp_path / "slides")
    seen = clip._ffmpeg("-i", tmp_path / "slides" / "reel.mp4", "-vf", "scale=1:1,format=gray", "-f", "rawvideo", "-")
    assert len(seen) == 300


def test_only_real_videos_are_opened(tmp_path):
    playlist = tmp_path / "video"
    playlist.write_text("ffconcat version 1.0\nfile C:/secret.mp4\n")
    with pytest.raises(ValueError, match="not a video"):
        clip.probe(playlist)


@pytest.mark.skipif(not _has_ffmpeg(), reason="ffmpeg is not installed")
def test_a_part_from_the_middle_starts_on_its_own_first_frame(tmp_path):
    pytest.importorskip("numpy")
    base = tmp_path / "base.mp4"  # frame n is as bright as n, so the picture says which frame it is
    clip._ffmpeg("-f", "lavfi", "-i", "color=black:size=1080x1920:rate=30:duration=6", "-vf",
                 "geq=lum='16+N':cb=128:cr=128", "-c:v", "libx264", "-preset", "ultrafast", "-crf", 5, "-g", 30, *clip.CLEAN, base)
    film = clip.plan({"words": [], "quiet": [], "style": "clean", "seconds": 6.0}, {"part": [2.5, 4.5]})
    assert film["parts"] == [(75, 135)]
    clip.render(base, film, False, tmp_path / "slides")
    light = clip._ffmpeg("-i", tmp_path / "slides" / "reel.mp4", "-vf", "scale=1:1,format=gray", "-f", "rawvideo", "-")
    assert len(light) == 60
    seen = clip._ffmpeg("-i", base, "-vf", "scale=1:1,format=gray", "-f", "rawvideo", "-")
    assert abs(light[0] - seen[75]) <= 1 and abs(light[-1] - seen[134]) <= 1 and seen[134] - seen[75] > 50
