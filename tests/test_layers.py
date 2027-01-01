import subprocess

import pytest

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_projects import _clip, _clips, _import, _media, _new, _save, files  # noqa: F401
from test_sequence import _close, _frames, _heard, _render, _video
from test_server import client  # noqa: F401

from ink import projects
from ink.reel import find_ffmpeg


def _picture(video, at):
    """pixel(x, y) of the frame at this time of a 540x540 video: one ffmpeg run for all the points."""
    raw = subprocess.run([find_ffmpeg(), "-v", "error", "-ss", str(at), "-i", str(video), "-frames:v", "1",
                          "-vf", "scale=in_color_matrix=bt709,format=rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return lambda x, y: tuple(raw[(y * 540 + x) * 3:][:3])


def _doc(clips, *layers):
    """clips are (asset id, in, out); layers are (asset the moment is in, at, length)."""
    return {"tracks": [
        {"kind": "sequence", "clips": [{"asset_id": a, "in_ms": i, "out_ms": o} for a, i, o in clips]},
        {"kind": "layers", "clips": [{"id": n, "over": {"asset_id": a, "at_ms": at}, "in_ms": 100, "out_ms": 100 + length}
                                     for n, (a, at, length) in enumerate(layers)]}]}


def _shown(doc):
    return [(c["id"], start, end) for c, start, end in projects.placed(doc)]


@pytest.mark.parametrize("clips, layer, want", [
    ([("a", 0, 10_000)], ("a", 2000, 1000), (2000, 3000)),
    ([("a", 0, 2500), ("a", 2500, 10_000)], ("a", 2000, 1000), (2000, 3000)),  # a split changes nothing
    ([("a", 0, 2000), ("a", 2500, 9000)], ("a", 2200, 1000), (2000, 3000)),  # the anchor is in a removed pause
    ([("a", 0, 2000), ("a", 4000, 9000)], ("a", 2200, 1000), None),  # all of the moment was cut
    ([("a", 0, 2000)], ("a", 2000, 1000), None),  # out_ms is not in the clip
    ([("a", 3000, 9000)], ("a", 2000, 1000), None),  # nor is the end of the moment
    ([("a", 3000, 9000)], ("a", 2000, 1500), (0, 1500)),  # trimmed past the anchor: from the start of the clip
    ([("b", 0, 1000), ("a", 1500, 9000)], ("a", 2000, 1000), (1500, 2500)),
    ([("a", 5000, 9000), ("a", 0, 5000)], ("a", 1000, 1000), (5000, 6000)),  # moved clips take their layers
    ([("a", 0, 3000), ("b", 0, 500)], ("a", 2000, 4000), (2000, 3500)),  # cut at the end of the video
    ([(None, 0, 3000)], ("a", 0, 1000), None),
    ([], ("a", 0, 1000), None),
])
def test_where_a_layer_shows(clips, layer, want):
    assert _shown(_doc(clips, layer)) == ([(0, *want)] if want else [])


def test_layers_keep_their_order_and_a_project_may_have_none():
    assert _shown(_doc([("a", 0, 9000)], ("a", 3000, 1000), ("a", 90_000, 1000), ("a", 1000, 5000))) == [
        (0, 3000, 4000), (2, 1000, 6000)]
    assert projects.placed({"tracks": [{"kind": "sequence", "clips": []}]}) == []


def _layer(asset, over, at=0, start=0, end=1000, **more):
    return {"asset_id": asset["id"], "over": {"asset_id": over["id"], "at_ms": at}, "in_ms": start, "out_ms": end, **more}


def _tracks(project, clips, *layers):
    return [*_clips(project, *clips), {"kind": "layers", "clips": list(layers)}]


@pytest.fixture
def made(client, files):
    project = _new(client)
    video, sound, image = (_import(client, project, files[k]).json() for k in ("video", "audio", "image"))
    return project, video, sound, image


def test_layers_are_saved_checked_and_kept(client, made):
    project, video, sound, image = made
    saved = _save(client, project, tracks=_tracks(
        project, [_clip(video, 0, 2000)], _layer(image, video, 500, end=60_000), _layer(video, sound, 2000, 100, 600,
                                                                                       place="Corner"))).json()
    assert [c["place"] for c in saved["tracks"][1]["clips"]] == ["Full", "Corner"]
    assert "props" not in client.get(f"/api/projects/{project['id']}").json()["tracks"][1]["clips"][0]
    good = _layer(video, video)
    for bad in ({**good, "asset_id": sound["id"]}, {**good, "asset_id": []}, {**good, "out_ms": 499},
                {**good, "out_ms": 2001}, _layer(image, video, end=60_001), _layer(image, video, start=1),
                _layer(video, image), _layer(video, video, 2001), _layer(video, video, -1),
                _layer(video, video, place="Left"), _layer(video, video, place=[]), {**good, "over": None},
                {**good, "props": {}}, {**good, "id": saved["tracks"][0]["clips"][0]["id"]}):
        r = _save(client, saved, tracks=_tracks(saved, saved["tracks"][0]["clips"], bad))
        assert r.status_code == 400, bad
    assert _save(client, saved, tracks=[saved["tracks"][1], saved["tracks"][0]]).status_code == 400
    assert _save(client, saved, tracks=_tracks(saved, [], *[good] * 101)).status_code == 400

    # a proposal and a restore leave the layers as they are
    shot = saved["tracks"][0]["clips"][0]["id"]
    proposal = client.post(f"/api/projects/{project['id']}/proposals",
                        json={"base_revision": 2, "ops": [{"op": "split", "clip": shot, "at_ms": 1000}]}).json()
    after = client.post(f"/api/projects/{project['id']}/proposals/{proposal['id']}/apply").json()["project"]
    assert after["tracks"][1] == saved["tracks"][1] and len(after["tracks"][0]["clips"]) == 2
    bare = _save(client, after, tracks=after["tracks"][:1]).json()
    assert len(bare["tracks"]) == 1
    back = client.post(f"/api/projects/{project['id']}/revisions/2/restore", json={"base_revision": 4}).json()
    assert back["tracks"] == saved["tracks"]


def test_extract_takes_the_layers_of_the_stretch(client, made):
    project, video, sound, image = made
    _save(client, project, tracks=_tracks(project, [_clip(video, 0, 2000)], _layer(image, video, 500),
                                          _layer(video, video, 1500), _layer(image, sound, 600)))
    out = client.post(f"/api/projects/{project['id']}/tools/extract", json={
        "asset_id": video["id"], "in_ms": 0, "out_ms": 1000, "ratio": "9:16", "name": "Made-up moment"}).json()
    assert [c["over"]["at_ms"] for c in out["tracks"][1]["clips"]] == [500]
    assert {a["id"]: a["status"] for a in out["assets"]} == {video["id"]: "ok", image["id"]: "ok"}


def test_only_a_layer_that_shows_needs_its_media(client, root, made):
    project, video, _, image = made
    hidden = _save(client, project, tracks=_tracks(project, [_clip(video, 0, 1000)], _layer(image, video, 1500))).json()
    next((root / ".projects" / project["id"] / "media").glob(f"{image['id']}.*")).unlink()
    url = f"/api/projects/{project['id']}/renders"
    assert _render(client, hidden, "preview")["state"] == "done"
    shown = _save(client, hidden, tracks=_tracks(hidden, hidden["tracks"][0]["clips"], _layer(image, video, 500))).json()
    r = client.post(url, json={"revision": shown["revision"], "kind": "preview"})
    assert r.status_code == 409 and image["name"] in r.json()["detail"]


def _flat(folder, name, colour, size="320x180", seconds=3, *more):
    return _media(folder, name, "-f", "lavfi", "-i", f"color=c={colour}:size={size}:rate=30:duration={seconds}", *more,
                  "-vf", "scale=out_color_matrix=bt709,format=yuv420p", "-colorspace", "bt709")


@pytest.mark.parametrize("place", ["Full", "Top", "Corner"])
def test_a_layer_is_drawn_in_its_box_across_a_cut(client, tmp_path, place, monkeypatch):
    monkeypatch.setattr(projects, "EASE", 0)  # the frames where it is there as a whole
    base = _media(tmp_path, "base.mp4", "-f", "lavfi", "-i", "color=c=0x208040:size=320x320:rate=30:duration=3",
                  "-f", "lavfi", "-i", "sine=duration=3", "-shortest",
                  "-vf", "scale=out_color_matrix=bt709,format=yuv420p", "-colorspace", "bt709")
    # red for its first 0.7 s, then blue: its own time must carry on over the cut at 1 s
    over = _media(tmp_path, "over.mp4", "-f", "lavfi", "-i", "color=c=red:size=320x180:rate=30:duration=0.7",
                  "-f", "lavfi", "-i", "color=c=blue:size=320x180:rate=30:duration=2.3",
                  "-filter_complex", "[0][1]concat,scale=out_color_matrix=bt709,format=yuv420p", "-colorspace", "bt709")
    project = _new(client, ratio="1:1")
    under, top = _import(client, project, base).json(), _import(client, project, over).json()
    clips = [_clip(under, 0, 1000), _clip(under, 1500, 2500)]
    plain = _save(client, project, tracks=_clips(project, *clips)).json()
    before = _video(client, _render(client, plain, "preview"), tmp_path)
    sound, length = _heard(before), _frames(before)
    # starts at 0.5 s of the video, ends at 1.5 s: red to 1.2 s, then blue
    saved = _save(client, plain, tracks=_tracks(plain, plain["tracks"][0]["clips"],
                                                _layer(top, under, 500, place=place))).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    out = _video(client, view, tmp_path)

    x, y, w, h = (round(n * 540) for n in projects.PLACES[place])
    inside = [(x + 4, y + 4), (x + w - 5, y + h - 5)]
    outside = [(px, py) for px, py in ((x - 8, y + 4), (x + w + 7, y + 4), (x + 4, y - 8), (x + 4, y + h + 7))
               if 0 <= px < 540 and 0 <= py < 540]
    green, red, blue = (0x20, 0x80, 0x40), (255, 0, 0), (0, 0, 255)
    for frame, colour in ((14, green), (15, red), (29, red), (30, red), (35, red), (36, blue), (44, blue), (45, green)):
        pixel = _picture(out, (frame - 0.5) / 30)  # ffmpeg seeks to the first frame at or after this
        for point in inside:
            _close(pixel(*point), colour, by=12)
        for point in outside:
            _close(pixel(*point), green, by=12)
    assert _frames(out) == length == 60 and _heard(out) == sound


def test_a_picture_and_a_short_video_hold_until_the_layer_ends(client, tmp_path):
    base = _flat(tmp_path, "base.mp4", "0x208040", "320x320", 4)
    # one second of picture in three seconds of file
    short = _media(tmp_path, "short.mp4", "-f", "lavfi", "-i", "color=c=red:size=64x64:rate=30:duration=1",
                   "-f", "lavfi", "-i", "sine=duration=3", "-vf", "scale=out_color_matrix=bt709,format=yuv420p",
                   "-colorspace", "bt709")
    picture = _media(tmp_path, "blue.png", "-f", "lavfi", "-i", "color=c=blue:size=40x90", "-frames:v", "1")
    project = _new(client, ratio="1:1")
    under, red, blue = (_import(client, project, p).json() for p in (base, short, picture))
    saved = _save(client, project, tracks=_tracks(
        project, [_clip(under, 0, 2500), _clip(under, 2500, 4000)],
        _layer(red, under, 0, end=3000), _layer(blue, under, 2000, end=1000, place="Corner"))).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    out = _video(client, view, tmp_path)
    assert _frames(out) == 120
    for at in (0.5, 2.0, 2.7):  # the last is in the second clip, well past the end of the picture
        _close(_picture(out, at)(100, 400), (255, 0, 0), by=12)
    _close(_picture(out, 3.2)(100, 400), (0x20, 0x80, 0x40), by=12)
    for at in (2.2, 2.8):  # the picture, on top, on both sides of the cut
        _close(_picture(out, at)(400, 100), (0, 0, 255), by=12)
