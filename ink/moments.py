"""Finds the parts of a long talk that could be posted on their own, each as its own clip.

A small local model reads a few minutes at a time and picks sentences by number. Rules turn a pick into a clip: whole
sentences, a watchable length, no overlaps, and an opening that does not lean on what was said before it. Then the model
reads each clip alone, as a stranger would. With no model, longer pauses in the talk say where a clip could start.
"""

from ink import clip, llm

STRETCH, SHARE = 330, 60  # seconds the model reads at a time, and how much of it the next stretch reads again
MOST = 12
# What a clip is, in words the author sees. The model picks one of these and never writes its own.
WHY = {"story": "tells a story", "tip": "gives a tip", "opinion": "makes a strong point", "question": "answers a question",
       "personal": "says something personal", "funny": "a funny moment"}
LEANS = {"and", "but", "or", "because", "which", "then", "also", "he", "she", "they", "him", "her", "them"}


def find(words, seconds, model=""):
    """([{"start", "end", "why"}], best first, and True when the model was asked and gave no answer)."""
    said = clip.sentences(words)
    if seconds <= clip.LONG or len(said) < 6:
        return [], False
    texts = [" ".join(w for w, _ in words[a:b + 1]) for a, b in said]
    picks, answered = [], False
    for first, last in stretches([words[a][1] for a, _ in said]):
        found = llm.video_moments(texts[first:last + 1], model) if model else None
        answered = answered or found is not None
        picks += [(rank, first + a, first + b) for rank, (a, b) in enumerate(found or [])]
    if not answered:
        picks = [(rank, *pick) for rank, pick in enumerate(by_pauses(words, said))]
    clips = []
    for rank, first, last in picks:
        if not 0 <= first <= last < len(said):
            continue
        first, leans = _own_opening(texts, first)
        for start, end in clip.moments([(first, last)], words, seconds):
            text = " ".join(w for w, at in words if start <= at < end)
            seen = llm.clip_check(text, list(WHY), model) if answered else None
            weak = leans + (0 if seen is None else (not seen["alone"]) + (not seen["ends"]))
            clips.append((weak, rank, {"start": start, "end": end, "why": WHY[seen["why"]] if seen else ""}))
    out = []
    for _, _, one in sorted(clips, key=lambda c: c[:2]):  # a tie stays in the order of the talk
        if len(out) < MOST and all(one["end"] <= c["start"] or one["start"] >= c["end"] for c in out):
            out.append(one)
    return out, bool(model) and not answered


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


def by_pauses(words, said):
    """[(first sentence, last sentence)], the longest pause first: people stop before they start on something new."""
    starts = [words[a][1] for a, _ in said]
    gaps = [0] + [starts[i] - words[said[i - 1][1]][1] for i in range(1, len(said))]
    out = []
    for first in sorted(range(len(said)), key=lambda i: -gaps[i]):
        ends = [i for i in range(first, len(said) - 1) if 30 <= starts[i + 1] - starts[first] <= 75]
        if ends:
            out.append((first, max(ends, key=lambda i: gaps[i + 1])))
    return out[:MOST * 3]


def still(base, at):
    """One moment of the recording as a small JPEG."""
    return clip._ffmpeg("-ss", at, "-i", base, "-frames:v", 1, "-vf", "scale=270:-2", "-f", "image2pipe", "-c:v", "mjpeg",
                        "-pix_fmt", "yuvj420p", "-")
