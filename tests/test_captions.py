"""Captions set apart from the rest, and cuts that are moved to where they show the least. Made-up words and media only."""

import subprocess

import pytest

from test_jobs import cfg, fakes, root  # noqa: F401  (fixtures)
from test_motion import PLAN, _ask, _setup, editor  # noqa: F401
from test_projects import _clip, _save, files  # noqa: F401
from test_sequence import _level_of, _render, _video
from test_server import client  # noqa: F401

from ink import cuts, proposals, sequence, words
from ink.reel import find_ffmpeg

SAID = [[w, 200 + i * 250] for i, w in enumerate("Gulls steal chips. Pelicans carry buckets over the harbor.".split())]


def _piece(video, start, end, **more):
    return {"id": "c_piece0001", "asset_id": video, "from_ms": start, "to_ms": end, "props": {}, **more}


def test_a_piece_is_one_caption_and_the_others_stay_as_they_were():
    plain = words.lines(SAID, 0, 3000)
    made = words.lines(SAID, 0, 3000, pieces=[_piece("a", 950, 1451, text="Big birds", props={"caption_size": 150})])
    assert [line["text"] for line in plain] == ["Gulls steal chips.", "Pelicans carry buckets over the harbor."]
    assert [line["text"] for line in made] == ["Gulls steal chips.", "Big birds", "over the harbor."]
    assert made[0] == {**plain[0], "end_ms": made[0]["end_ms"]} and made[1]["props"] == {"caption_size": 150}
    assert made[1]["piece"] == "c_piece0001" and made[1]["words"][0]["at_ms"] == 950


def test_pieces_are_checked_saved_and_drawn(client, files, editor, tmp_path):
    project, video, url = _setup(client, files)
    clip = {**project["tracks"][0]["clips"][0]}
    clip["props"] = {**clip["props"], "captions": "On"}

    def save(piece, now):
        tracks = [{**project["tracks"][0], "clips": [clip]}, {"kind": "captions", "clips": [piece]}]
        return _save(client, now, ratio="9:16", tracks=tracks)

    for bad in ({"props": {"volume": 5}}, {"props": {"caption_size": 900}}, {"text": "x" * 201}, {"to_ms": 0}, {"asset_id": "a_no"}):
        assert save({**_piece(video["id"], 0, 1700), **bad}, project).status_code == 400, bad
    look = {"caption_place": "Free", "caption_y": 20, "caption_color": "#ff0000", "caption_size": 200}
    saved = save(_piece(video["id"], 0, 1700, text="HHHH", props=look), project).json()
    view = _render(client, saved, "preview")
    assert view["state"] == "done", view["error"]
    out = _video(client, view, tmp_path)
    assert _level_of(out, 0.5, 0.2) > 0 and _level_of(out, 0.5, 0.7) == 0  # red words are at the top, not where captions are
    hidden = save(_piece(video["id"], 0, 1700, props={**look, "captions": "Off"}), saved).json()
    assert _level_of(_video(client, _render(client, hidden, "preview"), tmp_path), 0.5, 0.2) == 0


def test_the_editor_may_set_the_look_of_captions_but_not_their_words(client, root, files, editor):
    _, video, url = _setup(client, files)
    editor[1][:] = [{**PLAN, "drop": [], "caption_look": {"style": "Punchy", "size": 120},
                     "caption_pieces": [{"from": 4, "to": 5, "size": 180, "place": "Free", "y": 30}]}]
    made = _ask(client, url, 2)
    assert made["state"] == "ready", made["error"]
    tracks = {t["kind"]: t["clips"] for t in made["result"]["tracks"]}
    assert all(c["props"]["caption_style"] == "Punchy" and c["props"]["caption_size"] == 120 for c in tracks["sequence"])
    [piece] = tracks["captions"]
    assert piece["props"] == {"caption_size": 180, "caption_place": "Free", "caption_y": 30} and "text" not in piece
    editor[1][:] = [{**PLAN, "caption_pieces": [{"from": 4, "to": 5, "text": "Mine"}]}]
    assert _ask(client, url, 2)["state"] == "failed"


def test_the_authors_wording_stays_when_a_caption_gets_a_new_look():
    doc = {"tracks": [{"kind": "sequence", "clips": []}, {"kind": "music", "clips": []}]}
    made = proposals.with_pieces(doc, [{"asset_id": "a", "from_ms": 0, "to_ms": 900, "props": {"caption_size": 90}}])
    assert [t["kind"] for t in made["tracks"]] == ["sequence", "captions", "music"] and len(doc["tracks"]) == 2
    made["tracks"][1]["clips"][0]["text"] = "Mine"
    made = proposals.with_pieces(made, [{"asset_id": "a", "from_ms": 0, "to_ms": 900, "props": {"caption_size": 150}}])
    assert made["tracks"][1]["clips"][0]["text"] == "Mine" and made["tracks"][1]["clips"][0]["props"] == {"caption_size": 150}


def test_a_cut_moves_to_pictures_that_match_inside_the_silence(tmp_path):
    """A bar moves across and back while nobody speaks: the cut joins two moments where it is in the same place."""
    path = tmp_path / "bar.mp4"
    subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:size=320x320:rate=30:d=4", "-f", "lavfi", "-i",
                    "color=c=white:size=60x320:rate=30:d=4", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-filter_complex",
                    "[0][1]overlay=x='260*abs(mod(t,2)-1)':y=0[v];[2]volume='if(between(t,1,3),0.001,1)':eval=frame[a]",
                    "-map", "[v]", "-map", "[a]", "-pix_fmt", "yuv420p", path], check=True)
    stop, go = cuts.settle(path, 1.3, 2.5, 0.2, 2.5, 1.3, 3.8)  # mirrored about t = 2
    assert 1 <= stop <= 1.65 and 2.2 <= go <= 2.85 and stop + go == pytest.approx(4, abs=0.12)


def test_lines_end_where_a_part_of_the_sentence_does():
    said = [[w, i * 250] for i, w in enumerate("Everything grows from the soil and lives by its water and returns to its roots.".split())]
    assert [line["text"] for line in words.lines(said, 0, 5000)] == [
        "Everything grows from the soil", "and lives by its water", "and returns to its roots."]


def test_what_is_left_of_a_hidden_caption_does_not_flash(tmp_path):
    class Page:
        def evaluate(self, *a): drawn.append(a)
        def screenshot(self, path, **k): path.write_bytes(b"")

    line = {"words": [{"text": "Hm", "start_ms": 0}], "start_ms": 0, "end_ms": 1000, "props": {}}
    for until, length in ((800, 0.8), (400, 1.0)):
        drawn = []
        props = {"caption_style": "Clean", "captions": "On", "caption_place": "Low"}
        listed = sequence._captions(Page(), tmp_path, 0, [line], 2, props, hides=[(0, until)])
        assert f"duration {length:.3f}" in listed.read_text("utf-8")
