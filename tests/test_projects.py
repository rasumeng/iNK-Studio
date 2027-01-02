import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_server import TOKEN, client  # noqa: F401

from ink import jobs, projects, server, vault
from ink.reel import find_ffmpeg

WORDS = "  Two  spaces, a tab\t, “curly” quotes — and é.\n\nA wrod kept as typed.\r\nEnd \n"


def _media(folder, name, *args):
    out = Path(folder) / name
    subprocess.run([find_ffmpeg(), "-v", "error", "-y", *args, str(out)], check=True)
    return out


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    """Tiny made-up media."""
    folder = tmp_path_factory.mktemp("media")
    picture = ("-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=2")
    tone = ("-f", "lavfi", "-i", "sine=duration=2")
    return {
        "video": _media(folder, "clip.mp4", *picture, *tone, "-shortest", "-pix_fmt", "yuv420p"),
        "audio": _media(folder, "tone.wav", *tone),
        "image": _media(folder, "card.png", *picture, "-frames:v", "1"),
    }


def _new(client, **payload):
    r = client.post("/api/projects", json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _import(client, project, path, name=None):
    return client.post(f"/api/projects/{project['id']}/assets", params={"name": name or path.name},
                       content=path.read_bytes())


def _save(client, project, base=None, **changes):
    body = {k: project[k] for k in ("name", "ratio", "tracks")} | changes
    return client.put(f"/api/projects/{project['id']}",
                      json={"base_revision": project["revision"] if base is None else base, **body})


def _clips(project, *clips):
    return [{"id": project["tracks"][0]["id"], "kind": "sequence", "clips": list(clips)}]


def _clip(asset=None, start=0, end=1000, **props):
    return {"asset_id": asset and asset["id"], "in_ms": start, "out_ms": end, "props": props}


def test_a_clip_saved_before_a_setting_existed_has_its_default(client, root):
    project = _new(client)
    saved = _save(client, project, tracks=_clips(project, _clip(None, text="A made-up line."))).json()
    path = root / ".projects" / project["id"] / "revisions" / "000002.json"
    old = json.loads(path.read_text(encoding="utf-8"))
    del old["tracks"][0]["clips"][0]["props"]["captions"]
    path.write_text(json.dumps(old), encoding="utf-8")
    assert client.get(f"/api/projects/{project['id']}").json()["tracks"] == saved["tracks"]


def test_the_timeline_gets_small_pictures_of_a_video(client, root, files):
    project = _new(client)
    video = _import(client, project, files["video"]).json()
    sound = _import(client, project, files["audio"]).json()
    url = f"/api/projects/{project['id']}/assets/{video['id']}/thumb"
    for at in (0, 1500, 10**9):
        r = client.get(url, params={"at_ms": at})
        assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"
    assert len(list((root / ".projects" / project["id"] / "thumbs").iterdir())) == 2  # one for each second
    assert client.get(url.replace(video["id"], sound["id"])).status_code == 404


def test_save_split_reorder_and_reopen_after_a_restart(client, root, files):
    project = _new(client, name="Made-up cut", ratio="9:16")
    video = _import(client, project, files["video"]).json()
    assert video["kind"] == "video" and video["width"] == 320 and video["height"] == 180
    assert 1900 <= video["duration_ms"] <= 2100 and video["status"] == "ok" and "file" not in video

    first = _save(client, project, tracks=_clips(project, _clip(video, 0, 1500, scale=130),
                                                 _clip(None, 0, 5000, text=WORDS))).json()
    assert first["revision"] == 2
    [one, card] = first["tracks"][0]["clips"]
    assert card["asset_id"] is None and card["props"]["text"] == WORDS and card["props"]["fade_ms"] == 600

    # split the first shot at 700 ms and move the card to the front; the editor names the new half
    halves = [{**one, "out_ms": 700}, {**one, "id": "c_secondhalf01", "in_ms": 700}]
    second = _save(client, first, tracks=_clips(first, card, *halves)).json()
    assert second["revision"] == 3

    with TestClient(server.create_app(cfg(), token=TOKEN), headers={"Authorization": f"Bearer {TOKEN}"}) as again:
        loaded = again.get(f"/api/projects/{project['id']}").json()
        assert loaded == second
        assert [c["id"] for c in loaded["tracks"][0]["clips"]] == [card["id"], one["id"], "c_secondhalf01"]
        assert loaded["tracks"][0]["clips"][0]["props"]["text"] == WORDS
        [row] = again.get("/api/projects").json()
        assert row["clips"] == 3 and row["duration_ms"] == 6500


def test_a_stale_save_changes_nothing_and_old_revisions_come_back(client, root):
    project = _new(client)
    mine = _save(client, project, name="Mine").json()
    r = _save(client, project, name="Theirs")
    assert r.status_code == 409 and r.json()["current_revision"] == 2
    assert client.get(f"/api/projects/{project['id']}").json()["name"] == "Mine"
    assert _save(client, mine).json()["revision"] == 2  # nothing changed, so no new revision

    base = f"/api/projects/{project['id']}"
    assert [r["revision"] for r in client.get(f"{base}/revisions").json()] == [2, 1]
    assert client.get(f"{base}/revisions/1").json()["name"] == "Untitled sequence"
    assert client.get(f"{base}/revisions/9").status_code == 404
    assert client.post(f"{base}/revisions/1/restore", json={"base_revision": 1}).status_code == 409
    back = client.post(f"{base}/revisions/1/restore", json={"base_revision": 2}).json()
    assert back["revision"] == 3 and back["name"] == "Untitled sequence"
    assert client.get(f"{base}/revisions/2").json()["name"] == "Mine"
    body = {k: project[k] for k in ("name", "ratio", "tracks")}
    assert client.put(base, json=body).status_code == 400  # no base_revision


@pytest.mark.parametrize("bad", [
    {"start": 500, "end": 520}, {"start": -1}, {"start": 0, "end": 99_000}, {"start": 0.5}, {"start": True},
    {"scale": 99}, {"volume": "50"}, {"motion": "Spin"}, {"color": "red"}, {"shadow": 1}, {"text": 7},
])
def test_bad_clips_are_refused(client, files, bad):
    project = _new(client)
    video = _import(client, project, files["video"]).json()
    r = _save(client, project, tracks=_clips(project, _clip(video, **bad)))
    assert r.status_code == 400 and r.json()["detail"]
    assert client.get(f"/api/projects/{project['id']}").json()["revision"] == 1


def test_bad_documents_are_refused(client):
    project = _new(client)
    other = _clip({"id": "a_0000000000000000"})
    assert _save(client, project, tracks=_clips(project, other)).status_code == 400
    assert _save(client, project, tracks=project["tracks"] * 2).status_code == 400
    twice = {**_clip(), "id": "c_usedtwice1"}
    assert _save(client, project, tracks=_clips(project, twice, twice)).status_code == 400
    assert _save(client, project, ratio="2:1").status_code == 400
    assert _save(client, project, name="x" * 81).status_code == 400
    broken = json.dumps({"base_revision": 1, **{k: project[k] for k in ("ratio", "tracks")}, "name": "\ud800"})
    assert client.put(f"/api/projects/{project['id']}", content=broken,
                      headers={"Content-Type": "application/json"}).status_code == 400
    assert client.post("/api/projects", json={"id": "p_1"}).status_code == 400
    assert client.get("/api/projects/p_0000000000000000").status_code == 404
    assert client.get("/api/projects/..").status_code == 404


def test_imports_play_in_ranges_and_junk_is_refused(client, files):
    project = _new(client)
    for kind, mime in [("video", "video/mp4"), ("audio", "audio/wav"), ("image", "image/png")]:
        asset = _import(client, project, files[kind], name=f"C:\\somewhere\\{files[kind].name}").json()
        assert (asset["kind"], asset["mime"], asset["name"]) == (kind, mime, files[kind].name)
        assert (asset["duration_ms"] is None) == (kind == "image")
        r = client.get(asset["url"])
        assert r.status_code == 200 and r.content == files[kind].read_bytes() and r.headers["content-type"] == mime
    r = client.get(asset["url"], headers={"Range": "bytes=0-3"})
    assert r.status_code == 206 and len(r.content) == 4

    base = f"/api/projects/{project['id']}/assets"
    for junk in (b"", b"just words", b"#EXTM3U\n#EXTINF:1,\nfile:///secret.ts\n", b"\x89PNG\r\n\x1a\nbroken"):
        assert client.post(base, params={"name": "x.mp4"}, content=junk).status_code == 415
    assert len(client.get(f"/api/projects/{project['id']}").json()["assets"]) == 3


def test_references_are_checked_and_may_go_missing(client, root, files, tmp_path, monkeypatch):
    project = _new(client)
    base = f"/api/projects/{project['id']}/assets/reference"
    watched = tmp_path / "videos"
    watched.mkdir()
    (watched / "talk.mp4").write_bytes(files["video"].read_bytes())
    client.app.state.config["video_dirs"] = [str(watched)]

    for wrong in ({"video": "../talk.mp4"}, {"video": str(watched / "talk.mp4")}, {"video": "https://example.com/a.mp4"},
                  {"job": "../x"}, {"job": "no-such-job"}, {"path": "talk.mp4"}, {}):
        assert client.post(base, json=wrong).status_code == 400, wrong
    asset = client.post(base, json={"video": "talk.mp4"}).json()
    assert asset["source"] == {"type": "video", "id": "talk.mp4"} and str(watched) not in json.dumps(asset)
    assert client.post(base, json={"video": "talk.mp4"}).json()["id"] == asset["id"]  # not twice
    assert client.get(asset["url"]).status_code == 200

    client.app.state.config["video_dirs"] = []  # the folder is no longer watched
    assert client.get(asset["url"]).status_code == 404
    client.app.state.config["video_dirs"] = [str(watched)]
    (watched / "talk.mp4").unlink()
    loaded = client.get(f"/api/projects/{project['id']}").json()
    assert loaded["assets"][0]["status"] == "missing"
    assert client.get(asset["url"]).status_code == 404
    assert _save(client, loaded, tracks=_clips(loaded, _clip(asset))).status_code == 200  # the cut is not lost


def test_a_recording_job_is_referenced_and_left_alone(client, root, files):
    job = root / "made-up-clip"
    job.mkdir(parents=True)
    data = {"title": "Made up", "number": 0, "content_type": jobs.CLIP, "source": "abc", "clip": {}}
    (job / "job.json").write_text(json.dumps(data), encoding="utf-8")
    project = _new(client)
    base = f"/api/projects/{project['id']}/assets/reference"
    assert client.post(base, json={"job": job.name}).status_code == 409  # not processed yet
    (job / jobs.BASE).write_bytes(files["video"].read_bytes())
    before = (job / "job.json").read_bytes()

    asset = client.post(base, json={"job": job.name}).json()
    assert asset["name"] == "Made up" and client.get(asset["url"]).status_code == 200
    assert (job / "job.json").read_bytes() == before and sorted(p.name for p in job.iterdir()) == ["base.mp4", "job.json"]
    assert [p.name for p in jobs._job_dirs(root)] == [job.name]  # a project is not a job
    assert vault.list_items(vault.vault_dir(cfg())) == []

    (job / "job.json").write_text(json.dumps({**data, "source": "another"}), encoding="utf-8")
    assert client.get(asset["url"]).status_code == 404  # another video took the name


def test_projects_need_the_token(fakes, root):
    with TestClient(server.create_app(cfg(), token=TOKEN)) as anon:
        for method, path in [("get", "/api/projects"), ("post", "/api/projects"), ("get", "/api/projects/capabilities"),
                             ("get", "/api/projects/p_0000000000000000/assets/a_0/media")]:
            assert getattr(anon, method)(path).status_code == 401
    assert not (root / ".projects").exists()


def test_a_save_tells_open_pages(client):
    assert client.get("/api/projects/capabilities").json()["schema"] == projects.SCHEMA
    before = client.worker.version
    _new(client)
    assert client.worker.version > before


def test_a_deleted_project_can_be_restored_until_it_is_removed_for_good(client, files, root):
    project = _new(client, name="Pelicans")
    video = _import(client, project, files["video"]).json()
    saved = _save(client, project, tracks=_clips(project, _clip(video, 0, 1500))).json()
    url, bin = f"/api/projects/{project['id']}", "/api/projects/deleted"
    part = client.post(f"{url}/tools/extract", json={"asset_id": video["id"], "in_ms": 0, "out_ms": 1000}).json()
    client.worker.progress[f"proposal:{project['id']}:x"] = {"state": "running"}
    assert client.delete(url).status_code == 409
    client.worker.progress.clear()
    assert client.delete(url).status_code == 200 and client.get(url).status_code == 404
    assert [p["id"] for p in client.get("/api/projects").json()] == [part["id"]]
    gone = client.get(bin).json()
    assert [p["name"] for p in gone] == ["Pelicans"] and gone[0]["bytes"] > files["video"].stat().st_size
    assert client.post(f"{bin}/{project['id']}/restore").status_code == 200
    assert client.get(url).json() == saved and client.get(bin).json() == []
    assert client.delete(f"{bin}/{project['id']}").status_code == 404  # only a deleted one is removed
    client.delete(url)
    assert client.delete(f"{bin}/{project['id']}").status_code == 200
    assert client.get(bin).json() == [] and not list((root / ".projects").rglob(f"*{project['id']}*"))
    assert client.get(f"/api/projects/{part['id']}/assets/{video['id']}/media").status_code == 200
    assert files["video"].is_file() and client.delete(f"{bin}/..").status_code in (404, 405)
