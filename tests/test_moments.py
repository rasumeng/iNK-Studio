import json

import pytest

from test_clip import studio  # noqa: F401  (fixture)
from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_reel import _has_ffmpeg
from test_server import client, settle  # noqa: F401  (fixture)

from ink import clip, jobs, llm, moments, vault

# 100 sentences of 5 seconds, with a longer silence before every tenth one.
LONG = [[w, i * 1.25 + (i // 40) * 3] for i, w in enumerate(["We", "grow", "food", "here."] * 100)]
SECONDS = 560.0


def answers(monkeypatch, picks, check='{"why": "tip"}'):
    asked = []

    def chat(url, model, messages, schema=None, *a, **k):
        asked.append(messages[0]["content"])
        return picks if "moments" in schema["properties"] else check
    monkeypatch.setattr(llm, "_chat", chat)
    return asked


def test_every_part_of_a_long_talk_is_read_and_clips_never_overlap(monkeypatch):
    asked = answers(monkeypatch, '{"moments": [{"about": "x", "first": 3, "last": 9}, {"about": "x", "first": 5, "last": 12}]}')
    found, failed = moments.find(LONG, SECONDS, "m")
    assert not failed and len([a for a in asked if "numbered sentences" in a]) == 4
    assert all("\n36." not in a for a in asked)  # a few minutes at a time, so it fits the model
    assert found[0]["why"] == "gives a tip" and min(c["start"] for c in found) < 60 and max(c["start"] for c in found) > 250
    spans = sorted((c["start"], c["end"]) for c in found)
    assert all(b <= c for (_, b), (c, _) in zip(spans, spans[1:]))
    assert all(clip.MOMENT[0] <= b - a <= clip.MOMENT[1] for a, b in spans)


def raw(start, end):
    return round(end - start, 1)


@pytest.mark.parametrize("model", ["m", ""])
def test_clips_over_a_minute_last_that_long_after_their_cuts(monkeypatch, model):
    asked = answers(monkeypatch, '{"moments": [{"about": "x", "first": 3, "last": 9}, {"about": "x", "first": 30, "last": 34}]}')
    found, _ = moments.find(LONG, SECONDS, model, lasts=lambda a, b: (b - a) * 0.8)  # a fifth of the talk is cut
    assert len(found) >= 3 and all(moments.MINUTE / 0.8 <= raw(c["start"], c["end"]) <= moments.FAR for c in found)
    spans = sorted((c["start"], c["end"]) for c in found)
    assert all(b <= c for (_, b), (c, _) in zip(spans, spans[1:]))
    assert all("80 to 120 seconds" in a for a in asked if "numbered sentences" in a)


def test_a_clip_over_a_minute_ends_on_a_pause_or_starts_earlier_at_the_end_of_a_talk():
    said = clip.sentences(LONG)
    [(start, end)] = moments._over_a_minute(LONG, said, 2, 4, SECONDS, raw)
    assert (start, end) == (9.9, 105.9)  # the pause before sentence 21
    [(start, end)] = moments._over_a_minute(LONG, said, 97, 99, SECONDS, raw)
    assert end == SECONDS and end - start >= moments.MINUTE
    [(start, end)] = moments._over_a_minute(LONG, said, 0, 15, SECONDS, raw)
    assert end == 82.9  # long enough as it was picked
    assert moments._over_a_minute(LONG[:40], said[:10], 0, 9, 50.0, raw) == []


def test_a_mark_reaches_back_for_over_a_minute_and_is_never_lost():
    [one] = moments.find(LONG, SECONDS, marks=[200.0], lasts=raw)[0][:1]
    assert one["why"] == moments.MARKED and one["end"] >= 200 and raw(one["start"], one["end"]) >= moments.MINUTE
    assert len(moments.find(LONG[:120], 170.0, marks=[20.0], lasts=lambda a, b: 5)[0]) == 1  # not enough talk: stays short


def test_reading_aloud_comes_last_and_a_goodbye_is_left_out(monkeypatch):
    words = [[("I'm" if i >= 80 and w == "We" else w), at] for i, (w, at) in enumerate(LONG[:120])]  # the last part is talking
    whys = iter(["tip", "story", "greeting or goodbye"])  # talking is looked at first
    monkeypatch.setattr(llm, "_chat", lambda u, m, q, s, *a, **k: json.dumps(
        {"why": next(whys)} if "why" in s["properties"] else
        {"moments": [{"about": "x", "first": a, "last": a + 7} for a in (5, 13, 22)]}))
    found, _ = moments.find(words, 170.0, "m")
    assert [(round(c["start"]), c["why"]) for c in found] == [(111, "gives a tip"), (20, "tells a story")]


def test_a_clip_from_the_first_seconds_comes_after_the_others(monkeypatch):
    answers(monkeypatch, '{"moments": [{"about": "x", "first": 1, "last": 8}, {"about": "x", "first": 15, "last": 22}]}')
    assert [c["start"] for c in moments.find(LONG[:120], 170.0, "m")[0]] == [72.9, 0]


def test_a_short_pick_runs_on_to_the_next_long_pause(monkeypatch):
    answers(monkeypatch, '{"moments": [{"about": "x", "first": 3, "last": 4}]}')
    [one] = moments.find(LONG[:120], 170.0, "m")[0]
    assert (one["start"], one["end"]) == (9.9, 52.9)  # the pause before sentence 11


def test_a_clip_never_starts_or_ends_where_two_sentences_touch(monkeypatch):
    words = [list(w) for w in LONG[:120]]
    words[8][1], words[40][1] = words[7][1], words[39][1]  # sentences 3 and 11 start on the last word before them
    answers(monkeypatch, '{"moments": [{"about": "x", "first": 3, "last": 10}]}')
    [one] = moments.find(words, 170.0, "m")[0]
    assert (one["start"], one["end"]) == (4.9, 57.9)


def test_an_opening_that_leans_on_the_sentence_before_takes_it_along():
    texts = ["I met Sam.", "And he laughed.", "But why?", "And then.", "They left."]
    assert moments._own_opening(texts, 1) == (0, False)
    assert moments._own_opening(texts, 4) == (4, True)


@pytest.mark.parametrize("answer", ["not json", '{"moments": 5}'])
def test_with_no_answer_the_pauses_say_where_clips_start(monkeypatch, answer):
    answers(monkeypatch, answer)
    found, failed = moments.find(LONG, SECONDS, "m")
    assert failed and len(found) >= 5 and all(c["why"] == "" for c in found)
    assert moments.find(LONG, SECONDS) == (found, False)  # no model at all is not a failure
    after_a_pause = {round(LONG[i][1] - 0.1, 2) for i in range(0, 400, 40)}
    assert found[0]["start"] in after_a_pause


def test_nothing_is_found_in_a_short_video():
    assert moments.find(LONG[:80], 100.0) == ([], False)
    assert moments.find([], 500.0) == ([], False)


def test_stretches_cover_everything_even_with_one_endless_sentence():
    assert moments.stretches([0.0]) == [(0, 0)]
    assert moments.stretches([0.0, 1000.0, 2000.0]) == [(0, 0), (1, 1), (2, 2)]
    spans = moments.stretches([i * 5.0 for i in range(500)])
    assert spans[0][0] == 0 and spans[-1][1] == 499 and all(c <= b + 1 for (_, b), (c, _) in zip(spans, spans[1:]))


@pytest.fixture
def talk(client, studio, monkeypatch):  # noqa: F811
    monkeypatch.setattr(clip, "make_base", lambda s, o: o.write_bytes(b"base") and {"seconds": SECONDS, "sound": True})
    monkeypatch.setattr(clip, "hear", lambda base, info: {"words": LONG, "quiet": []})
    slug = client.post("/api/clips?title=Garden talk", content=b"a video").json()["slug"]
    settle(client)
    return slug


def test_many_clips_from_one_video(client, studio, root, talk):  # noqa: F811
    url = f"/api/jobs/{talk}/clips"
    rows = client.get(url).json()["clips"]
    assert len(rows) >= 5 and rows[0]["opening"].startswith("We grow food here.") and not rows[0]["job"]
    one, two = rows[0]["part"], rows[1]["part"]
    client.post(f"/api/jobs/{talk}/changes", json={"clip": {"style": "punchy", "place": "high"}})
    settle(client)
    assert client.post(f"{url}/pick", json={"part": one, "pick": "keep"}).json()["clips"][0]["pick"] == "keep"
    assert client.post(f"{url}/pick", json={"part": [1, 2], "pick": "keep"}).status_code == 400

    made = client.post(url, json={"parts": [one, two]}).json()["jobs"]
    settle(client)
    assert client.post(url, json={"parts": [one]}).json()["jobs"] == made[:1]  # not made twice
    settle(client)
    assert len(studio["made"]) == 2 and studio["made"][0]["style"] == "punchy" and studio["made"][0]["place"] == "high"
    rows = client.get(url).json()["clips"]
    assert [r["made"]["state"] for r in rows[:2]] == ["ready", "ready"] and rows[2]["made"] is None
    first = client.get(f"/api/jobs/{made[0]}").json()
    assert first["from"] == talk and first["title"] == "We grow food here" and first["clip"]["part"] == one
    assert client.get(f"/api/jobs/{talk}").json()["state"] == "planned"  # the whole video is untouched

    a, b = (client.post(f"/api/jobs/{m}/approve").json()["id"] for m in made)
    assert a != b and vault.read_item(vault.vault_dir({}) / a)["video"] == "reel.mp4"


def test_a_clip_is_opened_to_be_fixed_and_lives_without_the_recording(client, studio, root, talk):  # noqa: F811
    import shutil
    url = f"/api/jobs/{talk}/clips"
    [slug] = client.post(url, json={"parts": [[10, 40]], "make": False}).json()["jobs"]
    settle(client)
    assert client.get(f"/api/jobs/{slug}").json()["state"] == "planned" and studio["made"] == []
    assert client.get(url).json()["clips"][-1]["job"] == slug  # the author's own clip is in the list too
    assert client.post(f"/api/jobs/{slug}/clips", json={"parts": [[12, 30]]}).status_code == 400
    shutil.rmtree(root / talk)
    client.post(f"/api/jobs/{slug}/changes", json={"clip": {"part": [12, 40]}})
    settle(client)
    client.post(f"/api/jobs/{slug}/make")
    settle(client)
    assert client.get(f"/api/jobs/{slug}").json()["state"] == "ready"


@pytest.mark.parametrize("parts", [None, [], [[5, 3]], [[0, 9999]], [["a", 2]], [[1]], [None]])
def test_bad_clips_are_refused_and_nothing_is_made(client, studio, root, talk, parts):  # noqa: F811
    before = len(list(root.iterdir()))
    assert client.post(f"/api/jobs/{talk}/clips", json={"parts": parts}).status_code == 400
    assert len(list(root.iterdir())) == before


def test_a_finished_video_from_before_clips_stays_approved(studio, root, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(clip, "hear", lambda base, info: {"words": LONG, "quiet": []})
    monkeypatch.setattr(clip, "make_base", lambda s, o: o.write_bytes(b"base") and {"seconds": SECONDS, "sound": True})
    (tmp_path / "v").write_bytes(b"a video")
    job = jobs.create_clip(root, tmp_path / "v", "Old", "")
    data = jobs.read_job(job)
    del data["clipping"]
    (job / "job.json").write_text(json.dumps(data), "utf-8")
    jobs.run_job(job, cfg())
    jobs.make_video(job)
    jobs.run_job(job, cfg())
    jobs.approve(job, cfg())
    assert jobs.is_current(job, cfg()) and jobs.clips(job) == []
    jobs.find_clips(job)
    assert jobs.run_job(job, cfg())["ran"] == ["finds"]
    assert jobs.read_job(job)["approved"] and jobs.is_current(job, cfg()) and len(jobs.clips(job)) >= 5


@pytest.mark.skipif(not _has_ffmpeg(), reason="ffmpeg is not installed")
def test_a_still_is_a_small_picture(tmp_path):
    clip._ffmpeg("-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=30:duration=2", tmp_path / "base.mp4")
    assert moments.still(tmp_path / "base.mp4", 1.0)[:3] == b"\xff\xd8\xff"


def test_the_author_asks_for_clips_over_a_minute(client, root, studio, tmp_path, monkeypatch):  # noqa: F811
    from ink import usual
    lengths = []

    def find(words, seconds, model, marks, tell, lasts):
        lengths.append(lasts and lasts(0, seconds))
        return [], False
    monkeypatch.setattr(moments, "find", find)
    slug = client.post("/api/clips?title=Talk", content=b"a video").json()["slug"]
    settle(client)
    url = f"/api/jobs/{slug}/clips"
    assert client.get(url).json()["minute"] is False and lengths == [None]
    assert client.post(url + "/find", json={"minute": "yes"}).status_code == 400
    assert client.post(url + "/find", json={"minute": True}).status_code == 200
    settle(client)
    assert client.get(url).json()["minute"] is True and len(lengths) == 2 and lengths[1] > 0
    client.post(url + "/find")  # leaves the length as it is
    settle(client)
    assert client.get(url).json()["minute"] is True and len(lengths) == 2
    client.post(url + "/find", json={"minute": False})
    settle(client)
    assert "minute" not in jobs.read_job(root / slug) and lengths[2:] == [None]
    usual.save(root, {"minute": True})
    (tmp_path / "v").write_bytes(b"a video")
    assert jobs.read_job(jobs.create_clip(root, tmp_path / "v", "New", ""))["minute"] is True
