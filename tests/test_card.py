import pytest

from ink import card
from ink.card import render_card
from ink.render import KEEP_CHUNKS
from test_render import _chunks

UNITS = [{"text": "The kettle hums before the street is awake,", "gap": False, "verse": True},
         {"text": "and I let the window hold the weather.", "gap": True, "verse": True}]


def test_both_papers_render_one_clean_image(tmp_path):
    images = {}
    for template in ("ivory", "midnight"):
        out = tmp_path / template
        out.mkdir()
        (out / "02.png").write_bytes(b"old slide")
        (out / "notes.txt").write_text("keep me", encoding="utf-8")
        assert render_card(UNITS, out, template, signature="x.y.") == [out / "01.png"]
        assert sorted(p.name for p in out.iterdir()) == ["01.png", "notes.txt"]
        images[template] = (out / "01.png").read_bytes()
        chunks = _chunks(images[template])
        assert chunks[0] == (b"IHDR", 1080, 1350)
        assert {kind for kind, _, _ in chunks} <= KEEP_CHUNKS
    assert images["ivory"] != images["midnight"]


def test_text_that_cannot_fit_is_a_clear_error(tmp_path):
    lines = [{"text": "line", "gap": False, "verse": True}] * 60
    with pytest.raises(ValueError, match="does not fit on the card"):
        render_card(lines, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_lines_of_verse_stay_whole_when_a_smaller_size_allows_it(tmp_path, monkeypatch):
    seen, real = [], card._open_page

    def open_page(browser):
        page = real(browser)
        shot = page.screenshot
        page.screenshot = lambda **kw: seen.append(page.evaluate(card.WRAPPED)) or shot(**kw)
        return page

    monkeypatch.setattr(card, "_open_page", open_page)
    render_card(UNITS, tmp_path)
    assert seen == [False]  # nothing is wrapped in the image that is saved
