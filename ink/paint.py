"""Draws a video that Claude or Codex edited: the cut recording, moving graphics written as code, and captions.

The graphics are a model's own HTML, CSS and JavaScript, so they run in a browser that has nothing to reach: every
request but the page, its fonts and the frames of this one video is refused, and code that hangs is stopped."""

import base64
import os
import queue
import subprocess
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from ink import clip, reel

PAGE = Path(__file__).parent / "templates" / "graphics.html"
FONTS = Path(__file__).parent / "fonts"
WIDTH, HEIGHT, FPS = clip.WIDTH, clip.HEIGHT, clip.FPS
HOME = "http://studio.invalid"  # no such place: everything it "serves" comes from _serve
CHUNK = 60  # frames a tab draws before it hands them over
PATIENCE = 4000  # milliseconds one frame of a graphic may take
RULES = ("default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; style-src 'unsafe-inline'; "
         f"img-src {HOME} data: blob:; font-src {HOME}; form-action 'none'; base-uri 'none'")
SHUT = ["--host-resolver-rules=MAP * ~NOTFOUND", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]


class Page:
    """One closed browser tab with the film in it."""

    def __init__(self, browser, film, frames):
        self.film, self.frames = film, frames
        self.context = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1,
                                           service_workers="block", accept_downloads=False)
        self.context.route("**/*", self._serve)
        self.page = self.context.new_page()
        self.page.goto(HOME + "/")
        self.tools = self.context.new_cdp_session(self.page)
        self.page.evaluate("data => { window.given = data }", film)
        self.run("start(given)")
        self.page.evaluate("""() => Promise.all(["400 40px 'EB Garamond'", "700 40px 'Bricolage Grotesque'", "40px 'Anton'",
            "40px 'Instrument Serif'", "italic 40px 'Instrument Serif'", "italic 40px 'EB Garamond'", "40px 'JetBrains Mono'",
            "40px 'Caveat'"].map(f => document.fonts.load(f)))""")

    def _serve(self, route):
        url = urlsplit(route.request.url)
        name = url.path.rpartition("/")[2]
        if f"{url.scheme}://{url.netloc}" != HOME or route.request.method != "GET":
            return route.abort()
        if url.path == "/":
            return route.fulfill(body=PAGE.read_text("utf-8"), content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy": RULES})
        if url.path == f"/fonts/{name}" and name in [p.name for p in FONTS.iterdir()]:
            return route.fulfill(body=(FONTS / name).read_bytes(), content_type="font/woff2")
        if url.path == f"/frame/{name}" and name.removesuffix(".jpg").isdigit():
            picture = self.frames(int(name.removesuffix(".jpg")))
            if picture:
                return route.fulfill(body=picture, content_type="image/jpeg")
        return route.abort()

    def run(self, code):
        """Runs the model's code, and stops it when it does not end."""
        try:
            answer = self.tools.send("Runtime.evaluate", {"expression": code, "timeout": PATIENCE, "returnByValue": True})
        except PlaywrightError as e:
            if "terminated" not in str(e):
                raise
            raise ValueError("the graphics stopped working: their code does not end") from None
        if "exceptionDetails" in answer:
            about = answer["exceptionDetails"]
            raise ValueError("the graphics stopped working: "
                             + str(about.get("exception", {}).get("description") or about.get("text"))[:300])
        return answer["result"].get("value")

    def frame(self, n, speaker=True):
        if speaker:
            self.page.evaluate("url => show(url)", f"/frame/{n}.jpg")
        try:
            self.run(f"seek({n / FPS})")
        except ValueError as e:
            shot = next((s["n"] for s in self.film["shots"] if s["start"] <= n / FPS < s["end"]), None)
            raise ValueError(f"{e} (graphic {shot})" if shot else str(e)) from None

    def shot(self, quality=93):
        """One frame as a JPEG. A busy computer sometimes refuses, and one of thousands must not lose the video."""
        for wait in (300, 1500):
            try:
                return self.page.screenshot(type="jpeg", quality=quality)
            except PlaywrightError:
                self.page.wait_for_timeout(wait)
        return self.page.screenshot(type="jpeg", quality=quality)


def _launch(p):
    return p.chromium.launch(args=SHUT)


class Frames:
    """The frames of the cut video from one number on, read from ffmpeg a stretch at a time."""

    def __init__(self, video):
        self.video, self.first, self.pictures = video, 0, []

    def __call__(self, n):
        if not self.first <= n < self.first + len(self.pictures):
            self.load(n, 1)
        return self.pictures[n - self.first] if self.pictures else None

    def load(self, first, count):
        raw = clip._ffmpeg("-ss", max(0, (first - 0.25) / FPS), "-i", self.video, "-frames:v", count, "-an",
                           "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", 2, "-pix_fmt", "yuvj420p", "-")
        self.first, self.pictures = first, [b"\xff\xd8\xff" + part for part in raw.split(b"\xff\xd8\xff")[1:]]
        # The last frame of the sound can be past the last picture.
        self.pictures += self.pictures[-1:] * (count - len(self.pictures))


def inspect(film, video, moments):
    """Looks at the film before it is made. moments: [(shot number or None, seconds)].

    Returns (one JPEG for each moment, [what is wrong], [{the words in the graphics of each shot}])."""
    pictures, wrong, said, drawn = [], [], [set() for _ in film["shots"]], [[0, 0] for _ in film["shots"]]
    last = max(0, round(film["seconds"] * FPS) - 1)
    with sync_playwright() as p:
        browser = _launch(p)
        try:
            page = Page(browser, film, Frames(video) if video else lambda n: None)
            for shot, at in moments:
                page.frame(min(last, round(at * FPS)), bool(video))
                if shot is not None:
                    seen = page.run(f"look({shot})")
                    said[shot] |= set(seen["said"])
                    drawn[shot] = [max(drawn[shot][0], seen["words"]), max(drawn[shot][1], seen["drawings"])]
                    wrong += [f"graphic {film['shots'][shot]['n']} at {at - film['shots'][shot]['start']:.1f} s: {w}" for w in seen["found"]]
                pictures.append(page.shot(80))
            wrong += [f"graphic {s['n']} is only words: draw what the sentence is about" for s, (words, shapes)
                      in zip(film["shots"], drawn) if words and not shapes]
            wrong += page.run("errors")
        finally:
            browser.close()
    return pictures, list(dict.fromkeys(wrong)), said


def sheets(pictures, labels, across=4, down=2):
    """The pictures side by side on a few JPEGs, each with its label, for a model to look at."""
    out = []
    with sync_playwright() as p:
        browser = _launch(p)
        try:
            page = browser.new_page(viewport={"width": across * 380, "height": down * 712}, device_scale_factor=1)
            for i in range(0, len(pictures), across * down):
                page.set_content("<style>body{margin:0;background:#222;display:flex;flex-wrap:wrap;font:600 22px sans-serif;"
                                 "color:#fff}figure{margin:0;width:380px;height:712px;text-align:center}img{width:372px;"
                                 "height:661px;object-fit:contain}figcaption{line-height:42px}</style>")
                page.evaluate("""rows => Promise.all(rows.map(([src, text]) => {
                    const f = document.createElement("figure"), i = new Image(), c = document.createElement("figcaption");
                    c.textContent = text; f.append(c, i); document.body.append(f); i.src = src; return i.decode(); }))""",
                              [["data:image/jpeg;base64," + base64.b64encode(a).decode(), b]
                               for a, b in zip(pictures[i:i + across * down], labels[i:i + across * down])])
                out.append(page.screenshot(type="jpeg", quality=80))
        finally:
            browser.close()
    return out


def _draw(film, video, chunks, box, stop):
    """One browser tab in its own thread. It puts each chunk of frames, or the error that ended it, in box."""
    def put(item):
        while not stop.is_set():
            try:
                return box.put(item, timeout=0.5)
            except queue.Full:
                pass

    try:
        frames = Frames(video)
        with sync_playwright() as p:
            browser = _launch(p)
            try:
                page = Page(browser, film, frames if video else lambda n: None)
                for numbers in chunks:
                    if stop.is_set():
                        return
                    if video:
                        frames.load(numbers[0], len(numbers))
                    shots = []
                    for n in numbers:
                        page.frame(n, bool(video))
                        shots.append(page.shot())
                    put(shots)
            finally:
                browser.close()
    except Exception as e:
        put(e)


def _tabs():
    return max(1, min(4, (os.cpu_count() or 1) // 3))


def draw(film, video, sound, out, tell=lambda share: None):
    """Writes the finished video to out. video: the cut recording, or None when there is no speaker. sound: a file
    whose sound is used as it is, or None."""
    total = round(film["seconds"] * FPS)
    chunks = [range(n, min(n + CHUNK, total)) for n in range(0, total, CHUNK)]
    tabs = min(_tabs(), len(chunks))
    boxes, stop = [queue.Queue(maxsize=2) for _ in range(tabs)], threading.Event()
    threads = [threading.Thread(target=_draw, args=(film, video, chunks[k::tabs], boxes[k], stop), daemon=True)
               for k in range(tabs)]
    with tempfile.TemporaryDirectory() as tmp:
        silent, log = Path(tmp) / "silent.mp4", Path(tmp) / "log.txt"
        with log.open("wb") as err:
            encoder = subprocess.Popen(reel._encoder(silent), stdin=subprocess.PIPE, stderr=err)
            try:
                for t in threads:
                    t.start()
                for n in range(len(chunks)):
                    shots = boxes[n % tabs].get(timeout=300)
                    if isinstance(shots, Exception):
                        raise shots
                    for shot in shots:
                        encoder.stdin.write(shot)
                    tell((n + 1) / len(chunks))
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
        clip._ffmpeg("-i", silent, *(["-i", sound, "-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy"] if sound else []),
                     "-c:v", "copy", "-t", film["seconds"], "-map_metadata", "-1", "-fflags", "+bitexact",
                     "-movflags", "+faststart", out)
