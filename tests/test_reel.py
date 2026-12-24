import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_server import TOKEN, settle

from ink import cli, jobs, poem, reel, server

TIPS = "Three small habits\n\n1. Put the phone away.\n\n2. Drink some water.\n"


def _beats(*lines):
    return [[{"text": t, "gap": False}] for t in lines]


def test_every_screen_stays_long_enough_to_read():
    beats = _beats("Short", " ".join(["word"] * 20), "The end")
    for pace in reel.PACES:
        counts = reel.frame_counts(beats, pace)
        assert min(counts) >= reel.MIN_SECONDS * reel.FPS
    assert counts[1] > counts[0] and counts[2] > counts[0]  # more words, and the last one, stay longer
    longer = reel.frame_counts(beats, pauses=[1])
    assert longer[1] - reel.frame_counts(beats)[1] == reel.LONGER_PAUSE * reel.FPS
    with pytest.raises(ValueError, match="seconds long"):
        reel.frame_counts(_beats(*["a line of a very long text"] * 200))


def test_list_numbers_stay_with_their_text():
    assert [u["text"] for u in poem.split_units(TIPS)] == [
        "Three small habits", "1. Put the phone away.", "2. Drink some water."]


def _has_ffmpeg():
    try:
        return bool(reel.find_ffmpeg())
    except ValueError:
        return False


@pytest.mark.skipif(not _has_ffmpeg(), reason="ffmpeg is not installed")
def test_a_real_reel_is_a_clean_vertical_video(tmp_path):
    out = tmp_path / "slides"
    files = reel.render_reel(reel.pages("On beginning", _beats("Start small.", "Then go on."), "x.y.", emphasis=1), out,
                             "midnight", {"text": {"align": "center"}, "title": {"y": 60}}, pace="quick", cover=1)
    assert files == [out / "01.png", out / "reel.mp4"] == sorted(out.iterdir())
    probe = Path(reel.find_ffmpeg()).with_name("ffprobe.exe" if reel.find_ffmpeg().lower().endswith("exe")
                                               else "ffprobe")
    info = json.loads(subprocess.run([str(probe), "-v", "error", "-show_streams", "-of", "json", str(files[1])],
                                     capture_output=True, check=True).stdout)["streams"]
    assert len(info) == 1  # no sound
    video = info[0]
    assert (video["codec_name"], video["width"], video["height"], video["pix_fmt"], video["r_frame_rate"]) == (
        "h264", 1080, 1920, "yuv420p", "30/1")
    assert int(video["nb_frames"]) == sum(reel.frame_counts(_beats("Start small.", "Then go on."), "quick"))
    data = files[1].read_bytes()
    assert not any(tag in data for tag in (b"x264", b"Lavc", b"Lavf", b"On beginning"))

    before = data
    with pytest.raises(ValueError, match="screen 2"):
        reel.render_reel(reel.pages("T", _beats("Fine.", "word " * 300)), out)
    with pytest.raises(ValueError, match="the title runs off the edge of screen 1"):
        reel.render_reel(reel.pages("T", _beats("Fine.")), out, look={"title": {"y": -280}})
    assert files[1].read_bytes() == before and sorted(out.iterdir()) == files


@pytest.fixture
def drawn(fakes, monkeypatch):
    calls = []

    def render_reel(screens, out_dir, template="ivory", look=None, **options):
        big = [i for i, s in enumerate(screens) if s["emphasis"]]
        calls.append({"beats": [[u["text"] for u in s["units"]] for s in screens], "template": template,
                      **({"look": look} if look else {}), **({"emphasis": big[0]} if big else {}), **options})
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "01.png").write_bytes(b"cover")
        (out_dir / "reel.mp4").write_bytes(b"0123456789")

    monkeypatch.setattr(jobs.reel, "render_reel", render_reel)
    return calls


def _make(root, text="Line one\nline two\nline three"):
    return jobs.create_job(root, text, "Any Text", "llama", {}, content_type=jobs.REEL, template="midnight")


def test_a_reel_job_shows_one_line_at_a_time_and_keeps_the_words(drawn, fakes, root):
    job = _make(root)
    jobs.run_job(job, cfg())
    assert job.name == "any-text-reel" and jobs.read_job(job)["number"] == 0
    assert drawn == [{"beats": [["Line one"], ["line two"], ["line three"]], "template": "midnight"}]
    assert "break" not in fakes["calls"] and jobs.is_current(job, cfg())

    options = {"pace": "slow", "pauses": [1, 1], "emphasis": 2, "cover": 1}
    jobs.request_changes(job, reel_options=options)
    assert jobs.run_job(job, cfg())["ran"] == ["slides"]
    assert {k: drawn[-1][k] for k in options} == {**options, "pauses": [1]}
    jobs.request_changes(job, reel_options={"emphasis": None})
    assert jobs.read_job(job)["reel"] == {**options, "pauses": [1], "emphasis": None}

    jobs.request_changes(job, breaks=[0, 2])  # join two lines on one screen
    jobs.run_job(job, cfg())
    assert drawn[-1] == {"beats": [["Line one", "line two"], ["line three"]], "template": "midnight", "pace": "slow"}

    (job / "slides" / "reel.mp4").unlink()
    assert not jobs.is_current(job, cfg())


@pytest.mark.parametrize("bad", [{"pace": "warp"}, {"pace": []}, {"pauses": [9]}, {"pauses": "1"}, {"pauses": [[]]},
                                 {"emphasis": True}, {"cover": None}, {"cover": -1}, {"music": "x"}])
def test_bad_reel_settings_change_nothing(drawn, root, bad):
    job = _make(root)
    jobs.run_job(job, cfg())
    before = (job / "job.json").read_bytes()
    with pytest.raises(ValueError):
        jobs.request_changes(job, reel_options=bad)
    assert (job / "job.json").read_bytes() == before


def test_reels_over_the_api_and_into_the_vault(drawn, root):
    with TestClient(server.create_app(cfg(), token=TOKEN)) as c:
        assert c.get("/api/jobs/any-text-reel/video").status_code == 401
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        c.worker = c.app.state.worker
        made = c.post("/api/jobs", json={"text": "Line one\nline two", "title": "Any Text",
                                         "content_type": "post.reel.text"})
        assert made.status_code == 200
        settle(c)
        view = c.get("/api/jobs/any-text-reel").json()
        assert (view["state"], view["video"], view["slide_texts"]) == ("ready", "reel.mp4", ["Line one", "line two"])
        assert view["screen_times"] == [0, 2.3, 6.1]
        part = c.get("/api/jobs/any-text-reel/video", headers={"Range": "bytes=2-4"})  # iPhones ask for parts
        assert part.status_code == 206 and part.content == b"234" and part.headers["content-type"] == "video/mp4"

        assert c.post("/api/jobs/any-text-reel/changes", json={"reel": {"pace": "warp"}}).status_code == 400
        assert c.post("/api/jobs/any-text-reel/changes", json={"reel": {"pace": "quick"}}).status_code == 200
        settle(c)
        assert c.get("/api/jobs/any-text-reel").json()["reel"] == {"pace": "quick"}

        item = c.post("/api/jobs/any-text-reel/approve").json()
        assert item["video"] == "reel.mp4" and item["content_type"] == "post.reel.text"
        assert c.get(f"/api/vault/{item['id']}/video").content == b"0123456789"


def test_a_reel_is_arranged_as_a_whole_and_previewed_unsaved(drawn, root):
    job = _make(root)
    jobs.run_job(job, cfg())
    before = (job / "job.json").read_bytes()
    seen = jobs.preview(job, cfg(signature="x.y."), title="New", look_changes={"0": {"title": {"hide": True}}},
                        reel_options={"emphasis": 1}, slide_text={"0": "Mine"})
    assert [p["emphasis"] for p in seen["pages"]] == [False, True, False]
    assert seen["pages"][0]["title"] == "New" and seen["slide_texts"] == ["Mine", "line two", "line three"]
    assert ["signature" in p for p in seen["pages"]] == [False, False, True]
    assert (job / "job.json").read_bytes() == before

    jobs.request_changes(job, look_changes={"0": {"title": {"hide": True}}})
    assert jobs.run_job(job, cfg())["ran"] == ["slides"] and drawn[-1]["look"] == {"title": {"hide": True}}
    for bad in ({"1": {}}, {"0": {"number": {"hide": True}}}):
        with pytest.raises(ValueError):
            jobs.request_changes(job, look_changes=bad)


def test_only_a_reel_takes_reel_settings(fakes, root):
    job = jobs.create_job(root, "A line.\nAnother.", "Plain", "", {})
    jobs.run_job(job, cfg())
    with pytest.raises(ValueError, match="only a reel"):
        jobs.request_changes(job, reel_options={"pace": "slow"})


def test_ink_new_reel(drawn, root, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", cfg)
    source = tmp_path / "tips.txt"
    source.write_text(TIPS, encoding="utf-8")
    assert cli.main(["new", str(source), "--reel", "--template", "midnight", "--rules"]) == 0
    assert "reel.mp4" in capsys.readouterr().out and drawn[0]["template"] == "midnight"
