import json

import pytest
from playwright.sync_api import sync_playwright

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_projects import _clip, _clips, _import, _new, _save
from test_sequence import _render, _video
from test_server import client  # noqa: F401
from test_split_music import _level, _tone, _tracks

from ink import llm, motion, music, paint, style


def _row(title, feel, **more):
    return {"title": title, "filename": f"{title}.mp3", "length": "00:03:00", "instruments": "Piano", "genre": "7", "bpm": "100",
            "feel": feel, "uploaded": "2026-01-01", "url": f"{music.SONGS}{title}.mp3", "license": music.LICENCE,
            "credit": f'"{title}" by a made-up composer\n{music.LICENCE}', **more}


ROWS = [_row("Dull cellar", "Dark, Eerie"), _row("Open window", "Bright, Uplifting"), _row("Slow lake", "Calming, Relaxed"),
        _row("Singers", "Bright, Uplifting", instruments="Choir"), _row("Brief", "Bright, Uplifting", length="00:00:21"),
        _row("Not free", "Bright, Uplifting", license="all rights reserved"),
        _row("Elsewhere", "Bright, Uplifting", url="https://example.com/x.mp3"), _row("Broken", "Bright", length="soon")]


@pytest.fixture
def library(tmp_path, monkeypatch):
    """The catalogue and its files without the internet. Returns the addresses that were asked for."""
    tone, asked = _tone(tmp_path, "library.mp3", (1000, 6)).read_bytes(), []

    def get(url, limit):
        asked.append(url)
        return json.dumps(ROWS).encode() if url == music.LIST else tone

    monkeypatch.setattr(music, "_get", get)
    monkeypatch.setattr(music, "_moods", {})
    monkeypatch.setattr(llm, "music_mood", lambda *a, **k: None)
    return asked


def test_only_free_songs_are_suggested_and_the_fitting_ones_first(client, library, tmp_path, monkeypatch):
    project = _new(client, ratio="1:1")
    saved = _save(client, project, tracks=_clips(project, _clip(None, 0, 30_000, text="Morning light and hope, a new dawn"))).json()
    at = f"/api/projects/{project['id']}/music"
    found = client.get(at).json()
    titles = [s["title"] for s in found["songs"]]
    assert titles[0] == "Open window" and not {"Not free", "Elsewhere", "Broken"} & set(titles)
    assert titles.index("Singers") > 0 and titles.index("Brief") > 0 and titles[-1] == "Dull cellar"
    assert next(s for s in found["songs"] if s["title"] == "Brief")["short"] and found["by"] == "words" and not found["more"]
    monkeypatch.setattr(llm, "music_mood", lambda *a, **k: "Calm")
    calm = client.get(at, params={"mood": "Calm"}).json()
    assert calm["songs"][0]["title"] == "Slow lake" and calm["by"] == "author"
    assert music.mood("any words", "some-model") == ("Calm", True)
    assert client.get(at, params={"mood": "Loud"}).status_code == 400
    assert library == [music.LIST] and saved["revision"]  # the list is kept, and nothing of the project is in the address


def test_a_library_song_is_heard_in_the_export_with_its_credit(client, library, tmp_path):
    project = _new(client, ratio="1:1")
    speech = _import(client, project, _tone(tmp_path, "speech.wav", (440, 3))).json()
    saved = _save(client, project, tracks=_clips(project, _clip(speech, 0, 3000))).json()
    at = f"/api/projects/{project['id']}/music"
    song = client.get(at, params={"mood": "Hopeful"}).json()["songs"][0]
    heard = client.get(song["url"], headers={"Range": "bytes=0-9"})
    assert heard.status_code == 206 and heard.headers["content-type"] == "audio/mpeg"
    added = client.post(at, json={"song": song["id"]}).json()
    asset = added["asset"]
    assert asset["kind"] == "audio" and asset["name"] == "Open window" and asset["source"]["credit"] == ROWS[1]["credit"]
    assert added["volume"] == pytest.approx(100 * 10 ** (-music.UNDER / 20), abs=4)  # both tones are as loud
    assert client.post(at, json={"song": song["id"]}).json()["asset"]["id"] == asset["id"]  # not twice
    assert library.count(f"{music.SONGS}Open window.mp3") == 1
    tracks = _tracks(saved, saved["tracks"][0]["clips"], song={"asset_id": asset["id"], "in_ms": 0, "volume": 100})
    saved = _save(client, saved, tracks=tracks).json()
    done = _render(client, saved, "export")
    assert done["state"] == "done" and done["silenced"] == [speech["id"]] and done["credits"] == [ROWS[1]["credit"]], done["error"]
    assert _level(_video(client, done, tmp_path), 1000, 0.3) > 1000
    assert client.get("/api/music/nothing").status_code == 404
    assert client.post(at, json={"song": "nothing"}).status_code == 404


def test_without_the_internet_the_saved_list_is_used(root, library, monkeypatch):
    assert music.catalogue(root)

    def gone(url, limit):
        raise OSError

    monkeypatch.setattr(music, "_get", gone)
    monkeypatch.setattr(music, "KEEP", -1)
    songs = music.catalogue(root)
    assert songs
    with pytest.raises(ValueError, match="internet"):
        music.file(root, songs[0]["id"])


def test_a_drawing_that_touches_the_words_is_noticed():
    def seen(drawing):
        html = ("<div style='position:absolute;left:100px;width:880px;top:300px;text-align:center;font-size:80px;line-height:80px'>"
                f"lamps by the river</div><svg viewBox='0 0 1080 960' style='position:absolute;inset:0'>{drawing}</svg>")
        shot = {"n": 1, "place": "top", "length": 2, "words": {}, "html": html, "css": "", "js": "", "zoom": 1}
        safe = {"left": 60, "right": 1020, "top": 60, "bottom": 900}
        with sync_playwright() as p:
            browser = paint._launch(p)
            try:
                page = motion.Page(browser, motion._film([shot], style.theme(style.CALM), (1080, 1920), None, safe), (1080, 1920))
                page.run("seek(0, 1)")
                return [w for w in page.run("look(0)")["found"] if "touches" in w]
            finally:
                browser.close()

    line = "fill='none' stroke='#fff' stroke-width='12'"
    assert seen(f"<path {line} d='M400 372 H680 V520 H400 Z'/>")  # its top edge runs into the letters
    assert seen(f"<path {line} d='M400 382 H680 V540 H400 Z'/>")  # only its outline does
    assert not seen(f"<path {line} d='M400 440 H680 V588 H400 Z'/>")  # clear of them
    assert not seen("<rect x='100' y='260' width='880' height='160' fill='#246'/>")  # words on a panel
    assert not seen(f"<path {line} d='M300 384 H780'/>")  # an underline
