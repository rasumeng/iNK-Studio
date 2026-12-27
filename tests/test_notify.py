import json
import time

import pytest
from fastapi.testclient import TestClient

from test_clip import studio  # noqa: F401  (fixtures)
from test_jobs import cfg, fakes, root  # noqa: F401
from test_server import POEM_TEXT, TOKEN, settle

from ink import jobs, moments, notify, server

pytest.importorskip("pywebpush")


class Browser:
    """A made-up device: it signs up as a browser does and opens what is sent to it."""

    def __init__(self, name):
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from py_vapid import b64urlencode
        self.key, self.secret = ec.generate_private_key(ec.SECP256R1()), name[:1].encode() * 16
        public = self.key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        self.device = {"endpoint": f"https://web.push.apple.com/{name}", "expirationTime": None,
                       "keys": {"p256dh": b64urlencode(public), "auth": b64urlencode(self.secret)}}
        self.got, self.headers, self.status = [], [], 201

    def receive(self, data, headers):
        import http_ece
        self.headers.append(dict(headers))
        if self.status == 201:
            self.got.append(json.loads(http_ece.decrypt(data, private_key=self.key, auth_secret=self.secret)))
        return type("Answer", (), {"status_code": self.status, "text": "", "headers": {}})()


@pytest.fixture
def phone(monkeypatch):
    phone = Browser("phone")

    def post(url, data, headers, timeout):
        assert url == phone.device["endpoint"]
        return phone.receive(data, headers)
    monkeypatch.setattr("requests.post", post)
    monkeypatch.setattr(notify, "WAITS", (0, 0))
    monkeypatch.setattr(notify, "SLOW", 0)
    return phone


def start(run=None, token=TOKEN):
    app = server.create_app(cfg(), run=run, token=token)
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    client.worker = app.state.worker
    return client


def heard(phone, count):
    for _ in range(200):
        if len(phone.got) >= count:
            break
        time.sleep(0.01)
    time.sleep(0.05)  # one too many would be here by now
    assert len(phone.got) == count, phone.got
    return phone.got[-1] if phone.got else None


def test_a_device_signs_up_hears_about_a_post_and_signs_off(fakes, root, phone):
    client = start()
    assert len(client.get("/api/notify").json()["key"]) == 87
    assert client.post("/api/notify", json={"device": phone.device, "hello": True}).json() == {"on": True}
    assert heard(phone, 1)["title"] == "Notifications are on"
    slug = client.post("/api/jobs", json={"text": POEM_TEXT, "title": "Mirror"}).json()["slug"]
    settle(client)
    assert heard(phone, 2) == {"title": "Check a few words", "body": "Mirror", "url": f"/#/job/{slug}", "tag": slug}
    client.post(f"/api/jobs/{slug}/fixes", json={"fixes": {"wrod": "word"}})
    settle(client)
    assert heard(phone, 3)["title"] == "Your post is ready"
    sent = phone.headers[-1]
    assert sent["urgency"] == "high" and int(sent["ttl"]) > 0 and sent["authorization"].startswith("vapid t=")
    assert sent["authorization"] == phone.headers[0]["authorization"]  # one pass is kept, as Apple asks
    client.post("/api/notify/off", json={"endpoint": phone.device["endpoint"]})
    client.post(f"/api/jobs/{slug}/run")
    settle(client)
    heard(phone, 3)


def test_what_is_done_quickly_is_not_announced(fakes, root, phone, monkeypatch):
    monkeypatch.setattr(notify, "SLOW", 20)
    client = start()
    client.post("/api/notify", json={"device": phone.device})
    client.post("/api/jobs", json={"text": POEM_TEXT})
    settle(client)
    heard(phone, 0)


def test_a_failure_is_announced(fakes, root, phone):
    fakes["fail_render"] = True
    client = start()
    client.post("/api/notify", json={"device": phone.device})
    client.post("/api/jobs", json={"text": POEM_TEXT, "title": "Mirror"})
    settle(client)
    note = heard(phone, 1)
    assert note["title"] == "It stopped with an error" and note["body"] == "Mirror"


def test_clips_made_together_are_one_notification(fakes, studio, root, phone, monkeypatch):
    found = [{"start": 0.0, "end": 4.0, "why": ""}, {"start": 4.0, "end": 9.0, "why": ""}]
    monkeypatch.setattr(moments, "find", lambda *a: (found, False))
    client = start()
    client.post("/api/notify", json={"device": phone.device})
    slug = client.post("/api/clips?title=Rain", content=b"a video").json()["slug"]
    settle(client)
    assert heard(phone, 1)["title"] == "2 clips found"
    r = client.post(f"/api/jobs/{slug}/clips", json={"parts": [[0, 4], [4, 9]]})
    assert len(r.json()["jobs"]) == 2
    settle(client)
    assert heard(phone, 2) == {"title": "2 clips ready", "body": "From “Rain”", "url": f"/#/job/{slug}", "tag": slug}


def test_a_batch_with_failures_says_so():
    recording = {"slug": "talk", "title": "Talk"}
    ok, bad = {"state": "ready"}, {"state": "error"}
    note = notify.finished([ok, bad, ok], recording)
    assert note["title"] == "2 clips ready" and note["body"].endswith("1 stopped with an error.")
    assert notify.finished([bad, bad], recording)["title"] == "2 clips stopped with an error"


def test_work_cut_short_by_closing_the_studio_is_announced_once(fakes, root, phone):
    start().post("/api/notify", json={"device": phone.device})
    job = jobs.create_job(root, POEM_TEXT, "Mirror", "", {})
    (root / server.UNFINISHED).write_text(json.dumps([job.name, "gone", 7]), encoding="utf-8")
    start()
    note = heard(phone, 1)
    assert note["title"] == "The studio closed before it finished" and note["url"] == f"/#/job/{job.name}"
    client = start()
    heard(phone, 1)
    client.post(f"/api/jobs/{job.name}/run")
    settle(client)
    assert json.loads((root / server.UNFINISHED).read_text()) == []


def test_unfinished_work_is_written_down_while_it_runs(fakes, root):
    seen = []
    client = start(run=lambda job, config, on_stage: seen.append(json.loads((root / server.UNFINISHED).read_text())))
    slug = client.post("/api/jobs", json={"text": POEM_TEXT}).json()["slug"]
    settle(client)
    assert seen == [[slug]]


def test_only_real_push_services_are_ever_contacted(fakes, root, phone):
    client = start()
    for bad in ("http://web.push.apple.com/x", "https://127.0.0.1/x", "https://web.push.apple.com.evil.test/x",
                "https://evil.test/web.push.apple.com", "https://web.push.apple.com:8000/x"):
        assert client.post("/api/notify", json={"device": {**phone.device, "endpoint": bad}}).status_code == 400
    for bad in (None, {}, {**phone.device, "keys": {"p256dh": "x", "auth": "y"}}):
        assert client.post("/api/notify", json={"device": bad}).status_code == 400


def test_a_device_that_is_gone_or_unpaired_is_forgotten(fakes, root, phone):
    client = start()
    phone.status = 410
    assert client.post("/api/notify", json={"device": phone.device, "hello": True}).status_code == 502
    push = client.app.state.push
    assert push.devices() == []
    push.add(phone.device)
    assert len(notify.Push(root, TOKEN).devices()) == 1
    assert notify.Push(root, "a new token").devices() == []  # deleting the token unpairs every device
    with TestClient(client.app) as anon:
        assert anon.get("/api/notify").status_code == 401


def test_the_studio_works_without_the_package(fakes, root, monkeypatch):
    monkeypatch.setattr(notify, "installed", lambda: False)
    client = start()
    assert client.get("/api/notify").json() == {"key": ""}
    assert client.post("/api/notify", json={"device": {}}).status_code == 409
    client.post("/api/jobs", json={"text": POEM_TEXT})
    settle(client)
    assert client.get("/sw.js").headers["content-type"].startswith("text/javascript")
