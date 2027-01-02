"""Following the speaker in a project's video. The faces are made up."""

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_projects import _clip, _clips, _import, _new, _save, files  # noqa: F401
from test_sequence import _pixel, _render, _video, _wait
from test_server import client  # noqa: F401

from ink import frame, framing, recording

LOOKS = [[i * 0.5, 0.2 if i < 6 else 0.8, False] for i in range(12)]


def _x(moves, t):
    """The contract's x(t)."""
    x = moves[0][1]
    for (_, before), (at, after) in zip(moves, moves[1:]):
        if abs(after - before) < frame.JUMP:
            s = min(1, max(0, (t - at) / frame.EASE))
            x += (after - before) * s * s * (3 - 2 * s)
        elif t >= at:
            x += after - before
    return x


def test_the_crop_of_a_stretch_that_starts_in_a_move_follows_the_same_path():
    moves, start = [(0.0, 0.3), (2.0, 0.5), (4.0, 0.9), (6.0, 0.7)], 2.3
    expression = frame.crop(frame.from_here(moves, start, 7.0))
    for t in (0, 0.1, 0.3, 0.4, 1.0, 1.69, 1.71, 3.9, 4.3):
        got = eval(expression, {"t": t, "iw": 1000, "ow": 0, "max": max, "min": min,
                                "gte": lambda a, b: a >= b, "clip": lambda v, a, b: min(b, max(a, v))})
        assert abs(got - 1000 * _x(moves, start + t)) < 0.2, t


def _setup(client, files, monkeypatch, looks=LOOKS):
    monkeypatch.setattr(frame, "installed", lambda: True)
    monkeypatch.setattr(frame, "track", lambda path, seconds, size, tell, laid_out: (
        tell(0.5), {"size": list(size), "looks": looks})[1])
    project = _new(client, ratio="9:16")
    video = _import(client, project, files["video"]).json()
    saved = _save(client, project, tracks=_clips(project, _clip(video, 700, 1700, fit="follow"))).json()
    return saved, f"/api/projects/{project['id']}/assets/{video['id']}/framing"


def test_the_speaker_is_looked_for_and_the_moves_depend_on_the_ratio(client, files, monkeypatch):
    _, url = _setup(client, files, monkeypatch)
    assert client.get(url).json() == {"state": "none", "share": None, "error": None, "found": False,
                                      "ease_ms": 700, "jump": 0.35, "moves": []}
    client.post(url)
    _wait(client)
    tall = client.get(url).json()
    assert tall["state"] == "ready" and tall["found"] and len(tall["moves"]) == 2
    assert client.get(url, params={"ratio": "16:9"}).json()["moves"] == [[0, 0.5]]
    assert client.get(url, params={"ratio": "2:1"}).status_code == 400


def test_without_onnxruntime_it_says_so(client, files, monkeypatch):
    _, url = _setup(client, files, monkeypatch)
    monkeypatch.setattr(frame, "installed", lambda: False)
    said = client.post(url).json()
    assert said["state"] == "error" and said["error"]


def test_a_render_follows_the_speaker_it_has_to_find_first(client, files, monkeypatch, tmp_path):
    saved, url = _setup(client, files, monkeypatch)
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    followed = _video(client, view, tmp_path)
    assert client.get(url).json()["state"] == "ready"
    middle = _save(client, saved, tracks=_clips(saved, _clip(saved["assets"][0], 700, 1700, fit="cover"))).json()
    centred = _video(client, _render(client, middle, "preview"), tmp_path)
    assert any(_pixel(followed, 0.9, x, 480) != _pixel(centred, 0.9, x, 480) for x in range(20, 540, 40))


def test_a_render_draws_the_middle_when_nobody_can_be_found(client, files, monkeypatch):
    saved, _ = _setup(client, files, monkeypatch)

    def fail(*args, **kw):
        raise ImportError("no onnxruntime")

    monkeypatch.setattr(frame, "track", fail)
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]


def test_highlight_captions_and_a_four_by_five_preview_are_drawn(client, files, monkeypatch):
    monkeypatch.setattr(recording, "hear", lambda path, info, tell=None: {
        "words": [["pelican", 0.2], ["harbor", 0.6]], "quiet": []})
    project = _new(client, ratio="4:5")
    sound = _import(client, project, files["audio"]).json()
    saved = _save(client, project, tracks=_clips(project, _clip(
        sound, 0, 1000, captions="On", caption_style="Highlight", caption_place="High"))).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]


def test_a_video_no_wider_than_the_canvas_is_not_searched(client, files, monkeypatch):
    _, url = _setup(client, files, monkeypatch)
    monkeypatch.setattr(frame, "track", lambda *a, **k: 1 / 0)
    found = client.post(url, params={"ratio": "16:9"}).json()  # the test video is 16:9
    assert found["state"] == "ready" and found["found"] and found["moves"] == [[0, 0.5]]


def test_only_the_stretches_used_of_a_long_recording_are_looked_through(client, root, files, monkeypatch):
    from ink import projects
    asked = []

    def part(path, start, end, size, tell):
        asked.append([start, end])
        tell(1)
        return [[start + 0.5 * i, 0.2 if start + 0.5 * i < 1000 else 0.8, False] for i in range(int(end - start) * 2)]
    monkeypatch.setattr(framing, "_track", part)
    saved, url = _setup(client, files, monkeypatch)
    asset = {**projects._assets(projects._folder(root, saved["id"]))[0], "duration_ms": 3_600_000}

    def doc(*spans):
        return {"tracks": [{"kind": "sequence", "clips": [{"asset_id": asset["id"], "in_ms": a, "out_ms": b} for a, b in spans]}]}
    found = framing.find(root, {}, saved["id"], asset, doc=doc((990_000, 1_050_000), (1_060_000, 1_090_000)))
    assert asked == [[970, 1110]]
    moves = framing.camera(found, (9, 16))
    assert moves[0][0] == 0 and moves[0][1] < moves[-1][1] and 998 < moves[-1][0] < 1001
    framing.find(root, {}, saved["id"], asset, doc=doc((980_000, 1_105_000)))
    assert len(asked) == 1  # still inside what was seen
    found = framing.find(root, {}, saved["id"], asset, doc=doc((2_000_000, 2_060_000)))
    assert asked[1:] == [[1980, 2080]] and found["seen"] == [[970, 1110], [1980, 2080]]
    monkeypatch.setattr(projects, "_latest", lambda folder: doc((3_000_000, 3_050_000)))
    assert framing.view(root, saved["id"], asset, {}, "9:16")["state"] == "none"
