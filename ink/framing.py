"""Where the speaker is in a project's video, so that a clip can follow them (ink/frame.py).

The looks are kept in <project>/words/<asset id>.framing.json; the moves for a ratio are worked out when read."""

import sys

from ink import frame, jobs, projects, recording, words

MISSING = "this laptop cannot look for faces yet: install the voice extra, then restart the studio"


def cached(root, project_id, asset):
    found = words._kept(words._file(root, project_id, asset, ".framing"), asset)
    return found and found["track"]


def find(root, config, project_id, asset, tell=lambda share: None):
    """The looks of this video, made now if they were not before."""
    found = cached(root, project_id, asset)
    if found:
        return found
    folder = projects._folder(root, project_id)
    path = projects._media(root, config, folder, asset)
    size = path and recording.shape(path)
    if not size:
        raise ValueError("that media is missing")
    found = frame.track(path, asset["duration_ms"] / 1000, size, tell, laid_out=False)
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
    state = progress.get("state")
    state = "ready" if found else state if state in ("queued", "running", "error") else "none"
    moves = frame.camera(found, (across, down)) if found else []
    return {"state": state, "share": progress.get("share") if state == "running" else None,
            "error": progress.get("error") if state == "error" else None,
            "found": bool(found) and any(x is not None for _, x, _ in found["looks"]),
            "ease_ms": round(frame.EASE * 1000), "jump": frame.JUMP,
            "moves": [[round(at * 1000), x] for at, x in moves]}
