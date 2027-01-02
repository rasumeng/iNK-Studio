"""The speaker cut out of a project's video, so that a graphic stands behind them. The model is made up."""

import hashlib
import io

import pytest

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_layers import _layer, _picture, _tracks
from test_projects import _clip, _import, _media, _new, _save, files  # noqa: F401
from test_sequence import _render, _video, _wait
from test_server import client  # noqa: F401

from ink import cutout, frame, projects, stock, words


@pytest.fixture
def red(tmp_path):
    return _media(tmp_path, "red.png", "-f", "lavfi", "-i", "color=red:size=320x320", "-frames:v", "1")


@pytest.fixture
def person(monkeypatch):
    """Somebody fills the left half of every frame."""
    def alpha(picture):
        import numpy as np
        out = np.zeros(picture.shape[:2])
        out[:, :picture.shape[1] // 2] = 1
        seen.append(picture.shape)
        return out

    seen = []
    monkeypatch.setattr(frame, "installed", lambda: True)
    monkeypatch.setattr(cutout, "model_path", lambda: "model")
    monkeypatch.setattr(cutout, "_load", lambda: alpha)
    return seen


def _near(a, b, most=12):
    return all(abs(x - y) <= most for x, y in zip(a, b))


def _project(client, files, picture=None, **more):
    project = _new(client, ratio="1:1")
    video, image = (_import(client, project, f).json() for f in (files["video"], picture or files["image"]))
    return _save(client, project, tracks=_tracks(
        project, [_clip(video, 0, 2000, fit="cover")], _layer(image, video, 500, end=1000, **more))).json(), video


def test_only_a_layer_that_fills_the_screen_can_be_behind(client, files):
    saved, video = _project(client, files, behind=True)
    assert saved["tracks"][1]["clips"][0]["behind"] is True
    plain, _ = _project(client, files, behind=False)
    assert "behind" not in plain["tracks"][1]["clips"][0]
    for bad in ({"behind": "yes"}, {"behind": True, "place": "Corner"}):
        layer = {**saved["tracks"][1]["clips"][0], "place": "Full", **bad}
        assert _save(client, saved, tracks=[saved["tracks"][0], {"kind": "layers", "clips": [layer]}]).status_code == 400


def test_the_speaker_is_drawn_over_a_layer_that_is_behind(client, files, red, person, tmp_path):
    front, _ = _project(client, files, red)
    behind, _ = _project(client, files, red, behind=True)
    covered = _video(client, _render(client, front, "preview"), tmp_path)
    view = _render(client, behind, "preview")
    assert view["state"] == "done", view["error"]
    video = _video(client, view, tmp_path)
    alone = _save(client, front, tracks=front["tracks"][:1]).json()
    bare = _picture(_video(client, _render(client, alone, "preview"), tmp_path), 1)
    over, stood = _picture(covered, 1), _picture(video, 1)
    assert any(not _near(bare(x, 270), over(x, 270)) for x in range(20, 260, 20))
    for y in (100, 270, 440):
        for x in range(20, 260, 20):
            assert _near(stood(x, y), bare(x, y))  # the speaker, not the layer
        for x in (340, 480):
            assert _near(stood(x, y), over(x, y))  # beside them the layer
    done = len(person)
    assert done == 30 + cutout.WARM - 1
    paper = _save(client, behind, style="collage").json()
    lined = _picture(_video(client, _render(client, paper, "preview"), tmp_path), 1)
    assert _near(lined(274, 270), (251, 248, 241), 30) and _near(lined(340, 270), over(340, 270))  # a white border
    assert len(person) == done
    _render(client, behind, "export")  # the same frames are not looked at again
    assert len(person) == done


def test_without_the_model_the_layer_is_in_front(client, files, red, monkeypatch, tmp_path):
    monkeypatch.setattr(cutout, "model_path", lambda: None)
    front, _ = _project(client, files, red)
    behind, _ = _project(client, files, red, behind=True)
    a, b = (_picture(_video(client, _render(client, p, "preview"), tmp_path), 1) for p in (front, behind))
    assert all(_near(a(x, 270), b(x, 270)) for x in (60, 200, 340, 480))


def test_a_cut_out_that_loses_the_face_is_not_used(client, files, person, red, monkeypatch, tmp_path):
    monkeypatch.setattr(frame, "faces", lambda model, picture: [(600.0, 180.0, 60.0, 0.9)])  # on the right, which is cut away
    front, _ = _project(client, files, red)
    behind, video = _project(client, files, red, behind=True)
    a, b = (_picture(_video(client, _render(client, p, "preview"), tmp_path), 1) for p in (front, behind))
    assert all(_near(a(x, 270), b(x, 270)) for x in (60, 200, 340, 480))
    url, ask = f"/api/projects/{behind['id']}/assets/{video['id']}/cutout", {"from_ms": 500, "to_ms": 1000}
    client.post(url, params=ask)
    _wait(client)
    said = client.get(url, params=ask).json()
    assert said["state"] == "error" and "cleanly" in said["error"]


def test_the_editor_gets_a_cut_out_stretch(client, files, person, monkeypatch, root):
    saved, video = _project(client, files, behind=True)
    url = f"/api/projects/{saved['id']}/assets/{video['id']}/cutout"
    ask = {"from_ms": 500, "to_ms": 1000}
    assert client.get(url, params=ask).json()["state"] == "none"
    assert client.get(url + "/video", params=ask).status_code == 404
    client.post(url, params=ask)
    _wait(client)
    ready = client.get(url, params=ask).json()
    assert ready["state"] == "ready" and client.get(ready["url"]).status_code == 200
    about = projects.inspect(cutout.shown(root, saved["id"], words.asset(root, saved["id"], video["id"]), 500, 1000))
    assert about["duration_ms"] == 500 and about["width"] % 4 == 0
    for bad in ({"from_ms": 900, "to_ms": 100}, {"from_ms": 0, "to_ms": 10_000_000}):
        assert client.post(url, params=bad).status_code == 400
    monkeypatch.setattr(cutout, "model_path", lambda: None)
    assert client.post(url, params={"from_ms": 0, "to_ms": 400}).json()["state"] == "missing"


def test_only_the_right_file_is_kept_as_the_model(monkeypatch, tmp_path):
    monkeypatch.setattr(cutout, "MODEL", tmp_path / "models" / "one.onnx")
    monkeypatch.setattr(cutout.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"made up"))
    with pytest.raises(ValueError):
        cutout.fetch()
    assert not cutout.MODEL.exists()
    monkeypatch.setattr(cutout, "SHA256", hashlib.sha256(b"made up").hexdigest())
    cutout.fetch()
    assert cutout.MODEL.read_bytes() == b"made up"


def test_a_picture_found_on_pixabay_becomes_media_of_the_project(client, files, monkeypatch):
    project = _new(client)
    url = f"/api/projects/{project['id']}/assets/stock"
    monkeypatch.setattr(stock, "_hits", {})
    assert client.post(url, json={"kind": "picture", "id": 7}).status_code == 400  # nothing searched yet
    monkeypatch.setattr(stock, "fetch", lambda kind, hit: (files["image"].read_bytes(), "https://pixabay.com/photos/made-up-7/"))
    added = client.post(url, json={"kind": "picture", "id": 7}).json()
    assert added["kind"] == "image" and added["source"] == {"type": "import", "page": "https://pixabay.com/photos/made-up-7/"}
    assert client.get("/api/projects/capabilities").json()["stock"] is False
