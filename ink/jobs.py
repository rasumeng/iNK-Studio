"""Job folders: one poem or quote card per folder, each stage rerun only when its inputs change."""

import base64
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

from ink import card, clip, editor, extras, frame, helper, llm, look, moments, poem, recording, reel, render, scene, speak, usual, voice

PKG = Path(__file__).resolve().parent
ROOT = PKG.parent
DEFAULTS = {"signature": "", "signature_image": "", "model": "", "jobs_dir": "", "vault_dir": "", "pixabay_key": "",
            "videos_dir": "", "video_dirs": None, "claude_key": "", "openai_key": "", "editor_model": "", "codex_model": "",
            "buffer_key": ""}
STAGES = ["analysis", "storyboard", "slides", "caption", "songs"]
SCENE_STAGES = ["analysis", "storyboard", "plan", "voice", "caption", "songs", "slides"]  # the video is drawn last
CLIP_STAGES = ["listen", "look", "frame", "finds", "analysis", "caption", "songs", "edit", "slides"]
OUTPUTS = {
    "listen": "heard.json",
    "look": "look.json",
    "frame": "frame.json",
    "finds": "finds.json",
    "analysis": "analysis.json",
    "storyboard": "storyboard.json",
    "plan": "plan.json",
    "voice": "voice.json",
    "edit": "edit.json",
    "slides": "slides/01.png",
    "caption": "caption.txt",
    "songs": "songs.txt",
}
DESIGN_FILES = [PKG / "render.py", PKG / "templates" / "ivory.html"]
CARD_FILES = [PKG / "card.py"]  # only cards depend on it, so carousels keep their hashes
REEL_FILES = [PKG / "reel.py", PKG / "templates" / "reel.html"]
SCENE_FILES = [PKG / "scene.py", PKG / "templates" / "scene.html"]
CLIP_FILES = [PKG / "clip.py", PKG / "templates" / "clip.html"]
LOOK_FILES = [PKG / "look.py", PKG / "templates" / "look.js"]  # only posts the author arranged depend on them
SONGS = PKG / "data" / "songs.json"
SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "with"}
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
CAROUSEL, SINGLE, REEL, SCENE = "post.carousel.text", "post.single", "post.reel.text", "post.reel.scene"
CLIP = "post.reel.clip"  # a video the author recorded; made with create_clip, not from text
TEMPLATES = {CAROUSEL: ("ivory",), SINGLE: ("ivory", "midnight"), REEL: ("ivory", "midnight"), SCENE: ("ivory",)}
RECORDING = "voice.wav"
SOURCE, BASE = "source.video", "base.mp4"  # what the author uploaded, and the same video made vertical and plain
PAPERS = ("ivory", "midnight")  # what the author can switch any post to while editing
MAX_CARD = 400
MAX_CLIPS = 20  # made in one go
TOO_LONG = f"a finished video can last up to {recording.WHOLE // 60} minutes: choose a part of it"


def load_config():
    config = dict(DEFAULTS)
    path = ROOT / "config.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ValueError(f"config.json is not valid JSON: {e}") from None
        if not isinstance(data, dict):
            raise ValueError("config.json must hold a JSON object")
        unknown = sorted(set(data) - set(DEFAULTS))
        if unknown:
            raise ValueError(f"config.json has unknown key(s): {', '.join(unknown)}")
        config.update(data)
    return config


def jobs_dir(config):
    env = os.environ.get("INK_JOBS_DIR")
    if env:
        return Path(env)
    if config.get("jobs_dir"):
        return ROOT / Path(config["jobs_dir"]).expanduser()
    return Path.home() / "ink-jobs"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _file_sha(path):
    return _sha(path.read_bytes()) if path.is_file() else None


def _json_hash(obj):
    return _sha(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def save_setting(name, value):
    """Change one value in config.json, which git ignores."""
    path = ROOT / "config.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    _write(path, _dump({**saved, name: value}))


def _dump(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def _write(path, text):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    replace(tmp, path)


def replace(tmp, path):
    """os.replace that waits a moment when Windows refuses because the phone is reading the file."""
    for wait in (0.01, 0.02, 0.05, 0.1, 0.2):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            time.sleep(wait)
    os.replace(tmp, path)


def _normalise(text):
    return text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _slug(title):
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "untitled"
    return slug + "-poem" if slug in RESERVED else slug


def title_from(path):
    stem = Path(path).stem
    words = re.sub(r"[-_]+", " ", stem).split()
    if stem == stem.lower():
        last = len(words) - 1
        words = [w.capitalize() if i in (0, last) or w not in SMALL_WORDS else w for i, w in enumerate(words)]
    return " ".join(words)


def read_job(job):
    path = Path(job) / "job.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from None
    if not isinstance(data, dict) or not isinstance(data.get("number"), int) or not isinstance(data.get("title"), str):
        raise ValueError(f"{path} has the wrong shape")
    data.setdefault("model", "")
    data.setdefault("fixes", {})
    data.setdefault("done", {})
    data.setdefault("written", {})
    return data


def _save(job, data):
    _write(Path(job) / "job.json", _dump(data))


def _job_dirs(root):
    root = Path(root)
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if (p / "job.json").is_file())


def _next_number(root):
    numbers = []
    for job in _job_dirs(root):
        try:
            numbers.append(read_job(job)["number"])
        except (OSError, ValueError):
            pass
    return max(numbers, default=0) + 1


def job_folder(root, slug):
    if any(c in slug for c in "/\\:") or slug in ("", ".", ".."):
        raise ValueError(f"'{slug}' is not a job name")
    job = Path(root) / slug
    if not (job / "job.json").is_file():
        raise ValueError(f"no job named '{slug}'")
    return job


def create_job(root, text, title, model, fixes, number=None, content_type=CAROUSEL, template="ivory",
               account=None, feel=""):
    if content_type not in TEMPLATES:
        raise ValueError(f"unknown content type '{content_type}'")
    if template not in TEMPLATES[content_type]:
        raise ValueError(f"template must be one of: {', '.join(TEMPLATES[content_type])}")
    text = _normalise(text)
    if not text.strip():
        raise ValueError("the text is empty")
    feel = _clean_feel(feel)
    if feel and content_type != SCENE:
        raise ValueError("only a generated reel takes a prompt")
    slug = _slug(title)
    if content_type == SINGLE:
        if len(text) > MAX_CARD:
            raise ValueError(f"the card is longer than {MAX_CARD} characters")
        slug += "-card"  # a card made from a poem never collides with the poem
        number = 0  # not numbered, so cards never use up poem numbers
    elif content_type in (REEL, SCENE):
        slug += "-reel" if content_type == REEL else "-scene"
        number = 0
    job = Path(root) / slug
    if job.exists():
        raise FileExistsError(f"job '{job.name}' already exists; use `ink run {job.name}`")
    if number is None:
        number = _next_number(root)
    job.mkdir(parents=True)
    _write(job / "original.txt", text)
    data = {"title": title, "number": number, "model": model, "fixes": dict(fixes),
            "content_type": content_type, "template": template,
            "approved": False, "done": {}, "written": {}}
    if account:
        data["account"] = account
    if content_type == SCENE:
        data["scene"] = {"feel": feel}
    _save(job, data)
    return job


def create_posts(root, text, title, model, kinds, account=None):
    """The same words as several posts, one for each content type. All are made, or none."""
    if not kinds or len(set(kinds)) != len(kinds) or not set(kinds) <= set(TEMPLATES):
        raise ValueError("choose what to make from it")
    made = []
    try:
        for kind in kinds:
            words = text
            if kind == SINGLE and len(_normalise(text)) > MAX_CARD:  # one line of it, word for word
                fixed = poem.fix_spelling(_normalise(text), {})[0]
                said = [{"text": s} for row in fixed.split("\n") if row.strip() for s in poem._sentences(row.strip())]
                words = (extras.pull_quote(poem.split_units(fixed), poem.is_verse(fixed))
                         or extras.pull_quote([*said, {"text": ""}], False))
                if not words:
                    raise ValueError("no single line of this fits on a card: leave the card out")
            made.append(create_job(root, words, title, model, {}, content_type=kind, account=account))
    except (OSError, ValueError):
        for job in made:
            shutil.rmtree(job, ignore_errors=True)
        raise
    return made


def create_clip(root, video, title, model, account=None, stays=False, marks=()):
    """A job around a recorded video, which is moved into the job folder and never changed.

    stays: the video is the author's own file on the laptop, so it is left where it is. marks are the seconds at which
    the author pressed the button while recording."""
    video = Path(video)
    info = clip.probe(video)
    title = " ".join(title.split()) or "Untitled video"
    if len(title) > MAX_TITLE:
        raise ValueError(f"the title must be 1 to {MAX_TITLE} characters")
    slug, n = _slug(title) + "-clip", 1
    job = Path(root) / slug
    while job.exists():
        n += 1
        job = Path(root) / f"{slug}-{n}"
    chosen, fill = usual.options(root)
    data = {"title": title, "number": 0, "model": model, "fixes": {}, "content_type": CLIP, "template": "ivory",
            "source": recording.digest(video), "clip": chosen, "usual": chosen, "clipping": True, "approved": False, "done": {}, "written": {},
            **({"account": account} if account else {}), **({"marks": sorted(marks)} if marks else {}),
            **({"long": info["seconds"]} if info["seconds"] > recording.PLAIN else {}),
            **({"wide": True} if frame.installed() and recording.is_wide(video) else {}),
            **({} if fill else {"fill": False}), **({"minute": True} if usual.load(root)["minute"] else {}),
            **({"file": str(video.resolve())} if stays else {})}
    job.mkdir(parents=True)
    if not stays:
        replace(video, job / SOURCE)
    _write(job / "original.txt", "")  # the words come from the video
    _save(job, data)
    return job


def remove_job(job):
    """Delete a job for good. What it put in the vault stays, and so do clips made from it and the author's own files."""
    job = Path(job)
    gone = job.with_name(f".removed-{job.name}")
    if gone.exists():
        shutil.rmtree(gone)
    try:
        replace(job, gone)  # all of it or nothing: Windows refuses while a file is open
    except PermissionError:
        raise ValueError("it is being used right now: close its video and try again") from None
    shutil.rmtree(gone, ignore_errors=True)


def find_clips(job, minute=None):
    """Look for clips in a video from before the studio did so by itself, or again for clips of another length.

    minute: True for only clips that last over a minute, False for any length, None to leave that. The next run finds them."""
    data = read_job(job)
    if not _is_clip(data) or data.get("from"):
        raise ValueError("clips are found in a whole recording")
    data["clipping"] = True
    if minute is not None:
        data.pop("minute", None)
        if minute:
            data["minute"] = True
    _save(job, data)


def _part_key(part):
    return f"{part[0]:.2f}-{part[1]:.2f}"


def pick_clip(job, part, pick):
    """Remember that the author keeps or skips a clip (None: undecided again). It stays on the laptop."""
    if pick not in ("keep", "skip", None):
        raise ValueError("a clip is kept or skipped")
    data = read_job(job)
    if _part_key(part) not in [_part_key(c["part"]) for c in clips(job)]:
        raise ValueError("there is no such clip")
    picks = {**data.get("picks", {}), _part_key(part): pick}
    data["picks"] = {k: v for k, v in picks.items() if v}
    _save(job, data)


def clips(job):
    """The clips of a recording, best first, then the author's own: [{"part", "why", "pick", "job"}].

    job is the folder of a clip the author has made or opened, or None."""
    job = Path(job)
    data = read_job(job)
    found = _read_json(job, "finds.json")["clips"] if data.get("clipping") and (job / "finds.json").exists() else []
    rows = [{"part": [c["start"], c["end"]], "why": c.get("why", "")} for c in found]
    opened = {_part_key(c["part"]): c for c in data.get("clips", []) if (job.parent / c["job"] / "job.json").is_file()}
    known = {_part_key(r["part"]) for r in rows}
    rows += [{"part": c["part"], "why": ""} for key, c in opened.items() if key not in known]
    return [{**r, "pick": data.get("picks", {}).get(_part_key(r["part"])),
             "job": opened.get(_part_key(r["part"]), {}).get("job")} for r in rows]


def make_clips(job, parts, make=True):
    """A post of its own for each part of a recording, with the recording's style and corrected words. Returns the folders.

    A clip is a normal edited video that starts from what was already heard. With make, the next run draws it."""
    job = Path(job)
    data = read_job(job)
    if not _is_clip(data) or data.get("from"):
        raise ValueError("clips are made from a whole recording")
    if not (job / "heard.json").exists() or not (job / "look.json").exists():
        raise ValueError("this video has not been listened to yet")
    if not parts or len(parts) > MAX_CLIPS:
        raise ValueError(f"choose 1 to {MAX_CLIPS} clips")
    heard = clip_heard(job)
    choices = [clip.clean_choices(data["clip"], {"part": part}, heard) for part in parts]  # all are checked first
    if any(c["part"] is None for c in choices):
        raise ValueError("a clip starts and ends somewhere in the video")
    opened = {_part_key(c["part"]): c["job"] for c in clips(job) if c["job"]}
    if any(c["part"][1] - c["part"][0] > recording.WHOLE for c in choices):
        raise ValueError(TOO_LONG)
    out = []
    for chosen in choices:
        key = _part_key(chosen["part"])
        if key not in opened:
            opened[key] = _new_clip(job, data, heard, chosen).name
            data.setdefault("clips", []).append({"job": opened[key], "part": chosen["part"]})
            _save(job, data)
        folder = job.parent / opened[key]
        if make and not (folder / "slides" / "reel.mp4").exists():
            make_video(folder)
        if folder not in out:
            out.append(folder)
    return out


def _new_clip(job, data, heard, chosen):
    start, end = chosen["part"]
    if chosen.get("shows"):
        chosen["shows"] = [s for s in chosen["shows"] if start <= s["at"] < end]
    said = [w for w in clip.transcript(heard, chosen).split()]
    while said and clip._plain(said[0]) in clip.FILLERS:
        said.pop(0)
    title = ""
    for word in said:  # its own opening words, up to the end of the first sentence
        if len(title) + len(word) >= 60:
            break
        title = f"{title} {word}".strip()
        if word[-1:] in tuple(".?!"):
            break
    title = title.rstrip(".,;:") or data["title"]
    slug, n = _slug(title) + "-clip", 1
    folder = job.parent / slug
    while folder.exists():
        n += 1
        folder = job.parent / f"{slug}-{n}"
    folder.mkdir()
    names, written = [SOURCE, BASE, "heard.json", "look.json", "original.txt"], data["written"]
    done = {k: v for k, v in data["done"].items() if k in ("listen", "look", "frame")}
    if data.get("wide") and (job / "frame.json").exists():
        names.append("frame.json")
    if data.get("long"):  # two hours of words would make every step of a one-minute clip slow
        near, chosen = recording.nearby(_read_json(job, "heard.json"), chosen)
        text = _dump(near)
        names.remove("heard.json")
        _write(folder / "heard.json", text)
        written = {**written, "heard.json": _sha(text.encode("utf-8"))}
        done["listen"] = {**done["listen"], "out": written["heard.json"]}
    if chosen.get("shows") and (job / "pictures").is_dir():
        (folder / "pictures").mkdir()
        names += [f"pictures/{p.name}" for p in (job / "pictures").iterdir() if p.is_file()]
    for name in names:
        _share(job / name, folder / name)
    _save(folder, {"title": title, "number": 0, "model": data["model"], "fixes": {}, "content_type": CLIP,
                   "template": "ivory", "source": data["source"], "clip": chosen, "from": job.name, "approved": False,
                   "done": done, "written": {k: v for k, v in written.items() if k in ("heard.json", "look.json", "frame.json")},
                   **{k: data[k] for k in ("long", "wide", "fill") if k in data},
                   **({"account": data["account"]} if data.get("account") else {})})
    return folder


def _share(file, other):
    """The same file in a second folder, without using the space twice. Files here are replaced, never written into."""
    try:
        os.link(file, other)
    except OSError:  # another drive, or a disk that cannot
        shutil.copyfile(file, other)


def add_picture(job, data, moving=False, source=""):
    """Keep a picture, or a moving clip, for an edited video in its job folder, with the web page it came from.

    Returns the name clip_options refer to it by."""
    if not _is_clip(read_job(job)):
        raise ValueError("only an edited video has pictures")
    folder = Path(job) / "pictures"
    name = f"{hashlib.sha256(data).hexdigest()[:16]}.{'mp4' if moving else clip.picture_type(data)}"
    folder.mkdir(exist_ok=True)
    if moving and not (folder / name).exists():
        raw = folder / "raw.tmp"
        try:
            raw.write_bytes(data)
            clip.make_insert(raw, folder / name)
        finally:
            raw.unlink(missing_ok=True)
    elif not moving:
        (folder / name).write_bytes(data)  # shortcut: one taken out again stays on disk with the job
    if source:
        _write(folder / "sources.json", _dump({**_picture_sources(job), name: source}))
    return name


def _picture_sources(job):
    path = Path(job) / "pictures" / "sources.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def sources(job):
    """The web pages of the free pictures and clips in the video."""
    found = _picture_sources(job)
    return sorted({found[s["picture"]] for s in read_job(job).get("clip", {}).get("shows", [])
                   if s.get("picture") in found})


def _clean_feel(feel):
    feel = " ".join(feel.split())
    if len(feel) > MAX_FEEL:
        raise ValueError(f"the prompt is longer than {MAX_FEEL} characters")
    return feel


def update_options(job, model=None, fixes=None):
    job = Path(job)
    data = read_job(job)
    if model is not None:
        data["model"] = model
    if fixes:
        data["fixes"].update(fixes)
        _fix_own_text(data, fixes)
    _save(job, data)


def _fix_own_text(data, fixes):
    """A spelling answer also reaches the slides the author typed, which no longer follow the original text."""
    def fix(text):
        for word, right in fixes.items():
            text = re.sub(rf"\b{re.escape(word)}\b", lambda m: m[0] if m[0].lower() == right.lower()
                          else poem._match_case(m[0], right), text, flags=re.IGNORECASE)
        return text

    if data.get("own_slides"):
        data["own_slides"] = [fix(t) for t in data["own_slides"]]
    if data.get("slide_text"):
        data["slide_text"] = {k: fix(t) for k, t in data["slide_text"].items()}


def _signature_image(config):
    rel = config.get("signature_image")
    if not rel:
        return None
    path = ROOT / rel
    if not path.is_file():
        raise ValueError(f"signature image not found: {path}")
    return path


def _unit_ok(unit, slide=False):
    ok = isinstance(unit, dict) and isinstance(unit.get("text"), str) and isinstance(unit.get("gap"), bool)
    return ok and (not slide or isinstance(unit.get("verse"), bool))


def _shape_ok(name, obj):
    if not isinstance(obj, dict):
        return False
    if name == "plan.json":
        return (isinstance(obj.get("lines"), list) and obj.get("pace") in list(scene.PACES)
                and all(isinstance(line, dict) and isinstance(line.get("text"), str)
                        and line.get("scene") in list(scene.SCENES) and line.get("move") in list(scene.MOVES)
                        and (line.get("strong") is None or type(line["strong"]) is int) for line in obj["lines"]))
    if name == "heard.json":
        return isinstance(obj.get("words"), list) and isinstance(obj.get("quiet"), list) and "seconds" in obj
    if name == "look.json":
        return obj.get("style") in list(clip.STYLES) and isinstance(obj.get("why"), str)
    if name == "edit.json":
        return editor.shape_ok(obj)
    if name == "frame.json":
        return isinstance(obj.get("looks"), list) and isinstance(obj.get("size"), list)
    if name == "finds.json":
        return isinstance(obj.get("clips"), list) and all(
            isinstance(c, dict) and all(type(c.get(k)) in (int, float) for k in ("start", "end")) for c in obj["clips"])
    if name == "voice.json":
        return isinstance(obj.get("starts"), list)
    if name == "analysis.json":
        return (isinstance(obj.get("units"), list) and all(_unit_ok(u) for u in obj["units"])
                and isinstance(obj.get("verse"), bool) and isinstance(obj.get("moods"), list)
                and isinstance(obj.get("quote"), str))
    slides = obj.get("slides")
    return isinstance(slides, list) and all(
        isinstance(s, list) and all(_unit_ok(u, slide=True) for u in s) for s in slides)


def _read_json(job, name):
    path = Path(job) / name
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from None
    if not _shape_ok(name, obj):
        raise ValueError(f"{path} has the wrong shape; fix it, or delete it to rebuild it")
    return obj


def _group(units, starts, verse):
    starts = sorted({0, *(s for s in starts if 0 <= s < len(units))}) if units else []
    ends = starts[1:] + [len(units)]
    # Verse indents a wrapped line, which looks wrong once a line is a whole paragraph: draw the lines as typed instead.
    style = {"verse": verse}
    if verse and any(len(u["text"]) > poem.LONG_LINE for u in units):
        style = {"verse": False, "typed": True}
    return [[{"text": u["text"], "gap": u["gap"], **style} for u in units[a:b]]
            for a, b in zip(starts, ends)]


def _set(data, *keys):
    """The author's change requests that are set. Unset ones are left out so older jobs stay current."""
    return {k: data[k] for k in keys if data.get(k) not in (None, "")}


def _is_card(data):
    return data.get("content_type") == SINGLE


def _is_reel(data):
    """Any vertical video: one line on screen at a time. _is_scene tells the generated ones apart."""
    return data.get("content_type") in (REEL, SCENE, CLIP)


def _is_scene(data):
    return data.get("content_type") == SCENE


def _is_clip(data):
    return data.get("content_type") == CLIP


def _only_clips(data):
    """True for a recording too long to become one video: it is there to take clips from."""
    return data.get("long", 0) > recording.WHOLE and not data.get("from") and not data["clip"].get("part")


def has_plan(data):
    """True when the job stops at a plan until the author asks for the video."""
    return _is_scene(data) or _is_clip(data)


def _stages(data):
    if _is_clip(data):
        # Videos from before clips look for them only once the author asks, so finished ones stay approved.
        skip = {"finds": not data.get("clipping"), "frame": not data.get("wide"), "edit": not data.get("edit")}
        if _only_clips(data):  # too long to post, so only its clips get a caption
            skip |= dict.fromkeys(("analysis", "caption", "songs"), True)
        return [s for s in CLIP_STAGES if not skip.get(s)]
    return SCENE_STAGES if _is_scene(data) else STAGES


def is_reel(job):
    return _is_reel(read_job(job))


def is_scene(job):
    return _is_scene(read_job(job))


def _design_files(data):
    if _is_clip(data):
        return CLIP_FILES
    if _is_scene(data):
        return SCENE_FILES
    if _is_reel(data):
        return REEL_FILES
    return DESIGN_FILES + (CARD_FILES if _is_card(data) else []) + (CARD_FILES + LOOK_FILES if _arranged(data) else [])


def _arranged(data):
    """True when the author changed the look, so ink/look.py draws the post instead of the standard page."""
    if _is_reel(data):
        return False  # ink/reel.py draws every reel, arranged or not
    return bool(data.get("look")) or (not _is_card(data) and data.get("template", "ivory") != "ivory")


def _asks_line(data):
    """Jobs from before content types never get a model line, so approved ones stay current."""
    return bool(data["model"] and "content_type" in data and not data.get("caption"))


def _hashes(job, data, config):
    """Input hash of every stage, from what is on disk now (None if an upstream file is missing)."""
    job = Path(job)
    if _is_clip(data):
        return _clip_hashes(job, data, config)
    original = (job / "original.txt").read_text(encoding="utf-8-sig")
    analysis = _read_json(job, "analysis.json") if (job / "analysis.json").exists() else None
    storyboard = _read_json(job, "storyboard.json") if (job / "storyboard.json").exists() else None
    sig = config.get("signature", "")
    sig_img = _signature_image(config)
    texts = edit_texts(storyboard, data) if storyboard and _is_scene(data) else None
    return {
        **(_scene_hashes(job, data, texts) if texts is not None else {"plan": None, "voice": None}),
        "analysis": _json_hash({"text": original, "fixes": data["fixes"]}),
        "storyboard": _json_hash({"units": analysis["units"], "model": data["model"],
                                  **_set(data, "breaks", "note")}) if analysis else None,
        "slides": _json_hash({
            "slides": storyboard["slides"], "title": data["title"], "signature": sig,
            **_set(data, "slide_text", "own_slides"),
            "image": _file_sha(sig_img) if sig_img else None,
            "design": [_file_sha(p) for p in _design_files(data)],
            **(_set(data, "template") if _is_card(data) or _is_reel(data) or _arranged(data) else {}),
            **_set(data, "look", "reel"),
            **({"film": _scene_film(job, data, texts)} if _is_scene(data) else {}),
        }) if storyboard and (not _is_scene(data) or (job / "plan.json").exists()) else None,
        "caption": _json_hash({"number": data["number"], "title": data["title"],
                               "quote": analysis["quote"], "signature": sig,
                               **_set(data, "caption"),
                               **({"line": [data["model"], analysis.get("text", "")]} if _asks_line(data)
                                  else {})}) if analysis else None,
        "songs": _json_hash({"moods": analysis["moods"], "songs": _file_sha(SONGS)}) if analysis else None,
    }


def _clip_hashes(job, data, config):
    listened = (job / "heard.json").exists()
    heard = clip_heard(job) if listened and (job / "look.json").exists() else None
    analysis = _read_json(job, "analysis.json") if (job / "analysis.json").exists() else None
    view = clip_view(job, data)
    return {
        "listen": _json_hash({"source": data["source"], "ears": 2}),  # a new number listens again to videos heard before
        "look": _json_hash({"source": data["source"]}) if listened else None,
        "frame": _json_hash({"source": data["source"]}) if listened else None,
        "finds": _json_hash({"words": heard["words"], **_set(data, "marks", "minute")}) if heard else None,
        "analysis": _json_hash({"text": clip.transcript(heard, data["clip"])}) if heard else None,
        "caption": _json_hash({"title": data["title"], "signature": config.get("signature", ""), **_set(data, "caption"),
                               "line": [data["model"], analysis["text"]] if _asks_line(data) else None}) if analysis else None,
        "songs": _json_hash({"moods": analysis["moods"], "songs": _file_sha(SONGS)}) if analysis else None,
        "edit": _json_hash(data["edit"]) if heard and data.get("edit") else None,
        "slides": _json_hash({"source": data["source"], "film": clip_film(heard, data),
                              "design": [_file_sha(p) for p in CLIP_FILES + (editor.DESIGN if "edit" in heard else [])],
                              **({"drawn": recording.DRAWN} if data.get("long") or view["fill"] else {}),
                              **({"camera": view["camera"]} if view["fill"] else {})}) if heard else None,
    }


def clip_film(heard, data):
    """clip.plan, or for a recording that only gives clips all of it, uncut: planning two hours takes too long."""
    if not _only_clips(data):
        return editor.film(heard, data["clip"], heard["edit"]) if "edit" in heard else clip.plan(heard, data["clip"])
    return {"style": data["clip"].get("style") or heard["style"], "zoom": False, "cuts": [], "captions": [], "shows": [],
            "parts": [(0, round(heard["seconds"] * clip.FPS))], "part": [0, heard["seconds"]],
            "place": data["clip"].get("place", "low"), "seconds": heard["seconds"]}


def clip_view(job, data):
    """How a wide video fills the screen: {"fill", "suggested", "camera", "inset"}. fill is False for every other video."""
    path = Path(job) / "frame.json"
    seen = _read_json(job, "frame.json") if data.get("wide") and path.exists() else None
    if not seen or not any(x is not None for _, x, _ in seen["looks"]):
        return {"fill": False, "suggested": False, "camera": [], "inset": None}
    start, end = data["clip"].get("part") or (0, seen["looks"][-1][0] + frame.EVERY)
    moves = frame.within(frame.camera(seen), start, end)
    suggested = frame.suggested(seen)
    return {"fill": data.get("fill", suggested), "suggested": suggested, "camera": [list(m) for m in moves],
            "inset": frame.inset(seen["size"])}


def clip_heard(job):
    """What the studio heard and saw in the video, with the style it suggests, and the edit by Claude or Codex if any."""
    edit = {"edit": _read_json(job, "edit.json")} if (Path(job) / "edit.json").exists() else {}
    return {**_read_json(job, "heard.json"), **_read_json(job, "look.json"), **edit}


def clip_length(heard, choices):
    """A function (start, end) -> seconds: about how long a clip from there is after its cuts.

    A clip's own cuts are only planned once it is opened, and planning every candidate in a long talk is slow."""
    off = choices.get("keep", [])
    cuts = [c for c in clip.find_cuts(heard, heard["seconds"], choices.get("style") or heard["style"]) if c["id"] not in off]
    kept = clip.kept_parts(cuts, heard["seconds"])

    def lasts(start, end):
        start, end = clip._part(heard, {"part": [start, end]})
        return round(sum(max(0, min(b / clip.FPS, end) - max(a / clip.FPS, start)) for a, b in kept), 1)
    return lasts


def _scene_hashes(job, data, texts):
    wanted = data.get("scene", {})
    return {"plan": _json_hash({"texts": texts, "model": data["model"], "feel": wanted.get("feel", ""),
                                "again": wanted.get("again", 0)}),
            "voice": _json_hash({"texts": texts, **({"speaker": data["speaker"]} if data.get("speaker") else
                                                    {"recording": _file_sha(Path(job) / RECORDING)})})}


def scene_lines(job, data, texts):
    """The plan with the author's own choices on top, one entry for each line."""
    lines = scene.fit_lines(_read_json(job, "plan.json")["lines"], texts)
    chosen = data.get("scene", {}).get("lines", {})
    return [{**line, **chosen.get(str(i), {})} for i, line in enumerate(lines)]


def _scene_voice(job, texts):
    """The word times of the author's recording, or None when there is none or it was read from other text."""
    job = Path(job)
    if not (job / RECORDING).is_file() or not (job / "voice.json").is_file():
        return None
    timed = _read_json(job, "voice.json")
    return timed if [len(s) for s in timed["starts"]] == [len(t.split()) for t in texts] else None


def _scene_pace(job, data):
    return data.get("scene", {}).get("pace") or _read_json(job, "plan.json")["pace"]


def _scene_film(job, data, texts, signature="", uri=""):
    return scene.film(scene_lines(job, data, texts), _scene_pace(job, data), _scene_voice(job, texts), signature, uri)


def _current(job, data, stage, digest):
    record = data["done"].get(stage)
    if stage == "slides" and _is_reel(data) and not (Path(job) / "slides" / "reel.mp4").exists():
        return False
    return (digest is not None and record is not None and record.get("in") == digest
            and (Path(job) / OUTPUTS[stage]).exists())


def _retry(job, data, stage):
    """True when the model failed last time and asking again cannot undo the author's own edits."""
    if not data["done"][stage].get("retry"):
        return False
    if stage == "storyboard" and (data.get("slide_text") or data.get("own_slides") or set(data.get("look") or {}) - {"0"}):
        return False  # new breaks would no longer line up with the slides the author retyped or arranged
    if stage == "look" and (data.get("make") or data.get("clip", {}) != data.get("usual", {})):
        return False  # the author has started editing in the suggested style
    if stage == "finds" and (data.get("picks") or data.get("clips")):
        return False  # the author has been through these
    if stage == "voice" and (data.get("make") or (Path(job) / "slides" / "reel.mp4").exists()):
        return False  # a finished video keeps the voice it was made with
    if stage == "plan" and (data.get("make") or data.get("scene", {}).get("lines")):
        return False  # the author has seen this plan and worked on it
    return _file_sha(Path(job) / OUTPUTS[stage]) == data["written"].get(OUTPUTS[stage])


def _stale(job, data, config):
    hashes = _hashes(job, data, config)
    return [s for s in _stages(data) if not _current(job, data, s, hashes[s])]


def is_planned(job, config):
    """True for a generated or edited reel with nothing left to do but make the video."""
    data = read_job(job)
    return has_plan(data) and _stale(Path(job), data, config) == ["slides"]


def _backup(path):
    n = 1
    while True:
        tag = ".edited" + (str(n) if n > 1 else "")
        copy = path.with_name(path.stem + tag + path.suffix)
        if not copy.exists():
            shutil.copyfile(path, copy)
            return copy
        n += 1


def _put(job, data, name, text):
    """Write a stage output. A file the author changed since we wrote it is copied aside first."""
    path = Path(job) / name
    if path.exists() and _file_sha(path) != data["written"].get(name):
        _backup(path)
    _write(path, text)
    out = _sha(text.encode("utf-8"))
    data["written"][name] = out
    return out


def _done(job, data, ran, stage, digest, out=None, retry=False):
    """retry: the model failed, so the fallback counts as done but the next run asks the model again."""
    ran.append(stage)
    record = {"in": digest}
    if out:
        record["out"] = out
    if retry:
        record["retry"] = True
    # Finding clips leaves the video itself as it was.
    if stage != "finds" and (not retry or data["done"].get(stage) != record):  # failing again the same way changed nothing
        data["approved"] = False
    data["done"][stage] = record
    _save(job, data)


def run_job(job, config, on_stage=None):
    """Run every stale stage. on_stage(name) is called before each stage that runs, and on_stage(name, share) during
    the slow ones, with how much of it is done.

    A generated or edited reel stops at its plan; the video is drawn once make_video() asked for it."""
    job = Path(job)
    sig = config.get("signature", "")
    sig_img = _signature_image(config)
    for name in ("analysis.json", "storyboard.json", "plan.json", "voice.json", "heard.json", "look.json", "frame.json", "finds.json", "edit.json"):
        if (job / name).exists():
            _read_json(job, name)  # hand edits are checked before anything is written
    data = read_job(job)
    ran = []

    for stage in _stages(data):
        if stage == "slides" and has_plan(data) and not data.get("make"):
            continue
        digest = _hashes(job, data, config)[stage]
        if _current(job, data, stage, digest) and not _retry(job, data, stage):
            continue
        if on_stage:
            on_stage(stage)

        def tell(share, stage=stage):  # how much of a slow stage is done, from 0 to 1
            if on_stage:
                on_stage(stage, share)

        if stage == "listen":
            if not (job / SOURCE).exists():
                recording.fetch(data["file"], job / SOURCE, lambda share: tell(share * 0.1))
            if (job / BASE).exists():
                info = clip.probe(job / SOURCE)
            elif data.get("long"):
                info = recording.make_light(job / SOURCE, job / BASE, lambda share: tell(0.1 + share * 0.3))
            else:
                info = clip.make_base(job / SOURCE, job / BASE)
            heard = {**recording.hear(job / BASE, info, lambda share: tell(0.4 + share * 0.6)),
                     "seconds": info["seconds"], "sound": info["sound"]}
            _done(job, data, ran, stage, digest, _put(job, data, "heard.json", _dump(heard)))
        elif stage == "look":
            heard = _read_json(job, "heard.json")
            kind = data["model"] and llm.video_kind(clip.contact_sheet(job / SOURCE, heard["seconds"]), data["model"])
            style, why = clip.suggest(kind, heard["words"], heard["seconds"])
            out = _put(job, data, "look.json", _dump({"kind": kind or "", "style": style, "why": why}))
            _done(job, data, ran, stage, digest, out, retry=bool(data["model"]) and not kind)
        elif stage == "frame":
            heard, size = _read_json(job, "heard.json"), recording.shape(job / SOURCE)
            seen = frame.track(job / BASE, heard["seconds"], size, tell)
            _done(job, data, ran, stage, digest, _put(job, data, "frame.json", json.dumps(seen) + "\n"))
        elif stage == "finds":
            heard = clip_heard(job)
            found, failed = moments.find(heard["words"], heard["seconds"], data["model"], data.get("marks", ()), tell,
                                         clip_length(heard, data["clip"]) if data.get("minute") else None)
            _done(job, data, ran, stage, digest, _put(job, data, "finds.json", _dump({"clips": found})), retry=failed)
        elif stage == "analysis" and _is_clip(data):
            text = clip.transcript(clip_heard(job), data["clip"])  # as spoken: no spelling is changed in it
            out = _put(job, data, "analysis.json", _dump({
                "text": text, "fixed": [], "unsure": [], "verse": False, "units": poem.split_units(text),
                "moods": extras.moods(text), "quote": ""}))
            _done(job, data, ran, stage, digest, out)
        elif stage == "analysis":
            original = (job / "original.txt").read_text(encoding="utf-8-sig")
            text, fixed, unsure = poem.fix_spelling(original, data["fixes"])
            units = poem.split_units(text)
            verse = poem.is_verse(text)
            analysis = {"text": text, "fixed": fixed, "unsure": unsure, "verse": verse, "units": units,
                        "moods": extras.moods(text), "quote": extras.pull_quote(units, verse)}
            out = _put(job, data, "analysis.json", _dump(analysis))
            _done(job, data, ran, stage, digest, out)
        elif stage == "storyboard":
            analysis = _read_json(job, "analysis.json")
            units, model, note = analysis["units"], data["model"], data.get("note") or ""
            splitter, starts = "rules", None
            if _is_card(data):
                starts = [0]
            elif data.get("breaks") is not None:
                splitter, starts = "author", data["breaks"]
            elif _is_reel(data):
                starts = list(range(len(units)))  # one line or sentence on screen at a time
            elif model:
                starts = (llm.break_by_model(units, model, note=note) if note
                          else llm.break_by_model(units, model))
                if starts is not None:
                    splitter = model
            failed = starts is None and bool(model)
            if starts is None:
                starts = poem.break_by_rules(units)
            slides = _group(units, starts, analysis["verse"])
            out = _put(job, data, "storyboard.json", _dump({"splitter": splitter, "slides": slides}))
            _done(job, data, ran, stage, digest, out, retry=failed)
        elif stage == "plan":
            texts = edit_texts(_read_json(job, "storyboard.json"), data)
            plan, failed = _plan(job, data, texts)
            out = _put(job, data, "plan.json", _dump(plan))
            _done(job, data, ran, stage, digest, out, retry=failed)
        elif stage == "voice":
            texts, timed = edit_texts(_read_json(job, "storyboard.json"), data), {"starts": []}
            if data.get("speaker"):
                _speak(job, texts, data["speaker"])
            if (job / RECORDING).is_file():
                timed = voice.match(texts, voice.listen(job / RECORDING), voice.seconds(job / RECORDING))
            out = _put(job, data, "voice.json", _dump(timed))
            failed = timed["matched"] is None if "matched" in timed else bool(data.get("speaker"))
            _done(job, data, ran, stage, digest, out, retry=failed)
        elif stage == "edit":
            heard = clip_heard(job)
            before = heard.pop("edit", None)
            try:
                made = editor.work(job, heard, data["clip"], clip_view(job, data), bool(data.get("long")), data["edit"],
                                   config, before, tell)
            except Exception:
                _forget_ask(job, data)  # so the video can still be made, or asked for again
                raise
            _done(job, data, ran, stage, digest, _put(job, data, "edit.json", _dump(made)))
        elif stage == "slides" and _is_clip(data):
            heard = clip_heard(job)
            view = clip_view(job, data)
            if "edit" in heard:
                editor.render(job, clip_film(heard, data), view, bool(data.get("long")), job / "slides", tell)
            elif data.get("long") or view["fill"]:
                recording.render(job / SOURCE, clip_film(heard, data), clip.probe(job / SOURCE), job / "slides",
                                 view["camera"] if view["fill"] else None)
            else:
                clip.render(job / BASE, clip_film(heard, data), heard["sound"], job / "slides")
            data.pop("make")
            _done(job, data, ran, stage, digest)
        elif stage == "slides":
            storyboard = _read_json(job, "storyboard.json")
            slides = final_slides(storyboard, data)
            if _is_scene(data):
                film = _scene_film(job, data, edit_texts(storyboard, data), sig, _uri(sig_img))
                sound = job / RECORDING if _scene_voice(job, edit_texts(storyboard, data)) else None
                scene.render(film, job / "slides", sound)
                data.pop("make")
            elif _arranged(data):
                look.render_look(_pages(data, slides, config), job / "slides", data.get("look"),
                                 data.get("template", "ivory"), single=_is_card(data))
            elif _is_card(data):
                units = [u for slide in slides for u in slide]
                card.render_card(units, job / "slides", data["template"], sig, sig_img)
            elif _is_reel(data):
                options = {k: v for k, v in data.get("reel", {}).items() if k != "emphasis"}  # it is in the pages
                reel.render_reel(_pages(data, slides, config), job / "slides", data["template"],
                                 (data.get("look") or {}).get("0"), **options)
            else:
                render.render_slides(data["title"], slides, job / "slides",
                                     signature=sig, signature_image=sig_img)
            _done(job, data, ran, stage, digest)
        elif stage == "caption":
            analysis = _read_json(job, "analysis.json")
            line, asked = None, _asks_line(data)
            if data.get("caption"):
                text = data["caption"].rstrip() + "\n"  # the author's own caption, used as written
            else:
                if asked:
                    line = llm.caption_line(analysis.get("text", ""), data["model"])
                if _is_card(data) or _is_reel(data):
                    text = extras.card_caption(line or data["title"], sig)
                else:
                    text = extras.caption(data["number"], data["title"], line or analysis["quote"], sig)
            data["caption_by"] = "author" if data.get("caption") else "model" if line else "template"
            out = _put(job, data, "caption.txt", text)
            _done(job, data, ran, stage, digest, out, retry=asked and not line)
        elif stage == "songs":
            analysis = _read_json(job, "analysis.json")
            text = "".join(line + "\n" for line in extras.songs_for(analysis["moods"]))
            out = _put(job, data, "songs.txt", text)
            _done(job, data, ran, stage, digest, out)

    if _is_clip(data):
        analysis = _read_json(job, "analysis.json") if (job / "analysis.json").exists() else {"fixed": [], "unsure": []}
        return {"ran": ran, "analysis": analysis, "splitter": "rules"}
    storyboard = _read_json(job, "storyboard.json")
    return {"ran": ran, "analysis": _read_json(job, "analysis.json"),
            "splitter": storyboard.get("splitter", "rules")}


def _plan(job, data, texts):
    """(plan.json, True when the model was asked and failed). New wording keeps the plan of the lines that stayed."""
    wanted = {"feel": data.get("scene", {}).get("feel", ""), "again": data.get("scene", {}).get("again", 0)}
    if (Path(job) / "plan.json").exists():
        old = _read_json(job, "plan.json")
        lines = scene.fit_lines(old["lines"], texts)
        same = {line["text"] for line in old["lines"]} & set(texts)
        if same and lines != old["lines"] and all(old.get(k) == v for k, v in wanted.items()):
            return {**old, "lines": lines}, False
    plan = data["model"] and llm.scene_plan(texts, wanted["feel"], data["model"], seed=wanted["again"])
    by = data["model"] if plan else "rules"
    plan = plan or scene.plan_by_rules(texts, wanted["feel"])
    return ({"by": by, **wanted, "scene": plan["scene"], "pace": plan["pace"], "lines": scene.make_lines(texts, plan)},
            bool(data["model"]) and by == "rules")


def _speak(job, texts, who):
    """The computer voice's reading, or no recording when it could not be made: the reel still works silent."""
    path = Path(job) / RECORDING
    path.unlink(missing_ok=True)
    try:
        speak.read(texts, who, path)
        if voice.seconds(path) + 0.8 > scene.MAX_SECONDS:
            path.unlink()
            print(f"the reading is longer than {scene.MAX_SECONDS} seconds, so the reel has no voice")
    except Exception as e:  # not installed, no internet for the first download, out of memory
        print(f"the computer voice could not read this: {e}")
        path.unlink(missing_ok=True)


def make_video(job):
    """The author is happy with the plan: the next run draws the video."""
    data = read_job(job)
    if not has_plan(data):
        raise ValueError("only a generated or edited reel is made from a plan")
    if _is_clip(data) and data.get("long"):
        start, end = data["clip"].get("part") or (0, data["long"])
        if end - start > recording.WHOLE:
            raise ValueError(TOO_LONG)
    data["make"] = True
    _save(job, data)


def ask_editor(job, who, text="", model=""):
    """Have Claude or Codex edit the video, or change the edit it made. The next run does it and makes the video.

    The words of the video and some still pictures go to that service, so this is only ever called for the author."""
    data = read_job(job)
    if not _is_clip(data) or _only_clips(data):
        raise ValueError("choose a clip of this recording first" if _is_clip(data) else "only a recorded video is edited this way")
    if who not in helper.NAMES:
        raise ValueError(f"the editor must be one of: {', '.join(helper.NAMES)}")
    text = " ".join(text.split())
    if len(text) > editor.MAX_BRIEF:
        raise ValueError(f"that is longer than {editor.MAX_BRIEF} characters")
    asks = data.get("edit", {}).get("asks", [])
    if asks and not text:
        raise ValueError("say what should change")
    editor.check_length(clip_heard(job), data["clip"])
    data["edit"] = {"who": who, **({"model": model} if model else {}), "asks": [*asks, text]}
    data["make"] = True
    data["approved"] = False
    _save(job, data)


def _forget_ask(job, data):
    asks = data["edit"]["asks"][:-1]
    data["edit"]["asks"] = asks
    if not asks:
        data.pop("edit")
    else:  # the edit from before still stands
        made = _read_json(job, "edit.json")
        data["edit"]["who"] = made.get("by", data["edit"]["who"])
        data["edit"].pop("model", None)
        if made.get("model"):
            data["edit"]["model"] = made["model"]
        data["done"]["edit"]["in"] = _json_hash(data["edit"])
    data.pop("make", None)
    _save(job, data)


def drop_edit(job):
    """Go back to the studio's own cuts and captions."""
    data = read_job(job)
    if not data.pop("edit", None):
        raise ValueError("there is no edit to take away")
    data["approved"] = False
    data["done"].pop("edit", None)
    data["written"].pop("edit.json", None)
    data.pop("make", None)
    _save(job, data)
    (Path(job) / "edit.json").unlink(missing_ok=True)


def set_recording(job, recording, speaker=None):
    """The author's reading of the text, or None to take it away. It stays in the job folder.

    With a speaker instead, the next run has that computer voice read it, again whenever the text changes."""
    job = Path(job)
    data = read_job(job)
    if not _is_scene(data):
        raise ValueError("only a generated reel can be read aloud")
    if speaker is not None and speaker not in speak.VOICES:
        raise ValueError("unknown voice")
    if recording is None:
        (job / RECORDING).unlink(missing_ok=True)
    else:
        voice.save(recording, job / RECORDING)
    data.pop("speaker", None)
    if speaker:
        data["speaker"] = speaker
        data["done"].pop("voice", None)  # picking it again makes a new reading
    data["approved"] = False
    data.pop("make", None)
    _save(job, data)


MAX_TITLE, MAX_CAPTION, MAX_NOTE, MAX_SLIDE, MAX_FEEL = 80, 2200, 500, 1200, 300
MAX_SLIDES = 19  # Instagram takes 20 images, and the cover is one


def text_units(text, verse=True):
    """Slide text typed by the author: each line is its own line on the slide, a blank line a gap.

    The lines keep the poem's own style (verse or prose), so a retyped slide looks like the rest.
    They are marked typed, so only the author's blank lines add space between them."""
    units, gap = [], False
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            gap = bool(units)
            continue
        units.append({"text": line.rstrip(), "gap": gap, "verse": verse, "typed": True})
        gap = False
    return units


def units_text(units):
    """The reverse of text_units, for showing a slide in an edit box."""
    out = []
    for i, u in enumerate(units):
        if u["gap"] and i:
            out.append("")
        out.append(u["text"])
    return "\n".join(out)


ENDS_SENTENCE = re.compile(r"""[.!?…][”’"'»]?$""")  # the same test as in ivory.html


def _spaces(units, on_reel):
    """Which lines have space above them once drawn. ivory.html also adds it after each sentence of prose."""
    return [i > 0 and bool(u["gap"] or (not on_reel and not u["verse"] and not u.get("typed")
                                    and ENDS_SENTENCE.search(units[i - 1]["text"].rstrip())))
            for i, u in enumerate(units)]


def edit_text(units, on_reel=False):
    """A slide as the author edits it: one line each, and a blank line wherever the slide shows space."""
    return "\n".join("\n" * space + u["text"] for u, space in zip(units, _spaces(units, on_reel)))


def _own_units(text, units, on_reel):
    """The lines of a slide the author wrote. Lines still as the studio had them keep the studio's own layout."""
    typed = text_units(text, verse=bool(units and units[0]["verse"]))
    want = [(u["text"], u["gap"]) for u in typed]
    for start in range(len(units) - len(typed) + 1):
        run = units[start:start + len(typed)]
        if [(u["text"].rstrip(), s) for u, s in zip(run, _spaces(run, on_reel))] == want:
            return run
    return typed


def final_slides(storyboard, data):
    """The slides as rendered: the author's own list, or the storyboard with any slide retyped by hand."""
    if data.get("own_slides"):
        units = [u for slide in storyboard["slides"] for u in slide]
        return [_own_units(text, units, _is_reel(data)) for text in data["own_slides"]]
    edits = data.get("slide_text") or {}
    return [text_units(edits[str(i)], verse=bool(slide and slide[0]["verse"])) if str(i) in edits else slide
            for i, slide in enumerate(storyboard["slides"])]


def edit_texts(storyboard, data):
    return [edit_text(units, _is_reel(data)) for units in final_slides(storyboard, data)]


def _clean_slides(slides, data):
    """The author's whole list of slides, checked."""
    single, on_reel = _is_card(data), _is_reel(data)
    if not slides or not all(isinstance(t, str) for t in slides):
        raise ValueError("slides must be a list of texts")
    if single and len(slides) != 1:
        raise ValueError("a card has one text")
    if not single and not on_reel and len(slides) > MAX_SLIDES:
        raise ValueError(f"Instagram takes {MAX_SLIDES + 1} slides with the cover: join some")
    out = []
    for i, text in enumerate(slides):
        what = "the card" if single else f"screen {i + 1}" if on_reel else f"slide {i + 2}"
        text = "\n".join(line.rstrip() for line in _normalise(text).split("\n")).strip("\n")
        if not text.strip():
            raise ValueError(f"{what} is empty: type something" + ("" if single else " or remove it"))
        limit = MAX_CARD if single else MAX_SLIDE
        if len(text) > limit:
            raise ValueError(f"{what} is longer than {limit} characters")
        out.append(text)
    return out


def _reel_options(options, count):
    """Reel settings from the phone, checked."""
    def screen(n):
        return type(n) is int and 0 <= n < count

    unknown = set(options) - {"pace", "pauses", "emphasis", "cover"}
    if unknown:
        raise ValueError(f"unknown reel setting: {', '.join(sorted(map(str, unknown)))}")
    if "pace" in options and options["pace"] not in list(reel.PACES):
        raise ValueError(f"pace must be one of: {', '.join(reel.PACES)}")
    pauses = options.get("pauses", [])
    if not isinstance(pauses, list) or not all(map(screen, pauses)):
        raise ValueError(f"each pause must be a screen number from 0 to {count - 1}")
    if options.get("emphasis") is not None and not screen(options["emphasis"]):
        raise ValueError(f"emphasis must be a screen number from 0 to {count - 1}, or empty")
    if "cover" in options and not screen(options["cover"]):
        raise ValueError(f"cover must be a screen number from 0 to {count - 1}")
    return {**options, **({"pauses": sorted(set(pauses))} if "pauses" in options else {})}


def _scene_options(now, options, texts):
    unknown = set(options) - {"feel", "again", "pace", "lines"}
    if unknown:
        raise ValueError(f"unknown scene setting: {', '.join(sorted(map(str, unknown)))}")
    out = dict(now)
    if "feel" in options:
        if not isinstance(options["feel"], str):
            raise ValueError("the prompt must be text")
        out["feel"] = _clean_feel(options["feel"])
    if options.get("again") is True:
        out["again"] = now.get("again", 0) + 1
    if "pace" in options:
        if options["pace"] is not None and options["pace"] not in list(scene.PACES):
            raise ValueError(f"pace must be one of: {', '.join(scene.PACES)}, or empty for the planned one")
        out["pace"] = options["pace"]
    if "lines" in options:
        if not isinstance(options["lines"], dict):
            raise ValueError("lines must map line numbers to choices")
        lines = {**now.get("lines", {}), **scene.clean_choices(options["lines"], texts)}
        out["lines"] = {k: v for k, v in lines.items() if v}
    return out


def _uri(image):
    return "data:image/png;base64," + base64.b64encode(image.read_bytes()).decode() if image else ""


def _pages(data, slides, config):
    """What the page templates draw, one entry per image or per screen of a reel."""
    uri = _uri(_signature_image(config))
    signature = config.get("signature", "")
    if _is_reel(data):
        return reel.pages(data["title"], slides, signature, uri, data.get("reel", {}).get("emphasis"))
    return look.pages(data["title"], slides, signature, uri, single=_is_card(data))


def preview(job, config, **changes):
    """What the editor draws while the author is still editing: the same pages the renderer would get. Saves nothing."""
    job = Path(job)
    data = read_job(job)
    if changes:
        _apply(job, data, **changes)
    if _is_clip(data):
        film = clip_film(clip_heard(job), data)
        film.pop("shots", None)  # the graphics are a model's code: only the closed browser in ink/paint.py runs them
        return {"film": film, "view": clip_view(job, data)}
    storyboard = _read_json(job, "storyboard.json")
    if "breaks" in changes:
        analysis = _read_json(job, "analysis.json")
        storyboard = {"slides": _group(analysis["units"], data["breaks"], analysis["verse"])}
    if _is_scene(data):
        texts = edit_texts(storyboard, data)
        return {"film": _scene_film(job, data, texts, config.get("signature", ""), _uri(_signature_image(config))),
                "voice": bool(_scene_voice(job, texts)), "slide_texts": texts}
    slides = final_slides(storyboard, data)
    return {"pages": _pages(data, slides, config), "single": _is_card(data),
            "slide_texts": edit_texts(storyboard, data),
            "template": data.get("template", "ivory"), "look": data.get("look") or {},
            "styles": reel.STYLES if _is_reel(data) else look.STYLES}


def request_changes(job, **changes):
    """Record the author's changes and return the request as logged in job.json."""
    job = Path(job)
    data = read_job(job)
    request = _apply(job, data, **changes)
    if not request:
        raise ValueError("there is nothing to change")
    data.setdefault("requests", []).append(request)
    data["approved"] = False
    data.pop("make", None)
    _save(job, data)
    return request


def _apply(job, data, title=None, breaks=None, caption=None, note=None, reset_breaks=False,
           slide_text=None, slides=None, template=None, look_changes=None, reel_options=None, scene_options=None,
           clip_options=None):
    """Check the author's changes and put them in data. Returns what changed.

    The author may retype a slide (slide_text: {slide index: text}, "" to go back to the poem's text);
    that text is used exactly as typed and only redraws the slides. Everything the studio does on its
    own still keeps the poem's words.

    slides is the author's whole list of slide texts, cover left out, so slides can be added, removed, split and joined.
    What is arranged or timed stays with the slide number, so send those too when slides move.

    look_changes is {image index: look}, with 0 the cover (or the card); {} puts a slide back to the standard look.
    A reel has one look, 0, for all its screens.

    reel_options may set a reel's pace, and by screen number (from 0) its pauses, emphasis and cover.

    scene_options is for a generated reel: its prompt (feel), again to plan it anew, its pace, and lines, the author's
    own choices by line number. A line the author chose is kept when the rest is planned again.

    clip_options is for an edited video: its style, keep (ids of suggested cuts to leave in), captions on or off,
    part ([start, end] in seconds of the recording, null for all of it), place of the captions (low or high),
    words, the author's corrections by word number, and shows, the whole list of cards and pictures over the video. fill makes a wide video fill the
    screen and follow the speaker. Apart from these it only has a title and a caption."""
    if clip_options and not _is_clip(data):
        raise ValueError("only an edited video has these settings")
    if _is_clip(data) and (reset_breaks or any(v is not None for v in (breaks, note, slide_text, slides, template,
                                                                    look_changes, reel_options, scene_options))):
        raise ValueError("an edited video has a style, cuts and captions to change, and no slides")
    single = _is_card(data)
    if single and (breaks is not None or reset_breaks or note is not None):
        raise ValueError("a card has no slide breaks to change")
    a_reel = _is_reel(data)
    if a_reel and note is not None:
        raise ValueError("a reel shows one line at a time, so there is no note to give")
    if _is_scene(data) and (template is not None or look_changes or reel_options):
        raise ValueError("a generated reel is changed through its scenes")
    if scene_options and not _is_scene(data):
        raise ValueError("only a generated reel has scenes")
    if reel_options and not a_reel:
        raise ValueError("only a reel has a pace, pauses, emphasis and a cover")
    request = {}
    if clip_options:
        if "fill" in clip_options:
            if not isinstance(clip_options["fill"], bool) or not data.get("wide"):
                raise ValueError("only a wide video can fill the screen, or not")
            data["fill"] = clip_options["fill"]
        rest = {k: v for k, v in clip_options.items() if k != "fill"}
        data["clip"] = clip.clean_choices(data["clip"], rest, clip_heard(job)) if rest else data["clip"]
        if any(not (Path(job) / "pictures" / s["picture"]).is_file() for s in data["clip"].get("shows", [])
               if s["kind"] != "card"):
            raise ValueError("that picture is not on the laptop any more: add it again")
        request["clip"] = dict(clip_options)
    if template is not None:
        if template not in PAPERS:
            raise ValueError(f"template must be one of: {', '.join(PAPERS)}")
        data["template"] = request["template"] = template
    if title is not None:
        title = " ".join(title.split())
        if not title or len(title) > MAX_TITLE:
            raise ValueError(f"the title must be 1 to {MAX_TITLE} characters")
        data["title"] = request["title"] = title
    if reset_breaks:
        data.pop("breaks", None)
        request["breaks"] = "automatic"
    elif breaks is not None:
        units = len(_read_json(job, "analysis.json")["units"])
        if not all(type(b) is int and 0 <= b < units for b in breaks):
            raise ValueError(f"each break must be a line number from 0 to {units - 1}")
        data["breaks"] = request["breaks"] = sorted({0, *breaks})
    if caption is not None:
        caption = caption.replace("\r\n", "\n").strip()
        if len(caption) > MAX_CAPTION:
            raise ValueError(f"the caption is longer than Instagram's {MAX_CAPTION} characters")
        data["caption"] = request["caption"] = caption  # empty means: write it for me again
        if not caption:
            data["done"].pop("caption", None)  # also when the last one was the model's, which looks unchanged
    if note is not None:
        note = note.strip()
        if len(note) > MAX_NOTE:
            raise ValueError(f"the note is longer than {MAX_NOTE} characters")
        data["note"] = request["note"] = note
        if note and data.get("breaks") is not None and breaks is None:
            data.pop("breaks")  # a note asks the model to choose again
    moved = "breaks" in request or bool(request.get("note"))
    if moved and data.get("slide_text"):
        data.pop("slide_text")  # slides were regrouped, so the hand-typed ones no longer line up
        request["slide_text"] = "cleared because the breaks moved"
    if moved and data.pop("own_slides", None):
        request["slides"] = "cleared because the breaks moved"
    if slides is not None:
        if moved or slide_text:
            raise ValueError("change the slides and move the breaks in two separate requests")
        slides = _clean_slides(slides, data)
        storyboard = _read_json(job, "storyboard.json")
        before = edit_texts(storyboard, data)
        data.pop("slide_text", None)
        data.pop("own_slides", None)
        if slides != edit_texts(storyboard, data):  # the same as the studio's own needs nothing stored
            data["own_slides"] = slides
        request["slides"] = slides
        if data.get("scene", {}).get("lines"):  # the choices move along with their lines
            chosen = [{"text": t, "choice": data["scene"]["lines"].get(str(i))} for i, t in enumerate(before)]
            moved_lines = scene.fit_lines(chosen, slides) if any(c["choice"] for c in chosen) else []
            data["scene"]["lines"] = {str(i): m["choice"] for i, m in enumerate(moved_lines) if m.get("choice")}
        if data.get("look") and not single and not a_reel:
            data["look"] = {k: v for k, v in data["look"].items() if int(k) <= len(slides)}
        if data.get("reel"):
            data["reel"] = {k: [n for n in v if n < len(slides)] if k == "pauses" else v for k, v in data["reel"].items()
                            if k not in ("emphasis", "cover") or v is None or v < len(slides)}
    count = 0
    if reel_options or slide_text or look_changes or scene_options:
        count = len(data.get("own_slides") or _read_json(job, "storyboard.json")["slides"])
    if moved and data.get("reel"):
        data["reel"] = _set(data["reel"], "pace")  # the rest names screens by number, and those just moved
        request["reel"] = "pauses, emphasis and cover cleared because the breaks moved"
    if moved and set(data.get("look") or {}) - {"0"}:
        data["look"] = {k: v for k, v in data["look"].items() if k == "0"}  # the cover does not move
        request["look"] = "cleared after the cover because the breaks moved"
    if moved and data.get("scene", {}).pop("lines", None):
        request["scene"] = "choices cleared because the breaks moved"
    if scene_options:
        if moved:
            raise ValueError("move the breaks and change the scenes in two separate requests")
        texts = data.get("own_slides") or edit_texts(_read_json(job, "storyboard.json"), data)
        data["scene"] = _scene_options(data.get("scene", {}), scene_options, texts)
        request["scene"] = dict(scene_options)
    if reel_options:
        if moved:
            raise ValueError("move the breaks and change the reel in two separate requests")
        data["reel"] = {**data.get("reel", {}), **_reel_options(reel_options, count)}
        request["reel"] = dict(reel_options)
    if slide_text:
        if moved:
            raise ValueError("move the breaks and retype slides in two separate requests")
        if data.get("own_slides"):
            raise ValueError("this post has its own list of slides: send slides, not slide_text")
        edits = dict(data.get("slide_text") or {})
        for key, text in slide_text.items():
            if not (str(key).isdigit() and int(key) < count) or not isinstance(text, str):
                raise ValueError(f"there is no slide {key}")
            text = text.replace("\r\n", "\n").strip("\n")
            limit = MAX_CARD if single else MAX_SLIDE
            if len(text) > limit:
                what = "the card" if single else f"screen {int(key) + 1}" if a_reel else f"slide {int(key) + 2}"
                raise ValueError(f"{what} is longer than {limit} characters")
            if text.strip():
                edits[str(int(key))] = text
            else:
                edits.pop(str(int(key)), None)  # back to the poem's own text
        data["slide_text"] = edits
        request["slide_text"] = {str(int(k)): v for k, v in slide_text.items()}
        if not edits:
            data.pop("slide_text")
    if look_changes:
        if moved and set(map(str, look_changes)) - {"0"}:
            raise ValueError("move the breaks and arrange slides in two separate requests")
        images = 1 if single or a_reel else count + 1
        looks = dict(data.get("look") or {})
        for key, elements in look_changes.items():
            if not (str(key).isdigit() and int(key) < images):
                raise ValueError(f"there is no slide {key}")
            looks[str(int(key))] = look.clean(elements, reel.LOOK_FIELDS if a_reel else look.FIELDS)
        data["look"] = {k: v for k, v in looks.items() if v}
        request["look"] = {str(int(k)): looks[str(int(k))] for k in look_changes}
    if not data.get("look"):
        data.pop("look", None)
    return request


def approve(job, config=None):
    config = load_config() if config is None else config
    job = Path(job)
    data = read_job(job)
    stale = _stale(job, data, config)
    if stale:
        raise ValueError(f"run `ink run {job.name}` first (out of date: {', '.join(stale)})")
    data["approved"] = True
    _save(job, data)


def is_current(job, config=None):
    """True when every stage is up to date."""
    config = load_config() if config is None else config
    return not _stale(Path(job), read_job(job), config)


def status(root, config):
    rows = []
    for job in _job_dirs(root):
        try:
            data = read_job(job)
            stale = _stale(job, data, config)
            if stale:
                state = "planned" if has_plan(data) and stale == ["slides"] else "needs run"
            else:
                state = "approved" if data["approved"] else "ready"
            rows.append({"slug": job.name, "title": data["title"], "number": data["number"], "state": state})
        except (OSError, ValueError):
            rows.append({"slug": job.name, "title": job.name, "number": None, "state": "broken"})
    return sorted(rows, key=lambda r: (r["number"] is None, r["number"] or 0, r["slug"]))
