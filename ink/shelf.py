"""The Videos page: every recording in the watched folders, what was made from each, and a picture of it.

The recordings are the author's own files and are only read. Pictures and lengths are cached in <jobs>/.thumbs."""

import hashlib
import json
from pathlib import Path

from ink import clip, jobs, recording, vault, voice


def _key(path):
    """Changes when the file does, so an old picture is never shown for a new video."""
    about = Path(path).stat()
    return hashlib.sha256(f"{path}|{about.st_size}|{about.st_mtime_ns}".encode()).hexdigest()[:24]


def _cached(root, key):
    try:
        return json.loads((Path(root) / ".thumbs" / f"{key}.json").read_text(encoding="utf-8"))["seconds"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def seconds(root, path):
    """How long the video is, or None if the studio cannot read it."""
    key = _key(path)
    known = _cached(root, key)
    if known is None:
        try:
            known = clip.probe(path)["seconds"]
        except ValueError:
            return None
        cache = Path(root) / ".thumbs"
        cache.mkdir(exist_ok=True)
        (cache / f"{key}.json").write_text(json.dumps({"seconds": known}), encoding="utf-8")
    return known


def picture(root, path):
    """A small JPEG of the video, or None."""
    out = Path(root) / ".thumbs" / f"{_key(path)}.jpg"
    if not out.is_file():
        long = seconds(root, path)
        if long is None:
            return None
        tmp = out.with_suffix(".tmp.jpg")
        try:  # a little way in, past a black first frame
            clip._ffmpeg("-ss", min(3, long / 4), "-format_whitelist", voice.FORMATS,
                         "-protocol_whitelist", "file", "-i", path, "-frames:v", 1, "-vf", "scale=480:-2",
                         "-map_metadata", "-1", tmp)
            tmp.replace(out)
        except (OSError, RuntimeError, ValueError):
            tmp.unlink(missing_ok=True)
            return None
    return out


def listing(root, vroot, config, busy):
    """Every video, newest first, with what was made from it. busy: the slugs being worked on now.

    state: "new" (nothing made), "working", "started" (a post, no clips yet), "clips", "posted"."""
    made, children = {}, {}
    for job in jobs._job_dirs(root):
        try:
            data = jobs.read_job(job)
        except (OSError, ValueError):
            continue
        if data.get("content_type") != jobs.CLIP:
            continue
        row = {"slug": job.name, "title": data["title"]}
        if data.get("from"):
            children.setdefault(data["from"], []).append({**row, "kind": "clip"})
        elif data.get("file"):
            found = (job / "finds.json").is_file() and not data["clip"].get("part")
            made.setdefault(data["file"], []).append({**row, "kind": "recording", "found": found})
    posted = {v.get("source_job") for v in vault.list_items(vroot) if v.get("posted")}
    rows = []
    for video in recording.videos(config):
        path = recording.path_of(config, video["id"])
        posts = []
        for job in made.get(str(path.resolve()), []):
            posts += [job, *children.get(job["slug"], [])]
        slugs = {p["slug"] for p in posts}
        if slugs & busy:
            state = "working"
        elif slugs & posted:
            state = "posted"
        elif any(p["kind"] == "clip" or p.get("found") for p in posts):
            state = "clips"
        else:
            state = "started" if posts else "new"
        try:
            long = _cached(root, _key(path))
        except OSError:
            continue  # gone since it was listed
        rows.append({**video, "seconds": long, "state": state,
                     "made": [{k: p[k] for k in ("slug", "title", "kind")} for p in posts]})
    return rows
