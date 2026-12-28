import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from ink import buffer, jobs
from ink.server import create_app
from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_server import settle

KEY = "k3y-secret"


@pytest.fixture
def buf(monkeypatch, tmp_path):
    """A stand-in for Buffer that keeps what it was sent."""
    calls = {"posts": [], "uploads": 0, "fail": None}

    def request(url, key, data, headers):
        assert key == KEY
        if url == buffer.UPLOADS:
            calls["uploads"] += 1
            return {"id": f"asset{calls['uploads']}", "status": "ready"}
        body = json.loads(data)
        if "organizations" in body["query"]:
            return {"data": {"account": {"organizations": [{"id": "org"}]}}}
        if "channels(" in body["query"]:
            return {"data": {"channels": [{"id": "tt", "service": "tiktok", "name": "made_up"},
                                          {"id": "ig", "service": "instagram", "name": "made_up"},
                                          {"id": "x", "service": "twitter", "name": "other"}]}}
        if calls["fail"]:
            raise calls["fail"]
        calls["posts"].append(body["variables"]["input"])
        return {"data": {"createPost": {"__typename": "PostActionSuccess", "post": {"id": "p1", "dueAt": None}}}}

    monkeypatch.setattr(buffer, "_request", request)
    monkeypatch.setattr(jobs, "ROOT", tmp_path)
    return calls


@pytest.fixture
def studio(fakes, root, buf):
    app = create_app(cfg(), token="t" * 43)
    with TestClient(app, headers={"Authorization": "Bearer " + "t" * 43}) as client:
        client.worker = app.state.worker
        yield client


def approved(client):
    slug = client.post("/api/jobs", json={"text": "A line made for this test,\nand one more after it."}).json()["slug"]
    settle(client)
    return client.post(f"/api/jobs/{slug}/approve").json()["id"]


def test_the_key_is_checked_saved_and_never_sent_back(studio, tmp_path):
    assert studio.get("/api/buffer").json() == {"key": False, "channels": [], "error": ""}
    state = studio.post("/api/buffer/key", json={"key": KEY}).json()
    assert [c["id"] for c in state["channels"]] == ["tt", "ig"] and KEY not in json.dumps(state)
    assert json.loads((tmp_path / "config.json").read_text())["buffer_key"] == KEY


def test_a_post_is_sent_once_with_its_slides_and_caption(studio, buf, root):
    studio.post("/api/buffer/key", json={"key": KEY})
    item = approved(studio)
    assert buf["posts"] == []  # approving sends nothing
    url = f"/api/vault/{item}/send"
    assert studio.post(url, json={"channel": "ig"}).status_code == 200
    post = buf["posts"][0]
    assert post["channelId"] == "ig" and post["mode"] == "shareNow" and post["schedulingType"] == "automatic"
    assert len(post["assets"]) == buf["uploads"] > 0 and post["metadata"]["instagram"]["type"] == "post"
    assert studio.get(f"/api/vault/{item}").json()["posted"]
    assert studio.post(url, json={"channel": "ig"}).status_code == 400  # a second press
    assert studio.post(url, json={"channel": "ig", "again": True}).status_code == 200
    assert "made_up" not in (root / buffer.LOG).read_text()  # ids only, no handles


def test_a_scheduled_post_and_a_silent_buffer(studio, buf):
    studio.post("/api/buffer/key", json={"key": KEY})
    item = approved(studio)
    url = f"/api/vault/{item}/send"
    assert studio.post(url, json={"channel": "tt", "when": "at", "due": "2001-01-01T00:00:00Z"}).status_code == 400
    due = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert studio.post(url, json={"channel": "tt", "when": "at", "due": due, "remind": True}).status_code == 200
    assert buf["posts"][0]["mode"] == "customScheduled" and buf["posts"][0]["dueAt"].endswith("Z")
    assert not studio.get(f"/api/vault/{item}").json()["posted"]
    buf["fail"] = buffer.Unsure("no answer")
    answer = studio.post(url, json={"channel": "ig"})
    assert answer.status_code == 400 and "buffer.com" in answer.json()["detail"]
    assert studio.get("/api/sends").json()[item][-1]["unsure"]  # a retry has to be confirmed


def test_only_the_laptop_gets_a_pairing_code_or_stops_the_studio(studio):
    phone = TestClient(studio.app, cookies={"ink_token": "t" * 43})
    for path in ("/api/pair-code", "/api/quit"):
        assert phone.post(path).status_code == 403
    assert studio.post("/api/pair-code").json()["code"]
    stopped = []
    studio.app.state.stop = lambda: stopped.append(True)
    assert studio.post("/api/quit").status_code == 200 and stopped
