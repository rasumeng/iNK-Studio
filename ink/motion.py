"""An animated edit of a timeline: Claude or Codex tightens a talk and draws moving graphics for it, as one proposal.

It gets the words, numbered, and some stills, and answers with one JSON plan: what to cut by word number, and `shots`, each
a graphic written in HTML, CSS and JavaScript for a stretch of words. The studio works out every time, looks at the
graphics over stills of the video, and lets the editor correct its work once or twice. Each graphic then becomes a silent
video file and a layer on the timeline, so the author can move, trim or remove it like any other.

The graphics are a model's code: they only ever run in the closed browser of ink/paint.py (no network, no files, a time
limit), and what the page gets is the finished video file. Captions stay the words that were heard, and words in a
graphic that nobody said are listed for the author. ink/editor.py is the older form of this, for single posts."""

import base64
import copy
import json
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from ink import blocks, clip, cutout, editor, frame, helper, paint, projects, proposals, sequence, stock, style, voice, words

PAGE = Path(__file__).parent / "templates" / "motion.html"
FPS = sequence.FPS
MAX_SECONDS = 180  # of video: a longer one costs a lot and is better told as clips
MAX_SHOTS = 40
MAX_FOUND, CHOICES = 6, 8  # pictures from Pixabay in one edit, and how many results the editor chooses each from
MOST_WORDS = 14  # in one caption the editor sets apart
ROUNDS = 2  # times the editor sees its work; the second time only when something measured is still wrong
BIG_LEAST = 1.2  # seconds
LEAD = 0.12  # seconds a graphic starts before its first word
STAY = 0.8  # seconds a graphic stays after the last thing in it has changed
LOOKS = 8  # stills of the video it starts from
MOST_ZOOM = 1.3
PLACES = {"over": "Full", "top": "Top", "away": "Full"}  # what the editor calls it: the layer's place
CAPTIONS = {"captions": "On", "caption_style": "Highlight", "caption_place": "Low"}  # for a video that has none yet


# --- the words on the timeline -----------------------------------------------------------------------------------

def spoken(root, project_id, doc):
    """[{"word", "key", "at", "ends"}] in the order the timeline says them: at is when, in seconds of the video, key
    finds the same word again after a cut, and ends is whether the clip stops before the next word."""
    assets = {a["id"]: a for a in projects._assets(projects._folder(root, project_id))}
    heard, out, before, times = {}, [], 0, {}
    for c in doc["tracks"][0]["clips"]:
        asset = assets.get(c["asset_id"])
        if asset and asset["kind"] != "image" and asset["id"] not in heard:
            heard[asset["id"]] = words.corrected(words.cached(root, project_id, asset) or [],
                                                 words.fixes(root, project_id, asset))
        for i, (word, at) in enumerate(heard.get(c["asset_id"], [])):
            if word and c["in_ms"] <= at + 50 < c["out_ms"]:
                key = (c["asset_id"], i)
                times[key] = times.get(key, -1) + 1
                out.append({"word": word, "key": [*key, times[key]], "at": (before + max(0, at - c["in_ms"])) / 1000,
                            "source": at, "clip": c["id"]})
        before += c["out_ms"] - c["in_ms"]
    return out


def _seconds(doc):
    return sum(c["out_ms"] - c["in_ms"] for c in doc["tracks"][0]["clips"]) / 1000


# --- the plan ----------------------------------------------------------------------------------------------------

def clean(plan, count, before=None, look=None, make=None):
    """The plan, checked, with every part it may leave out filled in. before: the plan it corrects, whose shots it may
    name with {"keep": number} instead of writing them again. look: the author's style; the plan cannot change it. make: writes the code of a ready-made shot (blocks.build)."""
    if not isinstance(plan, dict):
        raise ValueError("the plan must be a JSON object")
    before = before or {}
    look = look or style.CALM
    out = {"say": " ".join(str(plan.get("say") or "").split())[:600], "theme": style.theme(look),
           "captions": plan.get("captions", before.get("captions", True)) is not False}

    def word(n, what):
        if type(n) is not int or not 0 <= n < count:
            raise ValueError(f"{what}: there is no word {n}")
        return n

    out["drop"] = []
    for row in plan.get("drop", before.get("drop", [])) or []:
        if not isinstance(row, list) or len(row) not in (2, 3):
            raise ValueError("drop must be a list of [first word, last word, reason]")
        first, last = word(row[0], "drop"), word(row[1], "drop")
        if first > last:
            raise ValueError(f"drop: {first} comes after {last}")
        out["drop"].append([first, last])
    out["look"] = _look(plan.get("caption_look", before.get("look", {})), "caption_look")
    out["pieces"] = []
    for row in plan.get("caption_pieces", [{**p, **p["look"]} for p in before.get("pieces", [])]) or []:
        if not isinstance(row, dict):
            raise ValueError("caption_pieces must be a list of objects")
        first, last = word(row.get("from"), "caption_pieces"), word(row.get("to"), "caption_pieces")
        if first > last or last - first >= MOST_WORDS:
            raise ValueError(f"caption_pieces: {first} to {last} must be one to {MOST_WORDS} words, in order")
        out["pieces"].append({"from": first, "to": last, "look": _look(
            {k: v for k, v in row.items() if k not in ("from", "to", "look")}, f"the caption at word {first}")})
    out["misheard"] = {}
    for row in plan.get("misheard", list(map(list, before.get("misheard", {}).items()))) or []:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("misheard must be a list of [word number, what was probably said]")
        maybe = " ".join(str(row[1]).split())[:words.MAX_WORD]
        if maybe:
            out["misheard"][word(row[0], "misheard")] = maybe
    for one in [out["look"], *(p["look"] for p in out["pieces"])]:
        _keep_colours(one, look)
    _lock(out, look)
    out["stock"] = []
    for row in plan.get("stock", before.get("stock", [])) or []:
        # A search suggestion only: one that is wrong is left out, and the edit stands.
        if (isinstance(row, dict) and row.get("kind") in ("picture", "clip") and type(row.get("from")) is int
                and type(row.get("to")) is int and 0 <= row["from"] <= row["to"] < count and len(out["stock"]) < 6):
            said_ = " ".join(str(row.get("words") or "").split())[:60]
            if said_:
                out["stock"].append({"from": row["from"], "to": row["to"], "kind": row["kind"], "words": said_})
    if sum(last - first + 1 for first, last in out["drop"]) > count / 2:
        raise ValueError("drop takes out more than half of what is said")
    shots, old = plan.get("shots", before.get("shots", [])), before.get("shots", [])
    if not isinstance(shots, list) or len(shots) > MAX_SHOTS:
        raise ValueError(f"shots must be a list of at most {MAX_SHOTS}")
    out["shots"] = []
    for i, shot in enumerate(shots, 1):
        if not isinstance(shot, dict):
            raise ValueError(f"shot {i} must be an object")
        if "keep" in shot:
            if type(shot["keep"]) is not int or not 1 <= shot["keep"] <= len(old):
                raise ValueError(f"shot {i} keeps shot {shot['keep']}, which does not exist")
            shot = {**old[shot["keep"] - 1], **{k: v for k, v in shot.items() if k != "keep"}}
        out["shots"].append(_shot(shot, i, word, make))
    out["shots"].sort(key=lambda s: s["from"])
    for one, after in zip(out["shots"], out["shots"][1:]):
        if after["from"] <= one["to"]:
            raise ValueError(f"the shots at words {one['from']} and {after['from']} overlap")
    out["pictures"] = []
    rows = plan.get("pictures", before.get("pictures", [])) or []
    if not isinstance(rows, list) or len(rows) > MAX_FOUND:
        raise ValueError(f"pictures must be a list of at most {MAX_FOUND}")
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError("pictures must be a list of objects")
        one = {"from": word(row.get("from"), f"picture {i}"), "to": word(row.get("to"), f"picture {i}")}
        if one["from"] > one["to"]:
            raise ValueError(f"picture {i} ends before it starts")
        if row.get("remove") is True:
            out["pictures"].append({**one, "remove": True})
            continue
        search = " ".join(str(row.get("words") or "").split())[:60]
        if row.get("kind") not in ("picture", "clip") or not search:
            raise ValueError(f'picture {i} needs "kind", picture or clip, and "words" to search for')
        pick = row.get("pick", 1)
        out["pictures"].append({**one, "kind": row["kind"], "words": search, "behind": row.get("behind") is True,
                                "pick": pick if type(pick) is int and 1 <= pick <= CHOICES else 1})
    out["pictures"].sort(key=lambda p: p["from"])
    for one, after in zip(out["pictures"], out["pictures"][1:]):
        if after["from"] <= one["to"]:
            raise ValueError(f"the pictures at words {one['from']} and {after['from']} overlap")
    for one in out["pictures"]:
        for shot in out["shots"]:
            if "remove" not in one and shot["html"] and shot["from"] <= one["to"] and one["from"] <= shot["to"]:
                raise ValueError(f"the picture at word {one['from']} and the shot at word {shot['from']} overlap: a moment has one of them")
    return out


def _look(given, what):
    """What the editor may set about captions, by the short names it uses: "size" is caption_size. Never their words."""
    if not isinstance(given, dict):
        raise ValueError(f"{what} must be an object")
    look = {("captions" if k == "hide" else f"caption_{k}"): ("Off" if v else "On") if k == "hide" else v for k, v in given.items()}
    try:
        projects._keys(look, projects.CAPTION_PROPS, what)
        projects._props(look)
    except ValueError as e:
        raise ValueError(f"{what}: {e}".replace("caption_", "")) from None
    return _look_of(look)


def _keep_colours(look, ours):
    """Caption colours the editor chose that are not of the author's style are left out: the style's stay."""
    allowed = {c.lower() for c in [*ours["colors"].values(), ours["captions"]["color"], ours["captions"]["mark"], "#ffffff", "#111111"]}
    for key in ("color", "mark"):
        if key in look and str(look[key]).lower() not in allowed:
            del look[key]


def _lock(plan, ours):
    """What makes a style's captions its own is not the editor's to change: their kind, and a colour that is not white."""
    fixed = ours["captions"]
    for look, whole in [(plan["look"], True), *((p["look"], False) for p in plan["pieces"])]:
        if "style" in fixed:
            look.pop("style", None)
        if whole and ours.get("on_paper"):
            look.pop("color", None)  # dark captions are for the page only
        if fixed["color"] != "#ffffff" and (whole or str(look.get("color", "")).lower() in ("#ffffff", "#111111")):
            look.pop("color", None)
    plan["pieces"] = [p for p in plan["pieces"] if p["look"]]


def _look_of(props):
    return {("hide" if k == "captions" else k.removeprefix("caption_")): v == "Off" if k == "captions" else v for k, v in props.items()}


def _props_of(look):
    return {("captions" if k == "hide" else f"caption_{k}"): ("Off" if v else "On") if k == "hide" else v for k, v in look.items()}


def _shot(shot, i, word, make=None):
    block = shot.get("block")
    if block and not shot.get("html"):
        first, last = word(shot.get("from"), f"shot {i}"), word(shot.get("to"), f"shot {i}")
        if not make or first > last:
            raise ValueError(f"shot {i} ends before it starts" if make else f"shot {i}: there is no ready-made shot here")
        try:
            shot = make(shot)
        except ValueError as e:
            raise ValueError(f"shot {i}: {e}") from None
    out = {"from": word(shot.get("from"), f"shot {i}"), "to": word(shot.get("to"), f"shot {i}"),
           "place": shot.get("place", "over"), "captions": shot.get("captions", True) is not False,
           "zoom": shot.get("zoom", 1), "idea": " ".join(str(shot.get("idea") or "").split())[:500]}
    if block in list(blocks.BLOCKS):
        out["block"] = block  # the studio wrote its code
        if shot.get("behind") is True and PLACES.get(out["place"]) == "Full":
            out["behind"] = True  # the speaker is drawn again, in front of it
    if out["from"] > out["to"]:
        raise ValueError(f"shot {i} ends before it starts")
    if out["place"] not in list(PLACES):
        raise ValueError(f"shot {i}: place must be one of: {', '.join(PLACES)}")
    if type(out["zoom"]) not in (int, float) or not 1 <= out["zoom"] <= MOST_ZOOM:
        raise ValueError(f"shot {i}: zoom must be 1 to {MOST_ZOOM}")
    for part in ("html", "css", "js"):
        out[part] = shot.get(part) or ""
        if not isinstance(out[part], str) or len(out[part]) > editor.MAX_CODE:
            raise ValueError(f"shot {i}: {part} must be text of at most {editor.MAX_CODE} characters")
    if not out["html"] and (out["place"] != "over" or out["zoom"] == 1):
        raise ValueError(f"shot {i} has no graphic and no zoom")
    return out


def _timed(plan, said, now, seconds):
    """The shots with their times in the edited video. said are the words the plan numbers, now the words after its cuts."""
    when = {tuple(w["key"]): w["at"] for w in now}
    times, out = [when.get(tuple(w["key"])) for w in said], []
    for n, shot in enumerate(plan["shots"], 1):
        heard = {k: times[k] for k in range(shot["from"], shot["to"] + 1) if times[k] is not None}
        if not heard:  # everything it was about is cut
            continue
        after = next((t for t in times[shot["to"] + 1:] if t is not None), None)
        start = max(0, min(heard.values()) - LEAD)
        if not out and start < 0.5:  # a graphic on the first words opens the video, without a blink of something else
            start = 0
        end = min(seconds, max(heard.values()) + 1.5, seconds if after is None else after - LEAD)
        if out:
            start = max(start, out[-1]["end"])
        if shot.get("block") == "big":  # one huge word needs a moment to be read, however fast it was said
            end = max(end, min(seconds, start + BIG_LEAST))
        start, end = round(start * FPS) / FPS, round(end * FPS) / FPS
        if end - start < projects.SHORTEST_LAYER / 1000:
            continue
        out.append({**shot, "n": n, "start": start, "end": end, "length": round(end - start, 3),
                    "words": {str(k): round(max(0, t - start), 3) for k, t in heard.items()},
                    "keys": [said[min(heard)]["key"], said[max(heard)]["key"]]})
    return out


# --- from the plan to a timeline ---------------------------------------------------------------------------------

def _without(doc, said, drop, assets):
    """The document without these passages."""
    cuts = {}
    for first, last in drop:
        for n in range(first, last + 1):
            one, after = said[n], said[n + 1] if n + 1 < len(said) else None
            clip_ = next(c for c in doc["tracks"][0]["clips"] if c["id"] == one["clip"])
            stops = after["source"] - 40 if after and after["clip"] == one["clip"] else clip_["out_ms"]
            cuts.setdefault(one["key"][0], []).append({"start": max(0, one["source"] - 40) / 1000, "end": stops / 1000})
    spoken_ = {a: ({"words": [[w["word"], w["source"]] for w in said if w["key"][0] == a]}, rows) for a, rows in cuts.items()}
    ops = proposals._pause_ops(doc["tracks"][0]["clips"], spoken_)
    # A clip that is dropped whole has nothing left to trim.
    gone = {c["id"] for c in doc["tracks"][0]["clips"] if (own := [n for n, w in enumerate(said) if w["clip"] == c["id"]])
            and all(any(a <= n <= b for a, b in drop) for n in own)}
    ops = [op for op in ops if op.get("clip") not in gone] + [{"op": "remove", "clip": i} for i in sorted(gone)]
    return proposals.apply_ops(doc, ops, assets, from_model=False, most=3 * projects.MAX_CLIPS) if ops else doc


def _on_paper(piece, ink):
    return piece["props"] == {"caption_color": ink} and not piece.get("text")


def _inked(doc, said, plan, ink):
    """The document with dark captions while a drawing of the editor's own has put its light page behind them, and only
    then: over the video they stay as they are. Ready-made shots show the words themselves."""
    doc = copy.deepcopy(doc)
    for track in doc["tracks"]:  # what an earlier edit set this way may not be under a page now
        if track["kind"] == "captions":
            track["clips"] = [p for p in track["clips"] if not _on_paper(p, ink)]
    doc["tracks"] = [t for t in doc["tracks"] if t["kind"] != "captions" or t["clips"]]
    dropped = {n for first, last in plan["drop"] for n in range(first, last + 1)}
    apart = {n for p in plan["pieces"] for n in range(p["from"], p["to"] + 1)}
    runs = []
    for shot in plan["shots"]:
        if not shot["html"] or shot.get("block") or shot["place"] == "over" or not shot["captions"]:
            continue
        run = []
        for n in range(shot["from"], shot["to"] + 1):
            if n in dropped:
                continue
            if n in apart:
                run = []
                continue
            if not run or len(run) == 5 or said[run[-1]]["clip"] != said[n]["clip"] or said[run[-1]]["word"][-1:] in ".!?":
                run = []
                runs.append(run)
            run.append(n)
    if not runs:
        return doc
    return proposals.with_pieces(doc, [{"asset_id": said[r[0]]["key"][0], "from_ms": said[r[0]]["source"],
                                        "to_ms": said[r[-1]]["source"] + 1, "props": {"caption_color": ink}} for r in runs])


def _zoomed(doc, shots, assets):
    """The document with the camera closer during the shots that ask for it: a clip of its own each time."""
    for shot in shots:
        if shot["zoom"] == 1:
            continue
        out, before = [], 0
        first, last = round(shot["start"] * 1000), round(shot["end"] * 1000)
        for c in doc["tracks"][0]["clips"]:
            length = c["out_ms"] - c["in_ms"]
            a, b = max(0, first - before), min(length, last - before)
            before += length
            least = projects.SHORTEST
            a, b = 0 if a < least else a, length if length - b < least else b
            if b - a < least or assets.get(c["asset_id"], {}).get("kind") != "video" or c["props"]["text"]:
                out.append(c)  # a title would come and go again at each part
                continue
            for x, y, closer in ((0, a, False), (a, b, True), (b, length, False)):
                if y > x:
                    scale = min(220, round(c["props"]["scale"] * shot["zoom"])) if closer else c["props"]["scale"]
                    out.append({**copy.deepcopy(c), "id": c["id"] if not x else projects._new_id("c"),
                                "in_ms": c["in_ms"] + x, "out_ms": c["in_ms"] + y, "props": {**c["props"], "scale": scale}})
        doc = copy.deepcopy(doc)
        doc["tracks"][0]["clips"] = out
    return doc


def _moment(doc, seconds):
    """(clip, source ms) the timeline is at."""
    at = round(seconds * 1000)
    for c in doc["tracks"][0]["clips"]:
        length = c["out_ms"] - c["in_ms"]
        if at < length:
            return c, c["in_ms"] + at
        at -= length
    return c, c["out_ms"] - 1


def _others(doc, graphics):
    """The author's own layers: everything that is not a graphic."""
    return [layer for layer in projects.track(doc, "layers") if layer["asset_id"] not in graphics]


def _with_layers(doc, layers):
    """The document with these layers and no others."""
    out = copy.deepcopy(doc)
    old = next((t for t in out["tracks"] if t["kind"] == "layers"), None)
    out["tracks"] = [t for t in out["tracks"] if t["kind"] != "layers"]
    if layers:
        out["tracks"].insert(1, {"id": old["id"] if old else projects._new_id("t"), "kind": "layers", "clips": layers})
    return out


# --- drawing ----------------------------------------------------------------------------------------------------

class Page(paint.Page):
    """One closed browser tab of this size with the graphics in it. It can reach its page and the fonts, nothing else."""

    def __init__(self, browser, film, size):
        self.context = browser.new_context(viewport={"width": size[0], "height": size[1]}, device_scale_factor=1,
                                           service_workers="block", accept_downloads=False)
        self.context.route("**/*", self._serve)
        self.page = self.context.new_page()
        self.page.goto(paint.HOME + "/")
        self.tools = self.context.new_cdp_session(self.page)
        self.page.evaluate("data => { window.given = data }", film)
        self.run("start(given)")
        self.page.evaluate("() => Promise.all([...document.fonts].map(f => f.load()))")

    def _serve(self, route):
        path = route.request.url.removeprefix(paint.HOME)
        if route.request.method == "GET" and path == "/":
            return route.fulfill(body=PAGE.read_text("utf-8"), content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy": paint.RULES})
        if route.request.method == "GET" and path in [f"/fonts/{p.name}" for p in paint.FONTS.iterdir()]:
            return route.fulfill(body=(paint.FONTS / path.rpartition("/")[2]).read_bytes(), content_type="font/woff2")
        return route.abort()

    def see(self, **how):
        """The picture of the page. A busy computer sometimes refuses, and one of hundreds must not lose the graphic."""
        for wait in (300, 1500):
            try:
                return self.page.screenshot(**how)
            except PlaywrightError:
                self.page.wait_for_timeout(wait)
        return self.page.screenshot(**how)


def _film(shots, theme, canvas, face=None, safe=None, motion=None):
    """What start() in motion.html takes."""
    motion = motion or style.CALM["motion"]
    colours = {k: theme[k] for k in editor.COLOURS}

    def near(zoom):  # the camera moves in on the middle of the picture
        middle = {"left": canvas[0] / 2, "right": canvas[0] / 2, "top": canvas[1] / 2, "bottom": canvas[1] / 2}
        return face and {k: middle[k] + (v - middle[k]) * zoom for k, v in face.items()}

    return {"safe": safe,
            "motion": motion, "theme": {**colours, "on-accent": "#111111" if editor._luminance(colours["accent"]) > 0.3 else "#FFFFFF",
                      **{k: f'"{theme[k]}", {editor.FONTS[theme[k]]}' for k in ("display", "body", "note") if k in theme}},
            "shots": [{**{k: s[k] for k in ("n", "place", "length", "words", "html", "css", "js")},
                       "face": near(s["zoom"]), "height": canvas[1] // 2 if s["place"] == "top" else canvas[1]} for s in shots]}


def draw(shot, theme, canvas, out, motion=None):
    """Write one graphic as a silent video. Over the picture it is twice as wide: its colours, and how solid they are."""
    alpha, size = shot["place"] == "over", (canvas[0], canvas[1] // 2 if shot["place"] == "top" else canvas[1])
    ending, how = ("png", {"type": "png", "omit_background": True}) if alpha else ("jpg", {"type": "jpeg", "quality": 95})
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, sync_playwright() as p:
        browser = paint._launch(p)
        try:
            page = Page(browser, _film([shot], theme, canvas, motion=motion), size)
            for n in range(round(shot["length"] * FPS) + 1):  # one more, so that it is never shorter than its layer
                page.run(f"seek(0, {n / FPS})")
                (Path(tmp) / f"{n:05}.{ending}").write_bytes(page.see(**how))
        finally:
            browser.close()
        split = ("format=gbrap,split[a][b];[a]premultiply=inplace=1,format=rgb24[c];[b]alphaextract,format=gray,format=rgb24[d];"
                 "[c][d]hstack," if alpha else "format=rgb24,")
        clip._ffmpeg("-framerate", FPS, "-i", Path(tmp) / f"%05d.{ending}", "-filter_complex",
                     f"[0:v]{split}scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[v]", "-map", "[v]", "-an",
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", 16, "-g", FPS, *clip.CLEAN, out)


def draw_all(shots, theme, canvas, folder, tell, motion=None):
    """[path] of each graphic, a few at a time."""
    def one(at):
        out = Path(folder) / f"graphic{at}.mp4"
        draw(shots[at], theme, canvas, out, motion)
        return out

    done, pool = [], ThreadPoolExecutor(paint._tabs())
    try:
        for path in pool.map(one, range(len(shots))):
            done.append(path)
            tell(len(done) / len(shots))
    finally:
        pool.shutdown(cancel_futures=True)  # after a refusal or a cancel the rest need not be drawn
    return done


# --- looking at it ----------------------------------------------------------------------------------------------

def find_face(pictures, canvas):
    """{"left", "right", "top", "bottom"} in pixels of the canvas that the speaker's face stays in, or None."""
    if not frame.installed():
        return None
    import numpy as np
    model, side, seen = frame._load(), frame.SIDE, []
    scale = side / max(canvas)
    wide, high = (round(n * scale) for n in canvas)
    with tempfile.TemporaryDirectory() as tmp:
        for n, picture in enumerate(pictures):
            at = Path(tmp) / f"{n}.jpg"
            at.write_bytes(picture)
            raw = clip._ffmpeg("-i", at, "-frames:v", 1, "-vf", f"scale={wide}:{high},pad={side}:{side}:0:0",
                               "-pix_fmt", "bgr24", "-f", "rawvideo", "-")
            found = frame.faces(model, np.frombuffer(raw, "uint8").reshape(side, side, 3))
            if found:
                seen.append(max(found, key=lambda f: f[2]))
    if len(seen) < max(2, len(pictures) / 3):
        return None
    return {"left": round(min(x - w / 2 for x, _, w, _ in seen) / scale), "right": round(max(x + w / 2 for x, _, w, _ in seen) / scale),
            "top": max(0, round(min(y - 0.7 * w for _, y, w, _ in seen) / scale)),  # a face is about 1.4 times as high as wide
            "bottom": round(max(y + 0.7 * w for _, y, w, _ in seen) / scale)}


def _room(canvas, props):
    """(the area to keep to, top and bottom of the captions), in pixels, as sequence.html lays captions out."""
    width, height = canvas
    small, upright = min(canvas), height > width
    size = {"Clean": 6.4, "Punchy": 9.1, "Highlight": 7.4, "Word": 12}[props["caption_style"]] * small / 100 * props["caption_size"] / 100
    tall = round(2.5 * size)  # two lines
    if props["caption_place"] == "High":
        top = round(height * (0.16 if height / width >= 1.25 else 0.08))
    elif props["caption_place"] == "Free":
        top = round(height * props["caption_y"] / 100 - tall / 2)
    else:
        top = round(height * (0.74 if upright else 0.9)) - tall
    phone = height / width > 1.5  # a phone puts its own buttons and words over the edges of an upright video
    safe = {"left": 60, "right": width - 60, "top": 200 if phone else 60, "bottom": 1250 if phone else height - 60}
    if props["captions"] == "On":
        if top < height / 3:
            safe["top"] = max(safe["top"], top + tall + 20)
        else:
            safe["bottom"] = min(safe["bottom"], top - 20)
    return safe, (top, top + tall)


def _below(canvas, props, face):
    """The look of the captions, moved to just under the chin when their usual low place is on the speaker's face."""
    top, bottom = _room(canvas, props)[1]
    if props["caption_place"] != "Low" or not face or not face["top"] < bottom or top >= face["bottom"] + 20:
        return props
    middle = face["bottom"] + 30 + (bottom - top) / 2
    if middle + (bottom - top) / 2 > canvas[1] * 0.83:  # a phone writes over what is lower
        return props
    return {**props, "caption_place": "Free", "caption_x": 50, "caption_y": round(100 * middle / canvas[1])}


def _light(root, config, project_id, doc, said):
    """What the editor is told about where the light in the video changes, which a few stills do not show."""
    folder, assets = projects._folder(root, project_id), {a["id"]: a for a in projects._assets(projects._folder(root, project_id))}
    spans, t0 = [], 0.0  # [start, end, how many looks, r, g, b]
    for c in doc["tracks"][0]["clips"]:
        seconds, asset = (c["out_ms"] - c["in_ms"]) / 1000, assets.get(c["asset_id"])
        path = asset and asset["kind"] == "video" and projects._media(root, config, folder, asset)
        raw = clip._ffmpeg("-ss", c["in_ms"] / 1000, "-t", seconds, "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file",
                           "-i", path, "-map", "0:v:0", "-vf", "fps=4,scale=8:8:flags=area,format=rgb24", "-f", "rawvideo", "-") if path else b""
        for k in range(len(raw) // 192):
            tile, at = raw[192 * k:192 * k + 192], t0 + k / 4
            now = [sum(tile[i::3]) / 64 for i in range(3)]
            if spans and sum(abs(a - b) for a, b in zip(now, spans[-1][3:])) < 24:
                n = spans[-1][2]
                spans[-1] = [spans[-1][0], at + 0.25, n + 1, *((old * n + new) / (n + 1) for old, new in zip(spans[-1][3:], now))]
            else:
                spans.append([at, at + 0.25, 1, *now])
        t0 += seconds
    lights = []  # [start, end, tint, brightness]
    for start, end, _, *rgb in spans:
        if end - start < 0.5:  # on its way from one light to the next
            continue
        strong = max(range(3), key=lambda i: rgb[i])
        tint = ("red", "green", "blue")[strong] if rgb[strong] > 1.2 * sorted(rgb)[1] else "no strong colour"
        bright = round(sum(rgb) / 7.65)
        if lights and lights[-1][2] == tint and abs(lights[-1][3] - bright) < 4:
            lights[-1][1] = end
        else:
            lights.append([start, end, tint, bright])
    if len(lights) < 2:
        return ""
    rows = []
    for start, end, tint, bright in lights:
        inside = [n for n, w in enumerate(said) if start <= w["at"] < end]
        rows.append(f"{start:.1f} to {end:.1f} s" + (f" (words {inside[0]} to {inside[-1]})" if inside else "")
                    + f": {tint}, brightness {bright} of 100")
    return ("\nThe light in the video changes, measured: " + "; ".join(rows[:30]) + ". When the author asks for something about the light, "
            "go by these words, and cover all of a stretch.")


def _rushed(shot):
    """What to tell the editor when a graphic is gone before its last change was seen, or None."""
    named = re.findall(r"(?:--w|\bat\()(\d+)", shot["html"] + shot["css"] + shot["js"])
    last = max((n for n in named if n in shot["words"]), key=lambda n: shot["words"][n], default=None)
    left = shot["length"] - shot["words"][last] if last else STAY
    if left < STAY:
        return (f"graphic {shot['n']} ends {left:.1f} s after its change on word {last}: unless that is something leaving, "
                "let the graphic run on over the next words, or make the change earlier")
    return None


def _caption(root, project_id, doc, seconds):
    """(words, props) of the caption on the timeline at this moment, or ("", None)."""
    c, at = _moment(doc, seconds)
    if c["props"]["captions"] != "On" or not c["asset_id"]:
        return "", None
    asset = next(a for a in projects._assets(projects._folder(root, project_id)) if a["id"] == c["asset_id"])
    heard = words.corrected(words.cached(root, project_id, asset) or [], words.fixes(root, project_id, asset))
    clips = doc["tracks"][0]["clips"]
    began, ended = words.run(clips, clips.index(c))
    pieces = [p for p in projects.track(doc, "captions") if p["asset_id"] == asset["id"]]
    for line in words.lines(heard, began, ended, c["props"]["caption_style"], pieces):
        look = {**c["props"], **line["props"]}
        if line["start_ms"] <= at - began < line["end_ms"] and look["captions"] == "On":
            return line["text"], {**look, "stays": line["props"].get("caption_place") == "Free"}
    return "", None


def inspect(root, config, project_id, doc, shots, theme, canvas, face, safe, said, look=None):
    """(sheets of stills of the edited video, what is wrong with it, the words in the graphics that nobody said)."""
    drawn = [s for s in shots if s["html"]]
    moments = [(i, s["length"] * share) for i, s in enumerate(drawn)
               for share in ((0.25, 0.6, 0.92) if s["length"] > 1.6 else (0.35, 0.85))]
    labels = [f"graphic {drawn[i]['n']}, {t:.1f} s in" for i, t in moments]
    times = [drawn[i]["start"] + t for i, t in moments]
    unders = sequence.stills(root, config, project_id, doc, [round(t * 1000) for t in times])
    pictures, wrong, shown, made = [], [], [set() for _ in drawn], [[0, 0, 0, 0] for _ in drawn]
    with sync_playwright() as p:
        browser = paint._launch(p)
        try:
            page = Page(browser, _film(drawn, theme, canvas, face, safe, (look or style.CALM)["motion"]), canvas)
            for (i, t), at, still in zip(moments, times, unders):
                shot = drawn[i]
                text, looks = _caption(root, project_id, doc, at) if shot["captions"] else ("", None)
                page.page.evaluate("a => under(...a)", [f"data:image/jpeg;base64,{base64.b64encode(still).decode()}",
                                                        shot["place"] == "top", text, looks])
                try:
                    page.run(f"seek({i}, {t})")
                except ValueError as e:
                    raise ValueError(f"{e} (graphic {shot['n']})") from None
                seen = page.run(f"look({i})")
                shown[i] |= set(seen["said"])
                made[i] = [max(pair) for pair in zip(made[i], (seen[k] for k in ("words", "drawings", "wide", "high")))]
                if not shot.get("block"):  # the studio's own shots are laid out on purpose
                    wrong += [f"graphic {shot['n']} at {t:.1f} s: {w}" for w in seen["found"]]
                pictures.append(page.see(type="jpeg", quality=80))
            wrong += [f"graphic {s['n']} is only words: draw what the sentence is about" for s, (text, shapes, _, _)
                      in zip(drawn[1:], made[1:]) if text and not shapes and not s.get("block")]  # the opening may be a line of words
            wrong += [f"graphic {s['n']} has the whole canvas and leaves most of it empty: its drawing takes {wide:.0%} of the width and "
                      f"{high:.0%} of the height there is. Draw it larger, with thicker lines" for s, (_, shapes, wide, high) in zip(drawn, made)
                      if s["place"] == "away" and shapes and not s.get("block") and (wide < 0.6 or high < 0.5)]
            wrong += page.run("errors")
        finally:
            browser.close()
    wrong += [w for w in map(_rushed, [s for s in drawn if not s.get("block")]) if w]
    wrong += [f"graphic {s['n']}: {w}" for s in drawn if not s.get("block") for w in style.strays(s["html"] + s["css"] + s["js"], look or style.CALM)]
    known, unsaid = {t for w in said for t in editor._tokens(w["word"])}, []
    for shot, texts in zip(drawn, shown):
        new = [t for text in sorted(texts) for t in editor._tokens(text) if t not in known and not t.isdigit()]
        if new:
            wrong.append(f"graphic {shot['n']} shows words that were not said: {', '.join(dict.fromkeys(new))}")
            unsaid += new
    return paint.sheets(pictures, labels), list(dict.fromkeys(wrong)), list(dict.fromkeys(unsaid))


# --- real pictures -----------------------------------------------------------------------------------------------

def _results(config, one, wide, seconds):
    """The search results the editor chooses this picture from. Long enough clips come first."""
    found = stock.search(config.get("pixabay_key", ""), one["kind"], one["words"], wide=wide)["hits"]
    return sorted(found, key=lambda hit: (hit["seconds"] or seconds) < seconds)[:CHOICES]


def _seen(found):
    """The sheets of these [(name, results)], each result with its number."""
    pictures, labels = [], []
    for name, hits in found:
        for n, hit in enumerate(hits, 1):
            try:
                pictures.append(stock.small(hit))
                labels.append(f"{name}: {n}" + (f", {hit['seconds']} s" if hit["seconds"] else ""))
            except (OSError, ValueError):
                continue  # one that does not load is not shown
    return paint.sheets(pictures, labels) if pictures else []


def _chosen(doc, assets):
    """[(layer, start_ms, end_ms)] of the pictures an AI editor chose before."""
    return [row for row in projects.placed(doc) if assets.get(row[0]["asset_id"], {}).get("source", {}).get("words")]


# --- the work ---------------------------------------------------------------------------------------------------

def _before(root, project_id, doc, said):
    """(the plan the graphics on the timeline were drawn from, or None, and the ids of those graphics)."""
    numbers = {tuple(w["key"]): n for n, w in enumerate(said)}
    shots, ids = [], set()
    for layer, _, _ in sorted(projects.placed(doc), key=lambda row: row[1]):
        code = projects.graphic_code(root, project_id, layer["asset_id"])
        if not code:
            continue
        ids.add(layer["asset_id"])
        first, last = (numbers.get(tuple(k)) for k in code["keys"])
        if first is None or last is None or shots and first <= shots[-1]["to"]:
            continue
        # The code names words by the numbers they had then.
        moved = {old: str(numbers[tuple(key)]) for old, key in code["named"].items() if tuple(key) in numbers}
        shot = {k: code[k] for k in ("place", "captions", "idea", "html", "css", "js")}
        for key in ("block", "behind"):
            if code.get(key):
                shot[key] = code[key]
        for part in ("html", "css", "js"):
            shot[part] = re.sub(r"(--w|\bat\()(\d+)", lambda m: m[1] + moved.get(m[2], m[2]), shot[part])
        shots.append({**shot, "from": first, "to": last, "zoom": 1, "captions": layer.get("captions", True)})
    return ({"drop": [], "captions": True, "shots": shots} if shots else None), ids


def run(root, config, project_id, record, tell=lambda share: None):
    """Make the animated edit and leave it as a proposal. Nothing in the project changes, but the graphics are kept as
    media of the project until the proposal is rejected."""
    record = copy.deepcopy(record)
    made = []

    def note(what):
        record["activity"].append(what)
        proposals._write(root, project_id, record)

    try:
        tell(0)
        _run(root, config, project_id, record, note, tell, made)
    except sequence.Cancelled:  # rejected while it worked, and written down as that
        projects.drop_graphics(root, project_id, made)
        return
    except Exception as e:
        projects.drop_graphics(root, project_id, made)
        record.update(state="failed", error=f"Nothing was changed: {e}" if isinstance(e, ValueError)
                      else "Nothing was changed: the laptop could not do this: see serve.log")
        proposals._write(root, project_id, record)
        raise
    proposals._write(root, project_id, record)


def _run(root, config, project_id, record, note, tell, made):
    who, doc = record["who"], proposals.ground(root, project_id, record)
    assets = {a["id"]: a for a in projects._assets(projects._folder(root, project_id))}
    for a in proposals._used(root, project_id, doc):
        if a["kind"] != "image" and words.cached(root, project_id, a) is None:
            note("Listening to the video on this laptop")
            words.heard(root, config, project_id, a, quiet=True, tell=lambda share: tell(0.1 * share))
    said = spoken(root, project_id, doc)
    if not said:
        raise ValueError("an animated edit works from what is said, and no words were heard in this video")
    if _seconds(doc) > MAX_SECONDS * 1.5:
        raise ValueError(f"an animated edit is for up to {MAX_SECONDS // 60} minutes of video. Find the best moments under "
                         "Words, open one as its own project, and ask there")
    before, old = _before(root, project_id, doc, said)
    ours = style.load(root, doc.get("style", "calm"))
    if not before:  # an edit that is there already keeps the cuts the author has now
        doc = proposals.without_pauses(root, config, project_id, doc, assets)
        said = spoken(root, project_id, doc)
    if _seconds(doc) > MAX_SECONDS + 5:
        raise ValueError(f"an animated edit is for up to {MAX_SECONDS // 60} minutes of video: this one is "
                         f"{_seconds(doc) / 60:.1f} minutes after its pauses are cut")
    talking = [c for c in doc["tracks"][0]["clips"] if c["id"] in {w["clip"] for w in said}]
    props = {**projects.DEFAULT_PROPS, **next((c["props"] for c in talking if c["props"]["captions"] == "On"),
                                              {**talking[0]["props"], **CAPTIONS})}
    props = style.captioned(props, ours)
    if "style" in ours["captions"]:
        props["caption_style"] = ours["captions"]["style"]
    canvas = sequence.SIZES[doc["ratio"]]
    seconds = _seconds(doc)
    times = [seconds * (i + 0.5) / LOOKS for i in range(LOOKS)]
    first = sequence.stills(root, config, project_id, doc, [round(t * 1000) for t in times])
    face = find_face(first, canvas)
    props = _below(canvas, props, face)
    safe, band = _room(canvas, props)
    sheets = paint.sheets(first, [f"{t:.1f} s" for t in times])
    tell(0.12)
    base = _brief(said, record["request"], canvas, face, safe, band, doc, old | {row[0]["asset_id"] for row in _chosen(doc, assets)}, ours,
                  _light(root, config, project_id, doc, said), _asked(config, doc, assets) if record["request"] else "")
    changing = f"\n\n# Your plan so far\n{json.dumps(before, ensure_ascii=False)}\n\n{AGAIN}" if before else ""
    spent = {"input": 0, "output": 0, "dollars": None}
    director, _, maker = (record.get("model") or helper.models(who, config)[1]).rpartition("+")

    def answer_of(text, pictures, model):
        answer, used = helper.ask(who, text, pictures, config, model)
        for key, value in used.items():
            if value is not None:
                spent[key] = (spent[key] or 0) + value
        record["usage"] = spent
        return answer

    def ask(text, pictures, latest):
        """One answer as a checked plan. A mistake in it goes back once with what was wrong."""
        for attempt in (0, 1):
            answer = answer_of(text, pictures, maker)
            tell(0.13)
            try:
                plan = clean(editor.read_answer(answer), len(said), latest, ours,
                             lambda shot: blocks.build(shot, said, canvas, face, safe, ours["captions"]["mark"]))
                if not record["request"] or not config.get("pixabay_key"):
                    plan["pictures"] = []  # only when the author asks for them
                extra, most = style.owns(plan["shots"], ours)
                bare = ours.get("blocks") and not any(s.get("block") for s in plan["shots"])
                if not attempt and (extra or bare):
                    raise ValueError(f"the {ours['name']} style is made of its ready-made shots"
                                     + (f" ({', '.join(ours['blocks'])}): use them for the main moments" if ours.get("blocks") else "")
                                     + f". It takes {most} graphic(s) of your own beside the ones you used, and there are {len(extra)} more")
                for shot in extra:  # asked once already: a drawing too many is left out, and its zoom stays
                    if shot["place"] == "over" and shot["zoom"] > 1:
                        shot.update(html="", css="", js="")
                    else:
                        plan["shots"].remove(shot)
                return plan
            except ValueError as e:
                if attempt:
                    raise ValueError(f"{helper.NAMES[who]}'s plan could not be used: {e}") from None
                text += f"\n\nYour last answer could not be used: {e}. Send the whole corrected JSON."

    if ours.get("strict"):
        director = ""  # the style has its pictures: nothing to think up
    if director:
        note(f"{helper.NAMES[who]} is thinking of the pictures")
        idea = answer_of(f"{base}{changing}\n\n{DIRECT}", sheets, director).strip()[:12_000]
        base += f"\n\n# The creative direction\n{idea}\n\n{FOLLOW}"
    note(f"{helper.NAMES[who]} is planning the edit and drawing")
    plan = ask(base + changing, sheets, before)

    def built(plan):
        """(the document with the plan's cuts, zooms and captions, its shots with their times)."""
        cut = _without(doc, said, plan["drop"], assets)
        if cut is not doc:
            cut = {**doc, **proposals.settled(root, config, project_id, doc, cut, assets)}
        if plan["captions"]:
            cut = copy.deepcopy(cut)
            for c in cut["tracks"][0]["clips"]:
                if assets.get(c["asset_id"], {}).get("kind") in ("video", "audio"):
                    c["props"].update({k: props[k] for k in projects.CAPTION_PROPS})
                    c["props"].update(_props_of(plan["look"]))
            cut = proposals.with_pieces(cut, [
                {"asset_id": said[p["from"]]["key"][0], "from_ms": said[p["from"]]["source"], "to_ms": said[p["to"]]["source"] + 1,
                 "props": _props_of(p["look"])} for p in plan["pieces"]
                if said[p["from"]]["key"][0] == said[p["to"]]["key"][0] and said[p["from"]]["source"] <= said[p["to"]]["source"]])
            if ours.get("on_paper"):
                cut = _inked(cut, said, plan, ours["on_paper"])
        shots = _timed(plan, said, spoken(root, project_id, cut), _seconds(cut))
        return _zoomed(cut, shots, assets), shots

    wide, results, missed = canvas[0] > canvas[1], {}, []

    def searched(plan):
        """Sheets of what Pixabay has for the plan's pictures, for searches the editor has not seen the results of."""
        new = []
        for one in plan["pictures"]:
            key = (one.get("kind"), one.get("words"))
            if "remove" in one or key in results:
                continue
            note(f"Searching Pixabay for “{one['words']}”")
            try:
                results[key] = _results(config, one, wide, max(2, said[one["to"]]["at"] - said[one["from"]]["at"] + 1))
            except ValueError as e:
                results[key] = []
                missed.append(str(e))
            new.append((f"“{one['words']}”", results[key]))
        empty = [name for name, hits in new if not hits]
        return _seen(new), [f"Pixabay has nothing for {name}: search for something simpler, or leave it out" for name in empty]

    unsaid = []
    for turn in range(ROUNDS + 1):
        edited, shots = built(plan)
        broken = False
        try:
            look = {**props, **_props_of(plan["look"])}
            pictures, wrong, unsaid = inspect(root, config, project_id, edited, shots, plan["theme"], canvas, face,
                                              _room(canvas, look)[0], said, ours)
            if not pictures:  # no graphics to look at: the edited video itself, for its framing
                at = [_seconds(edited) * (i + 0.5) / LOOKS for i in range(LOOKS)]
                pictures = paint.sheets(sequence.stills(root, config, project_id, edited, [round(t * 1000) for t in at]),
                                        [f"{t:.1f} s" for t in at])
        except ValueError as e:  # code that never ends, say: the editor gets the chance to put it right
            if turn == ROUNDS:
                raise
            pictures, wrong, broken = sheets, [str(e)], True
        if turn == ROUNDS:
            break
        offered, nothing = searched(plan)
        if turn and not wrong and not offered and not nothing:
            break
        pictures, wrong = [*pictures, *offered], [*wrong, *nothing]
        note(f"{helper.NAMES[who]} is checking its work" if not turn else f"{helper.NAMES[who]} is correcting {len(wrong)} thing(s)")
        found = "\n".join(f"- {w}" for w in wrong) or "- nothing was found automatically"
        try:
            now = ask(f"{base}\n\n# Your plan\n{json.dumps(plan, ensure_ascii=False)}\n\n{REVIEW}{CHOOSE if offered else ''}\n\nWhat the studio measured:\n{found}",
                      pictures, plan)
        except ValueError:
            if broken:
                raise
            break  # the plan that is there works, so a failed second look must not lose it
        same = {k: v for k, v in now.items() if k != "say"} == {k: v for k, v in plan.items() if k != "say"}
        plan = {**now, "say": now["say"] or plan["say"]}
        if same:
            break
    searched(plan)  # what it asked for last has not been looked up
    edited, shots = built(plan)
    layers = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        drawn = [s for s in shots if s["html"]]
        note(f"Drawing {len(drawn)} graphic(s) on this laptop")
        for shot, path in zip(drawn, draw_all(drawn, plan["theme"], canvas, tmp, lambda share: tell(0.2 + 0.75 * share),
                                          ours["motion"])):
            code = {**{k: shot[k] for k in ("keys", "place", "captions", "idea", "html", "css", "js", "block", "behind") if k in shot},
                    "theme": plan["theme"],
                    "named": {n: said[int(n)]["key"] for n in shot["words"]}}
            asset = projects.add_graphic(root, project_id, path, f"Graphic {len(layers) + 1}", shot["place"] == "over", code)
            made.append(asset["id"])
            under, at = _moment(edited, shot["start"])
            layer = {"id": projects._new_id("c"), "asset_id": asset["id"], "over": {"asset_id": under["asset_id"], "at_ms": at},
                     "in_ms": 0, "out_ms": min(round(shot["length"] * 1000), asset["duration_ms"]), "place": PLACES[shot["place"]]}
            if under["asset_id"] and assets[under["asset_id"]]["kind"] != "image":  # a layer belongs to a recording
                if shot.get("behind"):
                    layer["behind"] = True
                layers.append(layer if shot["captions"] else {**layer, "captions": False})
    others, found = _others(doc, old), []
    for one in _timed({"shots": [{**p, "search": p.get("words")} for p in plan["pictures"]]}, said, spoken(root, project_id, edited), _seconds(edited)):
        replaced = [layer["id"] for layer, start, end in _chosen(_with_layers(edited, others), assets)
                    if start < one["end"] * 1000 and one["start"] * 1000 < end]
        under, at = _moment(edited, one["start"])
        if "remove" not in one:
            hits = results.get((one["kind"], one["search"])) or []
            if not hits or not under["asset_id"] or assets[under["asset_id"]]["kind"] == "image":
                missed.append(f"nothing was found for “{one['search']}”")
                continue
            hit = hits[min(one["pick"], len(hits)) - 1]
            note(f"Downloading “{one['search']}” from Pixabay")
            tell(0.96)
            try:
                data, page = stock.fetch(hit["kind"], hit["id"])
                with tempfile.TemporaryDirectory(dir=root, prefix=".upload-", ignore_cleanup_errors=True) as tmp:
                    path = Path(tmp) / "asset"
                    path.write_bytes(data)
                    asset = projects.import_asset(root, config, project_id, path, f"Pixabay {hit['kind']} {hit['id']}", page, one["search"])
            except ValueError as e:
                missed.append(str(e))
                continue
            made.append(asset["id"])
            layer = {"id": projects._new_id("c"), "asset_id": asset["id"], "over": {"asset_id": under["asset_id"], "at_ms": at}, "in_ms": 0,
                     "out_ms": min(round(one["length"] * 1000), asset["duration_ms"] or projects.LONGEST_LAYER_STILL), "place": "Full",
                     **({"behind": True} if one["behind"] else {})}
            others.append(layer)
            found.append({"layer": layer["id"], "start_ms": round(one["start"] * 1000), "end_ms": round(one["start"] * 1000) + layer["out_ms"],
                          "kind": one["kind"], "words": one["search"], "behind": one["behind"]})
        others = [layer for layer in others if layer["id"] not in replaced]
    edited = _with_layers(edited, layers + others)
    known = {a["id"]: a for a in projects._assets(projects._folder(root, project_id))}
    result = projects._document({k: edited[k] for k in ("name", "ratio", "tracks")}, known)
    was = projects.revision(root, project_id, record["base_revision"])
    proposals._ready(record, was, result, [])
    record["graphics"] = [{"start_ms": round(s["start"] * 1000), "end_ms": round(s["end"] * 1000), "idea": s["idea"]}
                          for s in shots if s["html"]]
    record["made"], record["unsaid"], record["pictures"] = made, unsaid, found
    now = {tuple(w["key"]): w["at"] for w in spoken(root, project_id, result)}
    record["stock"] = []
    for one in plan["stock"]:
        heard_at = [now[k] for k in (tuple(said[n]["key"]) for n in range(one["from"], one["to"] + 1)) if k in now]
        if heard_at:
            record["stock"].append({"start_ms": round(min(heard_at) * 1000), "end_ms": round((max(heard_at) + 0.5) * 1000),
                                    "kind": one["kind"], "words": one["words"]})
    left = {tuple(w["key"]) for w in spoken(root, project_id, result)}
    record["misheard"] = [{"asset_id": said[n]["key"][0], "i": said[n]["key"][1], "heard": said[n]["word"], "maybe": maybe}
                          for n, maybe in plan["misheard"].items() if tuple(said[n]["key"]) in left and maybe != said[n]["word"]]
    shorter = round(_seconds(was) - _seconds(result), 1)
    record["summary"] = plan["say"]
    if missed:
        record["summary"] += f" Not every picture could be added: {'; '.join(dict.fromkeys(missed))}."
    if any(one["behind"] for one in found) and not cutout.model_path():
        record["summary"] += " To stand in front of a picture you need the free cut-out tool: select the picture on the timeline and press Get it. Until then it covers you."
    record["activity"].append(f"Made {len(layers)} graphic(s)" + (f", {shorter} seconds shorter" if shorter > 0 else ""))


# --- what the editor is told ------------------------------------------------------------------------------------

def _brief(said, request, canvas, face, safe, band, doc, graphics, ours, light="", real=""):
    width, height = canvas
    lines, line = [], []
    for n, w in enumerate(said):
        jump = n and said[n - 1]["clip"] != w["clip"]
        line.append(f"{'‖ ' if jump else ''}{n}:{w['word']}")
        if w["word"][-1:] in ".!?" or n + 1 == len(said) or said[n + 1]["at"] - w["at"] > 1.2:
            lines.append(f"[{said[n - len(line) + 1]['at']:.1f}s] " + " ".join(line))
            line = []
    where = (f"The speaker's face stays within x = {face['left']} to {face['right']}, y = {face['top']} to {face['bottom']}." if face else
             "No face was found by the studio: look at the pictures to see what must stay in view.")
    taken = [f"{start / 1000:.1f} to {end / 1000:.1f} s" for layer, start, end in projects.placed(doc) if layer["asset_id"] not in graphics]
    own = f"\nThe author put pictures of their own over the video at {', '.join(taken)}: leave those moments to them." if taken else ""
    for piece in projects.track(doc, "captions"):
        inside = [n for n, w in enumerate(said) if w["key"][0] == piece["asset_id"] and piece["from_ms"] <= w["source"] < piece["to_ms"]]
        if inside and not (ours.get("on_paper") and _on_paper(piece, ours["on_paper"])):
            own += (f"\nThe caption of words {inside[0]} to {inside[-1]} is set apart already: {json.dumps(_look_of(piece['props']))}"
                    + (", in the author's own wording." if piece.get("text") else "."))
    guide = GUIDE
    for name, value in (("[W]", width), ("[H]", height), ("[HALF]", height // 2), ("[LOW]", safe["bottom"]), ("[HIGH]", safe["top"]),
                        ("[RIGHT]", safe["right"]), ("[SEAM]", round(height * 0.485) - (band[1] - band[0]) - 20)):
        guide = guide.replace(name, str(value))
    if ours.get("strict"):
        head, rest = guide.split("# The manner\n", 1)
        rest = rest.split("# What to cut", 1)[1].split("# One good shot")[0]
        guide = f"{head}{_manner(ours)}\n\n# What to cut{rest.rstrip()}"
    return (f"{guide}\n\n{style.told(ours)}\n\n# This video\n{where} Captions take y = {band[0]} to {band[1]}. An \"over\" graphic stays clear of both. When "
            f"there is no room for it, use \"top\".{own}{light}{real}\n\n# What the author asked for\n"
            f"{request or 'Nothing special: make the edit you would be proud of.'}\n\n# What is said, as number:word\n" + "\n".join(lines))


def _asked(config, doc, assets):
    """What the editor is told about real pictures, which it may add when the author's request asks for them."""
    if not config.get("pixabay_key"):
        return ("\n\n# Real pictures\nThe studio has no picture library yet. When the author asks for a real picture or clip, say in "
                "\"say\" that it needs their free Pixabay key: they run `ink pixabay` on the laptop.")
    there = "".join(f'\nThere already, from {start / 1000:.1f} to {end / 1000:.1f} s: "{assets[layer["asset_id"]]["source"]["words"]}", '
                    f'{"behind the speaker" if layer.get("behind") else "over the video"}.' for layer, start, end in _chosen(doc, assets))
    return f"""

# Real pictures
Only when the request below asks for a real picture, photo, video clip, footage or background, or for something to be put
behind the speaker: add "pictures" to your JSON, up to {MAX_FOUND} moments, each as
{{"from": word, "to": word, "kind": "picture" or "clip", "words": "two to four plain English words for what is seen", "behind": true}}.
The studio searches a free library with those words and you choose from what it finds. It fills the screen. With "behind": true
the speaker is cut out and stands in front of it: that suits a place or a mood, and the request when it says so. With false it covers
the speaker, for something the viewer has to see whole. Let a moment last 2 to 8 seconds and begin on the word it is about.
Such a moment has no shot of its own and the captions go on over it. When the request does not ask for this, leave "pictures" out.{there}{"""
To change one of those, list its moment with what it should be. To take one away, list it with "remove": true. Leave the others out.""" if there else ""}"""


def _manner(ours):
    """The manner of a style the studio made: its own pictures, not diagrams drawn for the sentence."""
    if ours.get("blocks"):
        pictures = (f"""- The ready-made shots of this style, described further down, are the pictures of this video. Put its main moments in
  them: the opening, the key line, the ending. Write them with "block", not with code.
- Draw no diagrams, icons or objects. A graphic of your own is only for what those shots cannot show, at most one to every
  two of them, and in the same look. The studio leaves out any more.""")
    else:
        pictures = """- This style has no graphics. The video itself and its words are the picture: "shots" are only for "zoom", with no
  html, css or js."""
    return f"""# The manner
This video is in the "{ours['name']}" style and must look like no other: {ours['about']}
{pictures}
- The first two seconds must give a reason to stay.
- Return to the speaker's full face for feeling, jokes and the main point. About half of the video with shots is plenty,
  and a shot usually lasts 2 to 7 seconds."""


EXAMPLE_SAID = "40:You 41:fill 42:it 43:all 44:week, 45:and 46:one 47:small 48:hole 49:empties 50:it. 51:That 52:is 53:your 54:budget."
EXAMPLE = {
    "from": 40, "to": 52, "place": "top", "captions": True, "zoom": 1,
    "idea": "One large bucket. It fills on word 41, a hole opens low in its side on 48, and on 49 the water sinks to the hole.",
    "html": "<div class='in'><div class='water'></div></div><svg viewBox='0 0 1080 960'><path class='side' "
            "d='M300 230 L370 820 H710 L780 230'/><circle class='hole' cx='722' cy='720' r='30'/></svg>",
    "css": ".in{position:absolute;left:300px;top:230px;width:480px;height:590px;clip-path:polygon(0 0,100% 0,85.4% 100%,14.6% 100%)}"
           ".water{position:absolute;inset:0;background:var(--second);animation:fill 1.1s var(--ease) var(--w41) both,"
           "sink 1s var(--ease) var(--w49) forwards}"
           "@keyframes fill{from{transform:translateY(100%)}to{transform:translateY(14%)}}@keyframes sink{to{transform:translateY(83%)}}"
           "svg{position:absolute;inset:0;width:1080px;height:960px}"
           ".side{fill:none;stroke:var(--ink);stroke-width:18;stroke-linecap:round;stroke-linejoin:round}"
           ".hole{fill:var(--accent);transform-box:fill-box;transform-origin:center;animation:open .4s var(--ease) var(--w48) both}"
           "@keyframes open{from{transform:scale(0)}to{transform:scale(1)}}"}

GUIDE = f"""You are the senior editor of a short social video ([W] by [H]) of somebody talking. The first pictures are stills of it.
Plan the whole edit: tighten the talk, decide when the viewer should see the speaker and when something else, and design the
moving graphics yourself in code.

# The manner
Calm and clean. The speaker is the video, and a graphic is there to make a sentence easier to follow, never to show off.
- Find the one idea of the video first. The first two seconds must give a reason to stay: a strong graphic or line there.
  Keep the speaker's face in the opening, and start with something already on the canvas: never an empty half that waits.
- Think of the picture before the code. Ask what somebody would sketch on a napkin to explain this very sentence: two
  things compared, something that fills, tips, breaks, closes, is carried, is crossed out. Then ask what changes in the
  sketch when the sentence turns. If nothing would change, stay with the speaker.
- One picture at a time, large, in the middle, with empty space around it: a few plain shapes and at most two short
  labels. Before you add a thing, try to take one away. A box with the sentence in it is not a graphic, and a plain
  coloured card is not one either. Words alone are for the opening and for the one line that carries the video.
- One hand drew it all: flat shapes, the same line width, the same way to draw a person, and each colour with one meaning
  from beginning to end. A picture that comes back later, changed, is worth more than a new one. Avoid the default look
  of generated design: purple gradients, glass cards, glowing blobs, emoji, a pill above every title.
- The picture follows the voice: each part arrives on the word that names it. What arrives stays for a second or more, so
  let the graphic run on over the words after its last change. Movement nobody mentions is noise.
- Return to the speaker's full face for feeling, jokes and the main point. About half of the video with graphics is plenty,
  and a graphic usually lasts 2 to 7 seconds. Vary the places, but "top" explains best; use "away" rarely.
- Things arrive fast and settle slowly (ease-out, 0.35 to 0.6 s), and what has landed holds still. Exits are shorter than
  entrances. When one text takes the place of another, the first is gone before the second comes: never fade them across.
- Type is big: 90 px or more for the main words, 56 px or more for labels. Few words. Every shape and line stands out
  clearly from what is behind it, also over the speaker's picture: thick lines, light on dark.
- Say a thing once. When the graphic shows the words being said, set "captions" to false; when the captions are on, the
  graphic draws and labels, and does not repeat them.

# What to cut
Go through the talk sentence by sentence, and read each one as it will sound after your cut.
- Out: every false start, every slip of the tongue (words begun and then said another way), repeats that add nothing,
  and detours. Take the shortest run of words that leaves a clean sentence.
- In: lines where the speaker gets personal, builds up to something, or repeats on purpose for weight. They are the
  reason people watch. When you are not sure, leave it in.
- Never cut inside a sentence so that it says something else, and do not leave scraps shorter than a second between two
  cuts. The studio already cuts pauses and ums.
- Every cut makes the speaker jump, and many of them make a video restless. Cut a whole sentence or phrase rather than a word
  here and there, and leave a small stumble in when it is over in a moment. ‖ in the list of words is where the picture jumps
  already. A jump under an "away" graphic is not seen, and one where a zoom begins or ends looks meant: start or end
  shots there when the words allow it.
- The ending closes the thought. When the last words only announce something that the video does not show ("and the verse
  is ..."), cut them, and end on the last strong line. Nothing that has to be read arrives in the last second and a half.

# Rules
- Never change, add to or sum up what the speaker claims. Words in graphics come from what is said, or from what the author
  asked for. A short label a drawing needs, such as a unit, is fine; a fact, number, name or quote that was not said is not.
- Nothing of yours ever covers the speaker's face, and everything that matters, shapes as well as words, stays between
  x = 60 and x = [RIGHT] and between y = [HIGH] and y = [LOW].
- A graphic never shows half a reference. A verse, a book, a date or an address is written only when what was said, or what the
  author asked for, gives all of it ("Romans 7:13"). When a part is missing, leave it to the captions and ask for it in "say".
- Plain HTML, CSS, SVG, canvas and JavaScript, all inline. There is no network, no picture files, no libraries.

# Your answer
Only one JSON object, nothing before or after it:
{{"say": "two or three plain sentences to the author: what you did and why",
 "captions": true, or false only when the author asks for none,
 "drop": [[first word number, last word number, "why"]],
 "caption_look": {{"style": "Highlight", "size": 100}},
 "caption_pieces": [{{"from": word number, "to": word number, "size": 150, ...}}],
 "misheard": [[word number, "what was probably said"]],
 "stock": only when the style below asks for real pictures,
 "shots": [{{"from": first word number, "to": last word number, "place": "top", "captions": true, "zoom": 1,
            "idea": "the picture, and what changes in it on which word number", "html": "...", "css": "...", "js": "..."}}]}}
"caption_look" is the look of all captions, and everything in it may be left out: then it stays as it is. "style" is Clean (up
to 8 words), Punchy (3 words, large capitals), Highlight (5 words, a box of the colour "mark" behind the word being said) or Word (one
large word at a time).
Their colours come from the author's style: leave them, and when asked for others, say in "say" that the author can
change them in the editor. "place" is Low, High, or Free with its middle at "x" and "y", in percent of the canvas. The studio
has put the captions clear of the face: leave "place" out unless you have a reason. "size" is 50 to 200 percent. Choose what
suits this speaker and the theme, readable first.
"caption_pieces" sets single captions apart: those words become one caption with a look of its own, in the same fields, or with
"hide": true none at all. "color" and "mark" may only be colours of the style. Use it for the two or three lines that carry the video: larger, in the accent colour, or moved to the
empty part of the picture, never over the face. Keep a phrase together, {MOST_WORDS} words at most. Most videos need none to four.
You never write a caption: they are the words that were heard.

"misheard": a speech model wrote the words down, so a few may be wrong. List each word that makes no sense where it stands
but sounds like one that does, or a number that is a verse or a time ("713" for "7:13"), with what was probably said in its
place. The author is asked about each, and the captions stay as they are until then. Only clear cases, or an empty list.

"shots" are in order and do not overlap. Between them the speaker fills the screen. Places:
- "over": the speaker fills the screen and the graphic lies over it, with a see-through background. The canvas is
  [W] x [H]. Keep off the face. "zoom" (1 to {MOST_ZOOM}) cuts closer to the speaker for this shot; with no html it is just
  that, which suits a line that matters.
- "top": the graphic has the top half, a canvas of [W] x [HALF], and the speaker moves down into the lower half. Captions sit
  just above the seam, so keep everything above y = [SEAM].
- "away": only the graphic, [W] x [H], while the voice goes on. Use the whole canvas: the drawing takes at least two thirds of
  its width and most of the height there is, with lines of 16 px or more. A small drawing on a dark screen looks unfinished.
The studio lets "away" dissolve and "top" slide in and out, in about a quarter of a second at each end: do not draw that yourself,
and let nothing that matters happen in it. A jump cut is hidden best well inside an "away" graphic, half a second from its ends.
Write "idea" before the code, in one or two plain sentences, and then draw exactly that.

How the code runs: html goes in <div class="stage">, which fills the canvas, and css applies only to this shot. Behind it
is the theme's back colour, except in "over". The style's colours, fonts and motion are CSS variables. Time starts at 0 when the shot starts.
- CSS: use @keyframes with "animation: name var(--enter) var(--ease) both". var(--w12) is the moment word 12 is said
  in this shot, so "animation-delay: var(--w12)" lands on that word, and calc(var(--w12) + 0.1s) just after. var(--end) is
  the shot's length. Do not use transitions. A second animation on the same element is "forwards", not "both", or it
  hides the first one while it waits.
- JavaScript, when CSS is not enough: define function draw(t, stage), called for every frame with t in seconds. It must
  work out everything from t alone, since frames are drawn in any order. at(12) is the moment of word 12, seconds the
  length of the shot, and lib has clamp, lerp(a,b,u), out(u), inOut(u), back(u), part(t, from, seconds) and random(i).
  Timers, transitions and requestAnimationFrame do nothing.

# One good shot, from another video of 1080 x 1920
Said: {EXAMPLE_SAID}
{json.dumps(EXAMPLE)}
Learn the manner from it, not the bucket: one drawing, no words since the captions have them, and it turns when the
sentence turns."""

DIRECT = """For this step you are the creative director, and a colleague writes the code. So leave out the JSON and all code, and
answer in plain text of at most 900 words. Write:
- the one idea of the video, and the recurring picture that carries it
- the style of drawing, in the colours and fonts of the author's style
- the passages to drop, by word numbers, and why: every false start and slip of the tongue, but not the lines where the
  speaker gets personal or builds up to something
- each graphic, by its first and last word number and its place: what exactly is drawn, where, how large, what moves or
  changes on which word number, and how it ends. Let it run on for a second or more after its last change, over the next
  words, so that the ending is seen. Be so exact that somebody who has never seen it draws it as you see it.
Look for pictures that turn while the sentence turns: something that fills up, tips over, is crossed out, goes dark, or
becomes the next thing. Leave out every idea that would only show the words. When a plan is already there, write only what
has to change for the new request, and say that the rest stays."""

FOLLOW = editor.FOLLOW

CHOOSE = """

The last sheets are what the library found for your "pictures", each with its number; the stills do not show them yet. Choose: give each picture "pick", the
number that fits the sentence best. Look for one clear subject, room for the captions, and for "behind" an open, calm picture
without people in the middle, where the speaker stands. Of a clip, take one that is at least as long as its moment. When
none fits, change "words" and the studio searches once more."""

AGAIN = """The author has seen the video made from this plan. What they asked for is new: do exactly that and leave the rest as it
is. Send the whole JSON again. For a shot that stays as it was write only {"keep": its number}, counted from 1; add a field to
it to change just that field, such as {"keep": 3, "place": "over"}. Words that were cut before are not in the list and cannot come back: when they ask for
those, say so in "say"."""

REVIEW = """The pictures are stills of the video this plan makes. Look at them as the demanding senior editor who has to
sign it off, one graphic after the other:
- Is anything on the speaker's face, outside the area to keep to, cut off, overlapping, empty or hard to read?
- Does every shape and line stand out from what is behind it?
- With the sound off, would somebody understand the sentence better because of this picture? Is it the picture in "idea"?
  A weak one gets a better idea or goes, and the speaker's face takes its place.
- Can something be taken away? Labels nobody needs, words the captions show already, a second picture beside the first?
- Does it look like the same hand drew all of them?
Then read the talk once more as it sounds after your cuts: is a slip of the tongue left in, or a personal line gone?
Would the first seconds stop somebody who is scrolling?
Send the whole JSON again with what you corrected. Correct what is wrong and leave alone what is good. For a shot that is
good, write only {"keep": its number}, counted from 1; add a field to it to change just that field. When all of it is
good, keep every shot. Graphic numbers in the pictures are these shot numbers. "say" describes the finished edit to the author,
who has not seen this version: never what you corrected."""
