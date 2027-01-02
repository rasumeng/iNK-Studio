"""Saved projects for the local editor: a sequence of clips, layers, a song and the media, with every revision kept.

A project is <jobs>/.projects/<id>/: revisions/000001.json ... (the highest number is the project), assets.json
and media/ for imported files. It is not a job, so nothing that lists, draws or approves jobs sees it, and nothing
here is exported. Times are whole milliseconds. The author's text is kept exactly as sent. See docs/projects-api.md."""

import json
import math
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from ink import clip, jobs, recording, style, voice

SCHEMA = 1
TIMEBASE = 1000  # stored ticks per second
RATIOS = ("16:9", "9:16", "1:1", "4:5")
MAX_NAME = 80
MAX_TEXT = 20_000
MAX_CLIPS = 500
SHORTEST = 50  # ms a clip must last
LONGEST_STILL = 3_600_000  # ms a picture or title card may last
MAX_LAYERS = 100
MAX_PIECES = 1000  # captions the author or the AI editor set apart from the rest
MAX_CAPTION = 200  # characters
SHORTEST_LAYER = 500  # ms
LONGEST_LAYER_STILL = 60_000  # ms a picture may lie over the sequence
PLACES = {"Full": (0, 0, 1, 1), "Top": (0, 0, 1, 0.5), "Corner": (0.56, 0.08, 0.38, 0.24)}  # x, y, w, h of the canvas
SPLIT = 0.25  # of the canvas height: how far the picture moves down under a "Top" layer, so the speaker stays in view
EASE = 8  # frames a graphic that changes the whole picture takes to come and to go
TRACKS = ("sequence", "layers", "captions", "music")  # in this order, each at most once
SONG_VOLUME, SONG_FADE_MS = 20, 1500
MAX_IMPORT = 10_000_000_000  # an hour of 1080p is a few GB
STRIP = 20  # frames in one strip of a video for the timeline
STEPS = [250 * 2 ** k for k in range(12)]  # ms from one of them to the next, the closest first
_PICTURES = ThreadPoolExecutor(4)  # shared, so that a timeline asking for many strips does not start a program for each frame
NUMBERS = {  # prop: (default, lowest, highest)
    "volume": (100, 0, 100), "brightness": (100, 0, 200), "contrast": (100, 0, 200), "saturation": (100, 0, 200),
    "scale": (100, 100, 220), "size": (8, 2, 18), "y": (50, 10, 90), "fade_ms": (600, 100, 3000),
    "caption_x": (50, 15, 85), "caption_y": (70, 5, 95), "caption_size": (100, 50, 200),  # the middle of a "Free" caption, and its size
}
CHOICES = {"fit": ("contain", "cover", "follow"), "motion": ("None", "Fade", "Rise"),  # follow keeps the speaker in view
           "captions": ("Off", "On"),  # "On" shows the words heard in the recording
           "caption_style": ("Clean", "Punchy", "Highlight", "Word"), "caption_place": ("Low", "High", "Free"),
           "join": ("Cut", "Soft")}  # Soft: the picture before blends into this clip. The first is the default
COLORS = {"color": "#ffffff", "background": "#202844", "caption_color": "#ffffff", "caption_mark": "#ffd84d"}
DEFAULT_PROPS = {**{k: v[0] for k, v in NUMBERS.items()}, **{k: v[0] for k, v in CHOICES.items()}, **COLORS, "text": ""}
CAPTION_PROPS = [k for k in DEFAULT_PROPS if k.startswith("caption")]  # what one caption may have of its own
ID = re.compile(r"[tc]_[A-Za-z0-9_-]{8,40}")
PROJECT_ID = re.compile(r"p_[0-9a-f]{16}")
TYPES = {  # ffprobe's name for the container: (file ending, type with a picture, type with sound only)
    "mov,mp4,m4a,3gp,3g2,mj2": ("mp4", "video/mp4", "audio/mp4"),
    "matroska,webm": ("webm", "video/webm", "audio/webm"),
    "ogg": ("ogg", "video/ogg", "audio/ogg"),
    "wav": ("wav", None, "audio/wav"),
    "mp3": ("mp3", None, "audio/mpeg"),
    "aac": ("aac", None, "audio/aac"),
    "flac": ("flac", None, "audio/flac"),
}
PICTURES = {"jpg": ("jpeg_pipe", "image/jpeg"), "png": ("png_pipe", "image/png"), "webp": ("webp_pipe", "image/webp")}
UNSUPPORTED = "that file is not a video, sound, JPEG, PNG or WebP the studio can read"

lock = threading.Lock()  # one server process writes projects


class Conflict(Exception):
    def __init__(self, message, current=None):
        super().__init__(message)
        self.current = current  # the revision the project is at, for a save made from an older one


class Unsupported(ValueError):
    pass


def capabilities():
    return {"schema": SCHEMA, "timebase": TIMEBASE, "ratios": list(RATIOS), "tracks": list(TRACKS), "max_tracks": len(TRACKS),
            "split": SPLIT, "music": {"volume": {"default": SONG_VOLUME, "min": 0, "max": 100}, "fade_ms": SONG_FADE_MS, "library": True},
            "max_layers": MAX_LAYERS, "captions": {"max": MAX_PIECES, "max_text": MAX_CAPTION, "props": CAPTION_PROPS}, "places": {k: list(v) for k, v in PLACES.items()},
            "max_clips": MAX_CLIPS, "shortest_ms": SHORTEST, "longest_still_ms": LONGEST_STILL,
            "max_name": MAX_NAME, "max_text": MAX_TEXT, "max_import_bytes": MAX_IMPORT,
            "kinds": ["video", "audio", "image"], "references": ["job", "video"], "render": True, "renders": ["preview", "export"], "proposals": True,
            "strip": {"frames": STRIP, "steps": STEPS}, "words": True, "pauses": True, "cancel": True, "moments": True, "framing": True, "graphics": True,
            "ease": EASE / clip.FPS, "mark": True, "behind": True, "styles": style.listed(),
            "props": {**{k: {"default": d, "min": lo, "max": hi} for k, (d, lo, hi) in NUMBERS.items()},
                      **{k: {"default": v[0], "choices": list(v)} for k, v in CHOICES.items()},
                      **{k: {"default": v} for k, v in COLORS.items()}, "text": {"default": ""}}}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id(prefix):
    return f"{prefix}_{secrets.token_hex(8)}"


def _folder(root, project_id):
    if PROJECT_ID.fullmatch(project_id):
        folder = Path(root) / ".projects" / project_id
        if (folder / "revisions").is_dir():
            return folder
    raise LookupError("there is no such project")


def _numbers(folder):
    return sorted(int(p.stem) for p in (folder / "revisions").glob("*.json") if p.stem.isdigit())


def _read(folder, number):
    doc = json.loads((folder / "revisions" / f"{number:06}.json").read_text(encoding="utf-8"))
    for track in doc["tracks"]:  # a revision saved before a setting existed has its default
        for c in track["clips"] if track["kind"] == "sequence" else []:
            c["props"] = {**DEFAULT_PROPS, **c["props"]}
    return doc


def _latest(folder):
    numbers = _numbers(folder)
    if not numbers:
        raise LookupError("there is no such project")
    return _read(folder, numbers[-1])


def _commit(folder, doc):
    jobs._write(folder / "revisions" / f"{doc['revision']:06}.json", jobs._dump(doc))


def _assets(folder):
    path = folder / "assets.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def _text(value, what, most):
    if not isinstance(value, str) or len(value) > most:
        raise ValueError(f"{what} must be text of up to {most} characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{what} holds a broken character") from None
    return value


def _keys(obj, allowed, what):
    if not isinstance(obj, dict):
        raise ValueError(f"{what} must be an object")
    unknown = sorted(set(obj) - set(allowed))
    if unknown:
        raise ValueError(f"{what} has unknown field(s): {', '.join(unknown)}")
    return obj


def _id(given, prefix, used):
    """The id the editor made, or a new one. It must be this prefix's and used once."""
    if given is None:
        given = _new_id(prefix)
    if not isinstance(given, str) or not ID.fullmatch(given) or given[0] != prefix or given in used:
        raise ValueError(f"an id is '{prefix}_' and 8 to 40 letters or digits, used once")
    used.add(given)
    return given


def _props(given):
    _keys(given, DEFAULT_PROPS, "props")
    props = {**DEFAULT_PROPS, **given}
    for name, (_, low, high) in NUMBERS.items():
        value = props[name]
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{name} must be a number from {low} to {high}")
    for name, choices in CHOICES.items():
        if props[name] not in choices:
            raise ValueError(f"{name} must be one of: {', '.join(choices)}")
    for name in COLORS:
        if not isinstance(props[name], str) or not re.fullmatch("#[0-9a-fA-F]{6}", props[name]):
            raise ValueError(f"{name} must be a colour like #202844")
    _text(props["text"], "text", MAX_TEXT)
    return props


def _clip(given, assets, used):
    _keys(given, ("id", "asset_id", "in_ms", "out_ms", "props"), "a clip")
    asset_id, start, end = given.get("asset_id"), given.get("in_ms"), given.get("out_ms")
    if asset_id is not None and (not isinstance(asset_id, str) or asset_id not in assets):
        raise ValueError("a clip names an asset that is not in this project")
    if asset_id and assets[asset_id]["source"]["type"] == "graphic":
        raise ValueError("a graphic is a layer")
    most = (assets[asset_id]["duration_ms"] if asset_id else None) or LONGEST_STILL
    if type(start) is not int or type(end) is not int or not 0 <= start <= end - SHORTEST or end > most:
        raise ValueError(f"in_ms and out_ms are whole milliseconds: 0 <= in_ms, at least {SHORTEST} apart, "
                         f"out_ms up to {most}")
    return {"id": _id(given.get("id"), "c", used), "asset_id": asset_id, "in_ms": start, "out_ms": end,
            "props": _props(given.get("props", {}))}


def _layer(given, assets, used):
    """A picture or video shown over the sequence, tied to a moment of a recording rather than of the timeline."""
    def asset(of, kinds):
        found = assets.get(of) if isinstance(of, str) else None
        return found if found and found["kind"] in kinds else None

    _keys(given, ("id", "asset_id", "over", "in_ms", "out_ms", "place", "captions", "behind"), "a layer")
    shown = asset(given.get("asset_id"), ("video", "image"))
    if not shown:
        raise ValueError("a layer shows a video or picture of this project")
    start, end, still = given.get("in_ms"), given.get("out_ms"), shown["kind"] == "image"
    most = LONGEST_LAYER_STILL if still else shown["duration_ms"]
    if (type(start) is not int or type(end) is not int or not 0 <= start <= end - SHORTEST_LAYER or end > most
            or still and start):
        raise ValueError(f"a layer's in_ms and out_ms are whole milliseconds, at least {SHORTEST_LAYER} apart, "
                         f"out_ms up to {most}; a picture starts at 0")
    over = _keys(given.get("over"), ("asset_id", "at_ms"), "over")
    under, at = asset(over.get("asset_id"), ("video", "audio")), over.get("at_ms")
    if not under or type(at) is not int or not 0 <= at <= under["duration_ms"]:
        raise ValueError("over names a video or sound of this project and a time in it, in whole milliseconds")
    if under["source"]["type"] == "graphic":
        raise ValueError("a graphic is a layer")
    captions, behind = given.get("captions", True), given.get("behind", False)
    if type(captions) is not bool or type(behind) is not bool:
        raise ValueError("captions and behind are true or false")
    place = given.get("place", "Full")
    if not isinstance(place, str) or place not in PLACES:
        raise ValueError(f"place must be one of: {', '.join(PLACES)}")
    if behind and place != "Full":
        raise ValueError("only a layer that fills the screen can be behind the speaker")
    return {"id": _id(given.get("id"), "c", used), "asset_id": shown["id"],
            "over": {"asset_id": under["id"], "at_ms": at}, "in_ms": start, "out_ms": end, "place": place,
            **({} if captions else {"captions": False}),  # stored only when it says something: an old project saves unchanged
            **({"behind": True} if behind else {})}


def _song(given, assets, used):
    """The one sound that plays under the whole video, from in_ms on."""
    _keys(given, ("id", "asset_id", "in_ms", "volume"), "a song")
    asset_id, start, volume = given.get("asset_id"), given.get("in_ms"), given.get("volume", SONG_VOLUME)
    asset = assets.get(asset_id) if isinstance(asset_id, str) else None
    if not asset or asset["kind"] != "audio" or asset["source"]["type"] != "import":
        raise ValueError("the music is an imported sound of this project")
    if type(start) is not int or not 0 <= start <= asset["duration_ms"] - 1000:
        raise ValueError("the song's in_ms is whole milliseconds, from 0 to a second before its end")
    if type(volume) not in (int, float) or not math.isfinite(volume) or not 0 <= volume <= 100:
        raise ValueError("volume must be a number from 0 to 100")
    return {"id": _id(given.get("id"), "c", used), "asset_id": asset_id, "in_ms": start, "volume": volume}


def _piece(given, assets, used):
    """A caption set apart: the words said from from_ms to to_ms of a recording, with a look or wording of its own."""
    _keys(given, ("id", "asset_id", "from_ms", "to_ms", "text", "props"), "a caption")
    asset_id, start, end = given.get("asset_id"), given.get("from_ms"), given.get("to_ms")
    asset = assets.get(asset_id) if isinstance(asset_id, str) else None
    if not asset or asset["kind"] == "image" or asset["source"]["type"] == "graphic":
        raise ValueError("a caption belongs to a video or sound of this project")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= asset["duration_ms"] + 1:
        raise ValueError("a caption's from_ms and to_ms are whole milliseconds of the recording, in order")
    props = _keys(given.get("props", {}), CAPTION_PROPS, "a caption's props")
    _props(props)
    text = given.get("text")
    if text is not None:
        text = " ".join(_text(text, "a caption", MAX_CAPTION).split())
    return {"id": _id(given.get("id"), "c", used), "asset_id": asset_id, "from_ms": start, "to_ms": end, "props": dict(props),
            **({"text": text} if text else {})}


def track(doc, kind):
    """The clips of the track of this kind, or none."""
    return next((t["clips"] for t in doc["tracks"] if t["kind"] == kind), [])


def eased(doc, assets):
    """[(whether it comes gently, whether it goes gently)] for each of placed(doc). A "Top" layer slides, and a drawing that
    fills the screen dissolves. Not where another of them is there too, or at the ends of the video. The page does the same."""
    layers, total = placed(doc), sum(c["out_ms"] - c["in_ms"] for c in track(doc, "sequence"))
    whole = [c["place"] == "Top" or c["place"] == "Full" and (a := assets[c["asset_id"]])["source"]["type"] == "graphic" and not a.get("alpha")
             for c, _, _ in layers]
    there = [(n, start, end) for n, (_, start, end) in enumerate(layers) if whole[n]]
    return [(whole[n] and start > 0 and not any(a < start <= b for k, a, b in there if k != n),
             whole[n] and end < total and not any(a <= end < b for k, a, b in there if k != n)) for n, (_, start, end) in enumerate(layers)]


def placed(doc):
    """[(layer, start_ms, end_ms)] on the timeline of the layers that show, bottom first. The page uses the same rule."""
    clips, total = [], 0
    for c in track(doc, "sequence"):
        clips.append((c, total))
        total += c["out_ms"] - c["in_ms"]
    found = []
    for layer in track(doc, "layers"):
        at, length = layer["over"]["at_ms"], layer["out_ms"] - layer["in_ms"]
        for c, t0 in clips:  # the first clip that holds any of the moment
            if c["asset_id"] == layer["over"]["asset_id"] and c["out_ms"] > at and c["in_ms"] < at + length:
                start = t0 + max(0, at - c["in_ms"])
                found.append((layer, start, min(total, start + length)))
                break
    return found


def _document(given, assets):
    """The author's part of a project, checked."""
    name = _text(given.get("name"), "name", MAX_NAME)
    if given.get("ratio") not in RATIOS:
        raise ValueError(f"ratio must be one of: {', '.join(RATIOS)}")
    tracks = given.get("tracks")
    if not isinstance(tracks, list) or not 1 <= len(tracks) <= len(TRACKS):
        raise ValueError("a project has a sequence track, and may have layers, captions and music tracks after it")
    first, used = _keys(tracks[0], ("id", "kind", "clips"), "a track"), set()
    clips = first.get("clips")
    if first.get("kind") != "sequence" or not isinstance(clips, list) or len(clips) > MAX_CLIPS:
        raise ValueError(f"the track is a 'sequence' of up to {MAX_CLIPS} clips")
    out = [{"id": _id(first.get("id"), "t", used), "kind": "sequence",
            "clips": [_clip(c, assets, used) for c in clips]}]
    rules = {"layers": (_layer, MAX_LAYERS), "captions": (_piece, MAX_PIECES), "music": (_song, 1)}
    at = 0
    for after in tracks[1:]:
        _keys(after, ("id", "kind", "clips"), "a track")
        kind, held = after.get("kind"), after.get("clips")
        if kind not in TRACKS[at + 1:]:
            raise ValueError("after the sequence come layers, captions and music, in that order, each at most once")
        at = TRACKS.index(kind)
        check, most = rules[kind]
        if not isinstance(held, list) or len(held) > most:
            raise ValueError(f"the {kind} track holds up to {most}")
        out.append({"id": _id(after.get("id"), "t", used), "kind": kind,
                    "clips": [check(c, assets, used) for c in held]})
    chosen = given.get("style")
    if chosen is not None and chosen not in list(style.STYLES):
        raise ValueError(f"style must be one of: {', '.join(style.STYLES)}")
    return {"name": name, "ratio": given["ratio"], "tracks": out, **({"style": chosen} if chosen else {})}


def _view(root, config, project_id, doc, assets):
    return {**doc, "assets": [asset_view(root, config, project_id, a) for a in assets]}


def create(root, name="Untitled sequence", ratio="16:9"):
    doc = {"schema": SCHEMA, "id": _new_id("p"), "revision": 1, "timebase": TIMEBASE, "saved_at": _now(),
           **_document({"name": name, "ratio": ratio, "tracks": [{"kind": "sequence", "clips": []}]}, {})}
    folder = Path(root) / ".projects" / doc["id"]
    (folder / "revisions").mkdir(parents=True)
    _commit(folder, doc)
    return {**doc, "assets": []}


def load(root, config, project_id):
    folder = _folder(root, project_id)
    return _view(root, config, project_id, _latest(folder), _assets(folder))


def wider(path, ratio):
    """True when the picture of this video is wider than a canvas of this ratio, such as "9:16"."""
    size, (across, down) = recording.shape(path), map(int, ratio.split(":"))
    return bool(size) and size[0] * down > size[1] * across


def extract(root, config, project_id, payload):
    """A new project with one captioned clip of one stretch of a video or sound. This project is only read."""
    _keys(payload, ("asset_id", "in_ms", "out_ms", "ratio", "name"), "an extract")
    source = _folder(root, project_id)
    asset = next((a for a in _assets(source) if a["id"] == payload.get("asset_id")), None)
    if not asset or asset["kind"] == "image":
        raise ValueError("asset_id names a video or sound of this project")
    wanted = {"asset_id": asset["id"], "in_ms": payload.get("in_ms"), "out_ms": payload.get("out_ms"),
              "props": {"captions": "On", "fit": "cover"}}
    doc = {"schema": SCHEMA, "id": _new_id("p"), "revision": 1, "timebase": TIMEBASE, "saved_at": _now(),
           **_document({"name": payload.get("name", "Untitled sequence"), "ratio": payload.get("ratio", "16:9"),
                        "tracks": [{"kind": "sequence", "clips": [wanted]}]}, {asset["id"]: asset})}
    chosen = _latest(source).get("style")
    if chosen:
        doc["style"] = chosen
    path = _media(root, config, source, asset)
    if not path:
        raise Conflict("that media is missing: it was moved, changed, deleted or is on a drive that is not there")
    if asset["kind"] == "video" and wider(path, doc["ratio"]):
        doc["tracks"][0]["clips"][0]["props"]["fit"] = "follow"
    layers = [c for c in track(_latest(source), "layers")  # those of a moment in the stretch
              if c["over"]["asset_id"] == asset["id"] and wanted["in_ms"] <= c["over"]["at_ms"] < wanted["out_ms"]]
    if layers:
        doc["tracks"].append({"id": _new_id("t"), "kind": "layers", "clips": layers})
    pieces = [c for c in track(_latest(source), "captions")
              if c["asset_id"] == asset["id"] and c["from_ms"] < wanted["out_ms"] and c["to_ms"] > wanted["in_ms"]]
    if pieces:
        doc["tracks"].append({"id": _new_id("t"), "kind": "captions", "clips": pieces})
    used = {asset["id"], *(c["asset_id"] for c in layers)}
    taken = [a for a in _assets(source) if a["id"] in used]
    # built under a name that is no project, then renamed: it is there whole or not at all
    made = Path(tempfile.mkdtemp(dir=source.parent, prefix=".tmp-"))
    try:
        (made / "revisions").mkdir()
        _commit(made, doc)
        jobs._write(made / "assets.json", jobs._dump(taken))
        for one in taken:
            at = _media(root, config, source, one) if one["source"]["type"] in ("import", "graphic") else None
            if at:  # a layer's file that is missing stays missing
                (made / "media").mkdir(exist_ok=True)
                try:
                    os.link(at, made / "media" / one["file"])
                except OSError:
                    shutil.copyfile(at, made / "media" / one["file"])
            if one["source"]["type"] == "graphic" and (source / "graphics" / f"{one['id']}.json").is_file():
                (made / "graphics").mkdir(exist_ok=True)
                shutil.copyfile(source / "graphics" / f"{one['id']}.json", made / "graphics" / f"{one['id']}.json")
        (made / "words").mkdir()
        for kept in (source / "words").glob(f"{asset['id']}.*"):  # heard, corrected, moments: nothing is heard twice
            shutil.copyfile(kept, made / "words" / kept.name)
        jobs.replace(made, source.parent / doc["id"])
    finally:
        shutil.rmtree(made, ignore_errors=True)
    return _view(root, config, doc["id"], doc, taken)


def _summary(doc):
    clips = doc["tracks"][0]["clips"]
    return {**{k: doc[k] for k in ("id", "revision", "name", "ratio", "saved_at")}, "clips": len(clips),
            "duration_ms": sum(c["out_ms"] - c["in_ms"] for c in clips)}


def listing(root):
    """Every project, newest save first. A damaged one is left out, not deleted."""
    top, found = Path(root) / ".projects", []
    for folder in top.iterdir() if top.is_dir() else []:
        try:
            found.append(_summary(_latest(_folder(root, folder.name))))
        except (OSError, ValueError, LookupError, KeyError, TypeError):
            continue
    return sorted(found, key=lambda p: p["saved_at"], reverse=True)


def _trash(root):
    return Path(root) / ".projects" / ".deleted"


def _trashed(root, project_id):
    folder = _trash(root) / project_id
    if PROJECT_ID.fullmatch(project_id) and folder.is_dir():
        return folder
    raise LookupError("there is no such deleted project")


def _move(folder, out):
    out.parent.mkdir(exist_ok=True)
    try:
        jobs.replace(folder, out)
    except PermissionError:  # Windows, while a file in it is being watched
        raise Conflict("something in this project is in use: close it everywhere, then try again") from None


def delete(root, project_id):
    """Set a project aside, with its videos, until it is restored or removed for good."""
    with lock:
        folder = _folder(root, project_id)
        _move(folder, _trash(root) / project_id)
    return {"id": project_id}


def deleted(root):
    """Every project set aside, with the bytes its files take."""
    found = []
    for folder in _trash(root).iterdir() if _trash(root).is_dir() else []:
        try:
            found.append({**_summary(_latest(_trashed(root, folder.name))),
                          "bytes": sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())})
        except (OSError, ValueError, LookupError, KeyError, TypeError):
            continue
    return sorted(found, key=lambda p: p["saved_at"], reverse=True)


def undelete(root, project_id):
    with lock:
        _move(_trashed(root, project_id), Path(root) / ".projects" / project_id)
    return {"id": project_id}


def remove(root, project_id):
    """Remove a deleted project for good: its edits, what was copied into it and its finished videos. Recordings that
    stayed in their own folder are not touched, and neither is a project that was made from one of its moments."""
    with lock:
        gone = _trash(root) / f".gone-{project_id}"
        shutil.rmtree(gone, ignore_errors=True)
        _move(_trashed(root, project_id), gone)
    shutil.rmtree(gone, ignore_errors=True)
    return {"id": project_id}


def _replace_latest(folder, base, make):
    """A new revision from make(assets), only if base is still the latest. Call with the lock held."""
    current = _latest(folder)
    if type(base) is not int:
        raise ValueError("base_revision is needed: the revision your changes started from")
    if base != current["revision"]:
        raise Conflict("the project was saved somewhere else since you opened it", current["revision"])
    assets = _assets(folder)
    changed = make({a["id"]: a for a in assets})
    # A project that never chose a style has the calm one.
    if all(current.get(k, "calm" if k == "style" else None) == changed[k] for k in changed):
        return current, assets
    doc = {**current, **changed, "revision": base + 1, "saved_at": _now()}
    _commit(folder, doc)
    return doc, assets


def save(root, config, project_id, payload):
    _keys(payload, ("base_revision", "name", "ratio", "tracks", "style"), "a save")
    folder = _folder(root, project_id)
    with lock:
        doc, assets = _replace_latest(folder, payload.get("base_revision"), lambda known: _document(payload, known))
    return _view(root, config, project_id, doc, assets)


def revisions(root, project_id):
    folder, found = _folder(root, project_id), []
    for number in reversed(_numbers(folder)):
        try:
            found.append(_summary(_read(folder, number)))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def revision(root, project_id, number):
    try:
        return _read(_folder(root, project_id), number)
    except FileNotFoundError:
        raise LookupError("there is no such revision") from None


def restore(root, config, project_id, number, base):
    """An old revision's content as a new revision. History is never rewritten."""
    old, folder = revision(root, project_id, number), _folder(root, project_id)
    with lock:
        doc, assets = _replace_latest(folder, base, lambda known: {**{k: old[k] for k in ("name", "ratio", "tracks")},
                                                              "style": old.get("style", "calm")})
    return _view(root, config, project_id, doc, assets)


def _ffprobe(path, *how):
    tool = Path(recording.find_ffmpeg())
    done = subprocess.run([str(tool.with_name(tool.name.replace("ffmpeg", "ffprobe"))), "-v", "error", *how,
                           "-protocol_whitelist", "file", "-show_streams", "-show_format", "-of", "json", str(path)],
                          capture_output=True)
    return json.loads(done.stdout or b"{}")


def inspect(path):
    """What a media file is: kind, mime, ending, duration_ms (None for a picture), width, height."""
    try:
        with open(path, "rb") as f:
            ending = clip.picture_type(f.read(12))
    except ValueError:
        ending = None
    try:
        if ending:
            demuxer, mime = PICTURES[ending]
            stream = _ffprobe(path, "-f", demuxer)["streams"][0]
            if not stream["width"] or not stream["height"]:
                raise Unsupported(UNSUPPORTED)
            return {"kind": "image", "mime": mime, "ending": ending, "duration_ms": None,
                    "width": stream["width"], "height": stream["height"]}
        # a crafted playlist must not make ffmpeg open other files
        info = _ffprobe(path, "-format_whitelist", voice.FORMATS)
        ending, video, audio = TYPES[info["format"]["format_name"]]
        kinds = {s["codec_type"] for s in info["streams"] if not s.get("disposition", {}).get("attached_pic")}
        seconds = float(info["format"]["duration"])
    except (KeyError, IndexError, ValueError):
        raise Unsupported(UNSUPPORTED) from None
    kind = "video" if "video" in kinds else "audio" if "audio" in kinds else None
    mime = video if kind == "video" else audio
    if not kind or not mime or not math.isfinite(seconds) or seconds * TIMEBASE < SHORTEST:
        raise Unsupported(UNSUPPORTED)
    size = recording.shape(path) if kind == "video" else None
    return {"kind": kind, "mime": mime, "ending": ending, "duration_ms": int(seconds * TIMEBASE),
            "width": size[0] if size else None, "height": size[1] if size else None}


def _add(folder, asset):
    with lock:
        jobs._write(folder / "assets.json", jobs._dump([*_assets(folder), asset]))


def import_asset(root, config, project_id, uploaded, name, page=None, words=None, more=None):
    """Keep an uploaded file, which is moved into the project. page: where on the web it came from. words: what the AI
    editor searched for when it chose it. more: what else to remember of where it came from."""
    folder = _folder(root, project_id)
    about, asset_id = inspect(uploaded), _new_id("a")
    ending = about.pop("ending")
    name = _text(Path(name.replace("\\", "/")).name[:200] or f"{about['kind']}.{ending}", "name", 200)
    (folder / "media").mkdir(exist_ok=True)
    asset = {"id": asset_id, "name": name, **about, "bytes": Path(uploaded).stat().st_size,
             "source": {"type": "import", **({"page": page} if page else {}), **({"words": words} if words else {}), **(more or {})}, "file": f"{asset_id}.{ending}"}
    jobs.replace(uploaded, folder / "media" / asset["file"])
    _add(folder, asset)
    return asset_view(root, config, project_id, asset)


def add_graphic(root, project_id, path, name, alpha, code):
    """Keep a graphic drawn on the laptop, which is moved into the project, and the code it was drawn from.

    With alpha the file is twice as wide as the picture: premultiplied colours on the left, the alpha as grey on the right."""
    folder = _folder(root, project_id)
    about, asset_id = inspect(path), _new_id("a")
    ending = about.pop("ending")
    if alpha:
        about["width"] //= 2
    asset = {"id": asset_id, "name": _text(name, "name", 200), **about, "bytes": Path(path).stat().st_size,
             "source": {"type": "graphic"}, "file": f"{asset_id}.{ending}", "alpha": bool(alpha)}
    for held in ("media", "graphics"):
        (folder / held).mkdir(exist_ok=True)
    jobs._write(folder / "graphics" / f"{asset_id}.json", jobs._dump(code))
    shutil.move(path, folder / "media" / asset["file"])  # it may have been drawn on another drive
    _add(folder, asset)
    return asset_view(root, None, project_id, asset)


def graphic_code(root, project_id, asset_id):
    """What a graphic was drawn from, or None."""
    folder = _folder(root, project_id)
    if not any(a["id"] == asset_id and a["source"]["type"] == "graphic" for a in _assets(folder)):
        return None  # never a path made from what was asked
    path = folder / "graphics" / f"{asset_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def drop_graphics(root, project_id, ids):
    """Remove those of these graphics, and pictures the AI editor chose, that no saved revision uses. Other ids are ignored."""
    folder = _folder(root, project_id)
    with lock:
        try:  # a revision that cannot be read might use any of them
            used = {c["asset_id"] for n in _numbers(folder) for t in _read(folder, n)["tracks"] for c in t["clips"]}
        except (OSError, ValueError, KeyError, TypeError):
            return
        assets = _assets(folder)
        gone = [a for a in assets if a["id"] in ids and (a["source"]["type"] == "graphic" or a["source"].get("words"))
                and a["id"] not in used]
        if not gone:
            return
        jobs._write(folder / "assets.json", jobs._dump([a for a in assets if a not in gone]))
        for a in gone:
            for path in (folder / "media" / a["file"], folder / "graphics" / f"{a['id']}.json",
                         *(folder / "thumbs").glob(f"{a['id']}-*")):
                try:
                    path.unlink(missing_ok=True)
                except OSError:  # Windows, while it is being served: the record is gone, so nothing shows it
                    pass


def reference(root, config, project_id, payload):
    """Use a recording the studio already has, without copying it: {"job": slug} or {"video": shelf id}."""
    folder = _folder(root, project_id)
    _keys(payload, ("job", "video"), "a reference")
    if len(payload) != 1 or not isinstance(next(iter(payload.values())), str):
        raise ValueError('send either {"job": slug} or {"video": id}')
    if "job" in payload:
        job = jobs.job_folder(root, payload["job"])
        data = jobs.read_job(job)
        if data.get("content_type") != jobs.CLIP:
            raise Unsupported("only a recorded video's post can be used")
        path, name = job / jobs.BASE, data["title"]
        if not path.is_file():
            raise Conflict("that video is not ready yet: try again when it has been processed")
        source, where = {"type": "job", "slug": job.name}, {"digest": data.get("source")}
    else:
        recording.find_video(config, payload["video"])  # only a video on the Videos page
        path = recording.path_of(config, payload["video"])
        stat, name = path.stat(), path.name
        source, where = {"type": "video", "id": payload["video"]}, {
            "path": str(path), "size": stat.st_size, "changed": stat.st_mtime_ns}
    for asset in _assets(folder):  # asking twice must not make two
        if asset["source"] == source and all(asset.get(k) == v for k, v in where.items()):
            return asset_view(root, config, project_id, asset)
    about = inspect(path)
    about.pop("ending")
    asset = {"id": _new_id("a"), "name": name, **about, "bytes": path.stat().st_size, "source": source, **where}
    _add(folder, asset)
    return asset_view(root, config, project_id, asset)


def _media(root, config, folder, asset):
    """Where an asset's file is now, or None if it is gone, changed, or no longer the studio's to show."""
    try:
        kind = asset["source"]["type"]
        if kind in ("import", "graphic"):
            path = folder / "media" / asset["file"]
        elif kind == "job":
            job = jobs.job_folder(root, asset["source"]["slug"])
            if jobs.read_job(job).get("source") != asset["digest"]:  # another post took the name
                return None
            path = job / jobs.BASE
        else:
            path = Path(asset["path"])
            if not {path.parent, path.parent.parent} & set(recording.folders(config)):
                return None
            stat = path.stat()
            if (stat.st_size, stat.st_mtime_ns) != (asset["size"], asset["changed"]):
                return None
        return path if path.is_file() else None
    except (OSError, ValueError):
        return None


def asset_view(root, config, project_id, asset):
    """What the editor may know of an asset: never where its file is on the laptop."""
    there = _media(root, config, _folder(root, project_id), asset)
    shown = ("id", "name", "kind", "mime", "bytes", "duration_ms", "width", "height", "source")
    return {**{k: asset[k] for k in shown}, "alpha": bool(asset.get("alpha")), "status": "ok" if there else "missing",
            "url": f"/api/projects/{project_id}/assets/{asset['id']}/media"}


def media(root, config, project_id, asset_id):
    """(path, mime) of an asset's file."""
    folder = _folder(root, project_id)
    asset = next((a for a in _assets(folder) if a["id"] == asset_id), None)
    path = asset and _media(root, config, folder, asset)
    if not path:
        raise LookupError("that media is missing: it was moved, changed, deleted or is on a drive that is not there")
    return path, asset["mime"]


def _video(root, config, project_id, asset_id):
    """(project folder, asset, path) of a video there is a picture of."""
    folder = _folder(root, project_id)
    asset = next((a for a in _assets(folder) if a["id"] == asset_id), None)
    path = asset and asset["kind"] == "video" and _media(root, config, folder, asset)
    if not path:
        raise LookupError("there is no picture of that")
    return folder, asset, path


def _small(path, seconds, alpha=False, row=None):
    """The frame at this time as a small JPEG. Of a graphic with alpha only the colour half is shown.
    row: ms from one frame to the next, for STRIP of them side by side, read in one go."""
    return clip._ffmpeg("-ss", seconds, "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file", *(("-t", row * STRIP / 1000) if row else ()), "-i", path,
                        "-map", "0:v:0", "-frames:v", 1, "-vf", (f"fps={1000 / row}," if row else "") + ("crop=iw/2:ih:0:0," if alpha else "")
                        + "scale=-2:96" + (f",tile={STRIP}x1" if row else ""), "-f", "image2pipe", "-c:v", "mjpeg",
                        "-q:v", 5, "-pix_fmt", "yuvj420p", "-")


def thumb(root, config, project_id, asset_id, at_ms):
    """A small JPEG of a video at this second, for the timeline. Made once, then kept in <project>/thumbs."""
    folder, asset, path = _video(root, config, project_id, asset_id)
    second = max(0, min(at_ms, asset["duration_ms"] - 100)) // 1000
    out = folder / "thumbs" / f"{asset['id']}-{second}.jpg"
    if not out.is_file():
        picture = _small(path, second, asset.get("alpha"))
        out.parent.mkdir(exist_ok=True)
        jobs.replace(_temporary(out, picture), out)
    return out


def strip(root, config, project_id, asset_id, every_ms, part):
    """One JPEG of STRIP equal tiles in a row: tile i is the video at every_ms * (part * STRIP + i + 0.5). Made once."""
    if every_ms not in STEPS:
        raise ValueError(f"every_ms must be one of {STEPS}")
    folder, asset, path = _video(root, config, project_id, asset_id)
    if not 0 <= part * STRIP * every_ms < asset["duration_ms"]:
        raise LookupError("the video ends before that")
    out = folder / "thumbs" / f"{asset['id']}-{every_ms}-{part}.strip.jpg"
    if out.is_file():
        return out

    if every_ms <= 2000:  # so close together, reading the whole stretch is quicker than looking for each frame
        try:
            row = _PICTURES.submit(_small, path, (part * STRIP + 0.5) * every_ms / 1000, asset.get("alpha"), every_ms).result()
        except RuntimeError:
            row = b""
        if row:
            out.parent.mkdir(exist_ok=True)
            jobs.replace(_temporary(out, row), out)
            return out

    def frame(i):
        start = every_ms * (part * STRIP + i)
        if start >= asset["duration_ms"]:
            return b""
        try:
            return _small(path, min(start + every_ms / 2, max(start, asset["duration_ms"] - 100)) / 1000, asset.get("alpha"))
        except RuntimeError:
            return b""

    frames = list(_PICTURES.map(frame, range(STRIP)))
    previous = next((f for f in frames if f), None)
    if not previous:
        raise LookupError("there is no picture of that")
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".tmp-", ignore_cleanup_errors=True) as tmp:
        for i, data in enumerate(frames):  # one that fails, near the end, repeats the one before
            previous = data or previous
            (Path(tmp) / f"{i:02}.jpg").write_bytes(previous)
        made = Path(tmp) / "strip.jpg"
        clip._ffmpeg("-i", Path(tmp) / "%02d.jpg", "-vf", f"tile={STRIP}x1", "-frames:v", 1, "-q:v", 5, made)
        jobs.replace(made, out)
    return out


def _temporary(out, data):
    """The bytes in a file of their own beside out: two requests for one picture must not share it."""
    made = out.with_name(f".tmp-{secrets.token_hex(4)}")
    made.write_bytes(data)
    return made
