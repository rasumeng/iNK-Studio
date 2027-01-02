"""Where the speaker is in a project's video, so that a clip can follow them (ink/frame.py).

The looks are kept in <project>/words/<asset id>.framing.json; the moves for a ratio are worked out when read.
In a long recording only the stretches the timeline uses are looked through."""

import sys
import tempfile
from pathlib import Path

from ink import clip, frame, jobs, projects, recording, voice, words

AROUND = 20  # seconds on both sides of a stretch, so that a clip can be made a little longer without another look
PIECE = 300  # seconds the view is worked out for at a time: frame.camera follows less closely the more there is to follow

MISSING = "this laptop cannot look for faces yet: install the voice extra, then restart the studio"


def cached(root, project_id, asset):
    found = words._kept(words._file(root, project_id, asset, ".framing"), asset)
    return found and found["track"]


def _wanted(root, project_id, asset, doc=None):
    """[[start, end]] in seconds: what has to be looked through for doc, or for the timeline as it was last saved."""
    long = asset["duration_ms"] / 1000
    if long <= recording.PLAIN:
        return [[0, long]]
    doc, out = doc or projects._latest(projects._folder(root, project_id)), []
    for c in sorted((c for c in projects.track(doc, "sequence") if c["asset_id"] == asset["id"]), key=lambda c: c["in_ms"]):
        start, end = max(0, c["in_ms"] // 1000 - AROUND), min(long, c["out_ms"] / 1000 + AROUND)
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out or [[0, long]]


def _missing(found, wanted):
    """The stretches that were not looked through yet. A clip may have become longer, but not past what was seen."""
    if not found or "seen" not in found:  # all of it was
        return [] if found else wanted
    return [[a, b] for a, b in wanted if not any(c <= max(0, a + AROUND) and b - AROUND <= d for c, d in found["seen"])]


def _track(path, start, end, size, tell):
    """frame.track of one stretch, with times from the start of the recording."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        part = Path(tmp) / "part.mkv"  # small, with only the pictures that are looked at
        clip._ffmpeg("-ss", start, "-t", end - start, "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file",
                     "-i", path, "-map", "0:v:0", "-vf", f"fps={1 / frame.EVERY},scale=-2:'min({frame.SIDE},ih)'",
                     "-c:v", "libx264", "-preset", "ultrafast", "-crf", 18, part)
        found = frame.track(part, end - start, size, tell, laid_out=False)
    return [[at + start, x, other] for at, x, other in found["looks"]]


def camera(track, shape):
    """frame.camera, a few minutes at a time."""
    if "seen" not in track:
        return frame.camera(track, shape)
    moves = []
    for start, end in track["seen"]:
        while start < end:
            looks = [look for look in track["looks"] if start <= look[0] < min(end, start + PIECE)]
            if looks:
                first, *rest = frame.camera({"size": track["size"], "looks": looks}, shape)
                moves += [(start if moves else 0.0, first[1]), *rest]
            start += PIECE
    return moves or [(0.0, 0.5)]


def find(root, config, project_id, asset, tell=lambda share: None, doc=None):
    """The looks of this video, made now if they were not before."""
    found = cached(root, project_id, asset)
    missing = _missing(found, _wanted(root, project_id, asset, doc))
    if not missing:
        return found
    folder = projects._folder(root, project_id)
    path = projects._media(root, config, folder, asset)
    size = path and recording.shape(path)
    if not size:
        raise ValueError("that media is missing")
    if asset["duration_ms"] / 1000 <= recording.PLAIN:
        found = frame.track(path, asset["duration_ms"] / 1000, size, tell, laid_out=False)
    else:
        looks, seen = {look[0]: look for look in (found or {"looks": []})["looks"]}, [*(found or {"seen": []})["seen"], *missing]
        done, total = 0, sum(b - a for a, b in missing)
        for a, b in missing:
            looks.update((look[0], look) for look in _track(path, a, b, size, lambda share: tell((done + share * (b - a)) / total)))
            done += b - a
        merged = []
        for a, b in sorted(map(list, seen)):
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        found = {"size": list(size), "looks": [looks[at] for at in sorted(looks)], "seen": merged}
    if not found["looks"]:
        raise RuntimeError("no picture could be read")
    (folder / "words").mkdir(exist_ok=True)
    jobs._write(words._file(root, project_id, asset, ".framing"), jobs._dump({"of": words._of(asset), "track": found}))
    return found


def start(root, config, project_id, asset, tell):
    """find as the worker runs it: its error is shown to the editor, so it holds no path."""
    try:
        find(root, config, project_id, asset, tell)
    except ValueError:
        raise
    except Exception as e:
        print(f"The speaker was not looked for: {e}", file=sys.stderr)
        raise ValueError("the laptop could not look for the speaker: see serve.log") from None


def view(root, project_id, asset, progress, ratio):
    """What the editor sees. progress is the worker's entry while it looks."""
    if asset["kind"] != "video":
        raise ValueError("only a video has a picture to follow")
    if ratio not in projects.RATIOS:
        raise ValueError(f"ratio must be one of: {', '.join(projects.RATIOS)}")
    across, down = map(int, ratio.split(":"))
    # With nothing at the sides to choose from, the middle is all there is, as sequence.render draws it.
    found = ({"size": [asset["width"], asset["height"]], "looks": [[0, 0.5, False]]}
             if asset["width"] and asset["width"] * down <= asset["height"] * across
             else cached(root, project_id, asset))
    if found and _missing(found, _wanted(root, project_id, asset)):
        found = None
    state = progress.get("state")
    state = "ready" if found else state if state in ("queued", "running", "error") else "none"
    moves = camera(found, (across, down)) if found else []
    return {"state": state, "share": progress.get("share") if state == "running" else None,
            "error": progress.get("error") if state == "error" else None,
            "found": bool(found) and any(x is not None for _, x, _ in found["looks"]),
            "ease_ms": round(frame.EASE * 1000), "jump": frame.JUMP,
            "moves": [[round(at * 1000), x] for at, x in moves]}
