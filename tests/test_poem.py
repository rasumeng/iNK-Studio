import pytest

from ink.poem import _start_penalty, break_by_rules, fix_spelling, slide_size, split_units


def norm(text: str) -> str:
    return " ".join(text.split())


def joined(units: list[dict]) -> str:
    return " ".join(u["text"] for u in units)


# --- fix_spelling -----------------------------------------------------------

def test_codespell_single_answer():
    assert fix_spelling("I feel intrest now.", {}) == (
        "I feel interest now.",
        [{"from": "intrest", "to": "interest"}],
        [],
    )


def test_doubled_letter_rule():
    text, fixed, unsure = fix_spelling("She beenn minnd.", {})
    assert text == "She been mind."
    assert fixed == [{"from": "beenn", "to": "been"}, {"from": "minnd", "to": "mind"}]
    assert unsure == []


def test_n_t_rule_with_curly_apostrophe():
    text, fixed, _ = fix_spelling("It dun’t rhyme.", {})
    assert text == "It don’t rhyme."
    assert fixed == [{"from": "dun’t", "to": "don’t"}]


def test_unsure_words_stay_unchanged():
    text, fixed, unsure = fix_spelling("sonder unlove petrichor sylvara striken", {})
    assert text == "sonder unlove petrichor sylvara striken"
    assert fixed == []
    words = {u["word"]: u["suggestion"] for u in unsure}
    assert set(words) == {"sonder", "unlove", "petrichor", "sylvara", "striken"}
    assert words["sonder"] == "sounder"
    assert all(s is None or isinstance(s, str) for s in words.values())


def test_author_fix_wins_and_keep_is_neither_fixed_nor_unsure():
    text, fixed, unsure = fix_spelling("Sylvara came. beenn stayed.", {"sylvara": "kofi", "beenn": "beenn"})
    assert text == "Kofi came. beenn stayed."
    assert fixed == [{"from": "Sylvara", "to": "Kofi"}]
    assert unsure == []


def test_case_is_preserved():
    text, _, _ = fix_spelling("INTREST Intrest intrest", {})
    assert text == "INTEREST Interest interest"


def test_lowercase_i_and_untouched_words_stay_byte_identical():
    text, fixed, _ = fix_spelling("i  feel\tintrest,\n  ok", {})
    assert text == "i  feel\tinterest,\n  ok"
    assert fixed == [{"from": "intrest", "to": "interest"}]


def test_duplicates_are_reported_once():
    _, fixed, unsure = fix_spelling("sonder sonder intrest intrest", {})
    assert fixed == [{"from": "intrest", "to": "interest"}]
    assert [u["word"] for u in unsure] == ["sonder"]


def test_empty_text():
    assert fix_spelling("", {}) == ("", [], [])


# --- split_units ------------------------------------------------------------

PROSE = "The rain came in slow. Mr. Hale waited at the gate! Was it fair?\n\nA second paragraph here."


def test_prose_sentences_and_gaps():
    units = split_units(PROSE)
    assert [u["text"] for u in units] == [
        "The rain came in slow.",
        "Mr. Hale waited at the gate!",
        "Was it fair?",
        "A second paragraph here.",
    ]
    assert [u["gap"] for u in units] == [False, False, False, True]
    assert not any(u["verse"] for u in units)


def test_initial_and_abbreviation_do_not_split():
    units = split_units("J. Smith and Dr. Lee met. They talked.")
    assert [u["text"] for u in units] == ["J. Smith and Dr. Lee met.", "They talked."]


def test_an_ellipsis_ends_a_sentence_only_before_a_capital():
    for dots in ("...", "…"):
        units = split_units(f"If I wait{dots} the rain will stop. Or not{dots} It might.")
        assert [u["text"] for u in units] == [f"If I wait{dots} the rain will stop.", f"Or not{dots}", "It might."]


def test_closing_quote_belongs_to_sentence():
    units = split_units('He said "Stop." Then he left.')
    assert [u["text"] for u in units] == ['He said "Stop."', "Then he left."]


def test_verse_lines_and_stanzas():
    units = split_units("The first line  \nThe second line\n\nNew stanza here\nand more\n")
    assert [u["text"] for u in units] == [
        "The first line",
        "The second line",
        "New stanza here",
        "and more",
    ]
    assert [u["gap"] for u in units] == [False, False, True, False]
    assert all(u["verse"] for u in units)


def test_one_multiline_paragraph_makes_it_verse():
    units = split_units("One line only.\n\nTwo lines\nhere.")
    assert all(u["verse"] for u in units)
    assert len(units) == 3


def test_long_paragraphs_stay_prose_when_a_few_lines_are_broken_by_hand():
    long = "The kettle sang to an empty kitchen for most of the morning. Nobody came down to turn it off."
    units = split_units(f"One short line.\nThen another. And more.\n\n{long}\n\n{long}\n")
    assert not any(u["verse"] for u in units)
    assert [u["text"] for u in units[:3]] == ["One short line.", "Then another.", "And more."]
    assert [i for i, u in enumerate(units) if u["gap"]] == [3, 5]
    assert all(u["verse"] for u in split_units(f"One.\nTwo.\n\nThree.\nFour.\n\n{long}\n"))


def test_long_sentence_is_split_at_commas_evenly():
    sentence = "word, " * 60 + "end."
    units = split_units(sentence)
    assert len(units) > 1
    assert all(len(u["text"]) <= 180 for u in units)
    assert all(not u["gap"] for u in units)


def test_long_sentence_without_break_points_is_kept_whole():
    units = split_units("x" * 300 + ".")
    assert len(units) == 1


@pytest.mark.parametrize(
    "text",
    [
        PROSE,
        "The first line\nThe second line\n\nNew stanza here\nand more",
        "word, " * 60 + "end.",
        "Curly ’quoted’ words, isn’t it? Yes—it’s fine…\n\nDon’t stop.",
        "x" * 300 + ".",
    ],
)
def test_no_characters_lost_or_added(text):
    assert norm(joined(split_units(text))) == norm(text)


def test_empty_text_gives_no_units():
    assert split_units("") == []
    assert split_units("\n\n   \n") == []


# --- slide_size -------------------------------------------------------------

def test_slide_size_counts_text_and_verse_minimum():
    prose = [{"text": "abc", "gap": False, "verse": False}]
    verse = [{"text": "abc", "gap": False, "verse": True}]
    assert slide_size(prose) == 3
    assert slide_size(verse) == 24
    assert slide_size(prose + verse) == 27


# --- break_by_rules ---------------------------------------------------------

def prose_units(count: int, length: int) -> list[dict]:
    return [{"text": ("w" * (length - 1)) + ".", "gap": False, "verse": False} for _ in range(count)]


def test_short_poem_is_one_slide():
    assert break_by_rules(prose_units(3, 40)) == [0]


def test_no_units_gives_no_slides():
    assert break_by_rules([]) == []


def test_slides_respect_limit_and_start_at_zero():
    units = prose_units(30, 60)
    starts = break_by_rules(units, limit=230)
    assert starts[0] == 0
    assert all(a < b for a, b in zip(starts, starts[1:]))
    bounds = starts + [len(units)]
    for a, b in zip(bounds, bounds[1:]):
        if b - a > 1:
            assert slide_size(units[a:b]) <= 230


def test_single_unit_over_limit_is_allowed():
    units = prose_units(1, 400) + prose_units(1, 40)
    assert break_by_rules(units, limit=230) == [0, 1]


def test_max_slides_is_enforced_by_raising_the_limit():
    units = prose_units(200, 50)
    starts = break_by_rules(units, limit=230, max_slides=19)
    assert 1 <= len(starts) <= 19
    assert starts[0] == 0


def test_verse_stanzas_stay_whole_when_they_fit():
    lines = [
        {"text": "a" * 60, "gap": False, "verse": True},
        {"text": "b" * 60, "gap": False, "verse": True},
        {"text": "c" * 60, "gap": True, "verse": True},
        {"text": "d" * 60, "gap": False, "verse": True},
        {"text": "e" * 60, "gap": True, "verse": True},
        {"text": "f" * 60, "gap": False, "verse": True},
    ]
    assert break_by_rules(lines) == [0, 2, 4]


def test_repeated_openings_are_penalised_at_a_slide_start():
    same = [
        {"text": "I walk the road", "gap": False, "verse": True},
        {"text": "i walk the hill", "gap": False, "verse": True},
    ]
    different = [
        {"text": "I walk the road", "gap": False, "verse": True},
        {"text": "The sun goes down", "gap": False, "verse": True},
    ]
    assert _start_penalty(same, 1) > _start_penalty(different, 1)


def test_mid_sentence_start_is_penalised_for_prose_only():
    ends = [{"text": "It ended.", "gap": False, "verse": False}, {"text": "Then", "gap": False, "verse": False}]
    mid = [{"text": "It ended", "gap": False, "verse": False}, {"text": "then", "gap": False, "verse": False}]
    assert _start_penalty(mid, 1) > _start_penalty(ends, 1)
    verse_mid = [dict(u, verse=True) for u in mid]
    assert _start_penalty(verse_mid, 1) == _start_penalty(mid, 1) - 0.5


def test_prose_gap_is_rewarded():
    gap = [{"text": "One.", "gap": False, "verse": False}, {"text": "Two.", "gap": True, "verse": False}]
    plain = [dict(gap[0]), dict(gap[1], gap=False)]
    assert _start_penalty(gap, 1) < _start_penalty(plain, 1)


def test_author_fix_with_capitals_is_literal():
    text, fixed, _ = fix_spelling("and i said i'm here", {"i": "I"})
    assert text == "and I said i'm here"
    assert fixed == [{"from": "i", "to": "I"}]


def test_suggestion_is_the_closest_word():
    _, _, unsure = fix_spelling("striken", {})
    assert unsure == [{"word": "striken", "suggestion": "stricken"}]
