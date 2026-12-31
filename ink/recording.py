"""Recordings longer than 10 minutes, up to 2 hours, and videos that are already on the laptop.

A long recording gets a light copy to look through, and is heard a few minutes at a time so that it fits in memory. Each
finished clip is drawn from the original, not from the light copy. ink/clip.py is hashed into every finished edited reel,
so what is new lives here and leaves those approved.
"""

import hashlib
import json
import hashlib
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from ink import clip, frame, voice
from ink.reel import find_ffmpeg

PLAIN = clip.MAX_SECONDS  # seconds; a longer recording is a long one
clip.MAX_SECONDS, clip.MAX_BYTES = 2 * 3600, 40_000_000_000  # set here, because editing clip.py un-approves finished reels
WHOLE = 30 * 60  # seconds one finished video may last
NEAR = 120  # seconds of talk on both sides that a clip of a long recording keeps, to move its start and end in
PIECE = (8 * 60, 10 * 60)  # seconds heard at a time, up to the quietest moment between these
DRAWN = 1  # part of what a video drawn from its original is made of: a new number un-approves those already made
ENDINGS = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
MOST_FILES = 500


def digest(path):
    """Tells one recording from another. All of it is read up to 2 GB; reading more would take minutes."""
    path = Path(path)
    size = path.stat().st_size
    with path.open("rb") as f:
        if size <= 2_000_000_000:
            return hashlib.file_digest(f, "sha256").hexdigest()
        found = hashlib.sha256(str(size).encode())
        for at in (0, size // 2, size - 8_000_000):
            f.seek(at)
            found.update(f.read(8_000_000))
        return found.hexdigest()


def shape(path):
    """(width, height) as it is shown, or None. A phone stores a vertical video lying down, with a note to turn it."""
    tool = Path(find_ffmpeg())
    done = subprocess.run([str(tool.with_name(tool.name.replace("ffmpeg", "ffprobe"))), "-v", "error",
                           "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file", "-select_streams", "v:0",
                           "-show_streams", "-of", "json", str(path)], capture_output=True)
    try:
        video = json.loads(done.stdout)["streams"][0]
        size = int(video["width"]), int(video["height"])
        wide, high = (int(n) for n in video.get("sample_aspect_ratio", "1:1").split(":"))
    except (KeyError, IndexError, ValueError):
        return None
    if wide and high:
        size = round(size[0] * wide / high), size[1]
    turned = any(abs(round(float(d.get("rotation", 0)))) % 180 == 90 for d in video.get("side_data_list", []))
    return size[::-1] if turned else size


def is_wide(path):
    """True when the picture does not fill a phone screen, by the same line clip.make_base draws."""
    size = shape(path)
    return bool(size) and size[1] <= 1.6 * size[0]


def fetch(original, out, tell=lambda share: None):
    """The video that stays where it is on the laptop, in the job folder too. It takes no space on the same drive."""
    original, tmp = Path(original), Path(out).with_name("source.tmp")
    if not original.is_file():
        raise ValueError("the video is no longer where it was: put it back, or add it again")
    try:
        return os.link(original, out)
    except OSError:  # another drive
        pass
    size, done = original.stat().st_size, 0
    if shutil.disk_usage(tmp.parent).free < size * 1.2:
        raise ValueError(f"the laptop needs {size / 1e9 * 1.2:.0f} GB of free space to work on this video")
    try:
        with original.open("rb") as source, tmp.open("wb") as copy:
            while part := source.read(16_000_000):
                copy.write(part)
                done += len(part)
                tell(done / size)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


def _run(args, seconds, tell):
    """ffmpeg for a job that takes minutes, saying how far it is."""
    with tempfile.TemporaryFile() as problems:
        with subprocess.Popen([find_ffmpeg(), "-v", "error", "-y", "-nostdin", "-progress", "pipe:1", *map(str, args)],
                              stdout=subprocess.PIPE, stderr=problems, text=True) as going:
            try:
                for line in going.stdout:
                    name, _, value = line.strip().partition("=")
                    if name == "out_time_us" and value.isdigit():
                        tell(min(1, int(value) / 1e6 / seconds))
            except BaseException:  # tell stops a cancelled render: ffmpeg must not run on
                going.kill()
                raise
        if going.returncode:
            problems.seek(0)
            raise RuntimeError("ffmpeg could not work with the video: "
                               + problems.read().decode(errors="replace").strip()[-300:])


def _picture(info, width, moves=None, wide=True):
    """The ffmpeg graph from any recording to a vertical picture this wide, laid out as clip.make_base does.

    With moves the picture fills the screen instead and follows the speaker (ink/frame.py)."""
    height, k = width * 16 // 9, width / clip.WIDTH
    sdr = ("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=mobius,"
           "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,") if info["hdr"] else ""
    # Made smaller before the colours are worked out, which is slow on a 4K picture.
    small = f"scale=w='if(gt(iw,ih),min(iw,{2 * width}),min(iw,{width}))':h=-2," if width < clip.WIDTH else ""
    start = f"[0:v:0]fps={clip.FPS},{small}{sdr}setsar=1"
    if moves is not None:
        return (f"{start},crop=w='floor(min(iw,ih*9/16)/2)*2':h=ih:x='{frame.crop(moves)}':y=0,"
                f"scale={width}:{height}:flags=lanczos,setsar=1,format=yuv420p[v]")
    if not wide:  # it covers the whole screen, so there is no back to blur
        return (f"{start},scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
                "setsar=1,format=yuv420p[v]")
    tall = "gt(ih/iw,1.6)"
    # In the light copy the blurred back changes twice a second, which nobody sees and which halves the work.
    slow, again = ("fps=2,", f",fps={clip.FPS}") if width < clip.WIDTH else ("", "")
    return (f"{start},split[a][b];"
            f"[a]{slow}scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
            f"scale=270:480,gblur=12,scale={width}:{height},eq=brightness=-0.12{again}[back];"
            f"[b]scale=w='if({tall},max({width},{height}*iw/ih),min({width},{900 * k}*iw/ih))':h=-2,"
            f"crop='min(iw,{width})':'min(ih,{height})'[front];"
            f"[back][front]overlay=(W-w)/2:'if(gt(h,{1200 * k}),(H-h)/2,{280 * k}+({700 * k}-min(h,{700 * k}))/2)',"
            "format=yuv420p[v]")


def _sound(info):
    return ["-map", "0:a:0", "-af", "aresample=async=1:first_pts=0", "-ac", 2, "-ar", 48000, "-c:a", "aac",
            "-b:a", "192k"] if info["sound"] else []


def make_light(source, out, tell=lambda share: None):
    """The whole recording as a small vertical video, to listen to, look through and preview."""
    info = clip.probe(source)
    tmp = Path(out).with_name("base.tmp.mp4")
    try:
        _run(["-hwaccel", "auto", "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file", "-i", source,
              "-filter_complex", _picture(info, 720, wide=is_wide(source)), "-map", "[v]", *_sound(info),
              "-c:v", "libx264", "-preset", "superfast", "-crf", 26, "-g", clip.FPS, *clip.CLEAN, tmp], info["seconds"], tell)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return info


def hear(base, info, tell=lambda share: None):
    """clip.hear, a few minutes at a time, cut where it is quiet so that no word is split."""
    if info["seconds"] <= PLAIN or not info["sound"]:
        return clip.hear(base, info)
    import numpy as np
    rate = voice.RATE
    words, quiet = [], []
    with tempfile.TemporaryDirectory() as tmp:
        whole = Path(tmp) / "all.raw"
        clip._ffmpeg("-i", base, "-map", "0:a:0", "-ac", 1, "-ar", rate, "-f", "s16le", whole)
        sound = np.memmap(whole, "<i2", mode="r")
        begin = 0
        while begin < len(sound):
            end = len(sound)
            if end - begin > PIECE[1] * rate:
                span = np.abs(sound[begin + PIECE[0] * rate:begin + PIECE[1] * rate].astype("float32"))
                block = rate // 2
                end = begin + PIECE[0] * rate + int(span[:len(span) // block * block].reshape(-1, block).mean(axis=1).argmin()) * block + block // 2
            piece = Path(tmp) / "piece.wav"
            with wave.open(str(piece), "wb") as f:
                f.setnchannels(1)
                f.setsampwidth(2)
                f.setframerate(rate)
                f.writeframes(sound[begin:end].tobytes())
            heard, at = clip.hear(piece, info), begin / rate
            words += [[w, round(t + at, 3)] for w, t in heard["words"]]
            for a, b in heard["quiet"]:
                a, b = round(a + at, 3), round(b + at, 3)
                if quiet and a - quiet[-1][1] < 0.05:  # the silence the pieces were cut in
                    quiet[-1][1] = b
                else:
                    quiet.append([a, b])
            begin = end
            tell(begin / len(sound))
        del sound  # Windows cannot remove the file while it is mapped
    return {"words": words, "quiet": quiet}


def nearby(heard, choices):
    """(heard, choices) for one clip of a long recording: only the talk around it, with corrected words renumbered."""
    low, high = choices["part"][0] - NEAR, choices["part"][1] + NEAR
    numbers = [i for i, (_, at) in enumerate(heard["words"]) if low <= at <= high]
    first = numbers[0] if numbers else 0
    kept = {**heard, "words": [heard["words"][i] for i in numbers],
            "quiet": [q for q in heard["quiet"] if q[1] >= low and q[0] <= high]}
    fixed = {str(int(k) - first): w for k, w in choices.get("words", {}).items() if int(k) - first in range(len(numbers))}
    return kept, {**choices, **({"words": fixed} if choices.get("words") else {})}


def render(source, film, info, out_dir, moves=None):
    """clip.render, from the original: the stretch the video uses is first made vertical in full quality."""
    source = Path(source)
    begin = max(0, film["parts"][0][0] - clip.FPS)
    end = film["parts"][-1][1] + clip.FPS
    stretch = source.with_name("stretch.tmp.mp4")
    if moves is not None:
        moves = [(at - begin / clip.FPS, x) for at, x in frame.within(moves, begin / clip.FPS, end / clip.FPS)]
    try:
        clip._ffmpeg("-ss", begin / clip.FPS, "-t", (end - begin) / clip.FPS,
                     "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file", "-i", source,
                     "-filter_complex", _picture(info, clip.WIDTH, moves, is_wide(source)), "-map", "[v]", *_sound(info),
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", 16, "-g", clip.FPS, *clip.CLEAN, stretch)
        return clip.render(stretch, {**film, "parts": [(a - begin, b - begin) for a, b in film["parts"]]},
                           info["sound"], out_dir)
    finally:
        stretch.unlink(missing_ok=True)


def folder(config):
    """Where the author keeps recordings on the laptop."""
    return Path(config["videos_dir"]).expanduser() if config.get("videos_dir") else Path.home() / "Videos"


def folders(config):
    """Every folder of recordings the studio shows, the one new videos are added to first."""
    saved = config.get("video_dirs")
    return [Path(p).expanduser() for p in saved] if isinstance(saved, list) else [folder(config)]


def folder_key(place):
    return hashlib.sha256(str(place).encode()).hexdigest()[:8]


def videos(config):
    """The newest videos in those folders and the folders right inside them: [{"id", "name", "folder", "bytes", "changed"}].

    An id is the path inside its folder; from the second folder on it starts with that folder's key and a colon."""
    found, seen = [], set()
    for number, top in enumerate(folders(config)):
        try:
            inside = [top, *(p for p in top.iterdir() if p.is_dir() and not p.name.startswith((".", "$")))]
        except OSError:
            continue
        for place in inside:
            try:
                for path in place.iterdir():
                    if path.suffix.lower() in ENDINGS and not path.name.startswith(".") and path.is_file():
                        real = path.resolve()
                        if real in seen:  # one watched folder inside another
                            continue
                        seen.add(real)
                        about, rel = path.stat(), path.relative_to(top).as_posix()
                        found.append({"id": f"{folder_key(top)}:{rel}" if number else rel, "name": path.name,
                                      "folder": folder_key(top), "bytes": about.st_size, "changed": about.st_mtime})
            except OSError:  # a folder the studio may not open
                continue
    return sorted(found, key=lambda v: -v["changed"])[:MOST_FILES]


def path_of(config, wanted):
    """Where an id from videos() points."""
    places = folders(config)
    key, colon, rel = str(wanted).partition(":")
    if colon:
        return next(p for p in places if folder_key(p) == key) / rel
    return places[0] / wanted


def find_video(config, wanted):
    """The path of one of videos(), and never of any other file."""
    if wanted not in [v["id"] for v in videos(config)]:
        raise ValueError("that video is not in your videos folder")
    return path_of(config, wanted)
