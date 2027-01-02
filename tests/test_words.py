"""Strip, words and their corrections, captions, pause cutting and cancelling. Made-up words and media only."""

import threading

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_projects import _clip, _clips, _import, _new, _save, files  # noqa: F401
from test_sequence import _wait
from test_server import client  # noqa: F401

from ink import llm, moments, projects, proposals, recording, sequence, words

HEARD = {"words": [["pelican", 0.2], ["um", 0.5], ["harbor", 1.6]], "quiet": [[0.8, 1.6]]}


def _setup(client, files, monkeypatch, **props):
    monkeypatch.setattr(recording, "hear", lambda path, info, tell=None: HEARD)
    project = _new(client)
    video = _import(client, project, files["video"]).json()
    saved = _save(client, project, tracks=_clips(project, _clip(video, 0, 2000, **props))).json()
    return saved, video, f"/api/projects/{project['id']}"


def test_a_strip_is_a_row_of_equal_tiles(client, files, monkeypatch, tmp_path):
    _, video, url = _setup(client, files, monkeypatch)
    r = client.get(f"{url}/assets/{video['id']}/strip", params={"every_ms": 250, "part": 0})
    assert r.status_code == 200 and "max-age" in r.headers["cache-control"]
    (tmp_path / "strip.jpg").write_bytes(r.content)
    about = projects.inspect(tmp_path / "strip.jpg")
    assert about["height"] == 96 and about["width"] % projects.STRIP == 0 and about["width"] > 96 * projects.STRIP
    sound = _import(client, {"id": url.split("/")[-1]}, files["audio"]).json()
    assert client.get(f"{url}/assets/{sound['id']}/strip", params={"every_ms": 250, "part": 0}).status_code == 404
    at = f"{url}/assets/{video['id']}/strip"
    assert client.get(at, params={"every_ms": 300, "part": 0}).status_code == 400
    assert [client.get(at, params={"every_ms": 250, "part": p}).status_code for p in (-1, 50)] == [404, 404]


def test_words_are_heard_corrected_and_captioned(client, files, monkeypatch):
    project, video, url = _setup(client, files, monkeypatch, captions="On")
    at = f"{url}/assets/{video['id']}"
    assert client.get(f"{at}/words").json() == {"state": "none", "share": None, "error": None, "words": []}
    assert client.put(f"{at}/words", json={"i": 0, "text": "gull"}).status_code == 400
    client.post(f"{at}/words")
    _wait(client)
    assert client.get(f"{at}/words").json()["state"] == "ready"
    first = client.post(f"{url}/renders", json={"revision": 2, "kind": "preview"}).json()
    _wait(client)
    for bad in ({"i": 3, "text": "a"}, {"i": -1, "text": "a"}, {"i": 0}, {"i": 0, "text": "two\nlines"},
                {"i": 0, "text": "x" * 81}):
        assert client.put(f"{at}/words", json=bad).status_code == 400, bad
    client.put(f"{at}/words", json={"i": 1, "text": ""})
    shown = client.put(f"{at}/words", json={"i": 0, "text": "gull"}).json()["words"]
    assert shown[0] == {"i": 0, "text": "gull", "heard": "pelican", "start_ms": 200}
    lines = client.post(f"{at}/captions", json={"in_ms": 0, "out_ms": 2000}).json()["lines"]
    assert " ".join(line["text"] for line in lines) == "gull harbor"
    assert client.post(f"{at}/captions", json={"in_ms": 5, "out_ms": 5}).status_code == 400
    again = client.post(f"{url}/renders", json={"revision": 2, "kind": "preview"}).json()
    _wait(client)
    assert again["id"] != first["id"]  # the corrected words make another video
    assert client.put(f"{at}/words", json={"i": 0, "text": None}).json()["words"][0]["text"] == "pelican"


def test_pauses_and_ums_are_proposed_as_cuts(client, files, monkeypatch):
    project, video, url = _setup(client, files, monkeypatch, text="A made-up line.")
    made = client.post(f"{url}/tools/pauses", json={"base_revision": 2}).json()
    assert made["who"] == "studio"
    _wait(client)
    made = client.get(f"{url}/proposals/{made['id']}").json()
    assert made["state"] == "ready", made["error"]
    assert all("text" not in op and "props" not in op for op in made["ops"])
    clips = made["result"]["tracks"][0]["clips"]
    assert len(clips) > 1 and sum(c["out_ms"] - c["in_ms"] for c in clips) < 2000
    assert client.post(f"{url}/proposals/{made['id']}/apply").status_code == 200


def test_nothing_to_cut_says_so(client, files, monkeypatch):
    project, _, url = _setup(client, files, monkeypatch)
    monkeypatch.setattr(recording, "hear", lambda path, info, tell=None: {"words": [], "quiet": []})
    made = client.post(f"{url}/tools/pauses", json={"base_revision": 2}).json()
    _wait(client)
    after = client.get(f"{url}/proposals/{made['id']}").json()
    assert after["state"] == "failed" and after["error"].startswith("Nothing was changed: ")


def test_too_many_cuts_for_one_timeline_are_refused():
    clips = [{"id": "c_one000000", "asset_id": "a", "in_ms": 0, "out_ms": 600_000}]
    cuts = [{"start": i + 0.4, "end": i + 0.8} for i in range(600)]
    try:
        proposals._pause_ops(clips, {"a": ({"words": [["x", 100]]}, cuts)})
    except ValueError as e:
        assert "500 clips" in str(e)
    else:
        raise AssertionError("not refused")


def test_a_render_is_cancelled_waiting_or_running(client, root, files, monkeypatch):
    _, _, url = _setup(client, files, monkeypatch)
    running, gate = threading.Event(), threading.Event()

    def slow(tmp, doc, sources, record, tell, *more):
        running.set()
        gate.wait(30)
        tell(0.5)
        raise AssertionError("went on after it was cancelled")

    monkeypatch.setattr(sequence, "_draw", slow)
    one = client.post(f"{url}/renders", json={"revision": 2, "kind": "preview"}).json()
    assert running.wait(30)
    two = client.post(f"{url}/renders", json={"revision": 2, "kind": "export"}).json()
    assert two["state"] == "queued"
    for r in (two, one):
        assert client.delete(f"{url}/renders/{r['id']}").status_code == 204
    gate.set()
    _wait(client)
    assert client.get(f"{url}/renders").json() == [] and list((root / ".projects").glob("*/renders/*")) == []
    assert client.delete(f"{url}/renders/{one['id']}").status_code == 404
    monkeypatch.undo()
    done = client.post(f"{url}/renders", json={"revision": 2, "kind": "preview"}).json()  # the worker lives
    _wait(client)
    assert client.get(f"{url}/renders/{done['id']}").json()["state"] == "done"
    assert client.delete(f"{url}/renders/{done['id']}").status_code == 204


def test_a_cancel_kills_ffmpeg(tmp_path):
    def stop(share):
        raise sequence.Cancelled()

    out = tmp_path / "long.mp4"
    try:
        recording._run(["-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30:duration=600", out], 600, stop)
    except sequence.Cancelled:
        pass
    out.unlink()  # on Windows this fails while ffmpeg still holds it


def test_moments_are_found_with_no_model_and_extracted(client, root, files, monkeypatch):
    project, video, url = _setup(client, files, monkeypatch)
    at = f"{url}/assets/{video['id']}"
    empty = {"state": "none", "share": None, "error": None, "moments": []}
    assert client.get(f"{at}/moments").json() == empty
    client.post(f"{at}/moments")  # two seconds: nothing to pick
    _wait(client)
    assert client.get(f"{at}/moments").json() == {**empty, "state": "ready"}
    client.put(f"{at}/words", json={"i": 0, "text": "gull"})
    monkeypatch.setattr(moments, "find", lambda words, seconds, model="", **kw: (
        [{"start": 0.1, "end": 9.0, "why": ""}], False))
    client.post(f"{at}/moments")
    _wait(client)
    assert client.get(f"{at}/moments").json()["moments"] == [
        {"start_ms": 100, "end_ms": video["duration_ms"], "why": "", "text": "gull um harbor"}]

    body = {"asset_id": video["id"], "in_ms": 100, "out_ms": 1900, "ratio": "9:16", "name": "Made-up part"}
    for bad in ({"asset_id": "a_none"}, {"in_ms": 1900}, {"out_ms": 9_000_000}, {"ratio": "2:1"}, {"text": "x"}):
        assert client.post(f"{url}/tools/extract", json={**body, **bad}).status_code == 400, bad
    before = client.get(url).json()
    made = client.post(f"{url}/tools/extract", json=body).json()
    clip = made["tracks"][0]["clips"][0]
    assert (clip["in_ms"], clip["out_ms"], clip["props"]["captions"], clip["props"]["fit"]) == (100, 1900, "On", "follow")
    assert made["id"] != project["id"] and made["ratio"] == "9:16" and made["assets"][0]["status"] == "ok"
    assert client.get(url).json() == before
    new = f"/api/projects/{made['id']}/assets/{video['id']}"
    assert client.get(f"{new}/words").json()["words"][0]["text"] == "gull"
    assert client.get(f"{new}/moments").json()["state"] == "ready"
    assert client.get(f"{new}/media").content == files["video"].read_bytes()

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(projects.shutil, "copyfile", fail)
    there = sorted((root / ".projects").iterdir())
    assert client.post(f"{url}/tools/extract", json=body).status_code == 500
    assert sorted((root / ".projects").iterdir()) == there


def test_a_long_one_is_searched_by_pauses_when_no_model_answers(client, files, monkeypatch):
    _, video, url = _setup(client, files, monkeypatch)
    said = [[f"word{i}{'.' if i % 8 == 7 else ''}", i * 0.5 + i // 8] for i in range(480)]  # 5 made-up minutes
    monkeypatch.setattr(recording, "hear", lambda path, info, tell=None: {
        "words": said, "quiet": []})
    monkeypatch.setattr(llm, "video_moments", lambda *a, **kw: None)
    real = projects._assets
    monkeypatch.setattr(projects, "_assets", lambda folder: [{**a, "duration_ms": 300_000} for a in real(folder)])
    at = f"{url}/assets/{video['id']}/moments"
    client.post(at)
    _wait(client)
    found = client.get(at).json()
    assert found["state"] == "ready" and found["moments"], found
    assert all(0 <= m["start_ms"] < m["end_ms"] <= 300_000 and m["why"] == "" and m["text"] for m in found["moments"])


def test_punchy_and_highlight_have_shorter_lines_with_word_times():
    said = [[f"word{i}{'.' if i == 11 else ''}", i * 200] for i in range(14)]
    sizes = {style: [len(line["words"]) for line in words.lines(said, 0, 4000, style)]
             for style in ("Clean", "Punchy", "Highlight")}
    assert sizes == {"Clean": [6, 6, 2], "Punchy": [3, 3, 3, 3, 2], "Highlight": [4, 4, 4, 2]}
    second = words.lines(said, 1000, 3000, "Punchy")[1]
    assert second["words"][0] == {"text": "word7", "start_ms": second["start_ms"], "at_ms": 1400} and second["start_ms"] == 400


def test_the_caption_style_is_checked(client, files, monkeypatch):
    _, video, url = _setup(client, files, monkeypatch)
    at = f"{url}/assets/{video['id']}/captions"
    assert client.post(at, json={"in_ms": 0, "out_ms": 2000, "style": "Loud"}).status_code == 400


def test_a_caption_never_only_flashes():
    said = [["No.", 0], ["So", 1000], ["here.", 1080], ["We", 1200], ["go", 1700], ["out", 2300], ["now.", 2600]]
    for style in ("Punchy", "Highlight"):
        made = words.lines(said, 0, 4000, style)
        starts = [line["start_ms"] for line in made]
        assert all(b - a >= 400 for a, b in zip(starts, starts[1:]))
        assert " ".join(line["text"] for line in made) == "No. So here. We go out now."


def test_a_cut_leaves_only_a_short_breath():
    quiet = [[1.0, 1.4], [1.7, 2.1], [5.0, 6.0]]
    um = {"kind": "filler", "start": 1.42, "end": 1.9}
    pause = {"kind": "pause", "start": 5.225, "end": 5.775}
    end = {"kind": "end", "start": 5.5, "end": 6.0}
    made = proposals._tight([um, pause, end], quiet)
    assert [(round(c["start"], 2), round(c["end"], 2)) for c in made] == [(1.1, 2.0), (5.1, 5.9), (5.5, 6.0)]


def test_a_caption_breaks_where_the_sentence_does():
    said = [[w, i * 300] for i, w in enumerate("He did not know that was a bad thing, but we know it is a bad thing.".split())]
    assert [line["text"] for line in words.lines(said, 0, 6000)][-2:] == ["that was a bad thing,", "but we know it is a bad thing."]
    assert words.lines([["Hello", 120], ["there.", 500]], 0, 3000)[0]["start_ms"] == 0  # no blink after a cut


def test_a_split_does_not_end_a_caption_but_a_cut_does():
    def part(a, b, **props):
        return {"asset_id": "a_1", "in_ms": a, "out_ms": b, "props": {"captions": "On", **props}}

    clips = [part(0, 1000), part(1000, 1060, scale=115), part(1060, 2000), part(2400, 3000), part(3000, 4000, caption_place="High")]
    assert [words.run(clips, n) for n in range(5)] == [(0, 2000)] * 3 + [(2400, 3000), (3000, 4000)]


def test_quick_speech_never_joins_every_word_of_the_word_style():
    said = [(f"word{i}", i * 330) for i in range(20)] + [(f"fast{i}", 6600 + i * 120) for i in range(20)]
    shown = words.lines(said, 0, 9500, "Word")
    assert [len(line["words"]) for line in shown[:19]] == [1] * 19 and max(len(line["words"]) for line in shown) == 2
