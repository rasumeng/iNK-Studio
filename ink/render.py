"""Slides to PNG: the ivory HTML template is laid out and screenshotted in headless Chromium."""

import base64
import re
import struct
from pathlib import Path

from playwright.sync_api import Browser, sync_playwright

TEMPLATE = Path(__file__).parent / "templates" / "ivory.html"
WIDTH, HEIGHT = 1080, 1350
SIZES = range(54, 33, -1)  # body font size, largest first
SET_SLIDE = "d => setSlide(d)"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
KEEP_CHUNKS = {b"IHDR", b"PLTE", b"tRNS", b"sRGB", b"IDAT", b"IEND"}
FONTS_JS = """async () => {
  await document.fonts.ready;
  await Promise.all([
    document.fonts.load('400 54px "EB Garamond"'),
    document.fonts.load('italic 400 54px "EB Garamond"'),
    document.fonts.load('italic 400 120px "Cormorant Garamond"'),
  ]);
  return [...document.fonts].filter((f) => f.status !== "loaded").map((f) => f.family + " " + f.style);
}"""


def strip_png(data: bytes) -> bytes:
    """Keep only the chunks that affect pixels, dropping text, time and other metadata."""
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("not a PNG")
    out = [PNG_SIGNATURE]
    pos = len(PNG_SIGNATURE)
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        end = pos + 12 + length
        if end > len(data):
            raise ValueError("truncated PNG")
        if data[pos + 4:pos + 8] in KEEP_CHUNKS:
            out.append(data[pos:end])
        pos = end
    return b"".join(out)


def _open_page(browser: Browser):
    page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
    page.goto(TEMPLATE.resolve().as_uri())
    missing = page.evaluate(FONTS_JS)
    if missing:
        raise RuntimeError(f"fonts did not load: {missing}")
    return page


def _pages(title: str, slides: list[list[dict]], signature: str, sig_uri: str) -> list[dict]:
    cover = {"kind": "cover", "title": title, "signature": signature, "signatureImage": sig_uri}
    body = [
        {"kind": "body", "units": units, "number": n, "last": n == len(slides) + 1,
         "signature": signature, "signatureImage": sig_uri}
        for n, units in enumerate(slides, 2)
    ]
    return [cover, *body]


def _fit_size(page, pages: list[dict]) -> int:
    """Largest body size at which every body slide fits; one size for the whole carousel."""
    body = [d for d in pages if d["kind"] == "body"]
    for size in SIZES:
        bad = [d["number"] for d in body if not page.evaluate(SET_SLIDE, {**d, "size": size})]
        if not bad:
            return size
    raise ValueError(f"slide {bad[0]:02d} does not fit at {SIZES[-1]}px: shorten it or split it")


def render_slides(title: str, slides: list[list[dict]], out_dir: Path, signature: str = "",
                  signature_image: Path | None = None) -> list[Path]:
    sig_uri = ""
    if signature_image is not None:
        sig_uri = "data:image/png;base64," + base64.b64encode(Path(signature_image).read_bytes()).decode()
    pages = _pages(title, slides, signature, sig_uri)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = _open_page(browser)
            size = _fit_size(page, pages)
            images = []
            for d in pages:
                if not page.evaluate(SET_SLIDE, {**d, "size": size}):
                    raise ValueError("the title does not fit on the cover: shorten it with --title")
                images.append(strip_png(page.screenshot(type="png")))
        finally:
            browser.close()

    # Everything is in memory, so a failure above touched nothing on disk.
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = [f"{n:02d}.png" for n in range(1, len(images) + 1)]
    for name, data in zip(names, images):
        (out_dir / name).write_bytes(data)
    for old in out_dir.glob("*.png"):
        if re.fullmatch(r"[0-9]{2,}\.png", old.name) and old.name not in names:
            old.unlink()
    return [out_dir / name for name in names]
