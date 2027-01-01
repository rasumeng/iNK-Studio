import json
import subprocess
import time

import pytest

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_projects import _clip, _clips, _import, _media, _new, _save, files  # noqa: F401
from test_server import client  # noqa: F401

from ink import projects, recording, sequence, vault
from ink.reel import find_ffmpeg


def _wait(client):
    """A render takes far longer than settle() allows, more so on a busy laptop."""
    for _ in range(6000):
        if client.worker.idle():
            return
        time.sleep(0.02)
    raise AssertionError("render did not finish")


def _render(client, project, kind, **more):
    r = client.post(f"/api/projects/{project['id']}/renders",
                    json={"revision": project["revision"], "kind": kind, **more})
    assert r.status_code == 200, r.text
    _wait(client)
    return client.get(f"/api/projects/{project['id']}/renders/{r.json()['id']}").json()


def _video(client, view, tmp_path):
    out = tmp_path / f"{view['id']}.mp4"
    out.write_bytes(client.get(view["url"]).content)
    return out


def _pixel(video, at, x=10, y=10):
    raw = subprocess.run([find_ffmpeg(), "-v", "error", "-ss", str(at), "-i", str(video), "-frames:v", "1",
                          "-vf", "scale=in_color_matrix=bt709,format=rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    width = projects.inspect(video)["width"]
    i = (y * width + x) * 3
    return tuple(raw[i:i + 3])


def _frames(video):
    return int(projects._ffprobe(video)["streams"][0]["nb_frames"])


def _heard(video):
    return subprocess.run([find_ffmpeg(), "-v", "error", "-i", str(video), "-map", "0:a", "-ac", "1", "-f", "s16le", "-"],
                          capture_output=True, check=True).stdout


def _samples(video):
    return len(_heard(video)) // 2


def _loudness(video):
    raw = _heard(video)
    return max(abs(int.from_bytes(raw[i:i + 2], "little", signed=True)) for i in range(0, len(raw), 2))


def _close(got, want, by=8):
    assert all(abs(a - b) <= by for a, b in zip(got, want)), (got, want)


def test_render_lasts_as_long_as_the_cut_and_looks_like_it(client, root, files, tmp_path):
    project = _new(client, ratio="1:1")
    video = _import(client, project, files["video"]).json()
    picture = _import(client, project, files["image"]).json()
    saved = _save(client, project, tracks=_clips(
        project,
        _clip(None, 0, 1010, background="#336699", text="One made-up line\nand another", motion="Rise"),
        _clip(picture, 0, 505, fit="cover"),
        _clip(video, 200, 1190, background="#804020", brightness=50, scale=110))).json()

    view = _render(client, saved, "preview")
    assert view["state"] == "done" and view["error"] is None and view["silenced"] == []
    assert (view["width"], view["height"]) == (540, 540)
    made = _video(client, view, tmp_path)
    about = projects.inspect(made)
    assert (about["width"], about["height"]) == (540, 540)
    assert view["duration_ms"] == 2500 and abs(about["duration_ms"] - 2500) <= 60  # 75 frames at 30
    assert _frames(made) == 75 and abs(_samples(made) - 120_000) <= 2048  # sound as long as the picture
    _close(_pixel(made, 0.5), (0x33, 0x66, 0x99))  # the card's colour
    _close(_pixel(made, 1.8), (0x80, 0x40, 0x20))  # letterbox: brightness never touches the canvas
    again = client.post(f"/api/projects/{project['id']}/renders", json={"revision": 2, "kind": "preview"}).json()
    assert again["state"] == "done" and again["id"] == view["id"]
    assert vault.list_items(vault.vault_dir(cfg())) == [] and [p for p in root.iterdir() if (p / "job.json").exists()] == []

    r = client.get(view["url"], params={"download": "true"})
    assert 'filename="sequence-v2.mp4"' not in r.headers["content-disposition"]
    assert "sequence-v2-preview.mp4" in r.headers["content-disposition"]
    assert client.get(view["url"], headers={"Range": "bytes=0-9"}).status_code == 206


def test_an_export_is_silent_until_the_author_says_a_sound_is_theirs(client, files, tmp_path):
    project = _new(client)
    sound = _import(client, project, files["audio"]).json()
    saved = _save(client, project, tracks=_clips(project, _clip(sound, 0, 1000))).json()

    quiet = _render(client, saved, "export")
    assert quiet["silenced"] == [sound["id"]] and (quiet["width"], quiet["height"]) == (1920, 1080)
    assert _loudness(_video(client, quiet, tmp_path)) == 0
    assert _loudness(_video(client, _render(client, saved, "preview"), tmp_path)) > 1000  # as the editor plays it
    owned = _render(client, saved, "export", own_audio=[sound["id"]])
    assert owned["silenced"] == [] and _loudness(_video(client, owned, tmp_path)) > 1000
    assert client.get(f"/api/projects/{project['id']}/renders/{quiet['id']}/video").status_code == 404  # replaced
    assert len(client.get(f"/api/projects/{project['id']}/renders").json()) == 2  # one of each kind


def test_captions_show_the_heard_words_while_they_are_said(client, files, tmp_path, monkeypatch):
    monkeypatch.setattr(recording, "hear", lambda path, info, tell=None: {"words": [["pelican", 0.5]], "quiet": []})
    project = _new(client)
    sound = _import(client, project, files["audio"]).json()  # over a plain dark card

    saved = _save(client, project, tracks=_clips(project, _clip(sound, 0, 2000, captions="On"))).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    out = _video(client, view, tmp_path)

    def whitest(at):
        """The brightest green along the strip where the caption goes."""
        strip = subprocess.run([find_ffmpeg(), "-v", "error", "-ss", str(at), "-i", str(out), "-frames:v", "1", "-vf",
                                "crop=iw*0.6:ih*0.06:iw*0.2:ih*0.83,format=rgb24", "-f", "rawvideo", "-"],
                               capture_output=True, check=True).stdout
        return max(strip[1::3])

    assert whitest(1.0) > whitest(0.2) + 60


def test_what_cannot_be_drawn_is_refused(client, root, files, monkeypatch):
    project = _new(client)
    url = f"/api/projects/{project['id']}/renders"
    assert client.post(url, json={"revision": 1, "kind": "export"}).status_code == 400  # nothing in it
    video = _import(client, project, files["video"]).json()
    saved = _save(client, project, tracks=_clips(project, _clip(video))).json()
    for bad in ({"kind": "export"}, {"revision": 2, "kind": "gif"}, {"revision": 2, "kind": "export", "own_audio": [video["id"]]},
                {"revision": 2, "kind": "export", "path": "x"}):
        assert client.post(url, json=bad).status_code == 400, bad
    assert client.post(url, json={"revision": 9, "kind": "export"}).status_code == 404
    assert client.get(f"{url}/export-0000000000000000").status_code == 404
    assert client.get(f"{url}/..%2F..%2Fassets").status_code == 404

    def broken(*args):
        raise RuntimeError("made-up failure")

    monkeypatch.setattr(sequence, "_draw", broken)
    view = _render(client, saved, "preview")
    assert view["state"] == "error" and view["error"].endswith("see serve.log") and view["url"] is None
    monkeypatch.undo()
    assert _render(client, saved, "preview")["state"] == "done"  # asking again tries again

    next((root / ".projects" / project["id"] / "media").iterdir()).unlink()
    r = client.post(url, json={"revision": 2, "kind": "export"})
    assert r.status_code == 409 and video["name"] in r.json()["detail"]


@pytest.mark.parametrize("size", ["1280x720", "360x640"])
def test_recordings_of_other_shapes_and_without_sound(client, tmp_path, size):
    source = _media(tmp_path, "silent.mp4", "-f", "lavfi", "-i", f"color=c=0x40A060:size={size}:rate=25:duration=1",
                    "-vf", "scale=out_color_matrix=bt709,format=yuv420p", "-bsf:v",
                    "h264_metadata=colour_primaries=2:transfer_characteristics=2:matrix_coefficients=2")
    project = _new(client, ratio="9:16")
    video = _import(client, project, source).json()
    saved = _save(client, project, tracks=_clips(project, _clip(video, 0, 800, fit="cover"))).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done"
    made = _video(client, view, tmp_path)
    assert _frames(made) == 24 and _loudness(made) == 0
    if size == "1280x720":  # untagged HD is read as a browser reads it
        _close(_pixel(made, 0.3, 200, 400), _pixel(source, 0.3, 600, 300), by=3)  # _pixel reads as bt709


def test_no_cut_starts_with_an_empty_frame(client, files, tmp_path):
    project = _new(client, ratio="16:9")
    video = _import(client, project, files["video"]).json()
    starts = range(203, 1400, 37)  # between the frames of the recording
    saved = _save(client, project, tracks=_clips(
        project, *(_clip(video, at, at + 100, fit="cover", background="#ff00ff") for at in starts))).json()
    made = _video(client, _render(client, saved, "preview"), tmp_path)
    raw = subprocess.run([find_ffmpeg(), "-v", "error", "-i", str(made), "-vf", "scale=1:1,format=rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    frames = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 3)]
    assert len(frames) == 3 * len(starts)
    assert not [n for n, (r, g, b) in enumerate(frames) if r > 200 and g < 60 and b > 200]


def test_a_quiet_video_is_made_as_loud_as_posts_are(client, tmp_path):
    project = _new(client, ratio="1:1")
    for name, filters in (("quiet", "volume=0.3"), ("silent", "volume=0")):
        path = tmp_path / f"{name}.mp4"
        subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:size=320x320:rate=30",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-af", filters, "-t", "3", "-pix_fmt", "yuv420p", path], check=True)
        video = _import(client, project, path).json()
        saved = _save(client, project, tracks=_clips(project, _clip(video, 0, 3000))).json()
        view = _render(client, saved, "preview")
        assert view["state"] == "done", view["error"]
        out = _video(client, view, tmp_path)
        said = subprocess.run([find_ffmpeg(), "-hide_banner", "-i", out, "-af", "ebur128", "-f", "null", "-"],
                              capture_output=True, text=True).stderr
        level = float(said.rpartition("I:")[2].split()[0])
        assert -18 < level < -14 if name == "quiet" else level <= -70
        project = saved


def _level_of(video, at, y):
    """How many red picture points there are in the strip around this share of the height."""
    raw = subprocess.run([find_ffmpeg(), "-v", "error", "-ss", str(at), "-i", str(video), "-frames:v", "1", "-vf",
                          f"crop=iw:ih*0.06:0:ih*{y - 0.03},format=rgb24", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return sum(r > 200 and g < 60 and b < 60 for r, g, b in zip(raw[::3], raw[1::3], raw[2::3]))


def test_a_soft_cut_blends_and_a_hard_one_does_not(client, tmp_path):
    path = tmp_path / "two.mp4"
    subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:size=320x320:rate=30:d=2", "-f", "lavfi", "-i",
                    "color=c=blue:size=320x320:rate=30:d=2", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-filter_complex",
                    "[0][1]concat=n=2:v=1[v]", "-map", "[v]", "-map", "2:a", "-pix_fmt", "yuv420p", path], check=True)
    project = _new(client, ratio="1:1")
    video = _import(client, project, path).json()
    for join in ("Cut", "Soft"):
        project = _save(client, project, tracks=_clips(project, _clip(video, 0, 1000), _clip(video, 3000, 4000, join=join))).json()
        view = _render(client, project, "preview")
        assert view["state"] == "done", view["error"]
        out = _video(client, view, tmp_path)
        assert _frames(out) == 60 and _pixel(out, 0.9)[0] > 200
        red = [_pixel(out, 1 + (k + 0.5) / 30)[0] for k in (0, 2, 5)]
        assert red[2] < 20 and (red[0] > 150 > red[1] > 40 if join == "Soft" else red[0] < 20)
