"""Where exactly a jump cut falls: in a dip of the sound, between two pictures that look alike.

The words say roughly where to cut (ink/clip.py); this looks at the recording itself, on the laptop, and moves each end a
little. Nothing that was said is taken away or comes back: an end only moves inside the silence it is in."""

import subprocess
from functools import lru_cache

from ink import clip, voice
from ink.reel import find_ffmpeg

FPS, RATE, BIN = clip.FPS, 16000, 0.01
NEAR = 0.3  # seconds an end may move
DIP = 0.12  # seconds around an end in which the quietest moment is looked for when nothing there is silent
BREATH = 0.25  # seconds of silence that sound natural across a cut
WIDE, HIGH = 48, 48
SAFE = ["-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file"]


def _read(path, start, seconds, *how):
    return subprocess.run([find_ffmpeg(), "-v", "error", *SAFE, "-ss", f"{max(0, start):.3f}", "-i", str(path), "-t", f"{seconds:.3f}",
                           *how, "-"], capture_output=True, check=True).stdout


def _levels(path, start, seconds):
    """Loudness in dB of each BIN."""
    import numpy as np

    raw = np.frombuffer(_read(path, start, seconds, "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le"), np.int16)
    size = int(RATE * BIN)
    raw = raw[:len(raw) // size * size].reshape(-1, size) / 32768
    return 10 * np.log10((raw ** 2).mean(1) + 1e-9)


def _pictures(path, start, count):
    """Small grey pictures, each without its own brightness, so that a lamp that changes colour counts for little."""
    import numpy as np

    raw = np.frombuffer(_read(path, start, count / FPS + 0.1, "-map", "0:v:0", "-vf", f"fps={FPS}:start_time=0,scale={WIDE}:{HIGH},format=gray",
                              "-frames:v", str(count), "-f", "rawvideo"), np.uint8).reshape(-1, HIGH * WIDE).astype(float)
    return (raw - raw.mean(1, keepdims=True)) / (raw.std(1, keepdims=True) + 4)


def _places(levels, began, at, low, high, quiet):
    """The moments an end at `at` may move to, on its own frame grid: the silence it is in, or else the quietest moment."""
    def level(t):
        k = round((t - began) / BIN)
        return levels[max(0, k - 1):k + 2].max(initial=-90)

    steps = [at + k / FPS for k in range(-round(NEAR * FPS), round(NEAR * FPS) + 1) if low <= at + k / FPS <= high]
    near = [t for t in steps if abs(t - at) <= DIP and level(t) <= quiet]
    if not near:
        return [min((t for t in steps if abs(t - at) <= DIP), key=level, default=at)]
    first = last = steps.index(min(near, key=lambda t: abs(t - at)))
    while first and level(steps[first - 1]) <= quiet:
        first -= 1
    while last + 1 < len(steps) and level(steps[last + 1]) <= quiet:
        last += 1
    return steps[first:last + 1]


@lru_cache(512)  # an editor looks at its plan several times, and most of its cuts stay
def settle(path, stop, go, low, most, least, high):
    """(stop, go) in seconds for a cut that leaves `stop` and comes back at `go`, moved to where it shows and sounds
    the least. stop stays from low to most and go from least to high: inside the clips around the cut, and off every word."""
    import numpy as np

    began = max(0, stop - 3)
    levels = _levels(path, began, go + 3 - began)
    if not len(levels):
        return stop, go
    floor, speech = np.percentile(levels, [10, 90])
    quiet = floor + 0.35 * (speech - floor)
    outs = _places(levels, began, stop, max(low, stop - NEAR), min(most, stop + NEAR), quiet)
    ins = _places(levels, began, go, max(least, go - NEAR), min(high, go + NEAR), quiet)
    # the last picture that is seen is the one before `stop`
    befores = _pictures(path, outs[0] - 1 / FPS, len(outs))
    afters = _pictures(path, ins[0], len(ins))
    best = None
    for i, a in enumerate(befores):
        for k, b in enumerate(afters):
            if outs[i] > ins[k]:
                continue
            breath = (outs[i] - outs[0]) + (ins[-1] - ins[k])
            bad = np.abs(a - b).mean() + 0.6 * abs(breath - min(BREATH, outs[-1] - outs[0] + ins[-1] - ins[0]))
            if best is None or bad < best[0]:
                best = (bad, outs[i], ins[k])
    return best[1:] if best else (stop, go)
