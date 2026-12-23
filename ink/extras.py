"""Mood words, pull quotes, captions and song picks."""

import json
import re
from collections import Counter
from pathlib import Path

from ink.poem import ends_sentence

DATA = Path(__file__).resolve().parent / "data" / "songs.json"


def _mood_data():
    return json.loads(DATA.read_text(encoding="utf-8"))


def _words(text):
    return re.findall(r"\w+", text.lower())


def moods(text):
    data = _mood_data()
    counts = Counter(_words(text))
    scored = []
    for index, (name, entry) in enumerate(data.items()):
        score = sum(counts[w.lower()] for w in entry["words"])
        if score > 0:
            scored.append((-score, index, name))
    names = [name for _, _, name in sorted(scored)[:2]]
    return names or ["reflective"]


def songs_for(moods):
    data = _mood_data()
    quotas = [6] if len(moods) == 1 else [4, 2]
    picks = []
    for name, quota in zip(moods, quotas):
        picks += [s for s in data[name]["songs"] if s not in picks][:quota]
    return picks


def pull_quote(units, verse):
    data = _mood_data()
    mood_words = {w.lower() for entry in data.values() for w in entry["words"]}
    best, best_score = "", -1
    for i, unit in enumerate(units[:-1]):
        text = unit["text"]
        if not 30 <= len(text) <= 140:
            continue
        if not verse and not (ends_sentence(text) and (i == 0 or ends_sentence(units[i - 1]["text"]))):
            continue
        score = len(mood_words.intersection(_words(text)))  # different words, so repetition alone does not win
        if score > best_score:
            best, best_score = text, score
    return best


def card_caption(line, signature):
    return "\n\n".join([line, f"— {signature}"] if signature else [line]) + "\n"


def caption(number, title, quote, signature):
    parts = [f"{number:03d}. {title}"]
    if quote:
        parts.append(quote)
    if signature:
        parts.append(f"— {signature}")
    return "\n\n".join(parts) + "\n"
