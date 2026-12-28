"""Claude or Codex as the editor of a recorded video: what to cut, when to change the picture, and moving graphics.

It gets the words with their times and some stills, and answers with one JSON plan (`edit.json`): cuts by word number,
a look, and `shots`, each a graphic written in HTML, CSS and JavaScript for a stretch of words. The studio does the rest:
it works out every time from the recording, writes the captions from what was heard, draws stills of the result, and
shows them to the editor, who corrects its own work before the video is made.

Nothing here changes what was said. Cuts are whole words and each can be switched off, captions are always the words
that were heard, and words in a graphic that nobody said are listed for the author."""

import json
import re
import statistics
import tempfile
from pathlib import Path

from ink import clip, frame, helper, paint, recording

MAX_SECONDS = 180  # of finished video: a longer one costs a lot and is better told as clips
MAX_SHOTS = 40
MAX_CODE = 30_000  # characters in one graphic
MAX_BRIEF = 1000
MAX_IDEA = 500  # characters
STAY = 0.8  # seconds a graphic stays after the last thing in it has changed
ROUNDS = 2  # times the editor sees its own work and may correct it
LEAD = 0.12  # seconds a graphic starts before its first word
FONTS = {"Bricolage Grotesque": "sans-serif", "Anton": "sans-serif", "Instrument Serif": "serif", "EB Garamond": "serif",
         "JetBrains Mono": "monospace", "Caveat": "cursive"}
COLOURS = {"back": "#14130F", "ink": "#F6F1E7", "accent": "#FFB83D", "second": "#6FA8FF"}
HEIGHTS = {"low": 1170, "high": 360}  # the middle of the captions over the full picture
CAPTION = 115  # half the height of two lines of captions, with some air
LOWEST = 1240  # below this a phone puts its own buttons and words
DESIGN = [Path(__file__), Path(paint.__file__), paint.PAGE]


# --- the plan ---------------------------------------------------------------------------------------------------

def read_answer(text):
    """The JSON object in a model's answer, or ValueError."""
    start = text.find("{")
    if start < 0:
        raise ValueError("the answer held no JSON")
    try:
        return json.JSONDecoder(strict=False).raw_decode(text[start:])[0]  # not strict: code may hold real line breaks
    except ValueError as e:
        raise ValueError(f"the answer was not valid JSON: {e}") from None


def clean(plan, heard, before=None):
    """The plan, checked, with every part it may leave out filled in. before: the plan it corrects, whose shots it may
    name with {"keep": number} instead of writing them again."""
    if not isinstance(plan, dict):
        raise ValueError("the plan must be a JSON object")
    before, count = before or {}, len(heard["words"])
    theme = plan.get("theme") or before.get("theme") or {}
    if not isinstance(theme, dict):
        raise ValueError("theme must be an object")
    out = {"say": " ".join(str(plan.get("say") or "").split())[:600],
           "style": plan.get("style", before.get("style")), "look": plan.get("look", before.get("look", "outline")),
           "theme": {}}
    if out["style"] not in list(clip.STYLES):
        out["style"] = heard["style"]
    if out["look"] not in ("outline", "box"):
        raise ValueError('look must be "outline" or "box"')
    for name, usual in COLOURS.items():
        out["theme"][name] = str(theme.get(name) or usual)
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", out["theme"][name]):
            raise ValueError(f"theme.{name} must be a colour like #1A2B3C")
    for name, usual in (("display", "Bricolage Grotesque"), ("body", "Bricolage Grotesque")):
        out["theme"][name] = theme.get(name) or usual
        if out["theme"][name] not in list(FONTS):
            raise ValueError(f"theme.{name} must be one of: {', '.join(FONTS)}")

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
        out["drop"].append([first, last, str(row[2] if len(row) == 3 else "")[:120]])
    out["strong"] = sorted({word(n, "strong") for n in plan.get("strong", before.get("strong", [])) or []})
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
        out["shots"].append(_shot(shot, i, word))
    out["shots"].sort(key=lambda s: s["from"])
    for one, after in zip(out["shots"], out["shots"][1:]):
        if after["from"] <= one["to"]:
            raise ValueError(f"the shots at words {one['from']} and {after['from']} overlap")
    return out


def _shot(shot, i, word):
    out = {"from": word(shot.get("from"), f"shot {i}"), "to": word(shot.get("to"), f"shot {i}"),
           "layout": shot.get("layout", "full"), "captions": shot.get("captions", True) is not False,
           "zoom": shot.get("zoom", 1), "idea": " ".join(str(shot.get("idea") or "").split())[:MAX_IDEA]}
    if out["from"] > out["to"]:
        raise ValueError(f"shot {i} ends before it starts")
    if out["layout"] not in ("full", "split", "corner", "away"):
        raise ValueError(f"shot {i}: layout must be full, split, corner or away")
    if type(out["zoom"]) not in (int, float) or not 1 <= out["zoom"] <= 1.6:
        raise ValueError(f"shot {i}: zoom must be 1 to 1.6")
    for part in ("html", "css", "js"):
        out[part] = shot.get(part) or ""
        if not isinstance(out[part], str) or len(out[part]) > MAX_CODE:
            raise ValueError(f"shot {i}: {part} must be text of at most {MAX_CODE} characters")
    if out["layout"] != "full" and not out["html"]:
        raise ValueError(f"shot {i}: a {out['layout']} shot needs a graphic")
    return out


def shape_ok(plan):
    return isinstance(plan.get("shots"), list) and isinstance(plan.get("drop"), list) and plan.get("style") in list(clip.STYLES)


# --- from the plan to a film -------------------------------------------------------------------------------------

def film(heard, choices, edit):
    """clip.plan with the editor's work in it. What the author chose themselves always wins."""
    height = HEIGHTS[choices["place"]] if choices.get("place") else edit.get("caption", HEIGHTS["low"])
    chosen = {**choices, "style": choices.get("style") or edit["style"], "place": "high" if height < 800 else "low"}
    plain, words = clip.plan(heard, chosen), heard["words"]
    off, extra = choices.get("keep", []), []
    for first, last, _ in edit["drop"]:
        start = words[first][1] - 0.04
        end = words[last + 1][1] - 0.04 if last + 1 < len(words) else heard["seconds"]
        if end - start >= 0.1:
            name = f"editor-{round(start * 100)}"
            extra.append({"id": name, "kind": "editor", "start": round(max(0, start), 2), "end": round(end, 2),
                          "text": " ".join(w for w, _ in words[first:last + 1]), "on": name not in off})
    # A studio cut inside one of the editor's is part of it.
    cuts = [c for c in plain["cuts"] if not any(e["start"] - 0.3 <= c["start"] and c["end"] <= e["end"] + 0.3 for e in extra)]
    cuts = sorted(cuts + extra, key=lambda c: c["start"])
    start, end = plain["part"]
    parts = clip.kept_parts([c for c in cuts if c["on"]] + [{"start": 0, "end": start}, {"start": end, "end": heard["seconds"]}],
                            heard["seconds"])
    fixed = choices.get("words", {})
    spoken = [[fixed.get(str(i), w), at] for i, (w, at) in enumerate(words)]
    lines = clip.captions(spoken, parts, chosen["style"]) if choices.get("captions", True) else []
    joins = {_clock(words[d[1] + 1][1], parts) for d in edit["drop"] if d[1] + 1 < len(words)}
    lines = [piece for line in lines for piece in _split(line, joins)]
    strong = {at for n in edit["strong"] for at in [_clock(words[n][1], parts)] if at is not None}
    for line in lines:
        line["strong"] = [k for k, at in enumerate(line["times"]) if at in strong]
    seconds = round(sum(b - a for a, b in parts) / clip.FPS, 2)
    return {**plain, "cuts": cuts, "parts": parts, "captions": lines, "seconds": seconds, "look": edit["look"], "caption": height,
            "shows": clip.shown([s for s in choices.get("shows", []) if start <= s["at"] < end], parts),
            "theme": edit["theme"], "shots": _shots(edit["shots"], words, parts, seconds)}


def _split(line, joins):
    """A caption, in two where a passage was taken out of the middle, so that two sentences do not run together."""
    at = next((k for k, t in enumerate(line["times"]) if k and t in joins), None)
    if at is None:
        return [line]
    first = {"words": line["words"][:at], "times": line["times"][:at], "end": line["times"][at]}
    return [first, *_split({"words": line["words"][at:], "times": line["times"][at:], "end": line["end"]}, joins)]


def _clock(at, parts):
    """When a word is said in the edited video, as clip.captions works it out, or None when it was cut."""
    before = 0
    for a, b in parts:
        if a <= round((at + 0.05) * clip.FPS) < b:
            return round(max(0, (at * clip.FPS - a)) / clip.FPS + before / clip.FPS, 3)
        before += b - a
    return None


def _shots(shots, words, parts, seconds):
    out, times = [], [_clock(at, parts) for _, at in words]
    for number, shot in enumerate(shots, 1):
        said = {n: times[n] for n in range(shot["from"], shot["to"] + 1) if times[n] is not None}
        if not said:  # everything it was about is cut
            continue
        after = next((t for t in times[shot["to"] + 1:] if t is not None), None)
        start = max(0, min(said.values()) - LEAD)
        if not out and start < 0.5:  # a graphic on the first words opens the video, without a blink of something else
            start = 0
        end = min(seconds, max(said.values()) + 1.5, seconds if after is None else after - LEAD)
        if out:
            start = max(start, out[-1]["end"])
        if end - start < 0.4:
            continue
        out.append({"n": number, **{k: shot[k] for k in ("layout", "captions", "zoom", "html", "css", "js")},
                    "start": round(start, 3), "end": round(end, 3),
                    "words": {str(n): round(max(0, t - start), 3) for n, t in said.items()}})
    return out


def _luminance(colour):
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [p / 12.92 if p <= 0.04 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def caption_height(choices, face):
    """The middle of the captions over the full picture, in pixels: where the author put them, or else under the chin, or
    above a face that is low in the picture. The editor is told, so that its graphics leave this space free."""
    if choices.get("place"):
        return HEIGHTS[choices["place"]]
    top, chin = _face_reach(face)
    if chin + CAPTION <= LOWEST:
        return max(HEIGHTS["low"], chin + CAPTION)
    # No room on either side of a very large face: hair and forehead before the mouth.
    return HEIGHTS["high"] if HEIGHTS["high"] + CAPTION <= max(top, face[1] * 1920) else HEIGHTS["low"]


def _face_reach(face):
    """(top, chin) in pixels, with room for the camera moving in. A face is about 1.4 times as high as it is wide."""
    reach = 0.7 * face[2] * 1080 * 1.25
    return round(face[1] * 1920 - reach), round(face[1] * 1920 + reach)


def page(plan, face, speaker=True):
    """What start() in graphics.html draws from film()."""
    colours = {k: plan["theme"][k] for k in COLOURS}
    spans = [{"layout": "full", "zoom": 1, "start": 0}]
    for shot in plan["shots"]:
        if shot["start"] - spans[-1]["start"] < 0.05:
            spans.pop()
        spans += [{"layout": shot["layout"], "zoom": shot["zoom"], "start": shot["start"]},
                  {"layout": "full", "zoom": 1, "start": shot["end"]}]
    hidden = [(s["start"], s["end"]) for s in plan["shows"] if s["kind"] == "card"]  # a card has its own words
    return {"seconds": plan["seconds"], "speaker": speaker, "face": face, "look": plan["look"],
            "caption": plan["caption"] if speaker else HEIGHTS["low"],
            "spans": spans, "shots": plan["shots"],
            "captions": [c for c in plan["captions"] if not any(a <= c["times"][0] < b for a, b in hidden)],
            "theme": {**colours, "on-accent": "#111111" if _luminance(colours["accent"]) > 0.3 else "#FFFFFF",
                      **{k: f'"{plan["theme"][k]}", {FONTS[plan["theme"][k]]}' for k in ("display", "body")}}}


# --- the work ---------------------------------------------------------------------------------------------------

def _cut(job, plan, view, long, out):
    """The recording with the cuts, the zooms and the author's own pictures, and no captions: what the graphics go over."""
    from ink import jobs
    bare = {**plan, "captions": []}
    if long or view["fill"]:
        recording.render(job / jobs.SOURCE, bare, clip.probe(job / jobs.SOURCE), out, view["camera"] if view["fill"] else None)
    else:
        clip.render(job / jobs.BASE, bare, clip.probe(job / jobs.BASE)["sound"], out)
    return Path(out) / "reel.mp4"


def find_face(video, seconds, start=0):
    """[middle x, middle y, width] of the speaker's face, as shares of the picture. A likely place when none is found."""
    usual = [0.5, 0.36, 0.34]
    if not frame.installed():
        return usual
    import numpy as np
    model, side, seen = frame._load(), frame.SIDE, []
    wide = side * 9 // 16
    raw = clip._ffmpeg("-ss", start, "-t", seconds, "-i", video, "-an", "-vf", f"fps={min(2, 24 / seconds):.4f},scale={wide}:{side},pad={side}:{side}:0:0",
                       "-pix_fmt", "bgr24", "-f", "rawvideo", "-")
    for at in range(0, len(raw) - side * side * 3 + 1, side * side * 3):
        found = frame.faces(model, np.frombuffer(raw[at:at + side * side * 3], "uint8").reshape(side, side, 3))
        if found:
            seen.append(max(found, key=lambda f: f[2]))
    if len(seen) < 2:
        return usual
    return [round(statistics.median(f[0] for f in seen) / wide, 3), round(statistics.median(f[1] for f in seen) / side, 3),
            round(statistics.median(f[2] for f in seen) / wide, 3)]


def render(job, plan, view, long, out_dir, tell=lambda share: None):
    """Writes 01.png (the cover) and reel.mp4. A failure leaves the old files as they were."""
    from ink import jobs
    out_dir = Path(out_dir)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        cut = _cut(Path(job), plan, view, long, tmp / "cut")
        tell(0.1)
        sound = cut if clip.probe(cut)["sound"] else None
        paint.draw(page(plan, find_face(cut, plan["seconds"])), cut, sound, tmp / "reel.mp4",
                   lambda share: tell(0.1 + 0.9 * share))
        cover = next((s["start"] + min(1.2, (s["end"] - s["start"]) * 0.7) for s in plan["shots"]), plan["seconds"] / 3)
        clip._ffmpeg("-ss", cover, "-i", tmp / "reel.mp4", "-frames:v", 1, tmp / "cover.png")
        out_dir.mkdir(parents=True, exist_ok=True)
        part = out_dir / "reel.mp4.tmp"
        part.write_bytes((tmp / "reel.mp4").read_bytes())
        jobs.replace(part, out_dir / "reel.mp4")
        (out_dir / "01.png").write_bytes(clip.strip_png((tmp / "cover.png").read_bytes()))


def check_length(heard, choices):
    start, end = clip._part(heard, choices)
    if not heard["words"]:
        raise ValueError("the editor works from what is said, and no words were heard in this video")
    if end - start > MAX_SECONDS * 1.5:
        raise ValueError(f"the editor works on up to {MAX_SECONDS // 60} minutes at a time: choose a part, or a clip")


def work(job, heard, choices, view, long, asked, config, before=None, tell=lambda share: None):
    """The finished plan for edit.json. asked: {"who", "model", "asks": [the brief, then each thing to change]}."""
    from ink import jobs
    job, who = Path(job), asked["who"]
    spent = {"input": 0, "output": 0, "dollars": 0}

    director, _, maker = (asked.get("model") or helper.models(who, config)[1]).rpartition("+")

    def answer_of(text, pictures, model):
        answer, used = helper.ask(who, text, pictures, config, model)
        for k in ("input", "output"):
            spent[k] += used.get(k) or 0
        spent["dollars"] = None if used.get("dollars") is None or spent["dollars"] is None else spent["dollars"] + used["dollars"]
        return answer

    def ask(text, pictures):
        """One answer as a checked plan. A mistake in it goes back once with what was wrong."""
        nonlocal latest
        for attempt in (0, 1):
            answer = answer_of(text, pictures, maker)
            try:
                return clean(read_answer(answer), heard, latest)
            except ValueError as e:
                if attempt:
                    raise ValueError(f"{helper.NAMES[who]}'s plan could not be used: {e}") from None
                text += f"\n\nYour last answer could not be used: {e}. Send the whole corrected JSON."

    latest = before
    start, end = clip._part(heard, choices)
    face = find_face(job / jobs.BASE, end - start, start)
    height = caption_height(choices, face)
    base = _brief(heard, choices, asked["asks"], face, height)
    first = stills(job, heard, choices, view, long)
    changing = f"\n\n# Your plan so far\n{json.dumps(before, ensure_ascii=False)}\n\n{AGAIN}" if before else ""
    if director:
        idea = answer_of(f"{base}{changing}\n\n{DIRECT}", first, director).strip()[:12_000]
        base += f"\n\n# The creative direction\n{idea}\n\n{FOLLOW}"
        tell(0.2)
    latest = ask(base + changing, first)
    tell(0.45)
    unsaid = []
    for turn in range(ROUNDS + 1):
        plan = film(heard, choices, {**latest, "caption": height})
        if plan["seconds"] > MAX_SECONDS + 5:
            raise ValueError(f"the editor works on up to {MAX_SECONDS // 60} minutes of finished video: choose a shorter part")
        try:
            sheets, wrong, unsaid = review(job, heard, choices, plan, view, long)
        except ValueError as e:  # code that never ends, say: the editor gets the chance to put it right
            if turn == ROUNDS:
                raise
            sheets, wrong = first, [str(e)]
        tell(0.45 + 0.5 * (turn + 1) / (ROUNDS + 1))
        if turn == ROUNDS:
            break
        found = "\n".join(f"- {w}" for w in wrong) or "- nothing was found automatically"
        try:
            now = ask(f"{base}\n\n# Your plan\n{json.dumps(latest, ensure_ascii=False)}\n\n{REVIEW}\n\n"
                      f"What the studio measured:\n{found}", sheets)
        except ValueError:
            if any("stopped working" in w for w in wrong):
                raise
            break  # the plan that is there works, so a failed second look must not lose it
        same = {k: v for k, v in now.items() if k != "say"} == {k: v for k, v in latest.items() if k != "say"}
        latest = {**now, "say": now["say"] or latest["say"]}
        if same:
            break
    return {**latest, "caption": height, "by": who, "model": asked.get("model", ""), "unsaid": unsaid, "spent": spent}


def _original(heard, choices, job, view, long, at):
    """One upright picture of the recording at this second."""
    from ink import jobs
    return clip._ffmpeg("-ss", at, "-i", job / jobs.BASE, "-frames:v", 1, "-vf", "scale=540:960", "-f", "image2pipe",
                        "-c:v", "mjpeg", "-q:v", 3, "-pix_fmt", "yuvj420p", "-")


def stills(job, heard, choices, view, long, count=8):
    start, end = clip._part(heard, choices)
    times = [start + (end - start) * (i + 0.5) / count for i in range(count)]
    return paint.sheets([_original(heard, choices, job, view, long, t) for t in times], [f"{t:.1f} s" for t in times])


def review(job, heard, choices, plan, view, long):
    """(sheets of stills from the edited video, what is wrong with it, the words in graphics that nobody said)."""
    moments, labels = [], []
    for i, shot in enumerate(plan["shots"]):
        long_ = shot["end"] - shot["start"]
        for share in (0.25, 0.6, 0.92) if long_ > 1.6 else (0.35, 0.85):
            moments.append((i, shot["start"] + long_ * share))
            labels.append(f"graphic {shot['n']}, {long_ * share:.1f} s in")
    gaps = [0, *(s["end"] for s in plan["shots"])]
    moments.append((None, 0))  # what somebody who is scrolling sees first
    moments += [(None, min(plan["seconds"], g + 0.7)) for g in gaps[:4]]
    labels += [f"{at:.1f} s of the video" for _, at in moments[len(labels):]]
    with tempfile.TemporaryDirectory() as tmp:
        cut = _cut(job, plan, view, long, Path(tmp) / "cut")
        pictures, wrong, said = paint.inspect(page(plan, find_face(cut, plan["seconds"])), cut, moments)
    fixed = choices.get("words", {})
    known = {t for i, (w, _) in enumerate(heard["words"]) for v in (w, fixed.get(str(i), "")) for t in _tokens(v)}
    wrong += [w for w in map(_rushed, plan["shots"]) if w]
    unsaid = []
    for shot, texts in zip(plan["shots"], said):
        new = [t for text in sorted(texts) for t in _tokens(text) if t not in known and not t.isdigit()]
        if new:
            wrong.append(f"graphic {shot['n']} shows words that were not said: {', '.join(dict.fromkeys(new))}")
            unsaid += new
    return paint.sheets(pictures, labels), wrong, list(dict.fromkeys(unsaid))


def _rushed(shot):
    """What to tell the editor when a graphic is gone before its last change was seen, or None."""
    named = re.findall(r"(?:--w|\bat\()(\d+)", shot["html"] + shot["css"] + shot["js"])
    timed = [n for n in named if n in shot["words"]]
    last = max(timed, key=lambda n: shot["words"][n], default=None)
    left = shot["end"] - shot["start"] - shot["words"][last] if last else STAY
    if left < STAY:
        return (f"graphic {shot['n']} ends {left:.1f} s after its change on word {last}: unless that is something leaving, "
                "let the graphic run on over the next words, or make the change earlier")


def _tokens(text):
    return [t for t in re.findall(r"[\w']+", text.lower().replace("’", "'")) if t.strip("'")]


# --- what the editor is told ------------------------------------------------------------------------------------

def _brief(heard, choices, asks, face, height):
    start, end = clip._part(heard, choices)
    fixed, lines = choices.get("words", {}), []
    for first, last in clip.sentences(heard["words"]):
        said = [f"{n}:{fixed.get(str(n), heard['words'][n][0]) or '(hidden)'}" for n in range(first, last + 1)
                if start <= heard["words"][n][1] + 0.05 < end]
        if said:
            lines.append(f"[{heard['words'][int(said[0].partition(':')[0])][1]:.1f}s] " + " ".join(said))
    wishes = [a for a in asks if a]
    request = "\n".join(f"- {a}" for a in wishes) or "- Nothing special: make the edit you would be proud of."
    (top, chin), half = _face_reach(face), face[2] * 540
    place = (f"Over the full picture the captions take y = {height - CAPTION} to {height + CAPTION}, and the speaker's face is at about "
             f"x = {round(face[0] * 1080 - half)} to {round(face[0] * 1080 + half)}, y = {max(0, top)} to {chin}. A graphic in a "
             '"full" shot has to stay clear of both. When there is no room for it, use another layout, or set "captions" to false '
             "if the graphic shows the same words.")
    return f"{GUIDE}\n\n# This recording\n{place}\n\n# What the author asked for\n{request}\n\n# What is said, as number:word\n" + "\n".join(lines)


EXAMPLE_SAID = "40:You 41:fill 42:it 43:all 44:week, 45:and 46:one 47:small 48:hole 49:empties 50:it. 51:That 52:is 53:your 54:budget."
EXAMPLE = {
    "from": 40, "to": 52, "layout": "split", "captions": True, "zoom": 1,
    "idea": "One large bucket. It fills on word 41, a hole opens low in its side on 48, and on 49 the water sinks to the hole.",
    "html": "<div class='in'><div class='water'></div></div><svg viewBox='0 0 1080 1060'><path class='side' "
            "d='M300 270 L370 860 H710 L780 270'/><circle class='hole' cx='722' cy='760' r='30'/></svg>",
    "css": ".in{position:absolute;left:300px;top:270px;width:480px;height:590px;clip-path:polygon(0 0,100% 0,85.4% 100%,14.6% 100%)}"
           ".water{position:absolute;inset:0;background:var(--second);animation:fill 1.1s cubic-bezier(.16,1,.3,1) var(--w41) both,"
           "sink 1s cubic-bezier(.4,0,.2,1) var(--w49) forwards}"
           "@keyframes fill{from{transform:translateY(100%)}to{transform:translateY(14%)}}@keyframes sink{to{transform:translateY(83%)}}"
           "svg{position:absolute;inset:0;width:1080px;height:1060px}"
           ".side{fill:none;stroke:var(--ink);stroke-width:18;stroke-linecap:round;stroke-linejoin:round}"
           ".hole{fill:var(--accent);transform-box:fill-box;transform-origin:center;animation:open .4s cubic-bezier(.16,1,.3,1) var(--w48) both}"
           "@keyframes open{from{transform:scale(0)}to{transform:scale(1)}}"}

GUIDE = f"""You are the senior editor of a short vertical video (1080 by 1920) of someone talking to the camera, for
Instagram Reels and TikTok. The first pictures are stills of the raw recording. Plan the whole edit: tighten the talk,
decide when the viewer should see the speaker and when something else, and design the moving graphics yourself in code.

# The manner
Calm and clean. The speaker is the video, and a graphic is there to make a sentence easier to follow, never to show off.
- Find the one idea of the video first. The first two seconds must give a reason to stay: a strong graphic or line there.
  Keep the speaker's face in the opening, and start with something already on the canvas: never an empty half that waits.
- Think of the picture before the code. Ask what somebody would sketch on a napkin to explain this very sentence: two
  things compared, something that fills, tips, breaks, closes, is carried, is crossed out. Then ask what changes in the
  sketch when the sentence turns. If nothing would change, stay with the speaker.
- One picture at a time, large, in the middle, with empty space around it: a few plain shapes and at most two short
  labels. Before you add a thing, try to take one away. A box with the sentence in it is not a graphic. Words alone are for
  the opening and for the one line that carries the video.
- One hand drew it all: flat shapes, the same line width, the same way to draw a person, and each colour with one meaning
  from beginning to end. A picture that comes back later, changed, is worth more than a new one. Avoid the default look
  of generated design: purple gradients, glass cards, glowing blobs, emoji, a pill above every title.
- The picture follows the voice: each part arrives on the word that names it. What arrives stays for a second or more, so
  let the graphic run on over the words after its last change. Movement nobody mentions is noise.
- Return to the speaker's full face for feeling, jokes and the main point. About half of the video with graphics is plenty,
  and a graphic usually lasts 2 to 7 seconds. Vary the layouts, but "split" explains best; use "corner" and "away" rarely.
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

# Rules
- Never change, add to or sum up what the speaker claims. Words in graphics come from what is said. A short label a
  drawing needs, such as a unit, is fine; a fact, number, name or quote that was not said is not.
- Nothing of yours ever covers the speaker's face, and everything that matters, shapes as well as words, stays between
  x = 60 and x = 1020 and between y = 200 and y = 1250. Phones put their own buttons over the rest.
- Plain HTML, CSS, SVG, canvas and JavaScript, all inline. There is no network, no picture files, no libraries.

# Your answer
Only one JSON object, nothing before or after it:
{{"say": "two or three plain sentences to the author: what you did and why",
 "style": one of {json.dumps(list(clip.STYLES))}, the pace of the cuts and captions
 "look": "outline" (white captions with a dark edge) or "box" (captions on a solid box in the back colour),
 "theme": {{"back": "#14130F", "ink": "#F6F1E7", "accent": "#FFB83D", "second": "#6FA8FF", "display": font, "body": font}},
 "drop": [[first word number, last word number, "why"]],
 "strong": [word numbers to highlight in the captions: at most one in every eight words, only the ones that carry it],
 "shots": [{{"from": first word number, "to": last word number, "layout": "split", "captions": true, "zoom": 1,
            "idea": "the picture, and what changes in it on which word number", "html": "...", "css": "...", "js": "..."}}]}}
Fonts: {", ".join(FONTS)}.

"shots" are in order and do not overlap. Between them the speaker fills the screen. Layouts:
- "full": the speaker fills the screen and the graphic lies over it, with a see-through background. The canvas is
  1080 x 1920. Keep off the face. "zoom" (1 to 1.6) moves the camera in on the face for this shot; with no html it is
  just that move, which suits a line that matters.
- "split": the speaker moves to the lower part and the graphic has the top, a canvas of 1080 x 1060. Captions sit on the
  seam, so keep text above y = 940.
- "corner": the graphic has the whole screen and the speaker is a small tile at the lower left (60, 1010, 360 x 440).
  Captions are to its right. Keep the graphic between y = 200 and y = 960.
- "away": only the graphic, 1080 x 1920, while the voice goes on. Captions are at y = 1170.
Write "idea" before the code, in one or two plain sentences, and then draw exactly that.

How the code runs: html goes in <div class="stage">, which fills the canvas, and css applies only to this shot. Behind it
is the theme's back colour, except in "full". Use var(--back), var(--ink), var(--accent), var(--second), var(--display)
and var(--body). Time starts at 0 when the shot starts.
- CSS: use @keyframes with "animation: name 0.5s cubic-bezier(.16,1,.3,1) both". var(--w12) is the moment word 12 is said
  in this shot, so "animation-delay: var(--w12)" lands on that word, and calc(var(--w12) + 0.1s) just after. var(--end) is
  the shot's length. Do not use transitions. A second animation on the same element is "forwards", not "both", or it
  hides the first one while it waits.
- JavaScript, when CSS is not enough: define function draw(t, stage), called for every frame with t in seconds. It must
  work out everything from t alone, since frames are drawn in any order. at(12) is the moment of word 12, seconds the
  length of the shot, and lib has clamp, lerp(a,b,u), out(u), inOut(u), back(u), part(t, from, seconds) and random(i).
  Timers, transitions and requestAnimationFrame do nothing.

# One good shot, from another video
Said: {EXAMPLE_SAID}
{json.dumps(EXAMPLE)}
Learn the manner from it, not the bucket: one drawing, no words since the captions have them, and it turns when the
sentence turns."""

DIRECT = """For this step you are the creative director, and a colleague writes the code. So leave out the JSON and all code, and
answer in plain text of at most 900 words. Write:
- the one idea of the video, and the recurring picture that carries it
- the look: the four colours, the two fonts, the style of drawing
- the passages to drop, by word numbers, and why: every false start and slip of the tongue, but not the lines where the
  speaker gets personal or builds up to something
- each graphic, by its first and last word number and its layout: what exactly is drawn, where, how large, what moves or
  changes on which word number, and how it ends. Let it run on for a second or more after its last change, over the next
  words, so that the ending is seen. Be so exact that somebody who has never seen it draws it as you see it.
Look for pictures that turn while the sentence turns: something that fills up, tips over, is crossed out, goes dark, or
becomes the next thing. Leave out every idea that would only show the words. When a plan is already there, write only what
has to change for the new request, and say that the rest stays."""

FOLLOW = """This direction is from the creative director. Make it exactly: every picture, every change and the word it happens on, with
the care of a motion designer. Do not swap a drawing for a box of text because it is simpler. Where the direction breaks a
rule above, follow the rule. In your later corrections, compare the stills with this direction."""

AGAIN = """The author has seen the video made from this plan. The last line of what they asked for is new: do exactly
that and leave the rest as it is. Send the whole JSON again. For a shot that stays as it was write only {"keep": its
number}, counted from 1; add a field to it to change just that field, such as {"keep": 3, "layout": "corner"}."""

REVIEW = """The pictures are stills of the video this plan makes. Look at them as the demanding senior editor who has to
sign it off, one graphic after the other:
- Is anything on the speaker's face, outside the area phones leave free, cut off, overlapping, empty or hard to read?
- Does every shape and line stand out from what is behind it?
- With the sound off, would somebody understand the sentence better because of this picture? Is it the picture in "idea"?
  A weak one gets a better idea or goes, and the speaker's face takes its place.
- Can something be taken away? Labels nobody needs, words the captions show already, a second picture beside the first?
- Does it look like the same hand drew all of them?
Then read the talk once more as it sounds after your cuts: is a slip of the tongue left in, or a personal line gone?
Would the first seconds stop somebody who is scrolling?
Send the whole JSON again with what you corrected. Correct what is wrong and leave alone what is good. For a shot that is
good, write only {"keep": its number}, counted from 1; add a field to it to change just that field. When all of it is
good, keep every shot. Graphic numbers in the pictures are these shot numbers."""
