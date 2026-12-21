import time

import pytest
from fastapi.testclient import TestClient

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)

from ink import server

TOKEN = "t" * 43
POEM_TEXT = "I wonder what the quiet mirror keeps.\nWrod by wrod I start again.\n\nThe page is blank.\n"


@pytest.fixture
def client(fakes, root):
    app = server.create_app(cfg(), token=TOKEN)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        c.worker = app.state.worker
        yield c


def settle(client):
    for _ in range(200):
        if client.worker.idle():
            return
        time.sleep(0.02)
    raise AssertionError("worker did not finish")


def test_api_needs_the_token(fakes, root):
    app = server.create_app(cfg(), token=TOKEN)
    with TestClient(app) as anon:
        assert anon.get("/api/health").status_code == 200
        assert anon.get("/api/jobs").status_code == 401
        assert anon.get("/api/jobs", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert anon.get("/pair?code=wrong").status_code == 401
        assert anon.get(f"/pair?token={TOKEN}").status_code == 401  # the token itself is not a code
        code = app.state.pairing.new_code()
        r = anon.get(f"/pair?code={code}", follow_redirects=False)
        assert r.status_code == 303 and "httponly" in r.headers["set-cookie"].lower()
        assert anon.get("/api/jobs").status_code == 200  # the cookie now pairs this client
        assert anon.get("/").status_code == 200


def test_a_pairing_code_works_once(fakes, root):
    app = server.create_app(cfg(), token=TOKEN)
    code = app.state.pairing.new_code()
    with TestClient(app) as first, TestClient(app) as second:
        assert first.get(f"/pair?code={code}", follow_redirects=False).status_code == 303
        r = second.get(f"/pair?code={code}", follow_redirects=False)
        assert r.status_code == 401 and "expired" in r.text
        assert second.get("/api/jobs").status_code == 401


def test_pairing_codes_expire():
    now = [100.0]
    pairing = server.Pairing(ttl=600, clock=lambda: now[0])
    old, fresh = pairing.new_code(), None
    now[0] += 601
    fresh = pairing.new_code()
    assert not pairing.redeem(old)
    assert pairing.redeem(fresh) and not pairing.redeem(fresh)
    assert not pairing.redeem(None) and not pairing.redeem("")


def test_qr_prints(capsys):
    import io
    out = io.StringIO()
    server.print_qr("https://laptop.example.ts.net/pair?code=abc", out=out)
    assert len(out.getvalue().splitlines()) > 10


def test_poem_to_vault(client):
    r = client.post("/api/jobs", json={"text": POEM_TEXT})
    assert r.status_code == 200
    slug = r.json()["slug"]
    assert r.json()["title"] == "I wonder what the quiet mirror keeps"
    settle(client)
    job = client.get(f"/api/jobs/{slug}").json()
    assert job["state"] == "needs you" and job["unsure"][0]["word"] == "wrod"
    assert client.post(f"/api/jobs/{slug}/approve").status_code == 409

    r = client.post(f"/api/jobs/{slug}/fixes", json={"fixes": {"wrod": "word"}})
    assert r.status_code == 200
    settle(client)
    job = client.get(f"/api/jobs/{slug}").json()
    assert job["state"] == "ready" and job["slides"] and job["caption"]
    assert client.get(f"/api/jobs/{slug}/slides/{job['slides'][0]}").status_code == 200

    item = client.post(f"/api/jobs/{slug}/approve").json()
    assert item["slide_files"] == job["slides"]
    assert client.get(f"/api/jobs/{slug}").json()["state"] == "approved"
    listed = client.get("/api/vault").json()
    assert [i["id"] for i in listed] == [item["id"]]
    full = client.get(f"/api/vault/{item['id']}").json()
    assert full["caption"] == job["caption"] and full["songs"] == job["songs"]
    assert client.get(f"/api/vault/{item['id']}/slides/01.png").status_code == 200
    assert client.post(f"/api/vault/{item['id']}/posted", json={"posted": True}).json()["posted"] is True


def test_keep_as_written_clears_the_question(client):
    slug = client.post("/api/jobs", json={"text": POEM_TEXT, "title": "Mirror"}).json()["slug"]
    settle(client)
    client.post(f"/api/jobs/{slug}/fixes", json={"fixes": {"wrod": "wrod"}})
    settle(client)
    assert client.get(f"/api/jobs/{slug}").json()["state"] == "ready"


@pytest.mark.parametrize("payload, code", [({"text": ""}, 400), ({"text": 5}, 400),
                                           ({"text": "x" * 20_001}, 413)])
def test_bad_poems_are_refused(client, payload, code):
    assert client.post("/api/jobs", json=payload).status_code == code


def test_bad_fixes_and_paths_are_refused(client):
    slug = client.post("/api/jobs", json={"text": POEM_TEXT, "title": "Mirror"}).json()["slug"]
    settle(client)
    assert client.post(f"/api/jobs/{slug}/fixes", json={"fixes": {"a": ""}}).status_code == 400
    assert client.post(f"/api/jobs/{slug}/fixes", json={"fixes": []}).status_code == 400
    assert client.get(f"/api/jobs/{slug}/slides/..%2Fjob.json").status_code == 404
    assert client.get(f"/api/jobs/{slug}/slides/job.json").status_code == 404
    assert client.get("/api/jobs/..%2F..%2Fetc").status_code == 404
    assert client.get("/api/vault/nope").status_code == 404


def test_a_failed_run_is_reported(client, fakes):
    fakes["fail_render"] = True
    slug = client.post("/api/jobs", json={"text": "One line.\nTwo lines.\n", "title": "Broken"}).json()["slug"]
    settle(client)
    job = client.get(f"/api/jobs/{slug}").json()
    assert job["state"] == "error" and "browser missing" in job["progress"]["error"]


def test_token_is_made_once(tmp_path):
    first = server.load_token(tmp_path)
    assert len(first) >= 32 and server.load_token(tmp_path) == first


def test_slides_are_cached_by_version(client):
    slug = client.post("/api/jobs", json={"text": POEM_TEXT, "title": "Mirror"}).json()["slug"]
    settle(client)
    client.post(f"/api/jobs/{slug}/fixes", json={"fixes": {"wrod": "word"}})
    settle(client)
    job = client.get(f"/api/jobs/{slug}").json()
    rev = job["slide_rev"]
    assert rev
    url = f"/api/jobs/{slug}/slides/{job['slides'][0]}"
    assert "immutable" in client.get(f"{url}?v={rev}").headers["cache-control"]
    plain = client.get(url)
    assert plain.headers["cache-control"] == "private, no-cache" and plain.headers.get("etag")
    assert client.get("/api/jobs").headers["cache-control"] == "no-store"  # data is never cached

    client.post(f"/api/jobs/{slug}/fixes", json={"fixes": {"wrod": "wrod"}})
    settle(client)
    assert client.get(f"/api/jobs/{slug}").json()["slide_rev"] != rev  # redrawn slides get new URLs


def test_request_changes_reruns(client):
    slug = client.post("/api/jobs", json={"text": POEM_TEXT, "title": "Mirror"}).json()["slug"]
    settle(client)
    client.post(f"/api/jobs/{slug}/fixes", json={"fixes": {"wrod": "word"}})
    settle(client)
    job = client.get(f"/api/jobs/{slug}").json()
    assert job["units"] and job["starts"][0] == 0 and job["splitter"] == "rules"
    r = client.post(f"/api/jobs/{slug}/changes", json={"breaks": [0, 1], "caption": "Mine."})
    assert r.status_code == 200
    settle(client)
    job = client.get(f"/api/jobs/{slug}").json()
    assert job["starts"] == [0, 1] and job["splitter"] == "author"
    assert job["caption"] == "Mine.\n" and job["own_caption"] and job["state"] == "ready"
    assert client.post(f"/api/jobs/{slug}/changes", json={}).status_code == 400
    assert client.post(f"/api/jobs/{slug}/changes", json={"breaks": "0,1"}).status_code == 400
    assert client.post(f"/api/jobs/{slug}/changes", json={"text": "new words"}).status_code == 400


def test_page_and_server_agree_on_the_api_version(client):
    import re
    assert client.get("/api/health").json()["api"] == server.API_VERSION
    js = (server.WEB / "app.js").read_text(encoding="utf-8")
    assert int(re.search(r"const API_VERSION = (\d+);", js).group(1)) == server.API_VERSION


def test_retype_a_slide(client):
    slug = client.post("/api/jobs", json={"text": POEM_TEXT, "title": "Mirror"}).json()["slug"]
    settle(client)
    client.post(f"/api/jobs/{slug}/fixes", json={"fixes": {"wrod": "word"}})
    settle(client)
    r = client.post(f"/api/jobs/{slug}/changes", json={"slide_text": {"0": "a\nb"}})
    assert r.status_code == 200
    settle(client)
    job = client.get(f"/api/jobs/{slug}").json()
    assert job["slide_texts"][0] == "a\nb" and job["edited_slides"] == [0] and job["state"] == "ready"
    assert client.post(f"/api/jobs/{slug}/changes", json={"slide_text": "a"}).status_code == 400
