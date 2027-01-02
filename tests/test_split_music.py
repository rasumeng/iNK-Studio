import math
import subprocess
from array import array

import pytest

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_layers import _flat, _layer, _picture
from test_projects import _clip, _clips, _import, _media, _new, _save, files  # noqa: F401
from test_sequence import _close, _frames, _heard, _render, _video
from test_server import client  # noqa: F401

from ink import projects, proposals, recording
from ink.reel import find_ffmpeg


def _tracks(project, clips, layers=None, song=None):
    return [*_clips(project, *clips), *([{"kind": "layers", "clips": layers}] if layers is not None else []),
            *([{"kind": "music", "clips": [song] if song else []}])]


def _song(asset, start=0, **more):
    return {"asset_id": asset["id"], "in_ms": start, **more}


def _tone(folder, name, *parts):
    """A sound of (hertz, seconds) one after another."""
    inputs = [a for hz, s in parts for a in ("-f", "lavfi", "-i", f"sine=frequency={hz}:sample_rate=48000:duration={s}")]
    return _media(folder, name, *inputs, "-filter_complex", f"concat=n={len(parts)}:v=0:a=1")


def _level(video, hertz, at, seconds=0.1):
    """How loud this frequency is from this second on (Goertzel)."""
    samples = array("h", _heard(video))[round(at * 48000):round((at + seconds) * 48000)]
    turn = 2 * math.cos(2 * math.pi * hertz / 48000)
    one = two = 0.0
    for x in samples:
        one, two = x + turn * one - two, one
    return 2 * math.sqrt(max(0, one * one + two * two - turn * one * two)) / len(samples)


def test_the_music_is_saved_checked_and_kept(client, root, files, tmp_path):
    project = _new(client)
    video, sound, image = (_import(client, project, files[k]).json() for k in ("video", "audio", "image"))
    about = client.get("/api/projects/capabilities").json()
    assert about["tracks"] == ["sequence", "layers", "captions", "music"] and about["max_tracks"] == 4 and about["split"] == 0.25
    assert about["music"] == {"volume": {"default": 20, "min": 0, "max": 100}, "fade_ms": 1500, "library": True}

    bare = _save(client, project, tracks=_tracks(project, [_clip(video, 0, 2000)], song=_song(sound))).json()
    assert [t["kind"] for t in bare["tracks"]] == ["sequence", "music"] and bare["tracks"][1]["clips"][0]["volume"] == 20
    saved = _save(client, bare, tracks=_tracks(bare, bare["tracks"][0]["clips"], [_layer(image, video, 500)],
                                               _song(sound, 1000, volume=55))).json()
    assert [t["kind"] for t in saved["tracks"]] == ["sequence", "layers", "music"]
    assert client.get(f"/api/projects/{project['id']}").json()["tracks"] == saved["tracks"]
    assert len(projects.placed(saved)) == 1

    sequence_, layers, music = saved["tracks"]
    two = {**music, "clips": [_song(sound), _song(sound)]}
    for bad in ([sequence_, music, layers], [sequence_, music, music], [music, sequence_], [sequence_, two],
                [sequence_, {**music, "kind": "titles"}], [sequence_, {**music, "kind": []}],
                *([sequence_, {**music, "clips": [one]}] for one in (
                    _song(video), _song(image), _song(sound, 1001), _song(sound, -1), _song(sound, 0.5),
                    _song(sound, volume=101), _song(sound, volume="1"), _song(sound, out_ms=5)))):
        assert _save(client, saved, tracks=bad).status_code == 400, bad

    shot = sequence_["clips"][0]["id"]
    proposal = client.post(f"/api/projects/{project['id']}/proposals",
                           json={"base_revision": 3, "ops": [{"op": "split", "clip": shot, "at_ms": 1000}]}).json()
    after = client.post(f"/api/projects/{project['id']}/proposals/{proposal['id']}/apply").json()["project"]
    assert after["tracks"][1:] == saved["tracks"][1:]
    sent = proposals.material(root, project["id"], after, "Tighten it")
    assert video["id"] in sent and sound["id"] not in sent and music["clips"][0]["id"] not in sent
    plain = _save(client, after, tracks=after["tracks"][:1]).json()
    back = client.post(f"/api/projects/{project['id']}/revisions/3/restore",
                       json={"base_revision": plain["revision"]}).json()
    assert back["tracks"] == saved["tracks"]

    out = client.post(f"/api/projects/{project['id']}/tools/extract", json={
        "asset_id": video["id"], "in_ms": 0, "out_ms": 1000, "ratio": "9:16", "name": "Made-up moment"}).json()
    assert [t["kind"] for t in out["tracks"]] == ["sequence", "layers"]
    assert sound["id"] not in [a["id"] for a in out["assets"]]


def test_a_preview_plays_the_song_and_an_export_only_the_authors_own(client, root, tmp_path):
    speech = _tone(tmp_path, "speech.wav", (440, 3))
    music = _tone(tmp_path, "song.wav", (3000, 1), (1000, 2))  # begun a second in, two seconds are left
    project = _new(client, ratio="1:1")
    voice_, song = (_import(client, project, p).json() for p in (speech, music))
    plain = _save(client, project, tracks=_clips(project, _clip(voice_, 0, 1500), _clip(voice_, 1500, 3000))).json()
    before = _video(client, _render(client, plain, "preview"), tmp_path)
    frames, samples, spoken = _frames(before), len(_heard(before)), _level(before, 440, 0.2)
    assert spoken > 1000
    saved = _save(client, plain, tracks=_tracks(plain, plain["tracks"][0]["clips"],
                                                song=_song(song, 1000, volume=100))).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done" and view["silenced"] == [], view["error"]
    out = _video(client, view, tmp_path)
    assert _frames(out) == frames and len(_heard(out)) == samples
    full = _level(out, 1000, 0.2)
    assert full > 1000 and _level(out, 3000, 0.2) < full / 20  # in_ms was skipped
    assert _level(out, 1000, 1.2) == pytest.approx(full / 2, rel=0.15)  # half way down the fade of the song's end
    assert _level(out, 1000, 2.3) < full / 50  # it is over, and does not loop
    for at in (0.2, 1.2, 2.3):
        assert _level(out, 440, at) == pytest.approx(_level(out, 440, 0.2), rel=0.05)  # one steady gain for the whole

    # the speech is the author's own reading, the song is not said to be
    quiet = _render(client, saved, "export", own_audio=[voice_["id"]])
    assert quiet["silenced"] == [song["id"]]
    silent = _video(client, quiet, tmp_path)
    assert _level(silent, 1000, 0.2) < full / 50 and _level(silent, 440, 0.2) == pytest.approx(spoken, rel=0.05)
    owned = _render(client, saved, "export", own_audio=[voice_["id"], song["id"]])
    assert owned["silenced"] == [] and _level(_video(client, owned, tmp_path), 1000, 0.2) > full * 0.9

    next((root / ".projects" / project["id"] / "media").glob(f"{song['id']}.*")).unlink()
    r = client.post(f"/api/projects/{project['id']}/renders", json={"revision": 3, "kind": "preview"})
    assert r.status_code == 409 and song["name"] in r.json()["detail"]


def test_a_song_longer_than_the_video_fades_at_its_end(client, tmp_path):
    project = _new(client, ratio="1:1")
    song = _import(client, project, _tone(tmp_path, "song.wav", (1000, 6))).json()
    saved = _save(client, project, tracks=_tracks(project, [_clip(None, 0, 3000)], song=_song(song, volume=100))).json()
    out = _video(client, _render(client, saved, "preview"), tmp_path)
    full = _level(out, 1000, 0.5)
    assert full > 1000 and _level(out, 1000, 1.3) == pytest.approx(full, rel=0.05)
    assert _level(out, 1000, 2.2) == pytest.approx(full / 2, rel=0.15) and _level(out, 1000, 2.9) < full / 10
    assert _frames(out) == 90


def test_the_picture_moves_down_under_a_top_layer(client, tmp_path, monkeypatch):
    monkeypatch.setattr(projects, "EASE", 0)  # the frames where it is there as a whole
    base = _media(tmp_path, "band.mp4", "-f", "lavfi", "-i", "color=c=0x208040:size=320x320:rate=30:duration=3", "-vf",
                  "drawbox=y=100:h=20:w=iw:color=red:t=fill,scale=out_color_matrix=bt709,format=yuv420p",
                  "-colorspace", "bt709")
    top = _flat(tmp_path, "top.mp4", "blue")
    project = _new(client, ratio="1:1")
    under, over = (_import(client, project, p).json() for p in (base, top))
    # from 0.5 to 1.5 s of the video, over a cut at 1 s, with a second one on top of part of it: they count once
    saved = _save(client, project, tracks=[*_clips(project, _clip(under, 0, 1000), _clip(under, 1500, 2500)), {
        "kind": "layers", "clips": [_layer(over, under, 500, place="Top"),
                                    _layer(over, under, 700, end=500, place="Top")]}]).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    out = _video(client, view, tmp_path)
    green, red, blue = (0x20, 0x80, 0x40), (255, 0, 0), (0, 0, 255)
    here, lower = 186, 186 + 135  # the middle of the band, and a quarter of the height down
    for frame, under_top in ((14, False), (15, True), (22, True), (29, True), (30, True), (44, True), (45, False)):
        pixel = _picture(out, (frame - 0.5) / 30)
        _close(pixel(270, here), blue if under_top else red, by=12)
        _close(pixel(270, lower), red if under_top else green, by=12)


def test_captions_sit_on_the_seam_exactly_while_a_top_layer_shows(client, tmp_path, monkeypatch):
    monkeypatch.setattr(recording, "hear",
                        lambda path, info, tell=None: {"words": [["pelican", 0.5], ["heron", 2.5]], "quiet": []})
    project = _new(client, ratio="1:1")
    sound = _import(client, project, _tone(tmp_path, "talk.wav", (440, 4))).json()
    black = _import(client, project, _media(tmp_path, "black.png", "-f", "lavfi", "-i", "color=c=black:size=64x64",
                                            "-frames:v", "1")).json()
    saved = _save(client, project, tracks=_tracks(
        project, [_clip(sound, 0, 4000, captions="On", caption_place="High")],
        [_layer(black, sound, 300, end=700, place="Top")])).json()  # 0.3 to 1.0 s
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    out = _video(client, view, tmp_path)

    def white(at, y):
        """Whether there are words in the strip around this share of the height."""
        strip = subprocess.run([find_ffmpeg(), "-v", "error", "-ss", str(at), "-i", str(out), "-frames:v", "1", "-vf",
                                f"crop=iw*0.6:ih*0.06:iw*0.2:ih*{y - 0.03},format=rgb24", "-f", "rawvideo", "-"],
                               capture_output=True, check=True).stdout
        return max(strip[1::3]) > 180

    assert white(0.7, 0.5)
    assert white(1.4, 0.11) and not white(1.4, 0.5)  # the same line, after the layer has gone
    assert white(2.8, 0.11) and not white(2.8, 0.5)  # the next one is where the clip says


def test_the_slowed_style_plays_everything_slower_but_the_song(client, files, tmp_path):
    project = _new(client, ratio="1:1")
    video, song = (_import(client, project, files[k]).json() for k in ("video", "audio"))
    tracks = [*_clips(project, _clip(video, 0, 2000)), {"kind": "music", "clips": [{"asset_id": song["id"], "in_ms": 0, "volume": 20}]}]
    for cut in (tracks, tracks[:1]):
        project = _save(client, project, style="slowed", tracks=cut).json()
        view = _render(client, project, "preview")
        assert view["state"] == "done" and view["duration_ms"] == 2500, view["error"]
        made = _video(client, view, tmp_path)
        picture = projects._ffprobe(made)["streams"][0]
        assert _frames(made) == 60 and picture["codec_type"] == "video" and abs(float(picture["duration"]) - 2.5) < 0.05
        assert abs(len(_heard(made)) / 2 / 48000 - 2.5) < 0.05
