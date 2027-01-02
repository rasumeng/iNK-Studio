"""Free songs that fit what a project says, from Kevin MacLeod's own catalogue (incompetech.com).

Every song there is under Creative Commons: By Attribution 4.0, which allows videos that earn money as long as the
song is credited. So only a song with that licence is offered, and its credit is saved with it. The catalogue is made
for programs to read. Nothing about the project leaves the laptop: the whole list is downloaded and chosen from here.
"""

import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from ink import extras, jobs, llm, projects, sequence, voice, words
from ink.reel import find_ffmpeg

LIST = "https://incompetech.com/music/royalty-free/pieces.json"
SONGS = "https://incompetech.com/music/royalty-free/mp3-royaltyfree/"
LICENCE = "https://creativecommons.org/licenses/by/4.0/"
KEEP = 7 * 24 * 3600  # new songs come a few times a year
MAX_SONG = 60_000_000
HEARD = 30  # songs kept on the laptop after listening
PAGE = 8
UNDER = 18  # LU the music stays below the speech
LOWEST = 3
MOODS = {  # mood: what the catalogue calls it
    "Hopeful": ("Uplifting", "Bright"), "Calm": ("Calming", "Relaxed"), "Playful": ("Bouncy", "Humorous", "Bright"),
    "Driven": ("Driving", "Grooving", "Uplifting"), "Thoughtful": ("Calming", "Somber", "Mystical"),
    "Dramatic": ("Epic", "Intense", "Suspenseful"),
}
HEAVY = {"Dark", "Eerie", "Unnerving", "Aggressive", "Mysterious", "Somber", "Humorous", "Intense", "Suspenseful", "Action"}
WORDED = {"reflective": "Thoughtful", "weary": "Calm", "lost": "Thoughtful", "grief": "Thoughtful", "love": "Calm",
          "longing": "Thoughtful", "faith": "Hopeful", "hopeful": "Hopeful", "angry": "Dramatic"}  # extras.moods
NOT_UNDER_SPEECH = {"9", "10", "15", "20", "23"}  # holiday, horror, polka, silent film, stings
_lock = threading.Lock()
_moods = {}  # what the model said, by the words it read


def _get(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "local-studio/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("that song is too large")
    return data


def _folder(root):
    folder = Path(root) / ".music"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _write(path, data):
    """Whole or not at all."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".tmp-", delete=False) as f:
        f.write(data)
    jobs.replace(f.name, path)


def _song(row):
    """One song of the catalogue as the studio uses it, or None when it cannot be offered."""
    try:
        h, m, s = map(int, row["length"].split(":"))
        if row["license"] != LICENCE or not row["url"].startswith(SONGS) or not row["credit"].strip():
            return None
        return {"id": hashlib.sha256(row["filename"].encode()).hexdigest()[:16], "title": row["title"], "url": row["url"],
                "seconds": h * 3600 + m * 60 + s, "bpm": int(row["bpm"] or 0), "genre": row["genre"],
                "feel": [f.strip() for f in (row["feel"] or "").split(",") if f.strip()],
                "instruments": [i.strip() for i in (row["instruments"] or "").split(",") if i.strip()],
                "credit": row["credit"].strip()[:500], "new": row["uploaded"] or ""}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def catalogue(root):
    """Every song that may be offered. Without the internet the list saved last is used."""
    path = _folder(root) / "pieces.json"
    with _lock:
        if not path.is_file() or time.time() - path.stat().st_mtime > KEEP:
            try:
                data = _get(LIST, 20_000_000)
                if not any(_song(row) for row in json.loads(data)):
                    raise ValueError("no songs in it")
                _write(path, data)
            except (OSError, ValueError, TypeError):
                if not path.is_file():
                    raise ValueError("could not reach the music library: check the laptop's internet") from None
        rows = json.loads(path.read_text("utf-8"))
    return [song for row in rows if (song := _song(row))]


def _find(root, song_id):
    song = next((s for s in catalogue(root) if s["id"] == song_id), None)
    if not song:
        raise LookupError("there is no such song")
    return song


def file(root, song_id):
    """(path, song) of a song on the laptop, downloaded now if it was not before."""
    song = _find(root, song_id)
    path = _folder(root) / f"{song['id']}.mp3"
    if not path.is_file():
        try:
            data = _get(song["url"], MAX_SONG)
        except OSError:
            raise ValueError("could not download that song: check the laptop's internet") from None
        _write(path, data)
        for old in sorted(path.parent.glob("*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True)[HEARD:]:
            try:
                old.unlink()
            except OSError:  # it is being played
                pass
    else:
        os.utime(path)
    return path, song


def _said(root, project_id, doc):
    """The words the project's video says, in order, as far as they were heard already."""
    assets = {a["id"]: a for a in projects._assets(projects._folder(root, project_id))}
    out, seen = [], {}
    for c in projects.track(doc, "sequence"):
        asset = assets.get(c["asset_id"])
        if c["props"].get("text"):
            out.append(c["props"]["text"])
        if asset and asset["kind"] in ("video", "audio"):
            if asset["id"] not in seen:
                seen[asset["id"]] = words.cached(root, project_id, asset) or []
            out += [w for w, at in seen[asset["id"]] if c["in_ms"] <= at < c["out_ms"]]
    return " ".join(out)


def mood(text, model):
    """(mood, whether the local model chose it)."""
    text = " ".join(text.split()[:700])
    key = hashlib.sha256(f"{model}\n{text}".encode()).hexdigest()
    if text and model and key not in _moods:
        chosen = llm.music_mood(text, list(MOODS), model)
        if chosen:
            _moods[key] = chosen
    return (_moods[key], True) if key in _moods else (WORDED[extras.moods(text)[0]] if text else "Hopeful", False)


def _score(song, wanted, seconds):
    feel = set(song["feel"])
    points = sum(3 - n for n, f in enumerate(wanted) if f in feel) * 2
    points -= 3 * len(feel & (HEAVY - set(wanted)))
    points -= 4 * any(re.search(r"voice|choir|vocal", i, re.I) for i in song["instruments"])  # it would talk over the speech
    points -= 3 * (song["seconds"] < seconds)  # a song does not loop
    points += 60 <= song["bpm"] <= 130
    return points


def suggest(root, config, project_id, chosen=None, page=1):
    """Songs for this project, the best first: {"mood", "moods", "by", "songs", "more"}."""
    if chosen is not None and chosen not in MOODS:
        raise ValueError(f"mood is one of {', '.join(MOODS)}")
    if not 1 <= page <= 20:
        raise ValueError("page is from 1 to 20")
    doc = projects.load(root, config, project_id)
    songs = [s for s in catalogue(root) if s["genre"] not in NOT_UNDER_SPEECH and s["seconds"] >= 20]
    text = "" if chosen else _said(root, project_id, doc)
    feel, model = (chosen, False) if chosen else mood(text, config.get("model", ""))
    seconds = sum(c["out_ms"] - c["in_ms"] for c in projects.track(doc, "sequence")) / 1000
    songs.sort(key=lambda s: s["new"], reverse=True)
    songs.sort(key=lambda s: _score(s, MOODS[feel], seconds), reverse=True)
    kinds = {}  # one of each family: the catalogue has the same waltz at four speeds
    for s in songs:
        kinds.setdefault(" ".join(s["title"].lower().split()[:2]), s)
    songs = list(kinds.values())
    shown = songs[(page - 1) * PAGE:page * PAGE]
    return {"mood": feel, "moods": list(MOODS), "by": "author" if chosen else "model" if model else "words" if text else "start",
            "songs": [{**{k: s[k] for k in ("id", "title", "seconds", "bpm", "feel", "instruments")},
                       "short": s["seconds"] < seconds, "url": f"/api/music/{s['id']}"} for s in shown],
            "more": page * PAGE < len(songs) and page < 20}


def _loudness(path, start=0.0, seconds=60.0):
    """LUFS of a stretch of a file, or None when it is silent or has no sound."""
    said = subprocess.run([find_ffmpeg(), "-hide_banner", "-nostats", "-ss", str(start), "-t", str(seconds),
                           "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file", "-i", str(path),
                           "-map", "0:a:0", "-af", "ebur128", "-f", "null", "-"], capture_output=True).stderr.decode(errors="replace")
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", said)
    return float(found[-1]) if found and float(found[-1]) > -60 else None


def volume(root, config, project_id, doc, song):
    """The volume at which this file stays under the speech of the project."""
    folder = projects._folder(root, project_id)
    assets = {a["id"]: a for a in projects._assets(folder)}
    spoken = [c for c in projects.track(doc, "sequence") if c["asset_id"] and assets[c["asset_id"]]["kind"] in ("video", "audio")
              and c["props"].get("volume", 100)]
    music = _loudness(song)
    if spoken and music is not None:
        c = max(spoken, key=lambda c: c["out_ms"] - c["in_ms"])
        path = projects._media(root, config, folder, assets[c["asset_id"]])
        speech = path and _loudness(path, c["in_ms"] / 1000, min(60, (c["out_ms"] - c["in_ms"]) / 1000))
        if speech:
            share = c["props"].get("volume", 100) * 10 ** ((speech - UNDER - music) / 20)
            return max(LOWEST, min(100, round(share)))
    return projects.SONG_VOLUME


def add(root, config, project_id, song_id):
    """Put a song into the project's files: {"asset", "volume"}. The author's page then lays it under the video."""
    doc = projects.load(root, config, project_id)
    path, song = file(root, song_id)
    there = next((a for a in doc["assets"] if a["source"].get("song") == song_id and a["status"] == "ok"), None)
    if not there:
        with tempfile.TemporaryDirectory(dir=root, prefix=".upload-", ignore_cleanup_errors=True) as tmp:
            copy = Path(tmp) / "asset"
            copy.write_bytes(path.read_bytes())
            there = projects.import_asset(root, config, project_id, copy, song["title"], page=song["url"],
                                          more={"song": song_id, "credit": song["credit"], "licence": LICENCE})
    return {"asset": there, "volume": volume(root, config, project_id, doc, path)}
