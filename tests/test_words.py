"""Strip, words and their corrections, captions, pause cutting and cancelling. Made-up words and media only."""

import threading

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_projects import _clip, _clips, _import, _new, _save, files  # noqa: F401
from test_sequence import _wait
from test_server import client  # noqa: F401

from ink import projects, proposals, recording, sequence

HEARD = {"words": [["pelican", 0.2], ["um", 0.5], ["harbor", 1.6]], "quiet": [[0.8, 1.6]]}


def _setup(client, files, monkeypatch, **props):
    monkeypatch.setattr(recording, "hear", lambda path, info, tell=None: HEARD)
    project = _new(client)
    video = _import(client, project, files["video"]).json()
    saved = _save(client, project, tracks=_clips(project, _clip(video, 0, 2000, **props))).json()
    return saved, video, f"/api/projects/{project['id']}"


def test_the_strip_is_forty_equal_tiles(client, files, monkeypatch, tmp_path):
    _, video, url = _setup(client, files, monkeypatch)
    r = client.get(f"{url}/assets/{video['id']}/strip")
    assert r.status_code == 200 and "max-age" in r.headers["cache-control"]
    (tmp_path / "strip.jpg").write_bytes(r.content)
    about = projects.inspect(tmp_path / "strip.jpg")
    assert about["height"] == 96 and about["width"] % projects.STRIP == 0 and about["width"] > 96 * projects.STRIP
    sound = _import(client, {"id": url.split("/")[-1]}, files["audio"]).json()
    assert client.get(f"{url}/assets/{sound['id']}/strip").status_code == 404


def test_words_are_heard_corrected_and_captioned(client, files, monkeypatch):
    project, video, url = _setup(client, files, monkeypatch, captions="On")
    at = f"{url}/assets/{video['id']}"
    assert client.get(f"{at}/words").json() == {"state": "none", "error": None, "words": []}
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
    lines = client.get(f"{at}/captions", params={"in_ms": 0, "out_ms": 2000}).json()["lines"]
    assert " ".join(line["text"] for line in lines) == "gull harbor"
    assert client.get(f"{at}/captions", params={"in_ms": 5, "out_ms": 5}).status_code == 400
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

    def slow(tmp, doc, sources, record, tell, heard):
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
