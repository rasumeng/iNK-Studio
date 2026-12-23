"""One quote card: the ivory page laid out as a single image, on ivory or midnight paper."""

import base64
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

from ink.render import SET_SLIDE, _open_page, strip_png

SIZES = range(84, 39, -2)  # font size, largest first
WHOLE_LINES_MIN = 44  # go down to this size to keep each line of verse on one row
WRAPPED = """() => [...document.querySelectorAll(".verse")].some(
  (p) => p.getBoundingClientRect().height > 1.6 * parseFloat(getComputedStyle(p).lineHeight))"""
# The ivory page is shared with every carousel and its hash marks them stale, so midnight is laid over it here.
STYLES = {"ivory": "", "midnight": """
  html, body { background: #131315; }
  .slide { background: radial-gradient(ellipse at 50% 45%, #1B1B1E 0%, #131315 75%); color: #ECE8DF; }
  .grain { opacity: 0.12; }
  .text .sig-img { filter: invert(1); }
"""}


def render_card(units: list[dict], out_dir: Path, template: str = "ivory", signature: str = "",
                signature_image: Path | None = None) -> list[Path]:
    sig_uri = ""
    if signature_image is not None:
        sig_uri = "data:image/png;base64," + base64.b64encode(Path(signature_image).read_bytes()).decode()
    slide = {"kind": "body", "units": units, "number": "", "last": True,
             "signature": signature, "signatureImage": sig_uri}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = _open_page(browser)
            if STYLES[template]:
                page.add_style_tag(content=STYLES[template])
            fits, whole = None, None
            for size in SIZES:
                if (fits and size < WHOLE_LINES_MIN) or whole:
                    break
                if page.evaluate(SET_SLIDE, {**slide, "size": size}):
                    fits = fits or size
                    whole = None if page.evaluate(WRAPPED) else size
            if not fits:
                raise ValueError(f"the text does not fit on the card at {SIZES[-1]}px: shorten it or use fewer lines")
            page.evaluate(SET_SLIDE, {**slide, "size": whole or fits})
            image = strip_png(page.screenshot(type="png"))
        finally:
            browser.close()

    # The image is in memory, so a failure above touched nothing on disk.
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "01.png"
    path.write_bytes(image)
    for old in out_dir.glob("*.png"):
        if re.fullmatch(r"[0-9]{2,}\.png", old.name) and old.name != path.name:
            old.unlink()
    return [path]
