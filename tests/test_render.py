import struct


import pytest
from playwright.sync_api import sync_playwright

from ink.render import KEEP_CHUNKS, PNG_SIGNATURE, SET_SLIDE, _fit_size, _open_page, _pages, render_slides

SHORT = [{"text": "A short line.", "gap": False, "verse": False}]
PAGE_SLIDES = [
    [{"text": "The lamp was low and the rain kept its own time.", "gap": False, "verse": False},
     {"text": "Nobody came to the door", "gap": False, "verse": False},
     {"text": "that night.", "gap": False, "verse": False}],
    [{"text": "  first verse line", "gap": False, "verse": True},
     {"text": "a second line that is long enough to wrap onto another row in the frame", "gap": True, "verse": True}],
    [{"text": "The last page.", "gap": False, "verse": False}],
]


def _chunks(data: bytes) -> list[tuple[bytes, int, int]]:
    """Return (type, width, height) for each chunk; width/height only for IHDR."""
    out, pos = [], len(PNG_SIGNATURE)
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        w = h = 0
        if kind == b"IHDR":
            w, h = struct.unpack(">II", data[pos + 8:pos + 16])
        out.append((kind, w, h))
        pos += 12 + length
    return out


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    out = tmp_path_factory.mktemp("sample")
    render_slides("Sample Title", PAGE_SLIDES, out, signature="x.y.")
    return out


def test_file_count_names_and_size(sample):
    names = sorted(p.name for p in sample.glob("*.png"))
    assert names == ["01.png", "02.png", "03.png", "04.png"]
    for name in names:
        first = _chunks((sample / name).read_bytes())[0]
        assert first[0] == b"IHDR"
        assert (first[1], first[2]) == (1080, 1350), name


def test_only_allowed_chunks(sample):
    for path in sample.glob("*.png"):
        kinds = {kind for kind, _, _ in _chunks(path.read_bytes())}
        assert kinds <= KEEP_CHUNKS, path.name
        assert {b"IHDR", b"IDAT", b"IEND"} <= kinds, path.name


def test_rerun_with_fewer_slides_removes_leftovers_and_keeps_other_files(tmp_path):
    render_slides("T", PAGE_SLIDES, tmp_path, signature="x.y.")
    (tmp_path / "notes.txt").write_text("keep me", encoding="utf-8")
    render_slides("T", [SHORT], tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["01.png", "02.png", "notes.txt"]
    assert (tmp_path / "notes.txt").read_text(encoding="utf-8") == "keep me"


def test_text_is_inserted_literally():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = _open_page(browser)
            text = '<b>&"quotes"'
            unit = {"text": text, "gap": False, "verse": False}
            page.evaluate(SET_SLIDE, {"kind": "body", "units": [unit], "number": 2, "last": False,
                                      "signature": "", "signatureImage": "", "size": 54})
            assert page.evaluate("document.querySelectorAll('#frame b').length") == 0
            assert page.evaluate("document.querySelector('#frame p').textContent") == text
        finally:
            browser.close()


def test_shared_size_shrinks_for_long_text():
    long_unit = {"text": "word " * 200, "gap": False, "verse": False}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = _open_page(browser)
            assert _fit_size(page, _pages("T", [SHORT], "", "")) == 54
            size = _fit_size(page, _pages("T", [SHORT, [long_unit]], "", ""))
        finally:
            browser.close()
    assert 34 <= size < 54


def test_raises_when_text_cannot_fit_at_minimum_size(tmp_path):
    huge = [{"text": "word " * 1000, "gap": False, "verse": False}]
    with pytest.raises(ValueError, match="slide 03"):
        render_slides("T", [SHORT, huge], tmp_path)
    assert not list(tmp_path.glob("*.png"))


def test_same_input_gives_identical_bytes(tmp_path):
    render_slides("T", PAGE_SLIDES, tmp_path / "a", signature="x.y.")
    render_slides("T", PAGE_SLIDES, tmp_path / "b", signature="x.y.")
    for name in ["01.png", "02.png", "03.png", "04.png"]:
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
