"""Spelling fixes, text units and rule-based slide breaks for a poem."""

from __future__ import annotations

import difflib
import functools
import importlib.resources
import re

from spellchecker import SpellChecker

WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
SENTENCE_END = re.compile(r"[.!?…][\"'”’»)]*\s+")
PIECE_BREAK = re.compile(r"(?<=[,;:–—])\s+|\s+(?=[–—-]\s)")
ABBREVIATIONS = {"Mr", "Mrs", "Dr", "St"}
MIN_LINE = 24  # verse lines count as at least this many characters
IDEAL = 130
SENTENCE_MAX = 180
LONG_LINE = 80  # a paragraph on one line longer than this was written as prose


def _key(word: str) -> str:
    return word.replace("’", "'").lower()


def _one_edit(a: str, b: str) -> bool:
    """True when a and b differ by exactly one insertion, deletion or substitution."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1 :] == b[i + 1 :]
    return a[i:] == b[i + 1 :]


def _match_case(src: str, dst: str) -> str:
    if src.isupper():
        return dst.upper()
    if src[:1].isupper() and src[1:].islower():
        return dst[:1].upper() + dst[1:]
    return dst.lower()


@functools.cache
def _spell() -> SpellChecker:
    return SpellChecker()


@functools.cache
def _codespell() -> dict[str, tuple[list[str], bool]]:
    """wrong -> (candidates, ambiguous). Ambiguous when the entry ends with a comma or has several."""
    path = importlib.resources.files("codespell_lib") / "data" / "dictionary.txt"
    table: dict[str, tuple[list[str], bool]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "->" not in line:
            continue
        wrong, right = line.split("->", 1)
        candidates = [c.strip() for c in right.split(",") if c.strip()]
        if candidates:
            ambiguous = right.rstrip().endswith(",") or len(candidates) > 1
            table.setdefault(wrong.strip(), (candidates, ambiguous))
    return table


def _codespell_fix(key: str) -> str | None:
    entry = _codespell().get(key)
    if entry is None:
        return None
    candidates, ambiguous = entry
    if not ambiguous:
        return candidates[0]
    near = [c for c in candidates if _one_edit(key, c)]
    return near[0] if len(near) == 1 else None


def _doubled_fix(key: str) -> str | None:
    found = set()
    for i in range(len(key) - 1):
        if key[i] == key[i + 1]:
            candidate = key[:i] + key[i + 1 :]
            if _spell().known([candidate]):
                found.add(candidate)
    return found.pop() if len(found) == 1 else None


def _nt_fix(key: str) -> str | None:
    if not key.endswith("n't"):
        return None
    spell = _spell()
    near = {
        w
        for w in spell.edit_distance_1(key)
        if w.endswith("n't") and _one_edit(key, w) and spell.known([w])
    }
    return near.pop() if len(near) == 1 else None


def _suggest(key: str) -> str | None:
    """The closest-looking known word, the more common one on a tie. Only ever shown, never applied."""
    words = _spell().word_frequency.dictionary
    pool = [w for w in words if w[0] == key[0] and abs(len(w) - len(key)) < 3]
    close = difflib.get_close_matches(key, pool, n=5, cutoff=0.75)
    return max(close, key=lambda w: (difflib.SequenceMatcher(None, w, key).ratio(), words[w]), default=None)


def fix_spelling(text: str, fixes: dict[str, str]) -> tuple[str, list[dict], list[dict]]:
    """Return (corrected text, fixed, unsure). Only words the author or the rules are certain of change."""
    author = {_key(k): v for k, v in fixes.items()}
    spell = _spell()
    keys = {_key(w) for w in WORD.findall(text)}
    unknown = spell.unknown(list(keys))
    fixed: list[dict] = []
    unsure: list[dict] = []
    seen_fixed: set[tuple[str, str]] = set()
    seen_unsure: set[str] = set()

    def replace(match: re.Match) -> str:
        word = match.group()
        key = _key(word)
        if key in author:
            if author[key] == key:
                return word
            right = author[key]
            new = right if right != right.lower() else _match_case(word, right)  # "i=I" is taken literally
        elif key not in unknown:
            return word
        else:
            found = _codespell_fix(key) or _doubled_fix(key) or _nt_fix(key)
            if found is None:
                if word not in seen_unsure:
                    seen_unsure.add(word)
                    unsure.append({"word": word, "suggestion": _suggest(key)})
                return word
            new = _match_case(word, found)
        if "’" in word:
            new = new.replace("'", "’")
        if new != word and (word, new) not in seen_fixed:
            seen_fixed.add((word, new))
            fixed.append({"from": word, "to": new})
        return new

    return WORD.sub(replace, text), fixed, unsure


def _is_abbreviation(before: str) -> bool:
    if re.fullmatch(r"\d{1,2}", before):
        return True  # the number of a list item stays with its text
    match = re.search(r"([^\W\d_]+)$", before)
    return bool(match) and (len(match.group(1)) == 1 or match.group(1) in ABBREVIATIONS)


def _cap_length(sentence: str) -> list[str]:
    """Split a long sentence at the cut nearest its middle, recursively, until pieces fit."""
    if len(sentence) <= SENTENCE_MAX:
        return [sentence]
    cuts = list(PIECE_BREAK.finditer(sentence))
    if not cuts:
        return [sentence]
    middle = len(sentence) / 2
    cut = min(cuts, key=lambda m: abs(m.start() - middle))
    return _cap_length(sentence[: cut.start()]) + _cap_length(sentence[cut.end() :])


def _sentences(paragraph: str) -> list[str]:
    pieces, start = [], 0
    for match in SENTENCE_END.finditer(paragraph):
        if match.group()[0] == "." and _is_abbreviation(paragraph[: match.start()]):
            continue
        if paragraph[: match.start() + 1].endswith(("...", "…")) and paragraph[match.end() :][:1].islower():
            continue  # the sentence trails off, then goes on
        pieces.append(paragraph[start : match.start() + len(match.group().rstrip())])
        start = match.end()
    pieces.append(paragraph[start:])
    return [p for piece in pieces for p in _cap_length(piece.strip()) if p]


def _paragraphs(text: str) -> list[list[str]]:
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    paragraphs = [[line.rstrip() for line in block.split("\n") if line.strip()] for block in blocks]
    return [p for p in paragraphs if p]


def is_verse(text: str) -> bool:
    """Lines broken by hand make it verse, unless at least half the paragraphs are one long line."""
    paragraphs = _paragraphs(text)
    long = sum(len(p) == 1 and len(p[0]) > LONG_LINE for p in paragraphs)
    return any(len(p) > 1 for p in paragraphs) and 2 * long < len(paragraphs)


def split_units(text: str) -> list[dict]:
    """Smallest pieces a slide break can fall between. Joined, they give back the input's words.

    Each unit has "verse" too: True for line units, False for sentence units. The size and
    break rules need it.
    """
    verse = is_verse(text)
    units = []
    for index, lines in enumerate(_paragraphs(text)):
        pieces = lines if verse else [s for line in lines for s in _sentences(line.strip())]
        for position, piece in enumerate(pieces):
            units.append({"text": piece, "gap": position == 0 and index > 0, "verse": verse})
    return units


def _unit_size(unit: dict) -> int:
    length = len(unit["text"])
    return max(length, MIN_LINE) if unit.get("verse") else length


def slide_size(units: list[dict]) -> int:
    return sum(_unit_size(u) for u in units)


def _opening(unit: dict) -> tuple[str, ...]:
    return tuple(WORD.findall(unit["text"].lower())[:2])


def ends_sentence(text: str) -> bool:
    return text.rstrip().rstrip("\"'”’»)]").endswith((".", "!", "?", "…"))


def _start_penalty(units: list[dict], start: int) -> float:
    """Cost of a slide beginning at unit `start`. Negative is a reward."""
    if start == 0:
        return 0.0
    previous, current = units[start - 1], units[start]
    verse = current.get("verse", False)
    penalty = 0.0
    if current["gap"]:
        penalty -= 3.0 if verse else 0.5
    if _opening(current) and _opening(current) == _opening(previous):
        penalty += 1.0
    if not verse and not ends_sentence(previous["text"]):
        penalty += 0.5
    return penalty


def _solve(units: list[dict], prefix: list[int], limit: float, ideal: float) -> list[int]:
    n = len(units)
    best = [0.0] + [float("inf")] * n
    previous = [0] * (n + 1)
    for end in range(1, n + 1):
        for start in range(end):
            size = prefix[end] - prefix[start]
            if end - start > 1 and size > limit:
                continue
            total = best[start] + ((size - ideal) / ideal) ** 2 + _start_penalty(units, start)
            if total < best[end]:
                best[end], previous[end] = total, start
    starts = []
    end = n
    while end > 0:
        starts.append(previous[end])
        end = previous[end]
    return sorted(starts)


def break_by_rules(units: list[dict], limit: int = 230, max_slides: int = 19) -> list[int]:
    """0-based start index of each slide, beginning with 0."""
    if not units:
        return []
    prefix = [0]
    for unit in units:
        prefix.append(prefix[-1] + _unit_size(unit))
    ideal = float(IDEAL)
    while True:
        starts = _solve(units, prefix, limit, ideal)
        if len(starts) <= max_slides:
            return starts
        limit *= 1.25
        ideal *= 1.25
