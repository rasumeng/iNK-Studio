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
    assert abs(job["changed"] - time.time()) < 300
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
    assert full["text"].startswith("I wonder what the quiet mirror keeps")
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
    assert job["writing"].endswith("\n\nThe page is blank.")  # stanza gaps are kept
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


def add(client, name, handle=""):
    r = client.post("/api/profile/accounts", json={"name": name, "platform": "instagram", "handle": handle})
    assert r.status_code == 200
    return r.json()["accounts"][-1]["id"]


def finished(client, **payload):
    slug = client.post("/api/jobs", json=payload).json()["slug"]
    settle(client)
    return client.get(f"/api/jobs/{slug}").json()


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/profile"), ("POST", "/api/profile/accounts"), ("POST", "/api/profile/accounts/a"),
    ("DELETE", "/api/profile/accounts/a"), ("POST", "/api/profile/default")])
def test_the_profile_needs_the_token(fakes, root, method, path):
    with TestClient(server.create_app(cfg(), token=TOKEN)) as anon:
        assert anon.request(method, path, json={"name": "One", "platform": "tiktok"}).status_code == 401
    assert not (root / "profile.json").exists()


def test_profile_endpoints(client):
    assert client.get("/api/profile").json() == {"accounts": [], "default": None}
    a, b = add(client, "Page one", "@made.up"), add(client, "Page two")
    assert client.get("/api/profile").json()["accounts"][0]["handle"] == "made.up"
    assert client.post("/api/profile/default", json={"id": b}).json()["default"] == b
    r = client.post(f"/api/profile/accounts/{a}", json={"platform": "tiktok", "handle": ""})
    assert r.json()["accounts"][0] == {"id": a, "name": "Page one", "platform": "tiktok", "handle": ""}
    assert client.delete(f"/api/profile/accounts/{b}").json()["default"] == a

    assert client.post("/api/profile/accounts", json={"name": "New", "platform": "fax"}).status_code == 400
    assert client.post("/api/profile/accounts", json={"platform": "tiktok"}).status_code == 400
    assert client.post(f"/api/profile/accounts/{a}", json={"name": ""}).status_code == 400
    assert client.post("/api/profile/accounts/nope", json={"name": "X"}).status_code == 404
    assert client.delete("/api/profile/accounts/nope").status_code == 404
    assert client.post("/api/profile/default", json={}).status_code == 404


def test_new_posts_use_the_default_account(client):
    text = "One line.\nTwo lines.\n"
    assert finished(client, text=text, title="Before")["account"] == ""
    add(client, "Page one")
    b = add(client, "Page two")
    assert finished(client, text=text, title="Default")["account"] == "Page one"
    assert finished(client, text=text, title="Chosen", account=b)["account"] == "Page two"
    assert client.post("/api/jobs", json={"text": text, "title": "Bad", "account": "nope"}).status_code == 400
    client.delete(f"/api/profile/accounts/{b}")
    assert client.get("/api/jobs/chosen").json()["account"] == ""


def test_a_handle_never_leaves_the_profile(client):
    account = add(client, "Page one", "@secret.made.up")
    job = finished(client, text="One line.\nTwo lines.\n", title="Quiet")
    replies = [client.get("/api/jobs"), client.get("/api/jobs/quiet"), client.post("/api/jobs/quiet/approve")]
    item = replies[-1].json()
    replies += [client.get("/api/vault"), client.get(f"/api/vault/{item['id']}"),
                client.post(f"/api/vault/{item['id']}/posted", json={"posted": True})]
    for r in replies:
        assert r.status_code == 200 and "secret.made.up" not in r.text
    assert job["account"] == item["account"] == replies[4].json()["account"] == "Page one"
    assert replies[5].json()["account"] == "Page one"
    assert account not in replies[4].text  # the label is shown, not the id


def test_a_damaged_profile_does_not_break_the_other_screens(client, root):
    account = add(client, "Page one")
    finished(client, text="One line.\nTwo lines.\n", title="Quiet")
    item = client.post("/api/jobs/quiet/approve").json()
    (root / "profile.json").write_text("{broken", encoding="utf-8")
    assert client.get("/api/profile").status_code == 400
    assert client.post("/api/profile/accounts", json={"name": "New", "platform": "tiktok"}).status_code == 400
    assert [j["account"] for j in client.get("/api/jobs").json()] == [""]
    assert client.get("/api/jobs/quiet").json()["account"] == ""
    assert client.get(f"/api/vault/{item['id']}").json()["account"] == ""
    assert finished(client, text="Another line.\n", title="Still works")["state"] == "ready"
    r = client.post("/api/jobs", json={"text": "A line.\n", "title": "Asked", "account": account})
    assert r.status_code == 400
    assert (root / "profile.json").read_text(encoding="utf-8") == "{broken"


def test_job_view_defaults_to_a_carousel(client):
    job = finished(client, text="The quiet mirror keeps what I forgot.\nTwo lines.\n", title="Plain")
    assert job["content_type"] == "post.carousel.text" and job["template"] == "ivory"
    assert job["quote"] == "The quiet mirror keeps what I forgot." and job["caption_by"] == "template"


def test_make_a_card(client, monkeypatch):
    from ink import card

    def fake_card(units, out_dir, template, signature="", signature_image=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "01.png").write_bytes(template.encode())

    monkeypatch.setattr(card, "render_card", fake_card)
    single = {"content_type": "post.single", "template": "midnight"}
    job = finished(client, text="One quiet line.\n", title="Quiet", **single)
    assert job["slug"] == "quiet-card" and job["number"] == 0 and job["state"] == "ready"
    assert job["content_type"] == "post.single" and job["template"] == "midnight" and job["slides"] == ["01.png"]

    r = client.post("/api/jobs/quiet-card/changes", json={"template": "ivory"})
    assert r.status_code == 200
    settle(client)
    assert client.get("/api/jobs/quiet-card").json()["template"] == "ivory"
    assert client.get("/api/jobs/quiet-card/slides/01.png").content == b"ivory"
    assert client.post("/api/jobs/quiet-card/changes", json={"template": 5}).status_code == 400
    assert client.post("/api/jobs/quiet-card/changes", json={"breaks": [0]}).status_code == 400
    item = client.post("/api/jobs/quiet-card/approve").json()
    assert item["content_type"] == "post.single" and item["template"] == "ivory"

    for bad in ({"text": "x" * 401}, {"content_type": "post.reel"}, {"content_type": ["post.single"]},
                {"template": "neon"}):
        r = client.post("/api/jobs", json={"text": "A line.\n", "title": "Bad", **single, **bad})
        assert r.status_code == 400


def test_preview_and_arrange(client, monkeypatch):
    from ink import look

    def render_look(pages, out_dir, look=None, template="ivory", single=False):
        (out_dir / "01.png").write_bytes(b"arranged")

    monkeypatch.setattr(look, "render_look", render_look)
    slug = finished(client, text="The quiet mirror keeps what I forgot.\nTwo lines.\n", title="Plain")["slug"]
    url = f"/api/jobs/{slug}"
    out = client.post(f"{url}/preview", json={"title": "Fresh", "look": {"0": {"text": {"y": 30}}}}).json()
    assert out["pages"][0]["title"] == "Fresh" and out["look"] == {"0": {"text": {"y": 30}}}
    assert client.get(url).json()["title"] == "Plain" and client.get(url).json()["look"] == {}
    for bad in ({"look": []}, {"look": {"0": {"text": {"size": 9}}}}, {"title": ""}):
        assert client.post(f"{url}/preview", json=bad).status_code == 400
        assert client.post(f"{url}/changes", json=bad).status_code == 400
    assert client.post(f"{url}/changes", json={"look": {"0": {"text": {"y": 30}}}}).status_code == 200
    settle(client)
    job = client.get(url).json()
    assert job["look"] == {"0": {"text": {"y": 30}}} and job["state"] == "ready"
    page = client.get("/template/slide.html")
    assert "function drawSlide" in page.text and "function setSlide" in page.text


def test_a_job_is_worked_out_again_only_when_something_changed(client, monkeypatch):
    finished(client, text="One line.\nTwo lines.\n", title="Quiet")
    assert client.get("/api/jobs").json()[0]["account"] == ""
    real, looked = server.jobs._stale, []
    monkeypatch.setattr(server.jobs, "_stale", lambda *a: looked.append(1) or real(*a))
    first = client.get("/api/jobs").json()
    assert client.get("/api/jobs").json() == first and not looked  # kept
    add(client, "Page one")  # outside the job folder
    client.get("/api/jobs")
    (server.jobs.jobs_dir(cfg()) / "quiet" / "caption.txt").write_text("Changed by hand", encoding="utf-8")
    assert client.get("/api/jobs").json()[0]["caption"] == "Changed by hand" and len(looked) == 2
