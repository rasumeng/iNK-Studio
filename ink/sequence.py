"""Draw a saved project revision as a video: a preview to watch, or an export to download.

Chromium draws titles, pictures and title cards from templates/sequence.html, so they are laid out as in the editor.
ffmpeg draws recordings, with the same arithmetic as the CSS filters. Each clip is one segment file and the segments
are joined. Layers are drawn into the segments they cross,
and the song is mixed over the joined video.
A render is kept in <project>/renders; it is not a job and never reaches the vault or a send."""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from ink import clip, cutout, frame, framing, jobs, projects, recording, style, voice, words
from ink.reel import find_ffmpeg

TEMPLATE = Path(__file__).parent / "templates" / "sequence.html"
FPS, RATE = 30, 48000
SIZES = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350)}
KINDS = {"preview": (0.5, "veryfast", 26), "export": (1, "veryfast", 18)}  # (size, x264 preset, quality)
LOUD, MOST_GAIN = -16, 20  # LUFS of a finished video, and the most dB a quiet one is raised
SOFT = 0.012  # seconds the sound takes to come and go, which would click otherwise
SCRAP = 500  # ms: a caption hidden by a graphic does not come back for less than this. The page uses the same number
ACROSS = 0.05  # seconds the sound before a jump cut runs on under what comes after it
BLEND = 4  # frames the picture before a "Soft" cut takes to go
MAX_MS = recording.WHOLE * 1000
DRAWN = 9  # part of a render's id: a new number draws everything again
RENDER_ID = r"(preview|export)-[0-9a-f]{16}"


class Cancelled(Exception):
    """The author removed this render while it waited or ran."""


def _record(folder, render_id):
    return folder / "renders" / f"{render_id}.json"


def read(root, project_id, render_id):
    folder = projects._folder(root, project_id)
    for found in (folder / "renders").glob("*.json"):  # never a path made from what was asked
        if found.stem == render_id:
            return json.loads(found.read_text(encoding="utf-8"))
    raise LookupError("there is no such render")


def records(root, project_id):
    folder = projects._folder(root, project_id)
    found = (folder / "renders").glob("*.json")
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)]


def video_path(root, project_id, render_id):
    read(root, project_id, render_id)
    path = projects._folder(root, project_id) / "renders" / f"{render_id}.mp4"
    if not path.is_file():
        raise LookupError("that video is not made yet, or a newer one replaced it")
    return path


def remove(root, project_id, render_id):
    """The record and the video. The caller has stopped its drawing."""
    read(root, project_id, render_id)
    folder = projects._folder(root, project_id)
    (folder / "renders" / f"{render_id}.mp4").unlink(missing_ok=True)
    _record(folder, render_id).unlink(missing_ok=True)


def view(project_id, record, progress, made):
    """What the editor sees. progress is the worker's entry for it, made is whether the video file is there."""
    state = progress.get("state")
    if state not in ("queued", "running"):
        state = "done" if made else "error" if record.get("error") else "interrupted"
    url = f"/api/projects/{project_id}/renders/{record['id']}/video"
    return {**record, "state": state, "share": progress.get("share") if state == "running" else None,
            "error": record.get("error") if state == "error" else None, "url": url if state == "done" else None}


def _clips(doc):
    return doc["tracks"][0]["clips"]


def _frames(clips):
    """Frames of each clip. Boundaries are rounded from the start of the video, so they never drift."""
    at, out = 0, []
    for c in clips:
        end = at + c["out_ms"] - c["in_ms"]
        out.append((end * FPS + 500) // 1000 - (at * FPS + 500) // 1000)
        at = end
    return out


def _sources(root, config, project_id, doc):
    """{asset id: (asset, path)} for every asset the revision shows, or Conflict naming the missing ones."""
    folder = projects._folder(root, project_id)
    known = {a["id"]: a for a in projects._assets(folder)}
    used = {c["asset_id"] for c in _clips(doc) if c["asset_id"]}
    used |= {c["asset_id"] for c, _, _ in projects.placed(doc)}  # a hidden layer needs no media
    used |= {c["asset_id"] for c in projects.track(doc, "music")}
    found = {i: (known[i], projects._media(root, config, folder, known[i])) for i in used}
    missing = sorted(known[i]["name"] for i, (_, path) in found.items() if not path)
    if missing:
        raise projects.Conflict(f"missing media: {', '.join(missing)}")
    return found


def prepare(root, config, project_id, number, kind, own_audio=(), mark=False):
    """Check a render can be made and record it. Returns the record.

    Sound files are silent in an export unless named in own_audio: the author says each is their own reading. A song from
    the music library (ink/music.py) is heard, as its licence allows, and "credits" holds what has to be written with the post.
    mark: an export says "Edited by iNK Studio", small and at the top."""
    if kind not in KINDS:
        raise ValueError("kind is preview or export")
    if type(number) is not int:
        raise ValueError("revision is needed: the saved revision to draw")
    doc = projects.revision(root, project_id, number)
    clips = _clips(doc)
    if not clips:
        raise ValueError("there is nothing to draw: add a clip and save")
    length = sum(c["out_ms"] - c["in_ms"] for c in clips)
    if length > MAX_MS:
        raise ValueError(f"a finished video can last up to {recording.WHOLE // 60} minutes")
    sources = _sources(root, config, project_id, doc)
    sounds = {i for i, (a, _) in sources.items() if a["kind"] == "audio"}
    if not isinstance(own_audio, list | tuple) or not all(isinstance(i, str) and i in sounds for i in own_audio):
        raise ValueError("own_audio lists ids of sound assets that this revision uses")
    if type(mark) is not bool:
        raise ValueError("mark is true or false")
    mark = mark and kind == "export"
    licensed = {i: a["source"]["credit"] for i, (a, _) in sources.items() if i in sounds and a["source"].get("credit")}
    own = sorted({*own_audio, *licensed}) if kind == "export" else []
    silenced = sorted(sounds - set(own)) if kind == "export" else []
    captioned = {c["asset_id"] for c in clips if c["asset_id"] and c["props"].get("captions") == "On"}
    fixed = {i: f for i in sorted(captioned) if (f := words.fixes(root, project_id, sources[i][0]))}
    cut = any(c.get("behind") for c, _, _ in projects.placed(doc)) and cutout.model_path()  # without the model it is another video
    drawn = [DRAWN, number, own, *([fixed] if fixed else []), *(["mark"] if mark else []), *(["cut2"] if cut else [])]  # corrected words make another video
    render_id = f"{kind}-" + hashlib.sha256(json.dumps(drawn, sort_keys=True).encode()).hexdigest()[:16]
    size = KINDS[kind][0]
    width, height = (int(n * size) // 2 * 2 for n in SIZES[doc["ratio"]])  # x264 takes only even sizes
    record = {"id": render_id, "kind": kind, "revision": number, "own_audio": own, "mark": mark, "silenced": silenced, "credits": sorted(set(licensed.values())) if kind == "export" else [],
              "width": width, "height": height, "duration_ms": round(sum(_frames(clips)) * 1000 / FPS / style.speed(doc.get("style", "calm"))), "fixes": fixed, "error": None}
    path = _record(projects._folder(root, project_id), render_id)
    path.parent.mkdir(exist_ok=True)
    jobs._write(path, jobs._dump(record))
    return record


def _looks(root, config, project_id, doc, sources, tell):
    """{asset id: where the speaker is} for the videos whose clips follow them."""
    looks = {}
    for c in _clips(doc):
        asset, path = sources[c["asset_id"]] if c["asset_id"] else (None, None)
        if (asset and asset["kind"] == "video" and c["props"].get("fit") == "follow" and asset["id"] not in looks
                and projects.wider(path, doc["ratio"])):
            try:  # without the speaker the middle is drawn
                looks[asset["id"]] = framing.find(root, config, project_id, asset, tell=lambda _: tell(0), doc=doc)
            except Cancelled:
                raise
            except Exception as e:
                print(f"The speaker was not looked for: {e}", file=sys.stderr)
    return looks


def _side(root, config, project_id, doc):
    """The top corner for the mark: the left, or the right when the speaker's face comes up into the left one."""
    from ink import motion  # which needs this module

    canvas, total = SIZES[doc["ratio"]], sum(c["out_ms"] - c["in_ms"] for c in _clips(doc))
    try:
        face = motion.find_face(stills(root, config, project_id, doc, [total * (2 * k + 1) // 12 for k in range(6)]), canvas)
    except Exception as e:
        print(f"The speaker was not looked for: {e}", file=sys.stderr)
        return "left"
    return "right" if face and face["top"] < canvas[1] / 10 and face["left"] < canvas[0] - face["right"] else "left"


def stills(root, config, project_id, doc, times_ms, size=0.5):
    """A JPEG for each time on the timeline of doc: the sequence clips alone, laid out as an export does.

    Each moment becomes a clip of two frames, drawn as any video is; its first frame is the answer."""
    if not times_ms:
        return []
    clips = _clips(doc)
    if not clips:
        raise ValueError("there is nothing to draw: add a clip")
    folder = projects._folder(root, project_id)
    assets = {a["id"]: a for a in projects._assets(folder)}
    total = sum(c["out_ms"] - c["in_ms"] for c in clips)
    pieces = []
    for ms in times_ms:
        at = max(0, min(int(ms), total - 1000 // FPS))
        for c in clips:
            if at < c["out_ms"] - c["in_ms"]:
                break
            at -= c["out_ms"] - c["in_ms"]
        most = assets[c["asset_id"]]["duration_ms"] if c["asset_id"] else None
        start = c["in_ms"] + at
        if most:
            start = max(0, min(start, most - 67))
        props = {**projects.DEFAULT_PROPS, **c["props"], "text": "", "captions": "Off"}
        pieces.append({"asset_id": c["asset_id"], "in_ms": start, "out_ms": start + 67, "props": props})
    short = {"ratio": doc["ratio"], "style": doc.get("style", "calm"),
             "tracks": [{"kind": "sequence", "clips": pieces}]}
    sources = _sources(root, config, project_id, short)
    width, height = (int(n * size) // 2 * 2 for n in SIZES[doc["ratio"]])
    record = {"kind": "export", "size": size, "width": width, "height": height,
              "silenced": [i for i, (a, _) in sources.items() if a["kind"] == "audio"]}
    (folder / "renders").mkdir(exist_ok=True)
    # not ".tmp-": a render that starts meanwhile removes those
    with tempfile.TemporaryDirectory(dir=folder / "renders", prefix=".stills-", ignore_cleanup_errors=True) as tmp:
        looks = _looks(root, config, project_id, short, sources, lambda _: None)
        video = _draw(Path(tmp), short, sources, record, lambda _: None, {}, looks)
        # JPEG is bt601 at full range
        clip._ffmpeg("-i", video, "-vf", "scale=in_color_matrix=bt709:out_color_matrix=bt601:out_range=pc,format=yuvj420p",
                     "-q:v", 3, "-start_number", 0, Path(tmp) / "%d.jpg")
        firsts = [sum(_frames(pieces)[:i]) for i in range(len(pieces))]
        return [(Path(tmp) / f"{n}.jpg").read_bytes() for n in firsts]


def render(root, config, project_id, record, tell=lambda share: None):
    """Draw it. Raises when it cannot, and leaves a reason in the record."""
    folder = projects._folder(root, project_id)
    out = folder / "renders" / f"{record['id']}.mp4"
    for left in out.parent.glob(".tmp-*"):  # from a render the studio was closed during; only one is drawn at a time
        shutil.rmtree(left, ignore_errors=True)
    try:
        doc = projects.revision(root, project_id, record["revision"])
        sources = _sources(root, config, project_id, doc)
        heard = {}
        for c in _clips(doc):
            asset = sources[c["asset_id"]][0] if c["asset_id"] else None
            if asset and c["props"].get("captions") == "On" and asset["kind"] != "image":
                try:
                    said = words.listen(root, config, project_id, asset, tell=lambda _: tell(0))
                    heard[asset["id"]] = words.corrected(said, record.get("fixes", {}).get(asset["id"], {}))
                except ValueError as e:
                    raise projects.Conflict(f"captions could not be made: {e}") from None
        looks = _looks(root, config, project_id, doc, sources, tell)
        side = _side(root, config, project_id, doc) if record.get("mark") else None
        with tempfile.TemporaryDirectory(dir=folder / "renders", prefix=".tmp-", ignore_cleanup_errors=True) as tmp:
            made = _draw(Path(tmp), doc, sources, record, tell, heard, looks, side, folder)
            tell(0.99)  # the last chance to cancel before the video is there
            jobs.replace(made, out)
            if not _record(folder, record["id"]).is_file():  # removed in that instant
                out.unlink(missing_ok=True)
    except Cancelled:
        raise
    except Exception as e:
        # ffmpeg and Chromium name files on the laptop, which no answer may do; serve.log gets the whole of it.
        print(f"A project video was not drawn: {e}", file=sys.stderr)
        reason = str(e) if isinstance(e, projects.Conflict) else "the laptop could not draw this video: see serve.log"
        jobs._write(_record(folder, record["id"]), jobs._dump({**record, "error": reason}))
        raise
    for old in out.parent.glob(f"{record['kind']}-*"):  # one video of each kind is enough to keep
        if old.stem != record["id"]:
            try:
                old.unlink(missing_ok=True)
            except OSError:  # being watched right now: the next render takes it
                pass


def _captions(page, tmp, n, lines, seconds, props, splits=(), hides=()):
    """A list ffmpeg reads as one track: each caption for as long as it shows, and a clear picture between.

    splits are the (start, end) ms of "Top" layers: captions sit just above the seam of the two pictures exactly then,
    but for one that was given a place of its own. hides are those of layers that hide captions."""
    clear = tmp / f"clear{n}.png"
    page.evaluate("p => drawCaption([], p)", props)
    page.screenshot(path=clear, omit_background=True)
    states = []  # (words, its props, whether it stays where it is, the one being said, start ms, end ms): Highlight has a picture for each word
    for line in lines:
        said, look = [w["text"] for w in line["words"]], {**props, **line["props"]}
        if look["captions"] == "Off":
            continue
        stays = line["props"].get("caption_place") == "Free"
        stop = next((b for a, b in hides if line["start_ms"] < b < line["end_ms"] < b + SCRAP), line["end_ms"])
        if look["caption_style"] != "Highlight":
            states.append((said, look, stays, None, line["start_ms"], stop))
            continue
        ends = [min(stop, w["start_ms"]) for w in line["words"][1:]] + [stop]
        states += [(said, look, stays, k, w["start_ms"], ends[k]) for k, w in enumerate(line["words"])]
    edges = sorted({ms for split in splits for ms in split})
    placed = []
    for said, look, stays, now, begins, stops in states:
        cuts = [begins, *(ms for ms in edges if begins < ms < stops), stops]
        placed += [(said, look, now, a, b, not stays and any(x <= a < y for x, y in splits)) for a, b in zip(cuts, cuts[1:])]
    shown, at = [], 0.0
    for i, (said, look, now, begins, stops, seam) in enumerate(placed):
        start, end = max(at, begins / 1000), min(seconds, stops / 1000)
        if end <= start:
            continue
        picture = tmp / f"caption{n}-{i}.png"
        page.evaluate("a => drawCaption(...a)", [said, look, seam, now])
        page.screenshot(path=picture, omit_background=True)
        if start > at:
            shown.append((clear, start - at))
        shown.append((picture, end - start))
        at = end
    shown.append((clear, max(seconds - at, 0) + 1))
    listed = tmp / f"captions{n}.txt"
    listed.write_text("".join(f"file '{p.name}'\nduration {d:.3f}\n" for p, d in shown)
                      + f"file '{clear.name}'\n", "utf-8")
    return listed


def _rec(page, tmp, n, done, count):
    """A list ffmpeg reads as one track for a clip that starts at frame done: the camcorder's light and running time."""
    shown = []
    for second in range(done // FPS, (done + count - 1) // FPS + 1):
        picture = tmp / f"rec{second}.png"
        if not picture.exists():
            page.evaluate("text => drawRec(text)", f"{second // 60}:{second % 60:02}")
            page.screenshot(path=picture, omit_background=True)
        shown.append((picture, (min(done + count, (second + 1) * FPS) - max(done, second * FPS)) / FPS))
    page.evaluate("() => drawRec(null)")
    listed = tmp / f"rec{n}.txt"
    listed.write_text("".join(f"file '{p.name}'\nduration {d:.6f}\n" for p, d in shown)
                      + f"file '{shown[-1][0].name}'\n", "utf-8")
    return listed


def _layers(browser, tmp, doc, sources, width, height):
    """What _segment needs of each layer that shows: its box in pixels, its frames, and its picture or video."""
    out, eased = [], projects.eased(doc, {i: a for i, (a, _) in sources.items()})
    for n, (c, start, end) in enumerate(projects.placed(doc)):
        asset, path = sources[c["asset_id"]]
        x, y, w, h = projects.PLACES[c["place"]]
        box = (round(x * width), round(y * height), round(w * width), round(h * height))
        one = {"box": box, "place": c["place"], "ease": eased[n],
               "first": (start * FPS + 500) // 1000, "last": (end * FPS + 500) // 1000,  # as _frames rounds
               "path": path, "still": None, "start": c["in_ms"] / 1000,
               "alpha": asset.get("alpha", False), "captions": c.get("captions", True), "behind": c.get("behind", False)}
        if asset["kind"] == "image":  # Chromium turns it as its EXIF says, as the editor does
            page = browser.new_page(viewport={"width": box[2], "height": box[3]})
            page.goto(TEMPLATE.resolve().as_uri())
            see_through = {**projects.DEFAULT_PROPS, "fit": "cover", "background": "transparent"}
            page.evaluate("([p, url]) => drawStill(p, url)", [see_through, path.resolve().as_uri()])
            one["still"] = tmp / f"layer{n}.png"
            page.screenshot(path=one["still"], omit_background=True)
            page.close()
        else:
            one["look"] = _look(path)
            streams = projects._ffprobe(path, "-format_whitelist", voice.FORMATS)["streams"]
            picture = next(s for s in streams if s["codec_type"] == "video")
            # shortcut: WebM and MKV do not say how long their picture is, so one that ends well before the file's
            # sound does is not held. Count its packets if that ever happens.
            one["ends"] = float(picture["duration"]) if "duration" in picture else None
        out.append(one)
    return out


def _draw(tmp, doc, sources, record, tell, heard, looks, side=None, folder=None):
    _, preset, quality = KINDS[record["kind"]]
    width, height = record["width"], record["height"]
    clips, frames = _clips(doc), _frames(_clips(doc))
    total, done, segments, pieces = sum(frames), 0, [], {}
    for piece in projects.track(doc, "captions"):
        pieces.setdefault(piece["asset_id"], []).append(piece)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            full = SIZES[doc["ratio"]]
            page = browser.new_page(viewport={"width": full[0] // 2, "height": full[1] // 2},
                                    device_scale_factor=2 * record.get("size", KINDS[record["kind"]][0]))
            page.goto(TEMPLATE.resolve().as_uri())
            layers = _layers(browser, tmp, doc, sources, width, height)
            cuts = cutout.model_path() if any(one["behind"] for one in layers) else None
            mark = tmp / "mark.png" if side else None
            if mark:
                page.evaluate("side => drawMark(side)", side)
                page.screenshot(path=mark, omit_background=True)

            def jumps(n):
                """Whether clip n goes on somewhere else in the recording of the clip before it."""
                return (0 < n < len(clips) and clips[n]["asset_id"] and clips[n - 1]["asset_id"] == clips[n]["asset_id"]
                        and clips[n - 1]["out_ms"] != clips[n]["in_ms"] and frames[n - 1] and frames[n])

            for n, (c, count) in enumerate(zip(clips, frames)):
                if not count:
                    continue
                tell(done / total * 0.95)
                asset, path = sources[c["asset_id"]] if c["asset_id"] else ({"kind": "card", "id": None}, None)
                props = {**projects.DEFAULT_PROPS, **c["props"]}
                title, rise = None, 0
                if props["text"]:
                    title = tmp / f"title{n}.png"
                    rise = 0.45 * page.evaluate("p => drawTitle(p)", props) * height / (full[1] // 2)
                    page.screenshot(path=title, omit_background=True)
                still = None
                if asset["kind"] != "video":
                    still = tmp / f"still{n}.png"
                    url = path.resolve().as_uri() if asset["kind"] == "image" else None
                    page.evaluate("([p, url]) => drawStill(p, url)", [props, url])
                    page.screenshot(path=still)
                spoken = None
                if props["captions"] == "On" and asset["id"] in heard:
                    began, ended = words.run(clips, n)
                    early = c["in_ms"] - began  # _captions leaves out what is before and after this clip
                    lines = [{**line, "start_ms": line["start_ms"] - early, "end_ms": line["end_ms"] - early,
                              "words": [{**w, "start_ms": w["start_ms"] - early} for w in line["words"]]}
                             for line in words.lines(heard[asset["id"]], began, ended, props["caption_style"], pieces.get(asset["id"], ()))]
                    splits, hides = ([((one["first"] - done) * 1000 / FPS, (one["last"] - done) * 1000 / FPS) for one in layers if which(one)]
                                     for which in (lambda one: one["place"] == "Top", lambda one: not one["captions"]))
                    spoken = lines and _captions(page, tmp, n, lines, count / FPS, props, splits, hides)
                follow = None
                if props["fit"] == "follow" and asset["id"] in looks:
                    start = c["in_ms"] / 1000
                    follow = frame.from_here(framing.camera(looks[asset["id"]], SIZES[doc["ratio"]]),
                                             start, start + count / FPS)
                sound = path if asset["kind"] == "video" or (
                    asset["kind"] == "audio" and asset["id"] not in record["silenced"]) else None
                over = []  # (layer, first frame in this clip, frames, frames of it already shown)
                for one in layers:
                    a, b = max(one["first"], done), min(one["last"], done + count)
                    if a < b:
                        over.append((one, a - done, b - a, a - one["first"]))
                masks = {}
                if cuts and asset["kind"] == "video":
                    for k, (one, first, lasts, _) in enumerate(over):
                        if one["behind"]:
                            try:  # without a cut-out the graphic is in front, as any other
                                masks[k] = cutout.mask(folder, asset, path, c["in_ms"] / 1000, first, lasts, _look(path),
                                                       lambda share, done=done: tell(done / total * 0.95))
                            except Cancelled:
                                raise
                            except Exception as e:
                                print(f"The speaker was not cut out: {e}", file=sys.stderr)
                segment = tmp / f"{n:04}.mkv"
                ends = [not (beside and beside["asset_id"] == c["asset_id"] and beside[theirs] == c[ours])
                        for beside, theirs, ours in ((clips[n - 1] if n else None, "out_ms", "in_ms"),
                                                     (clips[n + 1] if n + 1 < len(clips) else None, "in_ms", "out_ms"))]
                _segment(segment, c, count, props, still, path, sound, title, rise, width, height, preset, quality,
                         lambda share, done=done, count=count: tell((done + share * count) / total * 0.95), spoken, follow,
                         over, ends, (clips[n - 1], looks) if jumps(n) else None, jumps(n + 1), mark,
                         style.grade(doc.get("style", "calm")), masks, doc.get("style") == "collage",
                         _rec(page, tmp, n, done, count) if doc.get("style") == "camcorder" else None)
                segments.append(segment)
                done += count
        finally:
            browser.close()
    listed = tmp / "segments.txt"
    listed.write_text("".join(f"file '{s.name}'\n" for s in segments), "utf-8")
    video = tmp / "video.mp4"
    # Everything above is at the usual speed, so the words and graphics stay in time; a song is not slowed.
    speed = style.speed(doc.get("style", "calm"))
    lasts = total / FPS / speed
    spoken, slower = ("[0:a]", "") if speed == 1 else (
        "[slow]", f"[0:a]atempo={speed},apad,atrim=end_sample={round(lasts * RATE)}[slow]")
    music, mix = [], ["-filter_complex", f"{slower};[slow]anull[a]", "-map", "[a]"] if slower else ["-map", "0:a"]
    for song in projects.track(doc, "music"):
        if song["asset_id"] in record["silenced"]:
            continue
        asset, path = sources[song["asset_id"]]
        stop = min(lasts, (asset["duration_ms"] - song["in_ms"]) / 1000)  # it does not loop
        fade = min(projects.SONG_FADE_MS / 1000, stop)
        music = ["-ss", song["in_ms"] / 1000, "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file",
                 "-i", path]
        mix = ["-filter_complex", f"{slower + ';' if slower else ''}[1:a:0]aresample={RATE}:async=1:first_pts=0,aformat=channel_layouts=stereo,"
               f"volume={song['volume'] / 100},atrim=end={stop},afade=t=out:st={stop - fade}:d={fade},apad,"
               f"atrim=end_sample={round(lasts * RATE)}[song];"
               f"{spoken}[song]amix=inputs=2:duration=first:normalize=0[a]", "-map", "[a]"]  # the speech stays as loud
    if "size" not in record:  # stills have no sound to even out
        mix = _evened(["-f", "concat", "-i", listed, *music], mix)
    clip._ffmpeg("-f", "concat", "-i", listed, *music, "-map", "0:v", *mix, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", *clip.CLEAN,
                 # after CLEAN, whose own filter it repeats: ffmpeg takes only the last -bsf:v
                 *(["-bsf:v", "filter_units=remove_types=6,"
                    f"setts=pts=PTS/{speed}:dts=DTS/{speed}:duration=DURATION/{speed}"] if slower else []), video)
    return video


def _evened(inputs, mix):
    """mix with one steady change of volume that makes the whole as loud as posts usually are (LOUD).

    What the author set between clips and music stays. Near silence is left alone: there is only noise to raise."""
    graph, out = (mix[1] + ";", "[a]") if mix[0] == "-filter_complex" else ("", "[0:a]")
    said = subprocess.run([find_ffmpeg(), "-hide_banner", "-nostats", *map(str, inputs), "-filter_complex",
                           f"{graph}{out}ebur128[heard]", "-map", "[heard]", "-f", "null", "-"],
                          capture_output=True).stderr.decode(errors="replace")
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", said)
    if not found or float(found[-1]) < -50:
        return mix
    gain = min(MOST_GAIN, LOUD - float(found[-1]))
    return ["-filter_complex", f"{graph}{out}volume={gain:.1f}dB,alimiter=limit=0.8:level=disabled,"
            f"aresample={RATE}[even]", "-map", "[even]"]


def _look(path):
    """(width, height, has sound, colour fix filters, YUV matrix to assume) of a recording."""
    streams = projects._ffprobe(path, "-format_whitelist", voice.FORMATS)["streams"]
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    sound = any(s["codec_type"] == "audio" for s in streams)
    if not video:
        return 0, 0, sound, "", None
    width, height = recording.shape(path)
    if video.get("color_transfer") in ("arib-std-b67", "smpte2084"):  # HDR, as clip.make_base does it
        return width, height, sound, ("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=mobius,"
                                      "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,"), None
    # A browser takes an untagged HD picture as bt709; ffmpeg would take it as bt601.
    untagged = video.get("color_space") in (None, "unknown")
    return width, height, sound, "", "bt709" if untagged and height >= 720 else None


def _colours(p):
    """The CSS filters brightness, contrast and saturate, in that order, on RGB."""
    b, c, s = p["brightness"] / 100, p["contrast"] / 100, p["saturation"] / 100
    out = ""
    if b != 1 or c != 1:
        value = f"clip((clip(val*{b},0,255)-127.5)*{c}+127.5,0,255)"
        out += f",lutrgb=r='{value}':g='{value}':b='{value}'"
    if s != 1:
        r, g, blue = 0.213 * (1 - s), 0.715 * (1 - s), 0.072 * (1 - s)
        out += (f",colorchannelmixer=rr={r + s}:rg={g}:rb={blue}:gr={r}:gg={g + s}:gb={blue}"
                f":br={r}:bg={g}:bb={blue + s}")
    return out


def _framed(props, wide, high, width, height, fix, matrix, follow, mask=False):
    """The filters that lay a recording out on the canvas with the look of its clip, or the mask of it in the same place."""
    fit = (min if props["fit"] == "contain" else max)(width / wide, height / high) * props["scale"] / 100
    w, h = max(1, round(wide * fit)), max(1, round(high * fit))
    convert = f":in_color_matrix={matrix}" if matrix else ""
    across = ""  # ffmpeg centres the crop unless told where
    if follow:
        w, h = w + w % 2, h + h % 2
        across = f":x='{frame.crop(follow)}'"
    # start_time: a seek can land just after a frame, and the gap before the next one would show the background
    return ((f"scale={w}:{h},setsar=1,format=gbrp," if mask else
             f"fps={FPS}:start_time=0,{fix}scale={w}:{h}{convert},setsar=1,format=gbrp{_colours(props)},") +
            f"crop={min(w, width)}:{min(h, height)}{across}")


def _there(one, began, n="n"):
    """How far a "Top" layer that begins at frame `began` has come in, from 0 to 1, as ffmpeg works it out for frame n."""
    length, steps = one["last"] - one["first"], projects.EASE + 1
    edges = [*([f"({n}-({began})+1)/{steps}"] if one["ease"][0] else []), *([f"({began}+{length}-{n})/{steps}"] if one["ease"][1] else [])]
    if not edges:
        return "1"
    share = "1"
    for edge in edges:
        share = f"min({share},{edge})"
    share = f"max(0,{share})"
    return f"({share}*{share}*(3-2*{share}))"


def _segment(out, c, count, props, still, path, sound, title, rise, width, height, preset, quality, tell, spoken=None,
             follow=None, over=(), ends=(False, False), left=None, jumps=False, mark=None, grade="", masks={}, edge=False, rec=None):
    """ends: whether the sound begins and stops here, rather than running on from and into the clips beside it.
    left: (the clip before, where the speaker is) at a jump cut: its sound, and its picture when the cut is soft, run on
    for a moment under this one. jumps: whether the next cut is one too, and so takes care of the end of this sound.
    masks: {index in over: a mask of the speaker on exactly its frames}, for a layer they stand in front of. edge: cut out
    of paper, with a white border."""
    seconds, start = count / FPS, c["in_ms"] / 1000
    safe = ["-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file"]
    inputs, graph, source = [], [], None
    base = "base"

    def add(*args):
        inputs.append(args)
        return len(inputs) - 1

    if path and (not still or sound):
        source = add("-ss", start, *safe, "-i", path)
        wide, high, has_sound, fix, matrix = _look(path)
        if not has_sound:
            sound = None
    if still:
        picture = add("-loop", 1, "-framerate", FPS, "-i", still)
        graph.append(f"[{picture}:v]format=rgb24,crop={width}:{height}:0:0[base]")
    else:
        graph.append(f"color=c=0x{props['background'][1:]}:s={width}x{height}:r={FPS},format=rgb24[back]")
        shown = _framed(props, wide, high, width, height, fix, matrix, follow)
        graph.append(f"[{source}:v:0]{shown}[pic]")
        graph.append("[back][pic]overlay=(W-w)/2:(H-h)/2:format=rgb[base]")
        if left and props["join"] == "Soft" and left[0]["out_ms"] < c["in_ms"]:  # so there is more of it to show
            before, looks = left
            theirs = {**projects.DEFAULT_PROPS, **before["props"]}
            went = before["out_ms"] / 1000
            move = theirs["fit"] == "follow" and looks.get(before["asset_id"])
            move = frame.from_here(framing.camera(move, (width, height)), went, went + BLEND / FPS) if move else None
            old = add("-ss", went, "-t", (BLEND + 1) / FPS, *safe, "-i", path)
            graph.append(f"color=c=0x{theirs['background'][1:]}:s={width}x{height}:r={FPS}:d={BLEND / FPS},format=rgb24[behind]")
            graph.append(f"[{old}:v:0]{_framed(theirs, wide, high, width, height, fix, matrix, move)}[gone]")
            graph.append(f"[behind][gone]overlay=(W-w)/2:(H-h)/2:format=rgb,format=gbrap,"
                         f"colorchannelmixer=aa={BLEND / (BLEND + 1)},fade=t=out:s=0:n={BLEND + 1}:alpha=1[going]")
            graph.append(f"[base][going]overlay=0:0:format=rgb:eof_action=pass:enable='lt(n,{BLEND})'[blended]")
            base = "blended"
    if grade:  # the style's look on the footage, under the graphics and the words
        graph.append(f"[{base}]{grade},format=rgb24[graded]")
        base = "graded"
    last = base
    split = ""
    for one, first, frames, shown in over:
        if one["place"] == "Top":
            there = f"between(n,{first},{first + frames - 1})*{_there(one, first - shown)}"
            split = f"max({split},{there})" if split else there
    if split:  # the picture moves down under a "Top" layer, on the layer's own frames, and loses its bottom
        down = round(projects.SPLIT * height)
        graph.append(f"[{last}]pad={width}:{height + down}:0:{down}:color=0x{props['background'][1:]},"
                     f"crop={width}:{height}:0:'{down}*(1-{split})':exact=1[split]")
        last = "split"
    if masks:
        graph.append(f"[{last}]split={len(masks) + 1}[plain]" + "".join(f"[speaker{k}]" for k in masks))
        last = "plain"
    for k, (one, first, frames, shown) in enumerate(over):
        x, y, w, h = one["box"]
        if one["place"] == "Top":
            # the n of overlay is one ahead of the n of crop
            y = f"'{y}-{h}*(1-{_there(one, first - shown, f'round(t*{FPS})')})'"
        if one["still"]:
            i = add("-loop", 1, "-framerate", FPS, "-i", one["still"])
            graph.append(f"[{i}:v]format=rgba[layer{k}]")
        else:
            across_, down_, _, hdr, assumed = one["look"]
            # Seek whole frames from in_ms, a second early, so the parts either side of a cut share one frame grid.
            back = max(0, shown - FPS)
            if one["ends"] is not None:
                back = min(back, max(0, int((one["ends"] - one["start"] - 1) * FPS)))
            i = add("-ss", one["start"] + back / FPS, *safe, "-i", one["path"])
            across_ //= 2 if one["alpha"] else 1
            fit = max(w / across_, h / down_)
            convert = f":in_color_matrix={assumed}" if assumed else ""
            sized = f"scale={max(w, round(across_ * fit))}:{max(h, round(down_ * fit))}"
            # tpad holds the last frame of a video that ends early
            timed = (f"[{i}:v:0]fps={FPS}:start_time=0,tpad=stop=-1:stop_mode=clone,trim=start_frame={shown - back},"
                     f"setpts=PTS-STARTPTS+{first},")
            if one["alpha"]:  # the left half is the colour, the right the alpha; as RGB both are full range
                graph.append(f"{timed}scale=in_color_matrix=bt709:in_range=tv,format=gbrp,split[colour{k}][grey{k}]")
                graph.append(f"[colour{k}]crop=iw/2:ih:0:0,{sized},setsar=1,format=gbrp,crop={w}:{h}[paint{k}]")
                graph.append(f"[grey{k}]crop=iw/2:ih:iw/2:0,{sized},setsar=1,format=gbrp,crop={w}:{h},split[by{k}][same{k}]")
                # Made straight by hand (colour over alpha): whether ffmpeg knows "premultiplied" differs between versions.
                graph.append(f"[paint{k}][by{k}]blend=all_mode=divide[straight{k}]")
                graph.append(f"[same{k}]extractplanes=g[mask{k}]")
                graph.append(f"[straight{k}][mask{k}]alphamerge[layer{k}]")
            elif one["place"] == "Full" and any(one["ease"]):  # it dissolves, counted from its own first frame
                gone = one["last"] - one["first"] - projects.EASE - back
                fades = (f",fade=t=in:s=0:n={projects.EASE}:alpha=1" if one["ease"][0] and not back else "") + (
                    f",fade=t=out:s={max(0, gone)}:n={projects.EASE}:alpha=1" if one["ease"][1] else "")
                whole, cut = timed.split("trim=")
                graph.append(f"{whole}{hdr}{sized}{convert},setsar=1,format=gbrap,crop={w}:{h}{fades},trim={cut.rstrip(',')}[layer{k}]")
            else:
                graph.append(f"{timed}{hdr}{sized}{convert},setsar=1,format=gbrp,crop={w}:{h}[layer{k}]")
        graph.append(f"[{last}][layer{k}]overlay={x}:{y}:format=rgb:enable='between(n,{first},{first + frames - 1})'"
                     f"[under{k}]")
        last = f"under{k}"
        if k in masks:  # the speaker again, on top of it: laid out as the picture was, outline and all
            i = add(*safe, "-i", masks[k])
            graph.append(f"color=c=black:s={width}x{height}:r={FPS},format=gbrp[dark{k}]")
            graph.append(f"[{i}:v]setpts=PTS-STARTPTS+{first}/{FPS}/TB,"
                         f"{_framed(props, wide, high, width, height, fix, matrix, follow, mask=True)}[cut{k}]")
            graph.append(f"[dark{k}][cut{k}]overlay=(W-w)/2:(H-h)/2:format=rgb[outline{k}]")
            if split:
                graph.append(f"[outline{k}]pad={width}:{height + down}:0:{down}:color=black,"
                             f"crop={width}:{height}:0:'{down}*(1-{split})':exact=1[moved{k}]")
            grey = f"[{'moved' if split else 'outline'}{k}]format=gbrp,extractplanes=g"
            shows = f"overlay=0:0:format=rgb:enable='between(n,{first},{first + frames - 1})'"
            if edge:  # blurred and hardened again, the outline grows by about the blur
                blur = height / 80
                graph.append(f"{grey},lut=y='clip((val-150)*4,0,255)',split[grey{k}][wider{k}]")  # cut with scissors: no smoke
                graph.append(f"[wider{k}]gblur=sigma={blur:.1f},lut=y='clip((val-16)*20,0,255)'[border{k}]")
                graph.append(f"color=c=0xFBF8F1:s={width}x{height}:r={FPS},format=gbrp[paper{k}]")
                graph.append(f"[paper{k}][border{k}]alphamerge[sheet{k}]")
                graph.append(f"[{last}][sheet{k}]{shows}[lined{k}]")
                last = f"lined{k}"
            else:
                graph.append(f"{grey}[grey{k}]")
            graph.append(f"[speaker{k}]format=gbrp[whole{k}]")
            graph.append(f"[whole{k}][grey{k}]alphamerge[front{k}]")
            graph.append(f"[{last}][front{k}]{shows}[stood{k}]")
            last = f"stood{k}"
    if title:
        layer = add("-loop", 1, "-framerate", FPS, "-i", title)
        fade, y = "", "0"
        if props["motion"] != "None":
            f = props["fade_ms"] / 1000
            # A clip shorter than two fades never reaches full strength, as min(t, length - t) / fade says.
            d, peak = min(f, seconds / 2), min(1, seconds / (2 * f))
            fade = (f",colorchannelmixer=aa={peak},fade=t=in:st=0:d={d}:alpha=1,"
                    f"fade=t=out:st={seconds - d}:d={d}:alpha=1")
            if props["motion"] == "Rise":
                y = f"'{rise}*(1-max(0,min(1,min(t/{f},({seconds}-t)/{f}))))'"
        graph.append(f"[{layer}:v]format=rgba{fade}[words]")
        graph.append(f"[{last}][words]overlay=0:{y}:format=rgb[named]")
        last = "named"
    if spoken:
        layer = add("-f", "concat", "-safe", 0, "-i", spoken)
        graph.append(f"[{layer}:v]fps={FPS},format=rgba[spoken]")
        # a layer may hide the captions, on exactly its own frames
        hidden = "+".join(f"between(n,{first},{first + frames - 1})"
                          for one, first, frames, _ in over if not one["captions"])
        hide = f":enable='not({hidden})'" if hidden else ""
        graph.append(f"[{last}][spoken]overlay=0:0:format=rgb:eof_action=repeat{hide}[heard]")
        last = "heard"
    if rec:
        layer = add("-f", "concat", "-safe", 0, "-i", rec)
        graph.append(f"[{layer}:v]fps={FPS},format=rgba[timer]")
        graph.append(f"[{last}][timer]overlay=0:0:format=rgb:eof_action=repeat[timed]")
        last = "timed"
    if mark:
        layer = add("-loop", 1, "-framerate", FPS, "-i", mark)
        graph.append(f"[{last}][{layer}:v]overlay=0:0:format=rgb[marked]")
        last = "marked"
    graph.append(f"[{last}]scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[v]")
    samples = count * RATE // FPS
    if sound:
        heard = f"aresample={RATE}:async=1:first_pts=0,aformat=channel_layouts=stereo,volume="
        graph.append(f"[{source}:a:0]{heard}{props['volume'] / 100},apad,atrim=end_sample={samples}"
                     + (f",afade=t=in:d={ACROSS if left else SOFT}" if ends[0] else "")
                     + (f",afade=t=out:st={max(0, seconds - SOFT)}:d={SOFT}" if ends[1] and not jumps else "") + "[own]")
        if left:
            theirs = {**projects.DEFAULT_PROPS, **left[0]["props"]}
            old = add("-ss", left[0]["out_ms"] / 1000, "-t", ACROSS, *safe, "-i", path)
            graph.append(f"[{old}:a:0]{heard}{theirs['volume'] / 100},afade=t=out:d={ACROSS},apad,atrim=end_sample={samples}[tail]")
            graph.append("[own][tail]amix=inputs=2:duration=first:normalize=0[a]")
        else:
            graph.append("[own]anull[a]")
    else:
        graph.append(f"anullsrc=r={RATE}:cl=stereo,atrim=end_sample={samples}[a]")
    recording._run([*(a for one in inputs for a in one), "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]",
                    "-frames:v", count, "-c:v", "libx264", "-preset", preset, "-crf", quality, "-r", FPS,
                    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-c:a", "pcm_s16le", out], seconds, tell)
