import json


import pytest

from test_clip import HEARD, WORDS, studio  # noqa: F401  (fixture)
from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_reel import _has_ffmpeg
from test_server import client, settle  # noqa: F401  (fixture)

from ink import clip, frame, jobs, llm, moments, recording

needs_ffmpeg = pytest.mark.skipif(not _has_ffmpeg(), reason="ffmpeg is not installed")
HOUR = [[w, i * 1.25 + (i // 40) * 3] for i, w in enumerate(["I'm", "growing", "food", "here."] * 700)]  # about an hour


@pytest.fixture
def long_studio(studio, monkeypatch):  # noqa: F811
    """A recording of an hour, with nothing real behind it."""
    info = {"seconds": 3700.0, "sound": True, "hdr": False}
    monkeypatch.setattr(clip, "probe", lambda path: info)
    monkeypatch.setattr(recording, "make_light", lambda source, out, tell: out.write_bytes(b"light") and info)
    monkeypatch.setattr(recording, "hear", lambda base, info, tell: tell(0.5) or {"words": HOUR, "quiet": []})
    studio["drawn"] = []

    def render(source, film, info, out, moves=None):
        clip.render(source, film, True, out)
        studio["drawn"].append((film, moves))
    monkeypatch.setattr(recording, "render", render)
    return studio


def make(root, **options):  # noqa: F811
    video = root.parent / "talk.mp4"
    video.write_bytes(b"a video")
    root.mkdir(parents=True, exist_ok=True)
    return jobs.create_clip(root, video, "My talk", "", **options)


def test_a_long_recording_gives_clips_but_never_one_long_video(root, long_studio):  # noqa: F811
    job, told = make(root, stays=True), []
    jobs.run_job(job, cfg(), lambda stage, share=None: told.append((stage, share)))
    assert (root.parent / "talk.mp4").exists() and (job / "source.video").read_bytes() == b"a video"
    assert not (job / "caption.txt").exists() and jobs.is_planned(job, cfg())  # only its clips are posts
    assert ("listen", 0.7) in told
    with pytest.raises(ValueError, match="up to 30 minutes"):
        jobs.make_video(job)
    with pytest.raises(ValueError, match="up to 30 minutes"):
        jobs.make_clips(job, [[0, 2000]])
    found = jobs.clips(job)
    assert len(found) == 12 and jobs.preview(job, cfg())["film"]["parts"] == [(0, 111000)]


def test_a_clip_of_a_long_recording_keeps_only_the_talk_around_it(root, long_studio):  # noqa: F811
    job = make(root)
    jobs.run_job(job, cfg())
    at = HOUR[1000][1]
    jobs.request_changes(job, clip_options={"words": {"1001": "raising", "3": "gone"}})
    [folder] = jobs.make_clips(job, [[at - 0.1, at + 30]])
    heard = jobs.clip_heard(folder)
    assert len(heard["words"]) < 250 and heard["seconds"] == 3700.0
    assert jobs.run_job(folder, cfg())["ran"] == ["analysis", "caption", "songs", "slides"]  # not listened to again
    assert jobs.is_current(folder, cfg()) and jobs._read_json(folder, "analysis.json")["text"].startswith("I'm raising food")
    [(film, moves)] = long_studio["drawn"]
    assert moves is None and film["parts"][0][0] == round((at - 0.1) * 30)


def test_the_model_reads_all_of_a_long_talk_and_clips_come_from_all_over_it(monkeypatch):
    monkeypatch.setattr(llm, "video_moments", lambda texts, model, long=False: [(2, 9), (12, 19)])
    monkeypatch.setattr(llm, "clip_kind", lambda *a: "tip")
    long = [[w, i * 1.25 + (i // 40) * 3] for i, w in enumerate(["I'm", "growing", "food", "here."] * 1300)]
    found, failed = moments.find(long, 6900.0, "m")
    assert not failed and len(found) == 23
    assert max(c["start"] for c in found) > 5500 and min(c["start"] for c in found) < 500


def test_a_press_of_the_button_becomes_the_first_clip():
    words = [[w, i * 1.0 + (i // 40) * 2] for i, w in enumerate(["We", "grow", "food", "here."] * 40)]
    found, _ = moments.find(words, 170.0, marks=[100.0])
    assert found[0]["why"] == moments.MARKED and 40 < found[0]["start"] < 80
    assert found[0]["end"] >= 100 and found[0]["end"] - found[0]["start"] <= clip.MOMENT[1]
    assert moments.find(words[:80], 84.0, marks=[50.0])[0][0]["why"] == moments.MARKED  # also in a short video
    assert moments.marked([0.0], [], [], 10.0) == []


def test_videos_on_the_laptop_are_offered_and_nothing_else(client, root, studio, tmp_path):  # noqa: F811
    place = tmp_path / "my videos"
    (place / "June").mkdir(parents=True)
    (place / "June" / "talk.MP4").write_bytes(b"a video")
    (place / "notes.txt").write_text("private")
    (tmp_path / "other.mp4").write_bytes(b"a video")
    client.app.state.config["videos_dir"] = str(place)
    seen = client.get("/api/videos").json()
    assert seen["folder"] == "my videos" and [v["id"] for v in seen["videos"]] == ["June/talk.MP4"]
    for bad in ("../other.mp4", "notes.txt", "", None, str(tmp_path / "other.mp4")):
        assert client.post("/api/videos", json={"id": bad}).status_code == 400
    job = client.post("/api/videos", json={"id": "June/talk.MP4", "title": "June"}).json()
    settle(client)
    assert client.get(f"/api/jobs/{job['slug']}").json()["state"] == "planned"
    assert (place / "June" / "talk.MP4").exists() and str(place) not in json.dumps(job)


def test_a_post_can_be_deleted_but_its_clips_and_the_vault_stay(client, root, studio):  # noqa: F811
    slug = client.post("/api/clips?title=Tips", content=b"a video").json()["slug"]
    settle(client)
    made = client.post(f"/api/jobs/{slug}/clips", json={"parts": [[1, 7]]}).json()["jobs"][0]
    settle(client)
    item = client.post(f"/api/jobs/{made}/approve").json()
    assert client.get(f"/api/jobs/{made}").json()["from"] == slug
    assert {j["slug"]: j["recording"] for j in client.get("/api/jobs").json()} == {slug: True, made: False}
    assert client.delete(f"/api/jobs/{slug}").status_code == 200
    assert client.get(f"/api/jobs/{slug}").status_code == 404 and client.delete(f"/api/jobs/{slug}").status_code == 404
    left = client.get(f"/api/jobs/{made}").json()
    assert left["state"] == "approved" and "from" not in left
    client.delete(f"/api/jobs/{made}")
    assert client.get(f"/api/vault/{item['id']}").status_code == 200
    assert not list(root.glob(".removed-*"))


def test_the_original_is_copied_from_another_drive(tmp_path, monkeypatch):
    (tmp_path / "a.mp4").write_bytes(b"x" * 100)
    monkeypatch.setattr(recording.os, "link", lambda a, b: (_ for _ in ()).throw(OSError()))
    told = []
    recording.fetch(tmp_path / "a.mp4", tmp_path / "b", told.append)
    assert (tmp_path / "b").read_bytes() == b"x" * 100 and told == [1.0]
    monkeypatch.setattr(recording.shutil, "disk_usage", lambda p: type("Disk", (), {"free": 10}))
    with pytest.raises(ValueError, match="free space"):
        recording.fetch(tmp_path / "a.mp4", tmp_path / "c")
    with pytest.raises(ValueError, match="no longer where it was"):
        recording.fetch(tmp_path / "gone.mp4", tmp_path / "c")


# Keeping the speaker in view

def looks(*places, size=(1920, 1080)):
    return {"size": list(size), "looks": [[i * 0.5, x, False] for i, x in enumerate(places)]}


def test_the_view_stays_still_until_the_speaker_has_moved():
    assert frame.camera(looks(*[0.5, 0.52, 0.49, 0.54] * 5)) == [(0.0, 0.52)]
    moved = frame.camera(looks(*[0.3] * 10, *[0.5] * 10))
    assert moved == [(0.0, 0.3), (4.75, 0.5)]
    assert frame.camera(looks(*[0.5] * 6, 0.62, *[0.5] * 6)) == [(0.0, 0.5)]  # only a glance
    assert frame.camera(looks(*[0.01] * 4)) == [(0.0, 0.158)]  # never past the edge
    assert len(frame.camera(looks(*[0.2, 0.2, 0.8, 0.8] * 200))) <= frame.MOST_MOVES
    assert frame.within([(0.0, 0.3), (5.0, 0.5), (9.0, 0.7)], 6, 10) == [(6, 0.5), (9.0, 0.7)]


def test_filling_the_screen_is_suggested_for_one_speaker_only():
    assert frame.suggested(looks(0.5, 0.5, None)) and not frame.suggested(looks(0.5, None, None))
    assert not frame.suggested({"size": [16, 9], "looks": [[0, 0.3, True], [0.5, 0.3, True]]})


def test_a_wide_video_follows_the_speaker_until_the_author_says_no(root, studio, monkeypatch):  # noqa: F811
    monkeypatch.setattr(recording, "is_wide", lambda path: True)
    monkeypatch.setattr(recording, "shape", lambda path: (1920, 1080))
    monkeypatch.setattr(frame, "installed", lambda: True)
    monkeypatch.setattr(frame, "track", lambda base, seconds, size, tell: looks(*[0.4] * 24))
    drawn = []
    monkeypatch.setattr(recording, "render", lambda source, film, info, out, moves=None: (
        drawn.append(moves), clip.render(source, film, True, out)))
    job = make(root)
    assert "frame" in jobs.run_job(job, cfg())["ran"]
    view = jobs.preview(job, cfg())["view"]
    assert view["fill"] and view["camera"] == [[0, 0.4]] and view["inset"][2] == 1
    jobs.make_video(job)
    jobs.run_job(job, cfg())
    assert drawn == [[[0, 0.4]]] and jobs.is_current(job, cfg())
    jobs.request_changes(job, clip_options={"fill": False})
    assert not jobs.is_current(job, cfg()) and not jobs.preview(job, cfg())["view"]["fill"]
    jobs.make_video(job)
    jobs.run_job(job, cfg())
    assert len(drawn) == 1 and len(studio["made"]) == 2  # drawn the usual way, from the vertical copy


def test_only_a_wide_video_can_fill_the_screen(root, studio):  # noqa: F811
    job = make(root)
    jobs.run_job(job, cfg())
    with pytest.raises(ValueError, match="wide"):
        jobs.request_changes(job, clip_options={"fill": True})


@needs_ffmpeg
def test_a_long_wide_recording_really_becomes_a_sharp_clip(tmp_path, monkeypatch):
    """A coloured bar walks to the right; the view has to be on it, and the clip has to start on the right frame."""
    source = tmp_path / "source.video"
    clip._ffmpeg("-f", "lavfi", "-i", "color=black:s=640x360:r=30:d=8", "-f", "lavfi", "-i", "color=red:s=40x360:r=30:d=8",
                 "-f", "lavfi", "-i", "sine=300:d=8", "-filter_complex", "[0][1]overlay=x='if(lt(t,5),100,500)'[v]",
                 "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-f", "mp4", source)
    assert recording.is_wide(source) and recording.shape(source) == (640, 360)
    told = []
    info = recording.make_light(source, tmp_path / "base.mp4", told.append)
    assert told and max(told) <= 1 and recording.shape(tmp_path / "base.mp4") == (720, 1280)
    film = {"style": "clean", "zoom": False, "captions": [], "shows": [], "parts": [(120, 135), (165, 195)],
            "place": "low", "seconds": 1.5}
    recording.render(source, film, info, tmp_path / "out", [[4.0, 120 / 640], [5.0, 520 / 640]])
    assert recording.shape(tmp_path / "out" / "reel.mp4") == (1080, 1920) and not (tmp_path / "stretch.tmp.mp4").exists()
    raw = clip._ffmpeg("-i", tmp_path / "out" / "reel.mp4", "-vf", "scale=27:48", "-pix_fmt", "gray", "-f", "rawvideo", "-")
    shots = [raw[i:i + 27 * 48] for i in range(0, len(raw), 27 * 48)]
    middle = [shot[24 * 27 + 13] for shot in shots]
    assert len(shots) == 45 and min(middle) > 40  # the bar is in the middle before and after the walk


@needs_ffmpeg
def test_a_long_recording_is_heard_in_pieces(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    monkeypatch.setattr(recording, "PLAIN", 5)
    monkeypatch.setattr(recording, "PIECE", (4, 6))
    clip._ffmpeg("-f", "lavfi", "-i", "sine=300:d=14:r=48000", "-af", "volume='if(between(t,4.9,5.7),0,1)':eval=frame", tmp_path / "a.wav")
    lengths = []

    def hear(piece, info):
        lengths.append((piece.stat().st_size - 44) / 32000)
        return {"words": [["Hi.", 0.5]], "quiet": [[0, 0.2], [round(lengths[-1] - 0.3, 3), round(lengths[-1], 3)]]}
    monkeypatch.setattr(clip, "hear", hear)
    heard = recording.hear(tmp_path / "a.wav", {"seconds": 14, "sound": True})
    assert len(lengths) == 3 and 4.9 < lengths[0] < 5.7 and round(sum(lengths), 1) == 14.0
    assert [round(at - 0.5, 2) for _, at in heard["words"]] == [0, round(lengths[0], 2), round(lengths[0] + lengths[1], 2)]
    assert len(heard["quiet"]) == 4  # the silences on both sides of a join are one


@pytest.mark.skipif(not frame.installed(), reason="onnxruntime is not installed")
def test_the_face_finder_loads_and_sees_nobody_in_an_empty_picture():
    import numpy as np
    assert frame.faces(frame._load(), np.zeros((640, 640, 3), "uint8")) == []


def test_the_videos_folder_is_chosen_on_the_command_line(tmp_path, monkeypatch, capsys):
    from ink import cli
    monkeypatch.setattr(jobs, "ROOT", tmp_path)
    (tmp_path / "talks").mkdir()
    assert cli.main(["videos", str(tmp_path / "talks")]) == 0
    assert json.loads((tmp_path / "config.json").read_text())["videos_dir"] == str((tmp_path / "talks").resolve())
    assert cli.main(["videos", str(tmp_path / "nowhere")]) == 1
