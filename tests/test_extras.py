import json

from ink import extras


def unit(text, gap=False):
    return {"text": text, "gap": gap}


def test_moods_ranks_by_whole_word_hits_case_insensitively():
    assert extras.moods("TIRED tired, lost lost tired") == ["weary", "lost"]


def test_moods_ignores_partial_words_and_falls_back_to_reflective():
    assert extras.moods("tirednessss mapping") == ["reflective"]


def test_moods_returns_at_most_two_best_first():
    assert len(extras.moods("tired lost grief love think wonder")) == 2


def test_songs_for_one_mood_gives_six_unique_songs():
    songs = extras.songs_for(["lost"])
    assert len(songs) == 6 and len(set(songs)) == 6


def test_songs_for_two_moods_gives_four_then_two():
    data = json.loads(extras.DATA.read_text(encoding="utf-8"))
    songs = extras.songs_for(["reflective", "weary"])
    assert songs == data["reflective"]["songs"][:4] + data["weary"]["songs"][:2]


def test_songs_for_never_repeats_a_song(tmp_path, monkeypatch):
    data = {"a": {"words": ["x"], "songs": ["S1 - A", "S2 - A", "S3 - A", "S4 - A", "S5 - A"]},
            "b": {"words": ["y"], "songs": ["S1 - A", "S6 - B", "S7 - B", "S8 - B"]}}
    path = tmp_path / "songs.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(extras, "DATA", path)
    songs = extras.songs_for(["a", "b"])
    assert len(songs) == len(set(songs)) == 6


def test_pull_quote_is_verbatim_and_a_complete_sentence_in_prose():
    units = [
        unit("Short line."),
        unit("I wonder what the quiet mirror keeps from the past nights."),
        unit("The map is drawn in pieces and the words scatter in the wind", True),
        unit("I am tired of the long weight of this heavy road ahead of me.", True),
        unit("This last line is long enough but it is never quoted at all."),
    ]
    quote = extras.pull_quote(units, verse=False)
    assert quote == units[1]["text"]
    assert quote in [u["text"] for u in units]


def test_pull_quote_prose_skips_unit_after_unfinished_line():
    units = [
        unit("This first line of the verse has no full stop at its end"),
        unit("and this one carries on from it without any full stop here"),
        unit("Ending line of the poem which is never quoted by the tool."),
    ]
    assert extras.pull_quote(units, verse=False) == ""


def test_pull_quote_verse_allows_lines_without_punctuation():
    units = [
        unit("The map is drawn in pieces and the words scatter in the wind"),
        unit("Ending line of the poem which is never quoted by the tool"),
    ]
    assert extras.pull_quote(units, verse=True) == units[0]["text"]


def test_pull_quote_empty_when_nothing_fits():
    assert extras.pull_quote([unit("Too short."), unit("ok")], verse=False) == ""


def test_caption_full_format():
    assert extras.caption(1, "Quiet Room", "A line that is long enough to quote.", "Ink") == (
        "001. Quiet Room\n\nA line that is long enough to quote.\n\n— Ink\n")


def test_caption_leaves_out_empty_parts():
    assert extras.caption(12, "Quiet Room", "", "") == "012. Quiet Room\n"
    assert extras.caption(12, "Quiet Room", "", "Ink") == "012. Quiet Room\n\n— Ink\n"


def test_card_caption_has_no_number():
    assert extras.card_caption("A quiet line.", "Ink") == "A quiet line.\n\n— Ink\n"
    assert extras.card_caption("A quiet line.", "") == "A quiet line.\n"
