import json

import pytest

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_projects import _clip, _clips, _import, _new, _save, files  # noqa: F401
from test_sequence import _wait
from test_server import client  # noqa: F401

from ink import helper, proposals, recording

WORDS = "A made-up line.\nKept exactly.  "


@pytest.fixture(autouse=True)
def no_speech_model(monkeypatch):
    monkeypatch.setattr(recording, "hear", lambda path, info: {"words": [], "quiet": []})


def _project(client, files):
    project = _new(client, name="Private made-up name")
    video = _import(client, project, files["video"], name="someone.mp4").json()
    saved = _save(client, project, tracks=_clips(project, _clip(None, 0, 2000, text=WORDS), _clip(video, 0, 1800))).json()
    return saved, video


def _url(project, more=""):
    return f"/api/projects/{project['id']}/proposals{more}"


def test_nothing_changes_until_the_author_applies(client, files):
    project, video = _project(client, files)
    card, shot = (c["id"] for c in project["tracks"][0]["clips"])
    ops = [{"op": "split", "clip": shot, "at_ms": 900}, {"op": "move", "clip": "new1", "after": None},
           {"op": "trim", "clip": shot, "in_ms": 100, "out_ms": 900}, {"op": "props", "clip": card, "props": {"size": 10}},
           {"op": "add", "after": card, "asset_id": None, "in_ms": 0, "out_ms": 500, "props": {"background": "#000000"}},
           {"op": "set_ratio", "ratio": "9:16"}]
    made = client.post(_url(project), json={"base_revision": 2, "ops": ops, "summary": "A made-up change"}).json()
    assert made["state"] == "ready" and made["changes"]["ratio"] == ["16:9", "9:16"] and made["sent"] is None
    assert len(made["changes"]["added"]) == 2 and {c["id"] for c in made["changes"]["changed"]} == {card, shot}
    assert client.get(f"/api/projects/{project['id']}").json()["revision"] == 2

    done = client.post(_url(project, f"/{made['id']}/apply")).json()
    assert done["proposal"]["state"] == "applied" and done["project"]["revision"] == 3
    clips = done["project"]["tracks"][0]["clips"]
    assert [(c["in_ms"], c["out_ms"]) for c in clips] == [(900, 1800), (0, 2000), (0, 500), (100, 900)]
    assert clips[1]["props"]["text"] == WORDS and clips[1]["props"]["size"] == 10
    assert client.post(_url(project, f"/{made['id']}/apply")).status_code == 409  # once
    back = client.post(f"/api/projects/{project['id']}/revisions/2/restore", json={"base_revision": 3}).json()
    assert back["tracks"] == project["tracks"]


def test_a_stale_or_rejected_proposal_is_never_applied(client, files):
    project, _ = _project(client, files)
    body = {"base_revision": 2, "ops": [{"op": "set_ratio", "ratio": "1:1"}]}
    one, two = (client.post(_url(project), json=body).json() for _ in range(2))
    assert client.post(_url(project, f"/{two['id']}/reject")).json()["proposal"]["state"] == "rejected"
    assert client.post(_url(project, f"/{two['id']}/apply")).status_code == 409
    _save(client, project, name="Changed since")
    r = client.post(_url(project, f"/{one['id']}/apply"))
    assert r.status_code == 409 and r.json()["current_revision"] == 3
    assert client.get(f"/api/projects/{project['id']}").json()["ratio"] == "16:9"
    assert client.get(_url(project, f"/{one['id']}")).json()["state"] == "ready"
    for bad in ([{"op": "erase"}], [{"op": "remove", "clip": "c_nothing00"}], [{"op": "set_ratio"}],
                [{"op": "trim", "clip": project["tracks"][0]["clips"][1]["id"], "in_ms": 0, "out_ms": 99_000}]):
        r = client.post(_url(project), json={"base_revision": 3, "ops": bad})
        assert r.status_code == 400 and r.json()["detail"].startswith("operation 1:"), bad


def test_a_model_proposes_but_never_writes_the_authors_words(client, files, monkeypatch):
    project, video = _project(client, files)
    card = project["tracks"][0]["clips"][0]["id"]
    monkeypatch.setattr(helper, "installed", lambda config=None: [{"id": "claude"}])
    sent = []
    answers = [{"summary": "Rewrote it", "ops": [{"op": "props", "clip": card, "props": {"text": "Another line"}}]},
               {"summary": "Made it bigger", "ops": [{"op": "props", "clip": card, "props": {"size": 12}}]}]

    def ask(who, prompt, pictures, config, model=""):
        sent.append((prompt, pictures))
        return "Here you are:\n" + json.dumps(answers[len(sent) - 1]), {"input": 10, "output": 5, "dollars": None}

    monkeypatch.setattr(helper, "ask", ask)
    r = client.post(_url(project), json={"base_revision": 2, "who": "claude", "request": "Make the words bigger"})
    assert r.status_code == 200 and r.json()["sent"] == {"to": "Claude", "what": proposals.SENDS}
    _wait(client)
    made = client.get(_url(project, f"/{r.json()['id']}")).json()
    assert made["state"] == "ready" and made["summary"] == "Made it bigger" and made["usage"]["input"] == 20
    assert any("only the author writes text" in line for line in made["activity"])
    assert made["result"]["tracks"][0]["clips"][0]["props"]["text"] == WORDS
    prompt, pictures = sent[0]
    assert len(pictures) == 2 and "Make the words bigger" in prompt and "A made-up line." in prompt
    assert "someone.mp4" not in prompt and "Private made-up name" not in prompt
    assert client.get(f"/api/projects/{project['id']}").json()["revision"] == 2


def test_a_model_that_fails_says_so(client, files, monkeypatch):
    project, _ = _project(client, files)
    body = {"base_revision": 2, "who": "codex", "request": "Shorten it"}
    monkeypatch.setattr(helper, "installed", lambda config=None: [])
    assert client.post(_url(project), json=body).status_code == 400
    monkeypatch.setattr(helper, "installed", lambda config=None: [{"id": "codex"}])

    def ask(*args, **kwargs):
        raise ValueError("Codex is not signed in on the laptop")

    monkeypatch.setattr(helper, "ask", ask)
    made = client.post(_url(project), json=body).json()
    _wait(client)
    after = client.get(_url(project, f"/{made['id']}")).json()
    assert after["state"] == "failed" and "not signed in" in after["error"]
    assert client.post(_url(project, f"/{made['id']}/apply")).status_code == 409


def test_an_answer_with_no_operations_says_nothing_was_changed(client, files, monkeypatch):
    project, _ = _project(client, files)
    monkeypatch.setattr(helper, "installed", lambda config=None: [{"id": "codex"}])
    monkeypatch.setattr(helper, "ask", lambda *a, **k: (json.dumps({"summary": "I cannot hear it.", "ops": []}), {}))
    made = client.post(_url(project), json={"base_revision": 2, "who": "codex", "request": "Add subtitles"}).json()
    _wait(client)
    after = client.get(_url(project, f"/{made['id']}")).json()
    assert after["state"] == "failed" and after["error"] == "Nothing was changed. I cannot hear it."
    assert client.post(_url(project, f"/{made['id']}/apply")).status_code == 409


def test_the_model_gets_what_was_heard_and_still_frames(client, files, monkeypatch):
    project, _ = _project(client, files)
    sent = {}

    def ask(who, prompt, pictures, config, model=""):
        sent.update(prompt=prompt, pictures=pictures)
        return json.dumps({"summary": "Captions on", "ops": [{"op": "props", "clip": shot, "props": {"captions": "On"}}]}), {}

    monkeypatch.setattr(helper, "installed", lambda config=None: [{"id": "codex"}])
    monkeypatch.setattr(helper, "ask", ask)
    monkeypatch.setattr(recording, "hear", lambda path, info: {"words": [["pelican", 0.5]], "quiet": []})
    shot = client.get(f"/api/projects/{project['id']}").json()["tracks"][0]["clips"][0]["id"]
    made = client.post(_url(project), json={"base_revision": 2, "who": "codex", "request": "Add subtitles"}).json()
    _wait(client)
    assert client.get(_url(project, f"/{made['id']}")).json()["state"] == "ready"
    assert '["pelican", 500]' in sent["prompt"] and "clip.mp4" not in sent["prompt"]
    assert len(sent["pictures"]) == 2 and all(p[:2] == b"\xff\xd8" for p in sent["pictures"])


def test_frames_are_picked_where_the_picture_changes():
    looks = [bytes(4)] * 30 + [bytes([200] * 4)] + [bytes(4)] * 17
    picked = proposals._pick(looks)
    assert len(picked) == proposals.STILLS and {30, 31} <= set(picked) and picked == sorted(picked)
    assert proposals._pick(looks[:3]) == [0, 1, 2]


def test_only_a_studio_recording_sends_its_words(client, root, files):
    job = root / "made-up-clip"
    job.mkdir(parents=True)
    data = {"title": "Made up", "number": 0, "content_type": "post.reel.clip", "source": "abc", "clip": {}}
    (job / "job.json").write_text(json.dumps(data), encoding="utf-8")
    (job / "base.mp4").write_bytes(files["video"].read_bytes())
    (job / "heard.json").write_text(json.dumps({"words": [["pelican", 0.5]], "quiet": []}), encoding="utf-8")
    project = _new(client)
    asset = client.post(f"/api/projects/{project['id']}/assets/reference", json={"job": job.name}).json()
    saved = _save(client, project, tracks=_clips(project, _clip(asset))).json()
    assert '["pelican", 500]' in proposals.material(root, project["id"], saved, "Cut it")
    (job / "job.json").write_text(json.dumps({**data, "source": "another"}), encoding="utf-8")
    assert "pelican" not in proposals.material(root, project["id"], saved, "Cut it")
