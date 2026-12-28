import base64
import hashlib
import json
import socket
import struct
import threading

import pytest

from test_clip import studio  # noqa: F401  (fixture)
from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_server import client, settle  # noqa: F401  (fixture)

from ink import clip, jobs, live, moments, usual

CAROUSEL, CARD, SCENE = jobs.CAROUSEL, jobs.SINGLE, jobs.SCENE


@pytest.fixture
def obs(monkeypatch, tmp_path):
    """An OBS that records whatever the test says."""
    state = {"on": False, "seconds": 0.0, "asked": []}

    def ask(request):
        state["asked"].append(request)
        if state.get("gone"):
            raise live.Problem("off")
        if request == "GetRecordStatus":
            return {"outputActive": state["on"], "outputPaused": False, "outputDuration": state["seconds"] * 1000}
        if request == "StartRecord":
            state["on"] = True
        if request == "StopRecord":
            state["on"] = False
            return {"outputPath": str(tmp_path / "rec.mkv")}
        return {"recordDirectory": str(tmp_path)}
    monkeypatch.setattr(live, "ask", ask)
    monkeypatch.setattr(live, "WAITS", (0,))
    return state


def test_marks_become_the_first_clips(client, root, obs, studio, tmp_path, monkeypatch):  # noqa: F811
    talk = [[w, i * 1.0 + (i // 40) * 2] for i, w in enumerate(["We", "grow", "food", "here."] * 40)]
    monkeypatch.setattr(clip, "make_base", lambda s, o: o.write_bytes(b"b") and {"seconds": 170.0, "sound": True, "hdr": False})
    monkeypatch.setattr(clip, "hear", lambda base, info: {"words": talk, "quiet": []})
    assert client.get("/api/live").json()["state"] == "ready"
    assert client.post("/api/live/mark").status_code == 409
    assert client.post("/api/live/start").json()["state"] == "recording"
    for obs["seconds"] in (50.0, 51.0, 120.0, 140.0):  # the second is a double tap
        seen = client.post("/api/live/mark").json()
    assert seen["marks"] == [50.0, 120.0, 140.0]
    assert client.post("/api/live/unmark").json()["marks"] == [50.0, 120.0]
    (tmp_path / "rec.mkv").write_bytes(b"a video")
    job = client.post("/api/live/finish", json={"title": "Live talk"}).json()
    settle(client)
    found = client.get(f"/api/jobs/{job['slug']}/clips").json()["clips"]
    assert [c["why"] for c in found[:2]] == [moments.MARKED] * 2 and found[0]["part"][1] >= 50
    assert (tmp_path / "rec.mkv").exists() and client.get("/api/live").json()["state"] == "ready"


def test_a_recording_stopped_in_obs_is_found(client, obs, studio, tmp_path):  # noqa: F811
    obs.update(on=True, seconds=30.0)
    client.post("/api/live/mark")
    obs["on"] = False
    assert client.get("/api/live").json()["state"] == "stopped"
    (tmp_path / "notes.txt").write_text("x")
    assert "not in the folder" in client.post("/api/live/finish", json={}).json()["detail"]
    (tmp_path / "2026-12-27.mkv").write_bytes(b"a video")
    job = client.post("/api/live/finish", json={}).json()
    assert job["title"].startswith("Recording ")
    settle(client)
    assert client.post("/api/live/finish", json={}).status_code == 409


def test_marks_of_an_older_recording_are_not_mixed_in(root, obs):  # noqa: F811
    root.mkdir(parents=True, exist_ok=True)
    live._save(root, {"since": 1000.0, "marks": [500.0]})
    obs.update(on=True, seconds=20.0)
    assert live.mark(root)["marks"] == [20.0]
    obs["gone"] = True
    seen = live.status(root)
    assert seen["state"] == "off" and "WebSocket" in seen["problem"] and seen["marks"] == [20.0]
    live.forget(root)
    assert live._load(root) is None


class FakeObs:
    """The start of a WebSocket conversation as OBS holds it, with a password."""

    def __init__(self, password):
        self.password, self.server = password, socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self.talk, daemon=True).start()

    def send(self, line, message):
        body = json.dumps(message).encode()
        line.sendall(b"\x81" + (bytes([len(body)]) if len(body) < 126 else b"\x7e" + struct.pack(">H", len(body))) + body)

    def receive(self, stream):
        size = stream.read(2)[1] & 127
        size = struct.unpack(">H", stream.read(2))[0] if size == 126 else size
        mask, body = stream.read(4), stream.read(size)
        return json.loads(bytes(b ^ mask[i % 4] for i, b in enumerate(body)))

    def talk(self):
        line, _ = self.server.accept()
        stream, key = line.makefile("rb"), b""
        while (row := stream.readline()) != b"\r\n":
            if row.lower().startswith(b"sec-websocket-key:"):
                key = row.split(b":", 1)[1].strip()
        accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        line.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        self.send(line, {"op": 0, "d": {"rpcVersion": 1, "authentication": {"challenge": "c", "salt": "s"}}})
        given = self.receive(stream)["d"]["authentication"]
        half = base64.b64encode(hashlib.sha256((self.password + "s").encode()).digest()).decode()
        if given != base64.b64encode(hashlib.sha256((half + "c").encode()).digest()).decode():
            line.sendall(b"\x88\x02\x0f\xa9")  # closed, as OBS does on a wrong password
            line.close()
            return
        self.send(line, {"op": 2, "d": {"negotiatedRpcVersion": 1}})
        asked = self.receive(stream)["d"]
        self.send(line, {"op": 7, "d": {"requestId": "ink", "requestStatus": {"result": asked["requestType"] == "GetRecordStatus",
                                        "code": 100, "comment": "not now"}, "responseData": {"outputActive": True}}})


def test_the_studio_speaks_to_obs(monkeypatch):
    pytest.importorskip("websocket")
    port = {}
    monkeypatch.setattr(live, "_settings", lambda: (port["now"], "secret"))
    port["now"] = FakeObs("secret").port
    assert live.ask("GetRecordStatus") == {"outputActive": True}
    port["now"] = FakeObs("secret").port
    with pytest.raises(live.Problem, match="not now"):
        live.ask("StartRecord")
    port["now"] = FakeObs("changed").port
    with pytest.raises(live.Problem, match="password"):
        live.ask("GetRecordStatus")
    with socket.create_server(("127.0.0.1", 0)) as closed:
        port["now"] = closed.getsockname()[1]
    with pytest.raises(live.Problem, match="WebSocket server"):
        live.ask("GetRecordStatus")


def test_the_password_comes_from_the_settings_of_obs(monkeypatch, tmp_path):
    monkeypatch.setattr(live.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert live._settings() == (4455, "")
    place = tmp_path / "obs-studio" / "plugin_config" / "obs-websocket"
    place.mkdir(parents=True)
    (place / "config.json").write_text('{"server_port": 4460, "server_password": "abc", "auth_required": true}')
    assert live._settings() == (4460, "abc")


# One text in several formats, and the usual look

def test_the_same_words_become_several_posts(client, root):  # noqa: F811
    text = "The rain stayed all week. " + "We planted the beans in the mud and hoped for sun. " * 9
    made = client.post("/api/posts", json={"text": text, "title": "Rain", "formats": [CAROUSEL, CARD, SCENE]}).json()
    assert "jobs" in made, made
    made = made["jobs"]
    settle(client)
    assert [j["content_type"] for j in made] == [CAROUSEL, CARD, SCENE]
    card = (root / made[1]["slug"] / "original.txt").read_text().strip()
    assert card in text and len(card) <= jobs.MAX_CARD  # one line of it, as it was written
    before = sorted(p.name for p in root.iterdir())
    again = client.post("/api/posts", json={"text": text, "title": "Rain", "formats": [jobs.REEL, CARD]})
    assert again.status_code == 409 and sorted(p.name for p in root.iterdir()) == before  # all or none
    for bad in ([], ["post.nothing"], [CARD, CARD], "x", [1]):
        assert client.post("/api/posts", json={"text": "Hi there.", "formats": bad}).status_code == 400


def test_a_new_video_starts_with_the_usual_look(client, root, studio):  # noqa: F811
    assert client.get("/api/usual").json() == usual.STUDIO
    assert client.post("/api/usual", json={"style": "punchy", "place": "high"}).json()["captions"] is True
    for bad in ({"style": "loud"}, {"place": "left"}, {"captions": 1}, {"more": 1}, {"fill": None}):
        assert client.post("/api/usual", json=bad).status_code == 400
    slug = client.post("/api/clips?title=Tips", content=b"a video").json()["slug"]
    settle(client)
    seen = client.get(f"/api/jobs/{slug}").json()["clip"]
    assert seen["style"] == "punchy" and seen["place"] == "high" and seen["suggested"] != "punchy"
    client.post("/api/usual", json={"style": None})
    assert client.get(f"/api/jobs/{slug}").json()["clip"]["style"] == "punchy"  # only new ones change
    (root / usual.FILE).write_text("broken")
    assert client.get("/api/usual").json() == usual.STUDIO
