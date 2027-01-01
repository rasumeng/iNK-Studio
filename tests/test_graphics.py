import subprocess
from pathlib import Path

import pytest

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_layers import _doc, _flat, _layer, _picture, _tracks  # noqa: F401
from test_projects import _clip, _clips, _import, _media, _new, _save, files  # noqa: F401
from test_sequence import _close, _render, _video
from test_server import client  # noqa: F401

from ink import projects, sequence
from ink.reel import find_ffmpeg

GREEN = (0x20, 0x80, 0x40)


def _rgb(jpeg):
    """(width, height) and pixel(x, y) of a JPEG."""
    def run(tool, *args):
        return subprocess.run([tool, "-v", "error", *args], input=jpeg, capture_output=True, check=True).stdout

    tool = Path(find_ffmpeg())
    probe = tool.with_name(tool.name.replace("ffmpeg", "ffprobe"))
    width, height = map(int, run(probe, "-show_entries", "stream=width,height", "-of", "csv=p=0", "-").split(b","))
    raw = run(find_ffmpeg(), "-i", "-", "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    return (width, height), lambda x, y: tuple(raw[(y * width + x) * 3:][:3])


def _graphic(tmp_path, root, project, name="Graphic 1", alpha=True):
    """Red, three bands of it: solid, half see-through and gone."""
    colours = ["0xff0000", "0x800000", "0x000000"]  # premultiplied
    if alpha:
        colours += ["0xffffff", "0x808080", "0x000000"]
    inputs = [x for c in colours for x in ("-f", "lavfi", "-i", f"color=c={c}:size=100x300:rate=30:duration=2,format=rgb24")]
    made = _media(tmp_path, "drawn.mp4", *inputs, "-filter_complex",
                  f"hstack=inputs={len(colours)},scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                  "-colorspace", "bt709")
    return projects.add_graphic(root, project["id"], made, name, alpha, {"html": "<p>Made up</p>"})


@pytest.fixture
def base(client, tmp_path):
    project = _new(client, ratio="1:1")
    under = _import(client, project, _flat(tmp_path, "base.mp4", "0x208040", "320x320", 3)).json()
    return project, under


def test_alpha_is_blended(client, root, tmp_path, base):
    project, under = base
    graphic = _graphic(tmp_path, root, project)
    assert graphic["alpha"] is True and (graphic["width"], graphic["height"]) == (300, 300)
    assert graphic["status"] == "ok" and under["alpha"] is False
    saved = _save(client, project, tracks=_tracks(project, [_clip(under, 0, 2000)], _layer(graphic, under))).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    pixel = _picture(_video(client, view, tmp_path), 0.5)
    _close(pixel(90, 270), (255, 0, 0))
    _close(pixel(270, 270), tuple(round(g * 127 / 255) + r for g, r in zip(GREEN, (128, 0, 0))))
    _close(pixel(450, 270), GREEN)
    thumb = client.get(f"/api/projects/{project['id']}/assets/{graphic['id']}/thumb?at_ms=0")
    assert _rgb(thumb.content)[0] == (96, 96)


def test_captions_hide_on_the_layers_frames_alone(client, root, tmp_path, base, monkeypatch):
    project, under = base
    graphic = _graphic(tmp_path, root, project)
    said = [{"text": "Made", "start_ms": 0, "end_ms": 2000}]
    monkeypatch.setattr(sequence.words, "listen", lambda *a, **k: said)
    monkeypatch.setattr(sequence.words, "corrected", lambda s, f: s)
    monkeypatch.setattr(sequence.words, "lines", lambda *a: [{"words": said, "start_ms": 0, "end_ms": 2000, "props": {}}])
    clips = [_clip(under, 0, 2000, captions="On", caption_style="Punchy")]
    # half a second in, for two seconds
    saved = _save(client, project, tracks=_tracks(
        project, clips, _layer(graphic, under, 500, captions=False, end=1000))).json()
    assert saved["tracks"][1]["clips"][0]["captions"] is False
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    out = _video(client, view, tmp_path)

    def words_at(frame):  # any white: only a caption is
        raw = subprocess.run([find_ffmpeg(), "-v", "error", "-ss", str((frame - 0.5) / 30),
                              "-i", str(out), "-frames:v", "1", "-vf", "format=gray",
                              "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        return max(raw) > 200

    assert [words_at(f) for f in (14, 15, 44, 45)] == [True, False, False, True]


def test_an_old_layer_saves_unchanged(client, root, tmp_path, base):
    project, under = base
    graphic = _graphic(tmp_path, root, project, alpha=False)
    saved = _save(client, project, tracks=_tracks(project, [_clip(under, 0, 2000)], _layer(graphic, under))).json()
    assert "captions" not in saved["tracks"][1]["clips"][0]
    layer = {**saved["tracks"][1]["clips"][0], "captions": True}
    again = _save(client, saved, tracks=[saved["tracks"][0], {**saved["tracks"][1], "clips": [layer]}]).json()
    assert again["revision"] == saved["revision"]
    assert client.get("/api/projects/capabilities").json()["graphics"] is True


def test_a_graphic_is_only_a_layer(client, root, tmp_path, base):
    project, under = base
    graphic = _graphic(tmp_path, root, project)
    for tracks in (_clips(project, _clip(graphic)),
                   _tracks(project, [_clip(under)], _layer(under, graphic)),
                   _tracks(project, [_clip(under)], _layer(graphic, under, captions="no"))):
        assert _save(client, project, tracks=tracks).status_code == 400
    r = _save(client, project, tracks=_clips(project, _clip(graphic)))
    assert r.json()["detail"] == "a graphic is a layer"


def test_only_unused_graphics_are_dropped_and_extract_takes_the_code(client, root, tmp_path, base):
    project, under = base
    now, once, never = (_graphic(tmp_path, root, project, f"Graphic {n}") for n in (1, 2, 3))
    clips = [_clip(under, 0, 2000)]
    first = _save(client, project, tracks=_tracks(project, clips, _layer(once, under))).json()
    saved = _save(client, first, tracks=_tracks(first, first["tracks"][0]["clips"], _layer(now, under))).json()
    folder = root / ".projects" / project["id"]
    client.get(f"/api/projects/{project['id']}/assets/{never['id']}/thumb?at_ms=0")
    projects.drop_graphics(root, project["id"], [now["id"], once["id"], never["id"], under["id"], "a_nothing"])
    assert {a["id"] for a in projects._assets(folder)} == {under["id"], now["id"], once["id"]}
    assert not list(folder.glob(f"*/{never['id']}*"))
    assert projects.graphic_code(root, project["id"], never["id"]) is None
    assert projects.graphic_code(root, project["id"], under["id"]) is None

    out = client.post(f"/api/projects/{saved['id']}/tools/extract", json={
        "asset_id": under["id"], "in_ms": 0, "out_ms": 1000, "ratio": "1:1", "name": "Made-up moment"}).json()
    assert {a["id"]: a["status"] for a in out["assets"]} == {under["id"]: "ok", now["id"]: "ok"}
    assert projects.graphic_code(root, out["id"], now["id"]) == {"html": "<p>Made up</p>"}


def test_stills_are_the_clips_alone_in_the_order_asked(client, root, tmp_path, base):
    project, under = base
    graphic = _graphic(tmp_path, root, project)
    saved = _save(client, project, tracks=_tracks(
        project, [_clip(under, 0, 1000, text="Made up"), _clip(None, 0, 1000, background="#336699")],
        _layer(graphic, under))).json()
    doc = projects.revision(root, project["id"], saved["revision"])
    got = sequence.stills(root, cfg(), project["id"], doc, [1500, 0, 99_000, 0])
    pictures = [_rgb(b) for b in got]
    assert [size for size, _ in pictures] == [(540, 540)] * 4
    for picture, colour in zip(pictures, [(0x33, 0x66, 0x99), GREEN, (0x33, 0x66, 0x99), GREEN]):
        _close(picture[1](90, 270), colour)
    assert not list((root / ".projects" / project["id"] / "renders").iterdir())


def test_a_drawing_that_fills_the_screen_dissolves_and_a_top_one_slides(client, root, tmp_path, base):
    project, under = base
    graphic = _graphic(tmp_path, root, project, alpha=False)
    for place in ("Full", "Top"):
        layer = _layer(graphic, under, 500, end=1000, place=place)
        saved = _save(client, project, tracks=_tracks(project, [_clip(under, 0, 2000)], layer)).json()
        project = saved
        view = _render(client, saved, "preview")
        assert view["state"] == "done", view["error"]
        video = subprocess.run([find_ffmpeg(), "-v", "error", "-i", str(_video(client, view, tmp_path)), "-vf", "scale=32:18,format=gray",
                                "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        frames = [video[i:i + 576] for i in range(0, len(video), 576)]
        change = [sum(abs(a - b) for a, b in zip(one, two)) / 576 for one, two in zip(frames, frames[1:])]
        full = sum(abs(a - b) for a, b in zip(frames[10], frames[30])) / 576
        assert full > 8 and max(change) < 0.45 * full
        assert frames[10] == frames[14] or max(change[10:13]) < 1  # nothing before its first frame


def test_the_mark_is_only_on_an_export_that_asks_for_it(client, base):
    project, under = base
    saved = _save(client, project, tracks=[{"id": project["tracks"][0]["id"], "kind": "sequence", "clips": [_clip(under, 0, 1000)]}]).json()
    url = f"/api/projects/{project['id']}/renders"
    asked = {"revision": saved["revision"], "kind": "export"}
    plain, marked = (client.post(url, json={**asked, **more}).json() for more in ({}, {"mark": True}))
    assert plain["id"] != marked["id"] and not plain["mark"] and marked["mark"]
    assert client.post(url, json={**asked, "kind": "preview", "mark": True}).json()["mark"] is False
    assert client.post(url, json={**asked, "mark": "yes"}).status_code == 400
