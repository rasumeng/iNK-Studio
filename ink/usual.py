"""The author's usual look for edited videos, chosen once in Settings and given to every new recording.

It is only where a new video starts: each one can still be changed. None leaves the choice to the studio."""

import json
from pathlib import Path

from ink import clip

FILE = "usual.json"  # in the jobs folder
STUDIO = {"style": None, "captions": True, "place": "low", "fill": True, "minute": False}  # minute: only clips that last over a minute


def load(root):
    try:
        return _clean(json.loads((Path(root) / FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError):  # not chosen yet, or damaged: a new video must still work
        return dict(STUDIO)


def save(root, changes):
    from ink import jobs
    if not isinstance(changes, dict):
        raise ValueError("the usual look has the wrong type")
    look = _clean({**load(root), **changes})
    jobs._write(Path(root) / FILE, jobs._dump(look))
    return look


def _clean(look):
    if not isinstance(look, dict) or set(look) - set(STUDIO):
        raise ValueError("unknown setting in the usual look")
    look = {**STUDIO, **look}
    if look["style"] is not None and look["style"] not in list(clip.STYLES):
        raise ValueError(f"style must be one of: {', '.join(clip.STYLES)}")
    if look["place"] not in ("low", "high") or not all(isinstance(look[k], bool) for k in ("captions", "fill", "minute")):
        raise ValueError("the usual look has the wrong type")
    return look


def options(root):
    """What differs from the studio's own way: (clip settings, fill)."""
    look = load(root)
    return {k: look[k] for k in ("style", "captions", "place") if look[k] != STUDIO[k]}, look["fill"]
