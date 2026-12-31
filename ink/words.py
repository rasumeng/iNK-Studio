"""What is said in a project's videos and sounds, heard on the laptop, for captions and for the AI editor.

Cached in <project>/words/<asset id>.json. These are the words as the speech model heard them: nothing rewrites them."""

import json

from ink import clip, jobs, projects, recording, voice


def _of(asset):
    """What the words belong to: an imported file never changes, the others say when they do."""
    return [asset.get(k) for k in ("digest", "size", "changed")]


def cached(root, project_id, asset):
    """[[word, start ms]] heard before, or None."""
    try:
        found = json.loads((projects._folder(root, project_id) / "words" / f"{asset['id']}.json").read_text("utf-8"))
        return found["words"] if found["of"] == _of(asset) else None
    except (OSError, ValueError, KeyError):
        pass
    if asset["source"]["type"] != "job":
        return None
    try:  # a studio recording was heard when it was made
        job = jobs.job_folder(root, asset["source"]["slug"])
        if jobs.read_job(job).get("source") != asset["digest"]:
            return None
        heard = json.loads((job / "heard.json").read_text(encoding="utf-8"))
        return [[word, round(start * 1000)] for word, start in heard["words"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def listen(root, config, project_id, asset):
    """[[word, start ms]] of a video or sound, heard now if it was not before. ValueError without the speech model."""
    found = cached(root, project_id, asset)
    if found is not None:
        return found
    folder = projects._folder(root, project_id)
    path = projects._media(root, config, folder, asset)
    if not path:
        raise ValueError("that media is missing")
    streams = projects._ffprobe(path, "-format_whitelist", voice.FORMATS)["streams"]
    sound = any(s["codec_type"] == "audio" for s in streams)
    heard = recording.hear(path, {"seconds": asset["duration_ms"] / 1000, "sound": sound})
    found = [[word, round(start * 1000)] for word, start in heard["words"]]
    (folder / "words").mkdir(exist_ok=True)
    jobs._write(folder / "words" / f"{asset['id']}.json", jobs._dump({"of": _of(asset), "words": found}))
    return found


def lines(words, in_ms, out_ms):
    """Caption lines for one stretch of a file: [{"text", "start_ms", "end_ms"}], counted from the stretch's start."""
    part = (round(in_ms * clip.FPS / 1000), round(out_ms * clip.FPS / 1000))
    made = clip.captions([[w, at / 1000] for w, at in words], [part], "clean")
    return [{"text": " ".join(line["words"]), "start_ms": round(line["times"][0] * 1000),
             "end_ms": round(line["end"] * 1000)} for line in made]
