"""Cuts the speaker out of the background, so that a graphic can stand behind them (a layer with "behind").

Robust Video Matting looks at every frame on this computer with onnxruntime; it remembers the frames before, so the outline
does not flicker. It is fetched once, when the author asks, and nothing of theirs is sent. It is GPL-3.0, which says nothing
about the videos made with it, and is not part of this repository. What it makes is kept in <project>/cutouts, named by
what it was made from."""

import hashlib
import json
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from ink import clip, frame, jobs, projects, recording, voice
from ink.reel import find_ffmpeg

URL = "https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/rvm_mobilenetv3_fp32.onnx"
BYTES, SHA256 = 14975696, "88d4531297118f595bf2fd60f6f566aec2e559393802d1f436c380f0cbbd2828"
MODEL = Path.home() / ".cache" / "ink-studio" / "rvm_mobilenetv3_fp32.onnx"
MEGABYTES = 15
SIDE = 720  # the short side of the picture the model gets
INSIDE = 270  # and of the one it finds the person in, before it sharpens the outline
WARM = 6  # times it sees the first frame before it counts: it knows nothing of the frames before yet
FPS = clip.FPS
LONGEST = 60_000  # ms of one stretch for the editor, as long as a layer may be
HIGH = 960  # the editor's copy is at most this high
KEEP = 60  # cut-outs of one project; the oldest go
CHECKED = 10  # every so many frames the speaker's face is looked for in the cut-out
DRAWN = 2  # a new number makes every cut-out again


def model_path():
    """Where the model is on this laptop, or None before it was fetched."""
    return str(MODEL) if MODEL.is_file() and frame.installed() else None


def fetch(tell=lambda share: None):
    """Get the model. Only when the author asks for it."""
    try:
        request = urllib.request.Request(URL, headers={"User-Agent": "local-studio/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read(BYTES + 1)
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise OSError("it is not the file it should be")
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        made = MODEL.with_suffix(".tmp")
        made.write_bytes(data)
        jobs.replace(made, MODEL)
    except OSError as e:
        print(f"The cut-out model was not fetched: {e}", file=sys.stderr)
        raise ValueError("the cut-out tool could not be downloaded: check the laptop's internet") from None


def _load():
    """A function that takes the frames in order, as height by width by RGB, and says how much of each pixel is a person."""
    import numpy as np
    import onnxruntime
    path = model_path()
    if not path:
        raise ValueError("the cut-out tool is not on this laptop yet")
    model = onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"])
    before = [np.zeros((1, 1, 1, 1), "float32")] * 4

    def alpha(picture):
        nonlocal before
        given = {"src": (picture.astype("float32") / 255).transpose(2, 0, 1)[None],
                 "downsample_ratio": np.array([INSIDE / min(picture.shape[:2])], "float32")}
        _, found, *before = model.run(None, {**given, **{f"r{k + 1}i": b for k, b in enumerate(before)}})
        return np.clip((found[0, 0] - 0.3) / 0.55, 0, 1)  # dark things beside a person come out as grey smoke

    return alpha


def _faces():
    """A function that says how much of the largest face in a picture a cut-out of it kept, or None without a face."""
    import numpy as np
    model = frame._load()

    def kept(picture, found):
        high, wide = picture.shape[:2]
        k = frame.SIDE / max(high, wide)
        rows, columns = ((np.arange(int(n * k)) / k).astype(int) for n in (high, wide))
        square = np.zeros((frame.SIDE, frame.SIDE, 3), "uint8")
        square[:len(rows), :len(columns)] = picture[rows][:, columns, ::-1]
        seen = frame.faces(model, square)
        if not seen:
            return None
        x, y, width, _ = (n / k for n in max(seen, key=lambda face: face[2]))
        r = width * 0.3
        return float(found[max(0, int(y - r)):int(y + r) + 1, max(0, int(x - r)):int(x + r) + 1].mean())

    return kept


def _size(wide, high):
    share = min(1, SIDE / min(wide, high))
    return tuple(max(2, round(n * share / 2) * 2) for n in (wide, high))


def _name(asset, *parts):
    about = [DRAWN, asset["id"], asset["bytes"], asset.get("digest"), asset.get("changed"), *parts]
    return hashlib.sha256(json.dumps(about).encode()).hexdigest()[:20]


def _keep(made, out):
    jobs.replace(made, out)
    for old in sorted(out.parent.glob("[!.]*.m*"), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP:]:
        try:
            old.unlink(missing_ok=True)
        except OSError:  # being watched right now
            pass


def mask(folder, asset, path, start, first, count, look, tell=lambda share: None):
    """A grey video of `count` frames, white where the speaker is: the frames from `first` on of the recording read from
    `start` seconds, counted as sequence._segment counts them. look is sequence._look(path). Made once, then kept.
    ValueError when it lost the speaker's face: a person without a head must not be shown."""
    out = Path(folder) / "cutouts" / f"{_name(asset, round(start, 4), first, count)}.mkv"
    if out.is_file():
        return out
    import numpy as np
    wide, high, _, fix, matrix = look
    w, h = _size(wide, high)
    convert = f":in_color_matrix={matrix}" if matrix else ""
    alpha, kept, looked, lost = _load(), _faces(), 0, 0
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".tmp-", ignore_cleanup_errors=True) as tmp:
        made = Path(tmp) / "mask.mkv"
        reading = subprocess.Popen(
            [find_ffmpeg(), "-v", "error", "-nostdin", "-ss", str(start), "-format_whitelist", voice.FORMATS,
             "-protocol_whitelist", "file", "-i", str(path), "-map", "0:v:0", "-vf",
             f"fps={FPS}:start_time=0,trim=start_frame={first}:end_frame={first + count},{fix}scale={w}:{h}{convert},format=rgb24",
             "-fps_mode", "passthrough", "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        writing = subprocess.Popen(
            [find_ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS),
             "-i", "-", "-c:v", "ffv1", "-pix_fmt", "gbrp", str(made)], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)

        try:
            with reading, writing:
                for n in range(count):
                    tell(n / count)  # also where a cancel is noticed
                    raw = reading.stdout.read(w * h * 3)
                    if len(raw) < w * h * 3:
                        break
                    picture = np.frombuffer(raw, "uint8").reshape(h, w, 3)
                    for _ in range(1 if n else WARM):
                        found = alpha(picture)
                    if n % CHECKED == 0 and (share := kept(picture, found)) is not None:
                        looked, lost = looked + 1, lost + (share < 0.6)
                    # as RGB: grey video is read as full or as limited range by different filters
                    writing.stdin.write(np.repeat((found * 255).round().astype("uint8")[..., None], 3, axis=2).tobytes())
        except BaseException:
            reading.kill()
            writing.kill()
            raise
        if writing.returncode or not made.is_file():
            raise RuntimeError("the cut-out could not be written")
        if lost > looked / 10:
            raise ValueError("the speaker could not be cut out cleanly here, so this shows in front of them")
        _keep(made, out)
    return out


def _stretch(asset, start, end):
    if asset["kind"] != "video" or asset["source"]["type"] == "graphic":
        raise ValueError("only a recorded video can be cut out")
    if (type(start) is not int or type(end) is not int or not 0 <= start < end <= asset["duration_ms"]
            or end - start > LONGEST):
        raise ValueError(f"from_ms and to_ms are whole milliseconds of the video, up to {LONGEST} apart")


def _shown(folder, asset, start, end):
    return Path(folder) / "cutouts" / f"{_name(asset, 'shown', start, end)}.mp4"


def shown(root, project_id, asset, start, end):
    """The editor's copy of this stretch: the speaker on the left half, their outline on the right, as a graphic with alpha."""
    _stretch(asset, start, end)
    path = _shown(projects._folder(root, project_id), asset, start, end)
    if not path.is_file():
        raise LookupError("that is not cut out yet")
    return path


def make(root, config, project_id, asset, start, end, tell=lambda share: None):
    """shown, made now if it was not before."""
    from ink import sequence  # which needs this module

    _stretch(asset, start, end)
    folder = projects._folder(root, project_id)
    out = _shown(folder, asset, start, end)
    if out.is_file():
        return out
    path = projects._media(root, config, folder, asset)
    if not path:
        raise ValueError("that media is missing")
    look = wide, high, _, fix, matrix = sequence._look(path)
    count = max(1, round((end - start) * FPS / 1000))
    grey = mask(folder, asset, path, start / 1000, 0, count, look, tell)
    share = min(1, HIGH / high)
    w, h = (max(2, round(n * share / 2) * 2) for n in (wide, high))
    convert = f":in_color_matrix={matrix}" if matrix else ""
    made = out.with_name(f".{out.name}.mp4")
    clip._ffmpeg("-ss", start / 1000, "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file", "-i", path, "-i", grey,
                 "-filter_complex",
                 f"[0:v:0]fps={FPS}:start_time=0,{fix}scale={w}:{h}{convert},setsar=1,format=gbrp[colour];"
                 f"[1:v]scale={w}:{h},setsar=1,format=gbrp,split[by][beside];"
                 "[colour][by]blend=all_mode=multiply:shortest=1[cut];[cut][beside]hstack=shortest=1,"
                 "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[v]",
                 "-map", "[v]", "-frames:v", count, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", 20, "-g", 15,
                 "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", *clip.CLEAN, made)
    _keep(made, out)
    return out


def start(root, config, project_id, asset, begin, end, tell):
    """make as the worker runs it: its error is shown to the editor, so it holds no path."""
    try:
        make(root, config, project_id, asset, begin, end, tell)
    except ValueError:
        raise
    except Exception as e:
        print(f"The speaker was not cut out: {e}", file=sys.stderr)
        raise ValueError("the laptop could not cut out the speaker: see serve.log") from None


def view(root, project_id, asset, start, end, progress):
    """What the editor sees. "missing" means that the model has to be fetched first."""
    _stretch(asset, start, end)
    there = _shown(projects._folder(root, project_id), asset, start, end).is_file()
    state = progress.get("state")
    state = ("ready" if there else state if state in ("queued", "running", "error")
             else "none" if model_path() else "missing")
    return {"state": state, "share": progress.get("share") if state == "running" else None,
            "error": progress.get("error") if state == "error" else None, "megabytes": MEGABYTES,
            "url": f"/api/projects/{project_id}/assets/{asset['id']}/cutout/video?from_ms={start}&to_ms={end}" if there else None}
