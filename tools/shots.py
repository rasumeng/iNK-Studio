"""Screenshot the web app with made-up content, to brief Codex and to show results.

    python tools/shots.py "job/{poem}" review-before
    python tools/shots.py home home --click "Expand"

Saves design/<name>-<size>-<theme>.png. Uses a throwaway jobs folder, never the real one.
"""

import argparse
import os
import re
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
SIZES = {"phone": (390, 844), "desktop": (1440, 900)}
TOKEN = "s" * 43
POEM = """The kettle hums before the street is up and I am already counting the small sounds, the spoon, the tap, the radio two floors down that never quite finds its station.

Morning comes in sideways,
a stripe across the tiles.

I leave the second cup out
in case the day has company.
Nobody rings. The steam climbs anyway,
and I decide that this is allso a kind of visit.
"""

TIPS = """Three small habits that made my mornings easier

1. Put the phone in another room before bed.

2. Drink a glass of water before coffee.

3. Write one line about today, even a dull one.
"""

SAID = """So um, here are three things I wish I knew before I grew tomatoes. First, plant them deep, right up to the top leaves.
Second, water the the soil and not the leaves. And um, third, pick them early and let them finish on the window."""

TALK = SAID + """
Nobody tells you the first year is mostly waiting. You dig, you plant, and then you stand there with a hose. I checked the
beds every morning before work, and nothing had changed. That slow part is what I ended up loving.
Why do we water at noon? Because it is when we remember. The plants would rather have it early, when the ground is still
cool. Half of what you pour at noon is gone by one.
Here is the mistake I made with the beans. I planted all of them in one weekend, so they were all ready in one weekend.
We ate beans for nine days. Now I plant a short row every two weeks, and there is always a little.
My neighbor never measures anything. She pushes a finger into the soil and knows. I bought a meter, two apps and a chart, and
she still wins every year. So I put the chart away and started using my hands.
People ask me if it saves money. It does not, not the way I do it. But I know what a carrot is supposed to taste like, and I
am outside for an hour every day. That is worth more to me than the shopping."""
# What the clip finder would say about it, best first: the opening words and the reason.
FINDS = {"Here is the": "tells a story", "My neighbor never": "a funny moment", "Nobody tells you": "says something personal",
         "Why do we": "answers a question", "People ask me": "makes a strong point"}


def sample_clip(root, folder, said=SAID):
    """An uploaded video with made-up speech, so no speech model is needed."""
    from ink import clip, jobs, moments

    words, at = [], 1.2
    for word in said.split():
        words.append([word, round(at, 2)])
        at += 1.9 if word[-1] in ".!?" else 0.34
    seconds = round(at, 1)
    quiet = [[round(t + 0.4, 2), round(t + 1.9, 2)] for w, t in words if w[-1] in ".!?"]
    clip.hear = lambda base, info: {"words": words, "quiet": [[0, 1.2], *quiet]}
    if said == TALK:
        text = said.split()
        starts = {o: next(words[i][1] - 0.1 for i in range(len(text)) if text[i:i + 3] == o.split()) for o in FINDS}
        moments.find = lambda *a: ([{"start": round(b, 2), "end": round(min([x for x in starts.values() if x > b], default=seconds), 2),
                                     "why": FINDS[o]} for o, b in starts.items()], False)
    video = Path(folder) / "sample.mp4"
    clip._ffmpeg("-f", "lavfi", "-i", f"gradients=s=540x960:c0=0x6b7f5c:c1=0xd9b28c:duration={seconds}:speed=0.02:rate=30",
                 "-f", "lavfi", "-i", f"sine=220:duration={seconds}", "-shortest", "-preset", "ultrafast", video)
    return jobs.create_clip(root, video, "Tomato tips", "")


def sample_stock(folder):
    """Made-up search results, so no key and no internet are needed. The word "nothing" finds nothing."""
    from ink import clip, stock

    picture, film = Path(folder) / "stock.png", Path(folder) / "stock.mp4"
    clip._ffmpeg("-f", "lavfi", "-i", "gradients=s=720x1280:c0=0x31506b:c1=0xc7d3d9", "-frames:v", 1, picture)
    clip._ffmpeg("-f", "lavfi", "-i", "gradients=s=640x360:c0=0x7a3b2e:c1=0xe8c07d:duration=5:speed=0.05:rate=30", film)

    def preview(n):
        svg = f"<svg xmlns='http://www.w3.org/2000/svg' width='360' height='{640 if n % 3 else 480}'><rect width='100%' " \
              f"height='100%' fill='hsl({n * 37 % 360} 35% 55%)'/></svg>"
        return "data:image/svg+xml," + quote(svg)

    stock.search = lambda key, kind, words, page=1: {"more": page < 2 and words != "nothing", "hits": [] if words == "nothing" else [
        {"id": n + page * 100, "kind": kind, "preview": preview(n + page), "alt": "a made-up result",
         "seconds": 5 if kind == "clip" else None} for n in range(24)]}
    stock.fetch = lambda kind, hit: ((film if kind == "clip" else picture).read_bytes(), "https://pixabay.com/")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("route", help="the part after #/ in the address; {poem}, {card}, {reel}, {clip} and {talk} (a long one) become the sample jobs")
    ap.add_argument("name")
    ap.add_argument("--click", action="append", default=[], help="press the button or link with this name first")
    a = ap.parse_args()

    import uvicorn
    from playwright.sync_api import sync_playwright

    from ink import jobs, server

    out = REPO / "design"
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        os.environ["INK_JOBS_DIR"] = str(Path(tmp) / "jobs")
        config = {**jobs.DEFAULTS, "vault_dir": str(Path(tmp) / "vault")}
        root = jobs.jobs_dir(config)
        poem = jobs.create_job(root, POEM, "The second cup", "", {})
        card = jobs.create_job(root, "I leave the second cup out\nin case the day has company.", "Company", "", {},
                               content_type=jobs.SINGLE)
        reel = jobs.create_job(root, TIPS, "Three small habits", "", {}, content_type=jobs.REEL)
        clip = sample_clip(root, tmp, TALK if "{talk}" in a.route else SAID) if re.search("{clip}|{talk}", a.route) else None
        if clip:
            sample_stock(tmp)
            config["pixabay_key"] = "made-up"
        for job in filter(None, (poem, card, reel, clip)):
            jobs.run_job(job, config)

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        web = uvicorn.Server(uvicorn.Config(server.create_app(config, token=TOKEN), port=port, log_level="error"))
        threading.Thread(target=web.run, daemon=True).start()
        while not web.started:
            time.sleep(0.05)
        base = f"http://127.0.0.1:{port}"
        route = a.route.format(poem=poem.name, card=card.name, reel=reel.name, clip=clip and clip.name, talk=clip and clip.name)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for size, (w, h) in SIZES.items():
                for theme in ("light", "dark"):
                    ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=theme,
                                              has_touch=size == "phone")
                    ctx.add_cookies([{"name": server.COOKIE, "value": TOKEN, "url": base}])
                    page = ctx.new_page()
                    page.on("pageerror", lambda e: print("PAGE ERROR", e))
                    page.on("console", lambda m: m.type == "error" and print("CONSOLE", m.text))
                    page.goto(f"{base}/#/{route}")
                    page.wait_for_timeout(900)
                    for label in a.click:
                        page.get_by_role("button", name=label).or_(page.get_by_role("link", name=label)).first.click()
                        page.wait_for_timeout(400)
                    wide = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                    path = out / f"{a.name}-{size}-{theme}.png"
                    page.screenshot(path=str(path), full_page=True)
                    print(path.relative_to(REPO).as_posix(), f"SCROLLS SIDEWAYS {wide}px" if wide > 0 else "")
                    ctx.close()
            browser.close()


if __name__ == "__main__":
    main()
