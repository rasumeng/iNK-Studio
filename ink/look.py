"""The author's own arrangement of the slides: where things sit, how big they are, what is hidden, which paper.

Only posts the author arranged come through here. The rest are drawn by render.py and card.py as before,
so their hashes, and their approvals, stay the same."""

import re
from pathlib import Path

from playwright.sync_api import sync_playwright

from ink import card, render

SCRIPT = Path(__file__).parent / "templates" / "look.js"
WIDTH, HEIGHT = render.WIDTH, render.HEIGHT
# Cards have no slide number or rule, so only carousels need these two on dark paper.
STYLES = {**card.STYLES,
          "midnight": card.STYLES["midnight"] + "  .num { color: #9A948A; }\n  .rule { background: #A8666D; }\n"}
ALIGN = ("left", "center", "right")
FIELDS = {"text": {"x", "y", "size", "align"}, "rule": {"x", "y", "hide"},
          "signature": {"x", "y", "size", "hide"}, "number": {"x", "y", "size", "hide"}}
LIMITS = {"x": (-WIDTH, WIDTH), "y": (-1920, 1920), "size": (50, 200)}
DEFAULTS = {"x": 0, "y": 0, "size": 100, "align": "left", "hide": False}


def clean(elements, allowed=FIELDS):
    """One slide's look, checked, without the values that change nothing."""
    if not isinstance(elements, dict):
        raise ValueError("the look of a slide has the wrong shape")
    out = {}
    for name, fields in elements.items():
        if name not in allowed or not isinstance(fields, dict):
            raise ValueError(f"'{name}' is not something on a slide")
        kept = {}
        for key, value in fields.items():
            if key not in allowed[name]:
                raise ValueError(f"the {name} has no '{key}' to change")
            if key == "align":
                ok = value in ALIGN
            elif key == "hide":
                ok = isinstance(value, bool)
            else:
                low, high = LIMITS[key]
                ok = type(value) is int and low <= value <= high
            if not ok:
                raise ValueError(f"the {name} cannot have that {key}")
            if value != DEFAULTS[key]:
                kept[key] = value
        if kept:
            out[name] = kept
    return out


def pages(title, slides, signature="", sig_uri="", single=False):
    """What setSlide in ivory.html draws, one entry per image."""
    if single:
        return [{"kind": "body", "units": [u for s in slides for u in s], "number": "", "last": True,
                 "signature": signature, "signatureImage": sig_uri}]
    return render._pages(title, slides, signature, sig_uri)


def render_look(pages, out_dir, look=None, template="ivory", single=False):
    look = look or {}
    what = (lambda i: "the card") if single else (lambda i: f"slide {i + 1}")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = render._open_page(browser)
            page.add_script_tag(path=str(SCRIPT))
            if STYLES[template]:
                page.add_style_tag(content=STYLES[template])
            fit = page.evaluate("([pages, single]) => fitSize(pages, single)", [pages, single])
            if "size" not in fit:
                raise ValueError(f"the text does not fit on {what(fit['bad'])}: shorten it or split it")
            images = []
            for i, d in enumerate(pages):
                off = page.evaluate("([d, size, look]) => drawSlide(d, size, look)",
                                    [d, fit["size"], look.get(str(i))])
                if off:
                    raise ValueError(f"the {off[0]} runs off the edge of {what(i)}: move it or make it smaller")
                images.append(render.strip_png(page.screenshot(type="png")))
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
