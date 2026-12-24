"""Generated reels: any writing over a picture drawn by code, with the words timed to a reading.

The pictures are written by hand in templates/scene.html. A model (or the rules below) only picks from this menu, so
nothing it returns is ever run and it can never change a word. Every frame is worked out from the time alone, so several
browser tabs draw parts of the same video at once.
"""

import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from ink import reel
from ink.render import FONTS_JS, strip_png

TEMPLATE = Path(__file__).parent / "templates" / "scene.html"
WIDTH, HEIGHT, FPS, PACES = reel.WIDTH, reel.HEIGHT, reel.FPS, reel.PACES
MAX_SECONDS = 120
MAX_LINES = 60
CHUNK = 15  # frames a tab draws before it hands them over

# id: (name, when it fits, words that point to it)
SCENES = {
    "rain": ("Rain on glass", "rain, storms, sadness, loneliness, a window at night",
             "rain rainy storm window glass wet sad sadness lonely alone grey tears cry"),
    "stars": ("Stars", "space, wonder, dreams, night sky, huge and calm",
              "star stars space sky moon night universe galaxy planet cosmic dream dreams dreamy infinite"),
    "sunrise": ("Sunrise over water", "sunrise, morning, sea, hope, warmth, new beginnings",
                "sun sunrise sunset morning dawn sea ocean water wave waves warm hope hopeful begin beginning summer"),
    "big": ("Big type", "tips, lists, facts, energy, bright colour, fast and bold",
            "tip tips habit habits list step steps bold bright fast energy energetic punchy fun hype gym loud fact facts"),
    "map": ("Paper map", "being lost, journeys, travel, paths, plans, memory",
            "map maps lost journey travel path paths road roads way trip explore wander compass plan"),
    "drift": ("Soft drift", "anything else, quiet thoughts, gentle and abstract", ""),
}
MOVES = {
    "holds": ("Holds", "nothing changes, the picture stays as it is", ""),
    "draws": ("Is drawn", "the picture is drawn or built up from nothing", "draw drawing drew write writing wrote build built make made"),
    "closer": ("Moves closer", "the camera moves in on a detail", "closer close look near small detail inside"),
    "back": ("Pulls back", "the camera moves away to show the whole thing", "whole everything world far all"),
    "breaks": ("Breaks", "it cracks, splits or falls to pieces", "break breaks broke broken crack cracked shatter shattered split pieces fell"),
    "scatters": ("Blows away", "wind or time carries it off", "wind scatter scattered blow blown away gone drift vanish dust ashes"),
    "fades": ("Goes dark", "it goes dark, ends or falls asleep", "dark darkness fade fades faded end ended death sleep silence out"),
}
DESTROYS = ("breaks", "scatters", "fades")
LIGHT_WORDS = set(
    "a about am an and any are as at be been but by can could did do does for from had has have he her here him his how i "
    "i'm if in into is it it's its just like me more my no not now of on one only or our out she so some than that the "
    "their them then there these they this to too up us very was we were what when where which who will with would you "
    "you're your after again before because go goes going into over through under until while".split())


def _plain(word):
    return re.sub(r"[^\w']", "", word.lower().replace("’", "'")).strip("'")


def _words(text):
    return [w for w in map(_plain, text.split()) if w]


def _match(menu, text):
    """The menu item most of whose words are in the text, or None."""
    found = _words(text)
    scores = {key: sum(found.count(w) for w in item[2].split()) for key, item in menu.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else None


def destroys(text):
    """True when the line itself speaks of something breaking, blowing away or ending."""
    return _match({k: MOVES[k] for k in DESTROYS}, text) is not None


def draws(text):
    return _match({"draws": MOVES["draws"]}, text) is not None


def strong_word(text):
    """The number of the word to stress: the longest that carries meaning. The model was poor at this."""
    words = [_plain(w) for w in text.split()]
    heavy = [i for i, w in enumerate(words) if w and w not in LIGHT_WORDS and not w.isdigit()]
    return max(heavy, key=lambda i: (len(words[i]), i)) if heavy else None


def plan_by_rules(texts, feel=""):
    """A plan with no model: words in the prompt pick the scene, then words in the text."""
    scene = (feel and _match(SCENES, feel)) or _match(SCENES, " ".join(texts)) or "drift"
    return {"scene": scene, "pace": "quick" if scene == "big" else "natural",
            "moves": [_match(MOVES, t) or "holds" for t in texts]}


def make_lines(texts, plan):
    return [{"text": t, "scene": plan["scene"], "move": m, "strong": strong_word(t)}
            for t, m in zip(texts, plan["moves"])]


def fit_lines(lines, texts):
    """The planned lines for texts that changed since. A line that is still there keeps its plan; a new one follows on."""
    left, out = list(lines), []
    for text in texts:
        found = next((n for n, line in enumerate(left) if line["text"] == text), None)
        if found is not None:
            out.append(left[found])
            del left[:found + 1]
        else:
            near = out[-1] if out else lines[0] if lines else {}
            out.append({"text": text, "scene": near.get("scene", "drift"), "move": "holds", "strong": strong_word(text)})
    return out


def clean_choices(choices, texts):
    """The author's own choices, {line number: {scene, move, strong}}, checked. {} gives a line back to the studio."""
    out = {}
    for key, choice in choices.items():
        if not (str(key).isdigit() and int(key) < len(texts)) or not isinstance(choice, dict):
            raise ValueError(f"there is no line {key}")
        i = int(key)
        if set(choice) - {"scene", "move", "strong"}:
            raise ValueError("a line has only a scene, a move and a strong word")
        if "scene" in choice and choice["scene"] not in list(SCENES):
            raise ValueError(f"scene must be one of: {', '.join(SCENES)}")
        if "move" in choice and choice["move"] not in list(MOVES):
            raise ValueError(f"move must be one of: {', '.join(MOVES)}")
        strong = choice.get("strong")
        if strong is not None and not (type(strong) is int and 0 <= strong < len(texts[i].split())):
            raise ValueError(f"line {i + 1} has no word {strong}")
        out[str(i)] = dict(choice)
    return out


def _timed(texts, pace):
    """Word starts and line ends for a silent reel, at a calm reading speed."""
    step, at, out = PACES[pace] / reel.WORDS_PER_SECOND, 0.0, []
    for text in texts:
        count = len(text.split())
        starts = [round(at + 0.1 + k * step * 0.7, 3) for k in range(count)]
        out.append(starts)
        at += max(reel.MIN_SECONDS, 0.6 * PACES[pace] + 0.4 + count * step)
    return out, round(at + reel.LAST_HOLD, 3)


def film(lines, pace="natural", voice=None, signature="", sig_uri=""):
    """What start() in scene.html plays. voice: {"starts": [[seconds of each word] per line], "seconds": length}."""
    texts = [line["text"] for line in lines]
    if not texts:
        raise ValueError("there is no text to show")
    if len(texts) > MAX_LINES:
        raise ValueError(f"the reel has {len(texts)} lines; use at most {MAX_LINES}")
    starts, total = (voice["starts"], round(voice["seconds"] + 0.8, 3)) if voice else _timed(texts, pace)
    if total > MAX_SECONDS:
        raise ValueError(f"the reel would be {round(total)} seconds long; "
                         f"use less text{'' if voice else ' or a quicker pace'} to stay under {MAX_SECONDS}")
    out = []
    for line, begins in zip(lines, starts):
        words = [{"w": w, **({"br": True} if last and n < len(rows) else {})}
                 for rows in [line["text"].split("\n")] for n, row in enumerate(rows, 1)
                 for ws in [row.split()] for last, w in ((k == len(ws) - 1, w) for k, w in enumerate(ws))]
        out.append({"at": begins[0], "scene": line["scene"], "move": line["move"], "strong": line["strong"],
                    "words": [{**w, "at": at} for w, at in zip(words, begins)]})
    return {"lines": out, "total": total, "signature": signature, "signatureImage": sig_uri}


def _open(browser, data):
    page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
    page.goto(TEMPLATE.resolve().as_uri())
    missing = [f for f in page.evaluate(FONTS_JS) if "EB Garamond" in f]
    if missing:
        raise RuntimeError(f"fonts did not load: {missing}")
    long = page.evaluate("d => start(d)", data)
    if long:
        raise ValueError(f"line {long[0] + 1} of the reel is too long to fit: split it or shorten it")
    return page


def _shot(page):
    """One frame. A busy computer sometimes refuses a screenshot, and one of thousands must not lose the video."""
    for wait in (300, 1500):
        try:
            return page.screenshot(type="jpeg", quality=93)
        except PlaywrightError:
            page.wait_for_timeout(wait)
    return page.screenshot(type="jpeg", quality=93)


def _draw(data, chunks, box, stop):
    """One browser tab in its own thread. It puts each chunk of frames, or the error that ended it, in box."""
    def put(item):
        while not stop.is_set():
            try:
                return box.put(item, timeout=0.5)
            except queue.Full:
                pass

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = _open(browser, data)
                for frames in chunks:
                    if stop.is_set():
                        return
                    shots = []
                    for n in frames:
                        page.evaluate("t => { seek(t) }", n / FPS)
                        shots.append(_shot(page))
                    put(shots)
            finally:
                browser.close()
    except Exception as e:
        put(e)


def _tabs():
    return max(1, min(3, (os.cpu_count() or 1) // 4))


def _add_sound(silent, sound, seconds, out):
    subprocess.run([reel.find_ffmpeg(), "-v", "error", "-y", "-i", str(silent), "-i", str(sound),
                    "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                    "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,apad", "-ar", "48000", "-c:a", "aac", "-b:a", "160k",
                    "-t", str(seconds), "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
                    "-movflags", "+faststart", str(out)], check=True, capture_output=True)


def render(data, out_dir, sound=None):
    """Writes 01.png (the cover) and reel.mp4 from film(). A failure leaves the old files as they were."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    total = round(data["total"] * FPS)
    first = data["lines"][1]["at"] - 0.5 if len(data["lines"]) > 1 else data["total"] - 0.1
    with sync_playwright() as p:  # the cover first: it also finds a line that does not fit before any drawing starts
        browser = p.chromium.launch()
        try:
            page = _open(browser, data)
            page.evaluate("t => { seek(t) }", max(0, first))
            image = strip_png(page.screenshot(type="png"))
        finally:
            browser.close()
    chunks = [range(n, min(n + CHUNK, total)) for n in range(0, total, CHUNK)]
    tabs = min(_tabs(), len(chunks))
    boxes, stop = [queue.Queue(maxsize=2) for _ in range(tabs)], threading.Event()
    threads = [threading.Thread(target=_draw, args=(data, chunks[k::tabs], boxes[k], stop), daemon=True)
               for k in range(tabs)]
    with tempfile.TemporaryDirectory() as tmp:
        video, log = Path(tmp) / "silent.mp4", Path(tmp) / "log.txt"
        with log.open("wb") as err:
            encoder = subprocess.Popen(reel._encoder(video), stdin=subprocess.PIPE, stderr=err)
            try:
                for t in threads:
                    t.start()
                for n in range(len(chunks)):
                    shots = boxes[n % tabs].get(timeout=180)
                    if isinstance(shots, Exception):
                        raise shots
                    for shot in shots:
                        encoder.stdin.write(shot)
                encoder.stdin.close()
                code = encoder.wait()
            except BrokenPipeError:  # ffmpeg stopped reading; its own message says why
                code = encoder.wait() or 1
            except queue.Empty:
                raise RuntimeError("drawing the video stopped halfway; run it again") from None
            finally:
                stop.set()
                if encoder.poll() is None:
                    encoder.kill()
                    encoder.wait()
                for t in threads:
                    if t.is_alive():
                        t.join(timeout=30)
        if code:
            raise RuntimeError("ffmpeg could not make the video: " + log.read_text(errors="replace").strip()[-300:])
        if sound:
            silent, video = video, Path(tmp) / "reel.mp4"
            _add_sound(silent, sound, data["total"], video)
        part = out_dir / "reel.mp4.tmp"
        shutil.copyfile(video, part)
    os.replace(part, out_dir / "reel.mp4")
    (out_dir / "01.png").write_bytes(image)
    return [out_dir / "01.png", out_dir / "reel.mp4"]
