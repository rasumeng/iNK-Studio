"""Finds the parts of a long talk that could be posted on their own, each as its own clip.

A small local model reads a few minutes at a time and picks sentences by number. Rules turn a pick into a clip: whole
sentences, a watchable length, no overlaps, and an opening that does not lean on what was said before it. Passages read
aloud come last. Then the model reads each clip alone to say what it is, and a hello or goodbye is left out. With no model,
longer pauses in the talk say where a clip could start.
"""

from ink import clip, llm

STRETCH, SHARE = 170, 50  # seconds the model reads at a time, and how much of it the next stretch reads again
MOST = 12
INTRO = 15  # seconds; a clip from before this still has the hello in it, so it comes later
SHORT = 25  # seconds; a shorter pick is usually the start of a longer thought
BEFORE = 60  # seconds before the author pressed the button that may belong to the clip
MARKED = "you marked this"
# What a clip is, in words the author sees. The model picks one of these and never writes its own.
WHY = {"story": "tells a story", "tip": "gives a tip", "opinion": "makes a strong point", "question": "answers a question",
       "personal": "says something personal", "funny": "a funny moment"}
LEANS = {"and", "but", "or", "because", "which", "then", "also", "he", "she", "they", "him", "her", "them",
         "hes", "shes", "theyre", "cause"}
HELLO = "greeting or goodbye"
SPOKEN = clip.FILLERS | {"like", "im", "ive", "its", "thats", "yeah", "okay", "gonna", "gotta", "kinda", "just", "yo", "wow", "really"}


def find(words, seconds, model="", marks=(), tell=lambda share: None):
    """([{"start", "end", "why"}], best first, and True when the model was asked and gave no answer).

    marks are the moments the author pressed the button while recording: those clips come before any other."""
    said = clip.sentences(words)
    out = marked(marks, words, said, seconds)
    if seconds <= clip.LONG or len(said) < 6:
        return out, False
    texts = [" ".join(w for w, _ in words[a:b + 1]) for a, b in said]
    joined = {i for i in range(1, len(said)) if words[said[i][0]][1] <= words[said[i - 1][1]][1]}  # no time to cut between
    most = max(MOST, round(seconds / 300))
    parts = stretches([words[a][1] for a, _ in said])
    turns = -(-len(parts) // most)  # a long talk has more stretches than clips, so its first hour must not take every place
    picks, answered = [], False
    for n, (first, last) in enumerate(parts):
        found = llm.video_moments(texts[first:last + 1], model) if model else None
        answered = answered or found is not None
        picks += [((rank, n % turns), first + a, first + b) for rank, (a, b) in enumerate(found or [])]
        tell((n + 1) / len(parts) * 0.9)
    if not answered:
        picks = [((rank, 0), *pick) for rank, pick in enumerate(by_pauses(words, said, most * 3))]
    clips = []
    for rank, first, last in picks:
        if not 0 <= first <= last < len(said):
            continue
        first, leans = _own_opening(texts, first - (first in joined))
        last = _natural_end(words, said, first, last)
        last += last + 1 in joined
        for start, end in clip.moments([(first, last)], words, seconds):
            text = [w for w, at in words if start <= at < end]
            clips.append((leans + _read_aloud(text) + (start < INTRO), rank, start, end, text))
    for _, _, start, end, text in sorted(clips, key=lambda c: c[:2]):  # a tie stays in the order of the talk
        if len(out) >= most or any(end > c["start"] and start < c["end"] for c in out):
            continue
        why = llm.clip_kind(" ".join(text), [*WHY, HELLO], model) if answered else None
        if why != HELLO:
            out.append({"start": start, "end": end, "why": WHY.get(why, "")})
    return out, bool(model) and not answered


def marked(marks, words, said, seconds):
    """A clip for each press of the button: the whole sentences up to it, from the longest pause in the minute before."""
    out, starts = [], [words[a][1] for a, _ in said]
    for mark in sorted(marks):
        last = max((i for i, at in enumerate(starts) if at <= mark), default=None)
        if last is None:
            continue
        low = max((c["end"] for c in out), default=0)
        inside = [i for i in range(last + 1) if starts[i] >= max(low, starts[last] - BEFORE)] or [last]
        early = [i for i in inside if mark - starts[i] >= SHORT] or inside[:1]
        first = max(early, key=lambda i: starts[i] - (words[said[i - 1][1]][1] if i else 0))
        for start, end in clip.moments([(_own_opening([words[a][0] for a, _ in said], first)[0], last)], words, seconds):
            if start >= low:
                out.append({"start": start, "end": end, "why": MARKED})
    return out


def stretches(starts):
    """[(first sentence, last sentence)] of a few minutes each. Each shares its end with the next, so no moment is split."""
    out, first = [], 0
    while True:
        last = max(i for i, at in enumerate(starts) if i == first or at < starts[first] + STRETCH)
        out.append((first, last))
        if last == len(starts) - 1:
            return out
        first = max(first + 1, next(i for i, at in enumerate(starts) if at >= starts[last] - SHARE))


def _own_opening(texts, first):
    """(where the clip starts, True when it still leans on something said earlier)."""
    def leans(i):
        return clip._plain(texts[i].split()[0]) in LEANS

    for i in range(first, max(-1, first - 3), -1):
        if not leans(i):
            return i, False
    return first, True


def _natural_end(words, said, first, last):
    """The model often picks two sentences of a longer thought. Those run on to the longest pause within a clip's length."""
    starts = [words[a][1] for a, _ in said]
    if last + 1 >= len(said) or starts[last + 1] - starts[first] >= SHORT:
        return last
    ends = [i for i in range(last, len(said) - 1) if SHORT <= starts[i + 1] - starts[first] <= 60]
    return max(ends, key=lambda i: starts[i + 1] - words[said[i][1]][1], default=last)


def _read_aloud(words):
    """True for a passage read from a book, which has almost none of the small words people use when they talk."""
    # shortcut: English only, and the line was drawn on one real talk (readings 53 words or more for each, talking 28 or fewer)
    return len(words) > 40 * sum(clip._plain(w) in SPOKEN for w in words)


def by_pauses(words, said, most=MOST * 3):
    """[(first sentence, last sentence)], the longest pause first: people stop before they start on something new."""
    starts = [words[a][1] for a, _ in said]
    gaps = [0] + [starts[i] - words[said[i - 1][1]][1] for i in range(1, len(said))]
    out = []
    for first in sorted(range(len(said)), key=lambda i: -gaps[i]):
        ends = [i for i in range(first, len(said) - 1) if 30 <= starts[i + 1] - starts[first] <= 75]
        if ends:
            out.append((first, max(ends, key=lambda i: gaps[i + 1])))
    return out[:most]


def still(base, at):
    """One moment of the recording as a small JPEG."""
    return clip._ffmpeg("-ss", at, "-i", base, "-frames:v", 1, "-vf", "scale=270:-2", "-f", "image2pipe", "-c:v", "mjpeg",
                        "-pix_fmt", "yuvj420p", "-")
