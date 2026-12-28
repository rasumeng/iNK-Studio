import json

from test_clip import HEARD, WORDS, studio  # noqa: F401  (fixture)
from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_server import client, settle  # noqa: F401  (fixture)

from ink import clip, jobs


def test_videos_show_what_was_made_and_folders_can_be_watched(client, root, studio, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(jobs, "ROOT", tmp_path)  # config.json
    first, second = tmp_path / "first", tmp_path / "second"
    for place in (first, second):
        place.mkdir()
        (place / "talk.mp4").write_bytes(b"a video")
    client.app.state.config["videos_dir"] = str(first)

    seen = client.post("/api/videos/folders", json={"path": f'"{second}"'}).json()
    assert [f["count"] for f in seen["folders"]] == [1, 1]
    assert {v["state"] for v in seen["videos"]} == {"new"}
    other = next(v["id"] for v in seen["videos"] if ":" in v["id"])
    assert client.get("/api/videos/file", params={"id": other}).content == b"a video"
    assert client.get("/api/videos/file", params={"id": "../config.json"}).status_code == 404
    assert client.post("/api/videos/folders", json={"path": str(tmp_path / "none")}).status_code == 400

    slug = client.post("/api/videos", json={"id": other}).json()["slug"]
    settle(client)
    used = next(v for v in client.get("/api/videos").json()["videos"] if v["id"] == other)
    assert used["state"] in ("started", "clips") and [p["slug"] for p in used["made"]] == [slug]

    added = client.post("/api/videos/add", params={"name": "..\\x/new one.MP4"}, content=b"a video").json()
    assert added == {"name": "new one.mp4"} and (first / "new one.mp4").read_bytes() == b"a video"
    assert client.post("/api/videos/add?name=notes.txt", content=b"x").status_code == 400
    assert not list(first.glob("*.part"))

    left = client.post("/api/videos/folders/remove", json={"id": seen["folders"][1]["id"]}).json()
    assert [f["name"] for f in left["folders"]] == ["first"] and (second / "talk.mp4").exists()
    assert json.loads((tmp_path / "config.json").read_text())["video_dirs"] == [str(first)]
