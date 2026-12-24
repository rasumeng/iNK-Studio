"""Text reels: any writing as a silent vertical video, one screen of text at a time.

Chromium draws the frames and ffmpeg packs them. Only the frames of a fade are drawn; a still screen repeats one image.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from ink.look import FIELDS, SCRIPT
from ink.render import FONTS_JS, strip_png

TEMPLATE = Path(__file__).parent / "templates" / "reel.html"
WIDTH, HEIGHT, FPS = 1080, 1920, 30
PACES = {"slow": 1.35, "natural": 1.0, "quick": 0.75}
WORDS_PER_SECOND = 2.5
MIN_SECONDS = 1.5  # nothing leaves the screen sooner than this, at any pace
LONGER_PAUSE = 1.5
LAST_HOLD = 1.5
MAX_SECONDS = 180
FADE_IN, FADE_OUT = 15, 9  # frames
STYLES = {"ivory": "", "midnight": """
  html, body { background: #131315; }
  .reel { background: radial-gradient(ellipse at 50% 45%, #1B1B1E 0%, #131315 75%); color: #ECE8DF; --em: #F0DFA8; }
  .grain { opacity: 0.12; }
  .text .sig-img { filter: invert(1); }
"""}
# One arrangement for the whole reel, so nothing jumps between screens.
LOOK_FIELDS = {"title": {"x", "y", "size", "hide"}, **{k: FIELDS[k] for k in ("rule", "text", "signature")}}
WINGET_EXE = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    if WINGET_EXE.is_file():  # installed since this terminal was opened
        return str(WINGET_EXE)
    raise ValueError("reels need ffmpeg, which is not installed: run `winget install Gyan.FFmpeg`")


def frame_counts(beats: list[list[dict]], pace: str = "natural", pauses=()) -> list[int]:
    """Frames each screen of text is shown for: time to read it, never less than MIN_SECONDS."""
    counts = []
    for i, units in enumerate(beats):
        words = sum(len(u["text"].split()) for u in units)
        seconds = max(MIN_SECONDS, (0.6 + words / WORDS_PER_SECOND) * PACES[pace])
        seconds += LONGER_PAUSE if i in pauses else 0
        seconds += LAST_HOLD if i == len(beats) - 1 else 0
        counts.append(round(seconds * FPS) + FADE_IN + FADE_OUT)
    if sum(counts) > MAX_SECONDS * FPS:
        raise ValueError(f"the reel would be {round(sum(counts) / FPS)} seconds long; "
                         f"use less text or a quicker pace to stay under {MAX_SECONDS}")
    return counts


def _encoder(path):
    return [find_ffmpeg(), "-v", "error", "-y", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
            "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            # no metadata, and no encoder settings written into the stream
            "-map_metadata", "-1", "-metadata:s:v", "encoder=", "-fflags", "+bitexact", "-flags:v", "+bitexact",
            "-bsf:v", "filter_units=remove_types=6", "-movflags", "+faststart", str(path)]


def pages(title, beats, signature="", sig_uri="", emphasis=None):
    """What setSlide in reel.html draws, one entry per screen. Only the last one is signed."""
    sign = {"signature": signature, "signatureImage": sig_uri}
    return [{"kind": "reel", "title": title, "units": units, "emphasis": i == emphasis,
             **(sign if i == len(beats) - 1 else {})} for i, units in enumerate(beats)]


def _frames(page, screens, counts, look):
    """Yields (jpeg, repeats) in order."""
    def shot():
        return page.screenshot(type="jpeg", quality=95)

    for i, (screen, count) in enumerate(zip(screens, counts)):
        _show(page, i, screen, look)
        # The first screen is there from the first frame, and the last one stays until the end.
        fade_in, fade_out = 0 if i == 0 else FADE_IN, 0 if i == len(screens) - 1 else FADE_OUT
        for n in range(1, fade_in + 1):
            left = (1 - n / (fade_in + 1)) ** 2
            page.evaluate("([o, y]) => setFade(o, y)", [1 - left, 24 * left])
            yield shot(), 1
        page.evaluate("setFade(1, 0)")
        yield shot(), count - fade_in - fade_out
        for n in range(1, fade_out + 1):
            page.evaluate("o => setFade(o, 0)", 1 - n / fade_out)
            yield shot(), 1


def _show(page, i, screen, look):
    page.evaluate("setFade(1, 0)")
    if not page.evaluate("d => setSlide(d)", screen):
        raise ValueError(f"screen {i + 1} of the reel has too much text: split it or shorten it")
    off = page.evaluate("([d, look]) => drawSlide(d, 0, look)", [screen, look])
    if off:
        raise ValueError(f"the {off[0]} runs off the edge of screen {i + 1}: move it or make it smaller")


def render_reel(screens: list[dict], out_dir: Path, template: str = "ivory", look: dict | None = None,
                pace: str = "natural", pauses=(), cover: int = 0) -> list[Path]:
    """Writes 01.png (the cover) and reel.mp4. A failure leaves the old files as they were."""
    counts = frame_counts([s["units"] for s in screens], pace, pauses)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        video, log = Path(tmp) / "reel.mp4", Path(tmp) / "log.txt"
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
            page.goto(TEMPLATE.resolve().as_uri())
            page.add_script_tag(path=str(SCRIPT))
            if STYLES[template]:
                page.add_style_tag(content=STYLES[template])
            missing = [f for f in page.evaluate(FONTS_JS) if "EB Garamond" in f]
            if missing:
                raise RuntimeError(f"fonts did not load: {missing}")
            cover = cover if cover < len(screens) else 0  # the text got shorter since the cover was chosen
            _show(page, cover, screens[cover], look)
            image = strip_png(page.screenshot(type="png"))
            with log.open("wb") as err:
                encoder = subprocess.Popen(_encoder(video), stdin=subprocess.PIPE, stderr=err)
                try:
                    for jpeg, repeats in _frames(page, screens, counts, look):
                        for _ in range(repeats):
                            encoder.stdin.write(jpeg)
                    encoder.stdin.close()
                    code = encoder.wait()
                except OSError:  # ffmpeg stopped reading; its own message says why
                    code = encoder.wait() or 1
                finally:
                    if encoder.poll() is None:
                        encoder.kill()
                        encoder.wait()
            if code:
                raise RuntimeError("ffmpeg could not make the video: " + log.read_text(errors="replace").strip()[-300:])
        finally:
            browser.close()
        part = out_dir / "reel.mp4.tmp"
        shutil.copyfile(video, part)
    os.replace(part, out_dir / "reel.mp4")
    (out_dir / "01.png").write_bytes(image)
    return [out_dir / "01.png", out_dir / "reel.mp4"]
