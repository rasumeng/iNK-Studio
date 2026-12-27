"""Edited reels: a video the author recorded, cut and captioned.

The studio listens for words (ink/voice.py), a local model says what kind of video it is, and rules pick an editing
style and suggest cuts. Every cut can be switched off, and any style chosen. The recording itself is never changed.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
from difflib import SequenceMatcher
from pathlib import Path

from playwright.sync_api import sync_playwright

from ink import voice
from ink.reel import find_ffmpeg
from ink.render import FONTS_JS, strip_png

TEMPLATE = Path(__file__).parent / "templates" / "clip.html"
WIDTH, HEIGHT, FPS = 1080, 1920, 30
MAX_BYTES = 2_000_000_000
MAX_SECONDS = 600
KINDS = {
    "talking": "a person speaks to the camera or an audience most of the time",
    "doing": "hands or a person making, cooking, showing or doing something",
    "screen": "a recording of a computer or phone screen",
    "scenery": "places, nature, streets or objects, with nobody speaking to the camera",
}
# pause: a silence longer than this is cut down to `keep` seconds. words: how many a caption shows at once.
STYLES = {
    "clean": {"name": "Clean talk", "about": "Long pauses and ums go. Calm captions.",
              "pause": 0.6, "keep": 0.3, "fillers": True, "zoom": False, "words": 8},
    "punchy": {"name": "Punchy", "about": "Tight cuts, small zooms and a few big words at a time.",
               "pause": 0.35, "keep": 0.15, "fillers": True, "zoom": True, "words": 3},
    "story": {"name": "Story", "about": "Breaths and ums stay. Only dead air goes.",
              "pause": 1.5, "keep": 0.8, "fillers": False, "zoom": False, "words": 8},
    "walkthrough": {"name": "Walkthrough", "about": "The whole picture stays in view, with long waits shortened.",
                    "pause": 2.0, "keep": 0.8, "fillers": True, "zoom": False, "words": 8},
    "scenes": {"name": "Scenes", "about": "Nothing is cut. For places, music and moments.",
               "pause": None, "keep": 0, "fillers": False, "zoom": False, "words": 8},
}
# shortcut: starting values, not measured on real posts; tune them once the author has edited a few videos.
FAST, SLOW, HARDLY_SPEAKS = 170, 115, 25  # words a minute
FILLERS = {"um", "umm", "uh", "uhh", "uhm", "er", "erm", "hmm", "mm", "mmm"}
# Said twice by accident. Other doubled words are often meant: "very very", "no no".
STUTTERS = {"i", "a", "an", "the", "and", "to", "of", "in", "it", "is", "we", "he", "she", "they", "you", "my", "so",
            "but", "that", "this", "if", "was", "for", "with", "its", "im"}
ZOOM = 1.12
HOLD = 3  # seconds a zoom stays before the next one, so a run of quick cuts does not flicker
CALM = {"pause": 0.8, "keep": 0.45, "piece": 1.5}  # a long talk breathes: tight cutting tires after a minute or two
MAX_SHOWS = 30
LONG = 120  # seconds; a longer recording gets moments suggested, because few people watch that much
MOMENT = (15, 90)  # seconds a suggested moment may last, before any cut
MAX_PICTURE = 20_000_000
COUNTS = {w: n for n, row in enumerate(("1 one first firstly", "2 two second secondly", "3 three third thirdly",
                                        "4 four fourth", "5 five fifth", "6 six sixth", "7 seven seventh",
                                        "8 eight eighth", "9 nine ninth", "10 ten tenth"), 1) for w in row.split()}
POINTS = {"number", "step", "tip", "rule", "reason", "lesson", "point"}  # "step two", "tip 3"
JOINS = {"and", "then", "so", "but", "or", "because", "which"}
BLOCK = 0.02  # seconds of sound judged loud or quiet at a time


def _ffmpeg(*args):
    done = subprocess.run([find_ffmpeg(), "-v", "error", "-y", *map(str, args)], capture_output=True)
    if done.returncode:
        raise RuntimeError("ffmpeg could not work with the video: "
                           + done.stderr.decode(errors="replace").strip()[-300:])
    return done.stdout


def probe(path):
    """{"seconds", "sound", "hdr"} of a real video file, or ValueError."""
    tool = Path(find_ffmpeg())
    done = subprocess.run([str(tool.with_name(tool.name.replace("ffmpeg", "ffprobe"))), "-v", "error",
                           # a crafted playlist must not make ffmpeg open other files
                           "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file",
                           "-show_streams", "-show_format", "-of", "json", str(path)], capture_output=True)
    try:
        info = json.loads(done.stdout or b"{}")
        video = next(s for s in info["streams"] if s["codec_type"] == "video"
                     and not s.get("disposition", {}).get("attached_pic"))
        seconds = float(info["format"]["duration"])
    except (KeyError, StopIteration, ValueError):
        raise ValueError("that file is not a video the studio can read") from None
    if not 1 <= seconds <= MAX_SECONDS:
        raise ValueError(f"the video must be 1 second to {MAX_SECONDS // 60} minutes long")
    return {"seconds": seconds, "sound": any(s["codec_type"] == "audio" for s in info["streams"]),
            "hdr": video.get("color_transfer") in ("arib-std-b67", "smpte2084")}


CLEAN = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
         "-map_metadata", "-1", "-map_chapters", "-1", "-metadata:s", "encoder=", "-fflags", "+bitexact",
         "-flags:v", "+bitexact", "-flags:a", "+bitexact", "-bsf:v", "filter_units=remove_types=6",
         "-movflags", "+faststart"]


def make_base(source, out):
    """The whole recording as a plain vertical video, which the preview plays and the cuts are taken from.

    A vertical recording fills the screen. Any other shape is shown whole on a blurred copy of itself, high enough
    to leave room for captions above what Instagram covers."""
    info = probe(source)
    sdr = ("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=mobius,"
           "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,") if info["hdr"] else ""
    tall = "gt(ih/iw,1.6)"
    graph = (f"[0:v:0]fps={FPS},{sdr}setsar=1,split[a][b];"
             f"[a]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},"
             f"scale=270:480,gblur=12,scale={WIDTH}:{HEIGHT},eq=brightness=-0.12[back];"
             f"[b]scale=w='if({tall},max({WIDTH},{HEIGHT}*iw/ih),min({WIDTH},900*iw/ih))':h=-2,"
             f"crop='min(iw,{WIDTH})':'min(ih,{HEIGHT})'[front];"
             f"[back][front]overlay=(W-w)/2:'if(gt(h,1200),(H-h)/2,280+(700-min(h,700))/2)',format=yuv420p[v]")
    tmp = Path(out).with_name("base.tmp.mp4")
    try:
        _ffmpeg("-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file", "-i", source,
                "-filter_complex", graph, "-map", "[v]", *(["-map", "0:a:0", "-af", "aresample=async=1:first_pts=0",
                                                             "-ac", 2, "-ar", 48000, "-c:a", "aac", "-b:a", "192k"]
                                                            if info["sound"] else []),
                "-c:v", "libx264", "-preset", "superfast", "-crf", 18, "-g", FPS, *CLEAN, tmp)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return info


def make_insert(source, out):
    """A clip to show over the video: silent, upright, filling the screen, and no longer than a show can stay."""
    probe(source)
    tmp = Path(out).with_name("insert.tmp.mp4")
    try:
        _ffmpeg("-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file", "-i", source, "-t", 8, "-an", "-vf",
                f"fps={FPS},scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},setsar=1,"
                "format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", 20, "-g", FPS, *CLEAN, tmp)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


def contact_sheet(source, seconds):
    """Four moments of the recording in one JPEG, two by two, for the model to look at."""
    with tempfile.TemporaryDirectory() as tmp:
        shots = [Path(tmp) / f"{i}.jpg" for i in range(4)]
        for i, shot in enumerate(shots):
            _ffmpeg("-ss", seconds * (i + 0.5) / 4, "-format_whitelist", voice.FORMATS, "-protocol_whitelist", "file",
                    "-i", source, "-map", "0:v:0", "-frames:v", 1, "-vf",
                    "scale=448:336:force_original_aspect_ratio=decrease,pad=448:336:(ow-iw)/2:(oh-ih)/2", shot)
        _ffmpeg(*[a for s in shots for a in ("-i", s)], "-filter_complex",
                "xstack=inputs=4:layout=0_0|w0_0|0_h0|w0_h0", Path(tmp) / "all.jpg")
        return (Path(tmp) / "all.jpg").read_bytes()


def _tones(samples, rate):
    """How loud each block is, in dB, in 16 bands between 250 and 4000 Hz: where a voice is, above hum and bass."""
    import numpy as np
    size = int(rate * BLOCK)
    blocks = samples[:len(samples) // size * size].reshape(-1, size) * np.hanning(size)
    power = np.abs(np.fft.rfft(blocks, axis=1)) ** 2 / size ** 2
    edges = np.geomspace(250, 4000, 17) * size / rate
    return 10 * np.log10(np.stack([power[:, int(a):max(int(a) + 1, int(b))].sum(axis=1)
                                   for a, b in zip(edges, edges[1:])], axis=1) + 1e-10)


def quiet_parts(samples, rate):
    """[(start, end)] of the silences, judged against how loud this recording is."""
    import numpy as np
    if len(samples) < int(rate * BLOCK) * 10:
        return []
    level = 10 * np.log10((10 ** (_tones(samples, rate) / 10)).sum(axis=1))
    floor, speech = np.percentile(level, 10), np.percentile(level, 95)
    if speech - floor < 12:  # music, or noise all the way through: nothing here is a pause
        return []
    quiet = level < floor + (speech - floor) * 0.35
    edges = np.flatnonzero(np.diff(np.concatenate(([0], quiet.astype(int), [0]))))
    return [(round(float(a) * BLOCK, 3), round(float(b) * BLOCK, 3)) for a, b in zip(edges[::2], edges[1::2]) if b - a >= 10]


def hear(base, info):
    """{"words": [[word, start]], "quiet": [[start, end]]} of the base video."""
    if not info["sound"]:
        return {"words": [], "quiet": []}
    model = voice.load_model()
    words = model and voice.listen(base, model)
    if words is None:
        raise ValueError("editing a video needs the speech model: run `pip install -e .[voice]` and try again online")
    import numpy as np
    raw = _ffmpeg("-i", base, "-map", "0:a:0", "-ac", 1, "-ar", voice.RATE, "-f", "f32le", "-")
    sound = np.frombuffer(raw, dtype="float32")
    words, quiet = settle([[w, round(at, 3)] for w, at in words], quiet_parts(sound, voice.RATE))
    return {"words": sharpen(words, quiet, sound, voice.RATE,
                             lambda part: model.recognize(part, sample_rate=voice.RATE).text), "quiet": quiet}


def _next_sound(at, quiet):
    """When the silence at this moment ends, past any click too short to be a word. Outside a silence, the same moment."""
    for a, b in quiet:
        if a - 0.06 <= at < b:
            at = b
    return at


def settle(words, quiet):
    """The words moved out of the silences, and the silences without any soft talking.

    The speech model marks a word a little early, inside the silence before it, or late, after a short word has ended.
    A word heard well inside a "silence" was said softly, so that stretch is not silence."""
    out, left = [list(w) for w in words], []
    for a, b in quiet:
        soft = []
        for i, (word, at) in enumerate(words):
            if not a <= at < b:
                continue
            sound, back = _next_sound(at, quiet), max(out[i - 1][1] + 0.04 if i else 0, a - 0.2)
            late = at - a < 0.25 and (word[-1:] in tuple(".,?!;:") or sound - at >= 0.6)
            if late and not any(c <= back < d for c, d in quiet):
                out[i][1] = round(back, 3)
            elif sound - at < 0.6 and word[-1:] not in tuple(".?!"):
                out[i][1] = sound
            else:
                soft.append(at)
        ends = [a, *(t for at in soft for t in (at - 0.3, at + 0.6)), b]
        left += [(round(c, 3), round(d, 3)) for c, d in zip(ends[::2], ends[1::2]) if d - c >= 0.2]
    return _in_order(out), left


def _in_order(words):
    for one, after in zip(words, words[1:]):
        after[1] = max(after[1], one[1])
    return words


def sharpen(words, quiet, sound, rate, understand):
    """The speech model marks a word up to a quarter of a second early or late, so a cut at its mark leaves part of an
    "um" in, or takes part of the next word. Each slip is cut at the moments nearby where the sound changes most, and
    `understand` (sound to text) hears every try: the one that sounds most like the sentence without the slip wins."""
    import numpy as np
    out, tones = [list(w) for w in words], _tones(sound, rate)
    rise = np.zeros(len(tones) + 2)
    for k in range(3, len(tones) - 3):
        rise[k] = np.maximum(tones[k:k + 3].mean(axis=0) - tones[k - 3:k].mean(axis=0), 0).sum()

    def begins(low, high):  # the three clearest starts of a sound
        spots = range(max(1, round(low / BLOCK)), min(len(tones) - 1, round(high / BLOCK) + 1))
        peaks = [k for k in spots if rise[k] > 0 and rise[k] >= rise[k - 1] and rise[k] >= rise[k + 1]]
        return [round(k * BLOCK, 3) for k in sorted(peaks, key=lambda k: -rise[k])[:3]]

    for i, n, _ in slips(words):
        near = [out[k] for k in range(max(0, i - 4), min(len(words), i + n + 4))]
        wanted = [_plain(w) for w, _ in out[max(0, i - 4):i] + out[i + n:i + n + 4] if _plain(w) not in FILLERS]
        at, after = words[i][1], words[i + n][1] if i + n < len(words) else len(sound) / rate
        left = max(0, near[0][1] - 0.2)
        right = words[i + n + 4][1] if i + n + 4 < len(words) else min(len(sound) / rate, near[-1][1] + 1)
        best = None
        for start in begins(max(at - 0.3, out[i - 1][1] + 0.05 if i else 0), at + 0.25) or [at]:
            for end in begins(max(after - 0.25, start + 0.1), after + 0.25) or [after]:
                kept = [sound[int(left * rate):int((start - 0.04) * rate)], sound[int((end - 0.04) * rate):int(right * rate)]]
                got = [_plain(w) for w in understand(np.concatenate(kept)).split()]
                score = (round(SequenceMatcher(None, wanted, got, autojunk=False).ratio(), 3),
                         rise[round(start / BLOCK)] + rise[round(end / BLOCK)])
                if best is None or score > best[0]:
                    best = score, start, end
        out[i][1] = best[1]
        if i + n < len(words):
            out[i + n][1] = _next_sound(best[2], quiet)
    return _in_order(out)


def slips(words):
    """[(first word, how many, "filler" or "repeat")]: the ums, and words said twice by accident."""
    plain, out, i = [_plain(w) for w, _ in words], [], 0
    while i < len(words):
        if plain[i] in FILLERS:
            out.append((i, 1, "filler"))
            i += 1
            continue
        for n in (4, 3, 2, 1):
            again = plain[i:i + n]
            # A repeated sentence is meant, and so are "I know you, you know me" and "what it takes to be to be happy".
            ended = (any(w[0][-1:] in ".!?" for w in words[i:i + n]) or words[i:i + n][-1][0][-1:] == ","
                     or again == ["to", "be"])
            if (len(plain) >= i + 2 * n and again == plain[i + n:i + 2 * n] and not ended
                    and (len(set(again)) > 1 or n == 1 and again[0] in STUTTERS)):
                out.append((i, n, "repeat"))
                i += n - 1
                break
        i += 1
    return out


def suggest(kind, words, seconds):
    """(style, why): which editing style fits, in words the author can check."""
    rate = len(words) * 60 / seconds
    if kind in ("screen", "doing"):
        return "walkthrough", ("it shows a screen, so all of it should stay in view" if kind == "screen"
                               else "it shows something being done, so the picture matters as much as the words")
    if rate < HARDLY_SPEAKS:
        return "scenes", "there is little or no speech"
    if kind == "scenery":
        return "clean", "a voice speaks over pictures"
    if rate >= FAST:
        return "punchy", f"you speak fast, about {round(rate)} words a minute"
    if rate <= SLOW:
        return "story", f"you speak slowly, about {round(rate)} words a minute, and the pauses may be part of it"
    return "clean", f"you talk at an everyday pace, about {round(rate)} words a minute"


def _plain(word):
    return re.sub(r"[^\w]", "", word.lower())


def find_cuts(heard, seconds, style, calm=False):
    """Suggested cuts, [{"id", "kind", "start", "end", "text"}]. An id names the same moment in every style.

    calm: for a long talk. Pauses keep more of their breath, and none is cut where it would leave a scrap of talking."""
    rules, words = STYLES[style], heard["words"]
    if rules["pause"] is None or not words:
        return []
    if calm:
        rules = {**rules, **{k: max(rules[k], CALM[k]) for k in ("pause", "keep")}}
    cuts = []

    def cut(kind, moment, start, end, text=""):
        if end - start >= 0.1:
            cuts.append({"id": f"{kind}-{round(moment * 100)}", "kind": kind, "start": round(start, 2),
                         "end": round(end, 2), "text": text})

    starts = [at for _, at in words] + [seconds]
    first, last = starts[0], starts[-2]
    for a, b in heard["quiet"]:
        if first < a < last and b - a > rules["pause"]:  # both ends are handled below
            cut("pause", a, a + rules["keep"] / 2, b - rules["keep"] / 2)
    if first > 0.5:
        cut("start", 0, 0, first - 0.2)
    tail = next((a for a, b in heard["quiet"] if a > last and b > seconds - 1), None)
    if tail is not None and seconds - tail > 1:
        cut("end", tail, tail + 0.5, seconds)
    for i, n, kind in slips(words) if rules["fillers"] else []:
        cut(kind, starts[i], starts[i] - 0.04, starts[i + n] - 0.04, " ".join(w for w, _ in words[i:i + n]))
    cuts.sort(key=lambda c: c["start"])
    return _calm(cuts, words) if calm else cuts


def _calm(cuts, words):
    """The cuts with no short scraps between them: a scrap of silence goes, and beside a scrap of talking the pause stays."""
    out = []
    for c in map(dict, cuts):
        while out and c["start"] - out[-1]["end"] < CALM["piece"]:
            last = out[-1]
            if not any(last["end"] <= at + 0.05 < c["start"] for _, at in words):
                last["end"] = max(last["end"], c["start"])
                break
            if c["kind"] == "pause":
                c = None
                break
            if last["kind"] != "pause":
                break
            out.pop()
        if c:
            out.append(c)
    return out


def kept_parts(cuts, seconds):
    """[(first frame, frame after the last)] that stay. Slivers shorter than 0.2 seconds between two cuts go too."""
    total, at, parts = round(seconds * FPS), 0, []
    for c in sorted(cuts, key=lambda c: c["start"]):
        a, b = round(c["start"] * FPS), min(round(c["end"] * FPS), total)
        if a - at >= FPS // 5:
            parts.append((at, a))
        at = max(at, b)
    if total - at >= FPS // 5:
        parts.append((at, total))
    if not parts:
        raise ValueError("every part of the video is cut: keep at least one")
    return parts


def captions(words, parts, style):
    """[{"words", "times", "end"}] on the clock of the edited video. Words that were cut are left out."""
    kept, before = [], 0
    for a, b in parts:
        for word, at in words:
            if word and a <= round((at + 0.05) * FPS) < b:
                kept.append((word, max(0, (at * FPS - a)) / FPS + before / FPS))
        before += b - a
    phrases = []
    for word, at in kept:
        if not phrases or phrases[-1][-1][0][-1:] in ".!?" or at - phrases[-1][-1][1] > 1.2:
            phrases.append([])
        phrases[-1].append((word, round(at, 3)))
    out = []
    for phrase in phrases:  # split evenly, so a sentence never leaves one word alone
        lines = -(-len(phrase) // STYLES[style]["words"])
        edges = [round(len(phrase) * k / lines) for k in range(lines + 1)]
        out += [{"words": [w for w, _ in phrase[a:b]], "times": [at for _, at in phrase[a:b]]}
                for a, b in zip(edges, edges[1:])]
    for line, after in zip(out, [*out[1:], None]):
        end = min(line["times"][-1] + 1.2, before / FPS)
        line["end"] = round(min(end, after["times"][0]) if after else end, 3)
    return out


def ideas(words):
    """Cards for a spoken list ("First, plant them deep"): the number, and the author's own words after it."""
    plain, found = [_plain(w) for w, _ in words], []
    for i, word in enumerate(plain):
        back = i - 1
        while back >= 0 and (plain[back] in FILLERS or plain[back] in JOINS):
            back -= 1
        if back >= 0 and words[back][0][-1:] not in tuple(".!?,;:"):
            continue
        pair = word in POINTS and i + 1 < len(words) and plain[i + 1] in COUNTS
        if not pair and not (word in COUNTS and words[i][0][-1:] in tuple(",:.")):
            continue
        number, text, k = COUNTS[plain[i + 1] if pair else word], [], i + 1 + pair
        if number != len(found) + 1:
            continue
        while k < len(words) and len(text) < 8 and not (len(text) > 1 and plain[k] in JOINS):
            if words[k][0] and plain[k] not in FILLERS:
                text.append(words[k][0])
            k += 1
            if words[k - 1][0][-1:] in tuple(".!?") or len(text) > 1 and words[k - 1][0][-1:] in tuple(",;:"):
                break
        if text:
            until = words[k][1] if k < len(words) else words[-1][1] + 1
            line = " ".join(text).rstrip(".,;:")
            found.append({"kind": "card", "at": words[i][1], "seconds": round(min(4, max(2, until - words[i][1])), 1),
                          "mark": str(number), "text": (line[0].upper() + line[1:])[:80]})
    return found if len(found) > 1 else []


def sentences(words):
    """[(first word, last word)] of what was said."""
    out, first = [], 0
    for i, (word, _) in enumerate(words):
        if word[-1:] in tuple(".?!") or i == len(words) - 1:
            out.append((first, i))
            first = i + 1
    return out


def moments(picks, words, seconds):
    """[[start, end]] in seconds from the sentences a model picked: whole sentences, no overlap, a watchable length."""
    said, out = sentences(words), []

    def span(a, b):
        return [round(max(0, words[said[a][0]][1] - 0.1), 2),
                round(words[said[b + 1][0]][1] - 0.1 if b + 1 < len(said) else seconds, 2)]

    for first, last in picks:
        if not 0 <= first <= last < len(said):
            continue
        while last > first and span(first, last)[1] - span(first, last)[0] > MOMENT[1]:
            last -= 1
        while last + 1 < len(said) and span(first, last)[1] - span(first, last)[0] < MOMENT[0]:
            last += 1
        a, b = span(first, last)
        if MOMENT[0] <= b - a <= MOMENT[1] and all(b <= c or a >= d for c, d in out):
            out.append([a, b])
    return out


def _part(heard, choices):
    """(start, end) of the piece of the recording the author wants, without the silence at its edges."""
    start, end = choices.get("part") or (0, heard["seconds"])
    if choices.get("part"):
        start = next((max(start, b - 0.2) for a, b in heard["quiet"] if a <= start < b < end), start)
        end = next((min(end, a + 0.4) for a, b in heard["quiet"] if start < a < end <= b + 0.15), end)
    return round(start, 2), round(end, 2)


def shown(shows, parts):
    """The author's cards and pictures on the clock of the edited video. One at a time: the next one ends the last."""
    out, total = [], sum(b - a for a, b in parts)
    for show in sorted(shows, key=lambda s: s["at"]):
        frame, before = round(show["at"] * FPS), 0
        for a, b in parts:
            if frame < b:
                start = before + max(0, frame - a)
                out.append({**show, "start": start / FPS, "end": min(total, start + round(show["seconds"] * FPS)) / FPS})
                break
            before += b - a
    for one, after in zip(out, out[1:]):
        one["end"] = min(one["end"], after["start"])
    return [s for s in out if s["end"] > s["start"]]


def plan(heard, choices):
    """What the video will be, from what was heard and what the author chose: style, cuts, captions and pictures."""
    style = choices.get("style") or heard["style"]
    off = choices.get("keep", [])
    start, end = _part(heard, choices)
    cuts = [{**c, "on": c["id"] not in off} for c in find_cuts(heard, heard["seconds"], style, end - start > LONG)]
    parts = kept_parts([c for c in cuts if c["on"]] + [{"start": 0, "end": start}, {"start": end, "end": heard["seconds"]}],
                       heard["seconds"])
    fixed = choices.get("words", {})
    words = [[fixed.get(str(i), w), at] for i, (w, at) in enumerate(heard["words"])]
    return {"style": style, "zoom": STYLES[style]["zoom"], "cuts": cuts, "parts": parts,
            "captions": captions(words, parts, style) if choices.get("captions", True) else [],
            "shows": shown([s for s in choices.get("shows", []) if start <= s["at"] < end], parts),
            "part": [start, end], "place": choices.get("place", "low"),
            "seconds": round(sum(b - a for a, b in parts) / FPS, 2)}


def clean_choices(now, changes, heard):
    """The author's choices, checked."""
    unknown = set(changes) - {"style", "keep", "words", "captions", "shows", "part", "place"}
    if unknown:
        raise ValueError(f"unknown clip setting: {', '.join(sorted(map(str, unknown)))}")
    out = {**now, **changes}
    if out.get("style") is not None and out["style"] not in list(STYLES):
        raise ValueError(f"style must be one of: {', '.join(STYLES)}")
    if not isinstance(out.get("captions", True), bool):
        raise ValueError("captions must be on or off")
    if out.get("place", "low") not in ("low", "high"):
        raise ValueError("captions sit low or high")
    part = out.get("part")
    if part is not None and not (isinstance(part, list) and len(part) == 2 and all(type(n) in (int, float) for n in part)
                                 and 0 <= part[0] and part[0] + 1 <= part[1] <= heard["seconds"] + 0.01):
        raise ValueError("the part must start before it ends, at least a second apart")
    keep = out.get("keep", [])
    if not isinstance(keep, list) or not all(isinstance(k, str) and re.fullmatch(r"[a-z]+-\d+", k) for k in keep):
        raise ValueError("keep must list the cuts to leave in")
    if "words" in changes:  # "" leaves the word out of the captions, null goes back to what was heard
        if not isinstance(changes["words"], dict):
            raise ValueError("words must map word numbers to text")
        for key, text in changes["words"].items():
            if not (str(key).isdigit() and int(key) < len(heard["words"])):
                raise ValueError(f"there is no word {key}")
            if text is not None and (not isinstance(text, str) or len(text) > 60):
                raise ValueError("a corrected word is at most 60 characters")
        words = {**now.get("words", {}), **{str(int(k)): v and " ".join(v.split()) for k, v in changes["words"].items()}}
        out["words"] = {k: v for k, v in words.items() if v is not None}
    if "shows" in changes:
        if not isinstance(changes["shows"], list) or len(changes["shows"]) > MAX_SHOWS:
            raise ValueError(f"an edit has at most {MAX_SHOWS} cards and pictures")
        out["shows"] = [_clean_show(s, heard["seconds"]) for s in changes["shows"]]
    plan(heard, out)  # refuses an edit that leaves nothing
    return out


def _clean_show(show, seconds):
    if not isinstance(show, dict):
        raise ValueError("a card or picture has the wrong type")
    at, long = show.get("at"), show.get("seconds", 3)
    if not all(type(n) in (int, float) for n in (at, long)) or not (0 <= at < seconds and 1 <= long <= 8):
        raise ValueError("a card or picture starts inside the video and stays 1 to 8 seconds")
    out = {"kind": show.get("kind"), "at": round(at, 2), "seconds": round(long, 1)}
    if out["kind"] in ("picture", "clip"):
        ending = "mp4" if out["kind"] == "clip" else "(jpg|png|webp)"
        if not re.fullmatch(rf"[0-9a-f]{{16}}\.{ending}", str(show.get("picture"))):
            raise ValueError("choose a picture first")
        return {**out, "picture": show["picture"]}
    text, mark = show.get("text", ""), show.get("mark", "")
    if out["kind"] != "card" or not isinstance(text, str) or not isinstance(mark, str):
        raise ValueError("a card or picture has the wrong type")
    text, mark = " ".join(text.split()), mark.strip()
    if not text or len(text) > 80 or len(mark) > 3:
        raise ValueError("a card needs 1 to 80 characters")
    return {**out, "text": text, "mark": mark}


def picture_type(data):
    """The file ending of a picture the browser can draw, or ValueError."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    raise ValueError("the picture must be a JPEG, PNG or WebP")


def transcript(heard, choices):
    fixed = choices.get("words", {})
    start, end = _part(heard, choices)
    return " ".join(filter(None, (fixed.get(str(i), w) for i, (w, at) in enumerate(heard["words"]) if start <= at + 0.05 < end)))


def _layer(folder, name, spans, total, none="none.png"):
    """The ffmpeg list of one see-through layer: which PNG is up when, [(file, start, end)], and nothing in between."""
    at, rows = 0.0, []
    for file, start, end in spans:
        if start > at:
            rows.append((none, start - at))
        rows.append((file, max(0.001, end - start)))
        at = end
    rows += [(none, max(0.1, total - at)), (none, 0.1)]
    listing = folder / name
    listing.write_text("ffconcat version 1.0\n" + "".join(f"file {f}\nduration {d:.3f}\n" for f, d in rows), "utf-8")
    return listing


def _layers(film, pictures, folder):
    """What goes over the video, from the bottom up: pictures, captions, cards. A card hides the captions.

    Returns [(list, how far down it starts)]. Captions are drawn as a strip just tall enough for all of them, because
    drawing the whole screen for every word took minutes on a long talk."""
    strip, mark, spans = None, film["style"] == "punchy", {"picture": [], "caption": [], "card": []}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
            page.goto(TEMPLATE.resolve().as_uri())
            missing = [f for f in page.evaluate(FONTS_JS) if "EB Garamond" in f]
            if missing:
                raise RuntimeError(f"fonts did not load: {missing}")

            def shot(name, area=None):
                page.screenshot(path=str(folder / name), type="png", omit_background=True, clip=area)

            shot("none.png")
            if film["captions"]:
                top, bottom = page.evaluate("([style, lines, place]) => captionSpan(style, lines, place)",
                                            [film["style"], [c["words"] for c in film["captions"]], film["place"]])
                strip = {"x": 0, "y": top, "width": WIDTH, "height": bottom - top}
                shot("blank.png", strip)
            for n, line in enumerate(film["captions"]):
                spots = line["times"] if mark else line["times"][:1]
                for k, start in enumerate(spots):
                    page.evaluate("([style, words, now, place]) => setCaption(style, words, now, place)",
                                  [film["style"], line["words"], k if mark else -1, film["place"]])
                    shot(f"{n}-{k}.png", strip)
                    spans["caption"].append((f"{n}-{k}.png", start, spots[k + 1] if k + 1 < len(spots) else line["end"]))
            page.evaluate("setCaption('', [], -1)")
            for n, show in enumerate(film["shows"]):
                if show["kind"] == "clip":  # moves, so render() lays it in itself
                    continue
                url = (Path(pictures) / show["picture"]).resolve().as_uri() if show["kind"] == "picture" else ""
                if not page.evaluate("([style, show, url]) => setShow(style, show, url)", [film["style"], show, url]):
                    raise RuntimeError("one of the pictures could not be opened: take it out or choose another")
                shot("solid.png")
                # A full picture comes without transparency; ffmpeg drops frames when the format changes midway.
                _ffmpeg("-i", folder / "solid.png", "-pix_fmt", "rgba", folder / f"show-{n}.png")
                spans[show["kind"]].append((f"show-{n}.png", show["start"], show["end"]))
        finally:
            browser.close()
    return [(_layer(folder, f"{kind}.txt", rows, film["seconds"], "blank.png" if kind == "caption" else "none.png"),
             strip["y"] if kind == "caption" else 0) for kind, rows in spans.items() if rows]


def _cut_sound(base, parts, out):
    """The kept sound, joined to the exact frame. Each join blends 30 ms of both sides, so the sound of the room never
    drops out. The blend borrows 15 ms from each side of the cut, inside the 40 ms the cuts leave before a word."""
    import wave

    import numpy as np
    rate, half = 48000, 720
    raw = np.frombuffer(_ffmpeg("-i", base, "-map", "0:a:0", "-ac", 2, "-ar", rate, "-f", "s16le", "-"), "<i2")
    per, total = rate // FPS, sum(b - a for a, b in parts)
    sound = np.zeros((max(len(raw) // 2, parts[-1][1] * per) + 2 * half, 2), "<i2")  # silence before and after
    sound[half:half + len(raw) // 2] = raw.reshape(-1, 2)
    ramp = np.sin(np.linspace(0, np.pi / 2, 2 * half))[:, None]
    mixed, at = np.zeros((total * per + 2 * half, 2), "float32"), 0
    for a, b in parts:
        piece = sound[a * per:b * per + 2 * half].astype("float32")
        piece[:2 * half] *= ramp
        piece[-2 * half:] *= ramp[::-1]
        mixed[at:at + len(piece)] += piece
        at += (b - a) * per
    with wave.open(str(out), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(mixed[half:-half].clip(-32768, 32767).astype("<i2").tobytes())


def _zooms(parts):
    """[(first frame, frame after the last)] of the edited video shown closer. It changes only at a cut."""
    out, at, since, near = [], 0, 0, False
    for a, b in parts:
        if at - since >= HOLD * FPS:
            if near:
                out.append((since, at))
            since, near = at, not near
        at += b - a
    return out + [(since, at)] if near else out


def _within(spans):
    """An ffmpeg test for "this frame is in one of these", paired up like a tree: it refuses a sum of over 100 in a row."""
    tests = [f"between(n,{a},{b - 1})" for a, b in spans]
    while len(tests) > 1:
        tests = [f"({'+'.join(tests[i:i + 2])})" for i in range(0, len(tests), 2)]
    return tests[0]


def render(base, film, sound, out_dir):
    """Writes 01.png (the cover) and reel.mp4 from plan(). A failure leaves the old files as they were."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        pictures = Path(base).with_name("pictures")
        layers = _layers(film, pictures, tmp)
        inserts = [s for s in film["shows"] if s["kind"] == "clip"]
        first, last = film["parts"][0][0], film["parts"][-1][1]  # only this stretch is read, not all of a long recording
        keep = _within([(a - first, b - first) for a, b in film["parts"]])
        graph = f"[0:v]select='{keep}',setpts=N/{FPS}/TB[cut];"
        near = _zooms(film["parts"]) if film["zoom"] else []
        if near:
            # Zoomed towards the upper middle, where a face usually is.
            graph += (f"[cut]split[a][b];[b]scale={round(WIDTH * ZOOM / 2) * 2}:-2,"
                      f"crop={WIDTH}:{HEIGHT}:(iw-ow)/2:(ih-oh)*0.3[near];"
                      f"[a][near]overlay=enable='{_within(near)}'[cut2];")
        else:
            graph += "[cut]null[cut2];"
        n = 0
        for n, s in enumerate(inserts, 1):  # under the captions; one that is too short holds its last frame
            graph += (f"[{n}:v]setpts=PTS-STARTPTS+{s['start']:.4f}/TB[l{n}];[cut{n + 1}][l{n}]overlay=eof_action=repeat:"
                      f"enable='between(n,{round(s['start'] * FPS)},{round(s['end'] * FPS) - 1})'[cut{n + 2}];")
        for n, (_, down) in enumerate(layers, len(inserts) + 1):
            graph += f"[{n}:v]fps={FPS},format=rgba[l{n}];[cut{n + 1}][l{n}]overlay=0:{down}:eof_action=pass[cut{n + 2}];"
        graph += f"[cut{n + 2}]format=yuv420p[v]"
        script = tmp / "graph.txt"
        script.write_text(graph, "utf-8")  # a long list of cuts would not fit on a Windows command line
        if sound:
            _cut_sound(base, film["parts"], tmp / "sound.wav")
        video = tmp / "reel.mp4"
        _ffmpeg("-ss", max(0, first - 0.25) / FPS, "-t", (last - first + 1) / FPS, "-i", base, *(a for s in inserts for a in ("-i", pictures / s["picture"])),
                *(a for one, _ in layers for a in ("-f", "concat", "-i", one)),
                *(["-i", tmp / "sound.wav"] if sound else []),
                "-/filter_complex", script, "-map", "[v]",
                *(["-map", f"{n + 1}:a:0", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", 48000, "-c:a", "aac", "-b:a", "192k"]
                  if sound else []),
                "-frames:v", sum(b - a for a, b in film["parts"]),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", 20, "-maxrate", "8M", "-bufsize", "16M",
                *CLEAN, video)
        cover = film["captions"][0]["end"] - 0.1 if film["captions"] else film["seconds"] / 2
        _ffmpeg("-ss", max(0, cover), "-i", video, "-frames:v", 1, tmp / "cover.png")
        part = out_dir / "reel.mp4.tmp"
        shutil.copyfile(video, part)
        os.replace(part, out_dir / "reel.mp4")
        (out_dir / "01.png").write_bytes(strip_png((tmp / "cover.png").read_bytes()))
    return [out_dir / "01.png", out_dir / "reel.mp4"]
