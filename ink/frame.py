"""Keeps the speaker in view when a wide recording fills a phone screen.

YuNet, a small face finder (ink/data/yunet.onnx, MIT licence), looks at two pictures a second. The view then stays still
and only moves when the speaker has clearly left the middle. It runs on this computer with onnxruntime, which the speech
model already needs. Nobody is recognised: only where a face is gets saved.
"""

import subprocess
from pathlib import Path

from ink import voice
from ink.reel import find_ffmpeg

MODEL = Path(__file__).parent / "data" / "yunet.onnx"
SIDE = 640  # the model takes pictures of 640 by 640
EVERY = 0.5  # seconds between two looks
SURE = 0.7
STEADY = 0.6  # the share of looks with one clear speaker that makes filling the screen the suggested choice
AWAY = 0.18  # how far, in widths of the view, the speaker may drift before the view follows
EASE = 0.7  # seconds a move takes; to a new place far away, such as another camera, it jumps
MOST_MOVES = 60
JUMP = 0.35  # a move this far, in widths of the picture, is a jump


def installed():
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def _load():
    import onnxruntime
    return onnxruntime.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])


def faces(model, picture):
    """[(middle x, middle y, width, how sure)] in pixels, the surest first. picture is 640 by 640, blue green red."""
    import numpy as np
    out = dict(zip([o.name for o in model.get_outputs()],
                   model.run(None, {"input": picture.astype("float32").transpose(2, 0, 1)[None]})))
    found = []
    for step in (8, 16, 32):
        sure = np.sqrt(np.clip(out[f"cls_{step}"][0, :, 0], 0, 1) * np.clip(out[f"obj_{step}"][0, :, 0], 0, 1))
        for i in np.flatnonzero(sure >= SURE):
            dx, dy, w, _ = out[f"bbox_{step}"][0, i]
            row, column = divmod(int(i), SIDE // step)
            found.append((float((column + dx) * step), float((row + dy) * step), float(np.exp(w) * step), float(sure[i])))
    kept = []
    for x, y, w, sure in sorted(found, key=lambda f: -f[3]):  # the model marks one face several times
        if all(abs(x - a) > max(w, b) / 2 or abs(y - c) > max(w, b) / 2 for a, c, b, _ in kept):
            kept.append((x, y, w, sure))
    return kept


def inset(size):
    """(x, y, width, height) of a wide picture inside the vertical copy clip.make_base lays out, as shares of it."""
    width = min(1080, 900 * size[0] / size[1])
    height = width * size[1] / size[0]
    return (1080 - width) / 2160, (280 + (700 - min(height, 700)) / 2) / 1920, width / 1080, height / 1920


def track(base, seconds, size, tell=lambda share: None, laid_out=True):
    """{"size", "looks": [[time, x or None, whether somebody else is as large]]}, with x from 0 (left) to 1 (right).

    It looks at the vertical copy of the recording, which is quicker to read than a 4K original. With laid_out
    False, base is the recording itself."""
    import numpy as np
    model, looks, before = _load(), [], None
    high = max(2, round(SIDE * min(1, size[1] / size[0])))
    wide = round(high * size[0] / size[1])
    x, y, w, h = inset(size)
    cut = f"crop=iw*{w:.4f}:ih*{h:.4f}:iw*{x:.4f}:ih*{y:.4f}," if laid_out else ""
    command = [find_ffmpeg(), "-v", "error", "-nostdin", "-format_whitelist", voice.FORMATS, "-protocol_whitelist",
               "file", "-i", str(base), "-an", "-vf", f"fps={1 / EVERY},{cut}scale={wide}:{high},pad={SIDE}:{SIDE}:0:0",
               "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as going:
        while len(raw := going.stdout.read(SIDE * SIDE * 3)) == SIDE * SIDE * 3:
            seen = faces(model, np.frombuffer(raw, "uint8").reshape(SIDE, SIDE, 3))
            at = len(looks) * EVERY
            large = sorted(seen, key=lambda f: -f[2])
            if not large:
                tell(min(1, at / seconds))  # also where a cancel is noticed
                looks.append([at, None, False])
                continue
            # The same person as before, unless somebody is much closer to the camera.
            near = [f for f in large if before is not None and abs(f[0] - before) < f[2] and f[2] > large[0][2] * 0.6]
            one = near[0] if near else large[0]
            other = any(f is not one and f[2] > one[2] * 0.7 for f in large)
            before = one[0]
            looks.append([at, round(one[0] / wide, 3), other])
            tell(min(1, at / seconds))
    return {"size": list(size), "looks": looks}


def suggested(track):
    """True when one person is in view most of the time, so that filling the screen loses nobody."""
    looks = track["looks"]
    return bool(looks) and sum(x is not None and not other for _, x, other in looks) >= STEADY * len(looks)


def camera(track, shape=(9, 16)):
    """[(time, x)]: where the middle of the view is from each time on. It starts moving there at that time.

    shape is the (width, height) ratio of the view."""
    size, looks = track["size"], [(at, x) for at, x, _ in track["looks"] if x is not None]
    view = min(1, size[1] * shape[0] / shape[1] / size[0])
    if not looks:
        return [(0.0, 0.5)]

    def fit(x):
        return round(min(1 - view / 2, max(view / 2, x)), 3)

    def settled(i):  # the middle of where the speaker is over the next moments
        places = sorted(x for at, x in looks[i:i + 4] if at <= looks[i][0] + 2)
        return places[len(places) // 2]

    moves = [(0.0, fit(settled(0)))]
    away = AWAY * view
    while True:
        out, i = moves[:1], 0
        for i, (at, x) in enumerate(looks):
            if abs(fit(x) - out[-1][1]) <= away or at - out[-1][0] < EASE:
                continue
            new = fit(settled(i))
            if abs(new - out[-1][1]) > away:  # not just a glance to the side
                out.append((round(max(0, at - EVERY / 2), 2), new))
        if len(out) <= MOST_MOVES or away >= 1:
            return out
        away *= 1.3  # somebody who walks around all the time: follow less closely


def within(moves, start, end):
    """The moves of one stretch, beginning with where the view is when it starts."""
    before = [m for m in moves if m[0] <= start]
    return [(start, (before or moves)[-1 if before else 0][1])] + [m for m in moves if start < m[0] < end]


def from_here(moves, start, end):
    """The moves of one stretch with times from its start. Unlike within, a move still under way keeps going."""
    settled = [m for m in moves if m[0] <= start - EASE]
    first = settled[-1] if settled else moves[0]
    return [(0.0, first[1])] + [(at - start, x) for at, x in moves[1:] if first[0] < at < end]


def crop(moves):
    """The left edge of the view for ffmpeg's crop, by the time t. The page draws the same path (clips.js)."""
    steps = [f"{x - y:.4f}*{_eased(at)}" if abs(x - y) < JUMP else f"{x - y:.4f}*gte(t,{at:.3f})"
             for (_, y), (at, x) in zip(moves, moves[1:])]
    while len(steps) > 1:  # ffmpeg refuses a very long sum in a row
        steps = [f"({'+'.join(steps[i:i + 2])})" for i in range(0, len(steps), 2)]
    middle = f"{moves[0][1]:.4f}" + "".join(f"+{s}" for s in steps)
    return f"max(0,min(iw-ow,iw*({middle})-ow/2))"


def _eased(at):
    share = f"clip((t-{at:.3f})/{EASE},0,1)"
    return f"({share}*{share}*(3-2*{share}))"
