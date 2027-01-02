"""What is said in a project's videos and sounds, heard on the laptop, for captions and for the AI editor.

Cached in <project>/words/<asset id>.json. These are the words as the speech model heard them: nothing rewrites them.
The author's corrections are kept beside them in <asset id>.fixes.json."""

import json
import sys
import unicodedata

from ink import clip, jobs, moments, projects, recording, voice

MAX_WORD = 80  # characters of a corrected word


def _of(asset):
    """What the words belong to: an imported file never changes, the others say when they do."""
    return [asset.get(k) for k in ("digest", "size", "changed")]


def _file(root, project_id, asset, more=""):
    return projects._folder(root, project_id) / "words" / f"{asset['id']}{more}.json"


def _kept(path, asset):
    """What a file in <project>/words holds for this very asset, or None."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if found["of"] == _of(asset) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _stored(root, project_id, asset):
    """{"words": [[word, start ms]], "quiet": [[start s, end s]]} heard before, or None. An old file has no "quiet"."""
    found = _kept(_file(root, project_id, asset), asset)
    if found or asset["source"]["type"] != "job":
        return found
    try:  # a studio recording was heard when it was made
        job = jobs.job_folder(root, asset["source"]["slug"])
        if jobs.read_job(job).get("source") != asset["digest"]:
            return None
        heard = json.loads((job / "heard.json").read_text(encoding="utf-8"))
        return {**heard, "words": [[word, round(start * 1000)] for word, start in heard["words"]]}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def cached(root, project_id, asset):
    """[[word, start ms]] as heard before, or None."""
    found = _stored(root, project_id, asset)
    return found and found["words"]


def heard(root, config, project_id, asset, quiet=False, tell=None):
    """_stored, heard now if it was not before, or if the silences are wanted and were not kept.

    ValueError without the speech model."""
    found = _stored(root, project_id, asset)
    if found and (not quiet or "quiet" in found):
        return found
    folder = projects._folder(root, project_id)
    path = projects._media(root, config, folder, asset)
    if not path:
        raise ValueError("that media is missing")
    streams = projects._ffprobe(path, "-format_whitelist", voice.FORMATS)["streams"]
    sound = any(s["codec_type"] == "audio" for s in streams)
    new = recording.hear(path, {"seconds": asset["duration_ms"] / 1000, "sound": sound}, *([tell] if tell else []))
    words = found["words"] if found else [[word, round(start * 1000)] for word, start in new["words"]]
    made = {"of": _of(asset), "words": words, "quiet": new["quiet"]}  # words once heard are never heard over
    (folder / "words").mkdir(exist_ok=True)
    jobs._write(_file(root, project_id, asset), jobs._dump(made))
    return made


def listen(root, config, project_id, asset, tell=None):
    """[[word, start ms]] of a video or sound, heard now if it was not before."""
    return heard(root, config, project_id, asset, tell=tell)["words"]


def fixes(root, project_id, asset):
    """{"index": the author's correction}, kept beside what was heard, which is never rewritten."""
    found = _kept(_file(root, project_id, asset, ".fixes"), asset)
    return found["fixes"] if found else {}


def corrected(words, fixed):
    """The words with the author's corrections. An empty one stays in place and is left out of captions."""
    return [[fixed.get(str(i), word), at] for i, (word, at) in enumerate(words)]


def fix(root, project_id, asset, payload):
    """Correct one heard word, or undo that with text null."""
    projects._keys(payload, ("i", "text"), "a correction")
    words, i, text = cached(root, project_id, asset), payload.get("i"), payload.get("text")
    if type(i) is not int or "text" not in payload or words is None or not 0 <= i < len(words):
        raise ValueError("send i, the number of a heard word, and text")
    if text is not None:
        text = projects._text(text, "text", MAX_WORD)
        if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in text):
            raise ValueError("a word is one line, without control characters")
    with projects.lock:
        fixed = fixes(root, project_id, asset)
        if text is None:
            fixed.pop(str(i), None)
        else:
            fixed[str(i)] = text.strip()
        path = _file(root, project_id, asset, ".fixes")
        path.parent.mkdir(exist_ok=True)
        jobs._write(path, jobs._dump({"of": _of(asset), "fixes": fixed}))


def asset(root, project_id, asset_id):
    """The video or sound of this project with this id."""
    found = next((a for a in projects._assets(projects._folder(root, project_id)) if a["id"] == asset_id), None)
    if not found:
        raise LookupError("there is no such file in this project")
    if found["kind"] == "image":
        raise ValueError("a picture has no words")
    return found


def view(root, project_id, asset, progress):
    """What the editor sees. progress is the worker's entry while it listens."""
    words = cached(root, project_id, asset)
    if words is None:
        state = progress.get("state")
        state = state if state in ("queued", "running", "error") else "none"
        return {"state": state, "share": progress.get("share") if state == "running" else None,
                "error": progress.get("error") if state == "error" else None, "words": []}
    shown = corrected(words, fixes(root, project_id, asset))
    return {"state": "ready", "share": None, "error": None,
            "words": [{"i": i, "text": text, "heard": was, "start_ms": at}
                      for i, ((text, at), (was, _)) in enumerate(zip(shown, words))]}


def stretch(root, project_id, asset, progress, payload):
    """The caption lines an export draws for this stretch of the file. The page sends its captions set apart, saved or not."""
    projects._keys(payload, ("in_ms", "out_ms", "style", "pieces"), "a stretch")
    in_ms, out_ms, style, pieces = (payload.get(k, d) for k, d in (("in_ms", None), ("out_ms", None), ("style", "Clean"), ("pieces", [])))
    if type(in_ms) is not int or type(out_ms) is not int or not 0 <= in_ms < out_ms <= asset["duration_ms"]:
        raise ValueError("in_ms and out_ms are times in the file, in order")
    if style not in projects.CHOICES["caption_style"]:
        raise ValueError(f"style must be one of: {', '.join(projects.CHOICES['caption_style'])}")
    if not isinstance(pieces, list) or len(pieces) > projects.MAX_PIECES:
        raise ValueError(f"pieces is a list of up to {projects.MAX_PIECES}")
    used = set()
    pieces = [projects._piece(p, {asset["id"]: asset}, used) for p in pieces]
    state = view(root, project_id, asset, progress)["state"]
    words = cached(root, project_id, asset) or []
    return {"state": state, "lines": lines(corrected(words, fixes(root, project_id, asset)), in_ms, out_ms, style, pieces)}


def find_moments(root, config, project_id, asset, tell):
    """The stretches of a long one that could be posted on their own, best first, kept in <asset id>.moments.json."""
    share = 0.8 if cached(root, project_id, asset) is None else 0  # how much of the bar the hearing takes
    words = heard(root, config, project_id, asset, tell=lambda done: tell(done * share))["words"]
    length = asset["duration_ms"]
    found, _ = moments.find([[w, at / 1000] for w, at in words], length / 1000, config.get("model", ""),
                            tell=lambda done: tell(share + done * (1 - share)))
    made = [{"start_ms": max(0, round(m["start"] * 1000)), "end_ms": min(length, round(m["end"] * 1000)),
             "why": m["why"]} for m in found]
    path = _file(root, project_id, asset, ".moments")
    path.parent.mkdir(exist_ok=True)
    jobs._write(path, jobs._dump({"of": _of(asset), "moments": made}))


def moments_view(root, project_id, asset, progress):
    """The moments found, with the words in each as the author corrected them. progress is the worker's entry."""
    state = progress.get("state")
    found = _kept(_file(root, project_id, asset, ".moments"), asset)
    if state not in ("queued", "running", "error"):
        state = "ready" if found else "none"
    out = []
    if state == "ready" and found:
        said = corrected(cached(root, project_id, asset) or [], fixes(root, project_id, asset))
        out = [{**m, "text": " ".join(w for w, at in said if w and m["start_ms"] <= at < m["end_ms"])}
               for m in found["moments"]]
    return {"state": state, "share": progress.get("share") if state == "running" else None,
            "error": progress.get("error") if state == "error" else None, "moments": out}


def start(root, config, project_id, asset, work=listen):
    """Listen, or other work on the words, as the worker runs it: its error is shown to the editor, so it holds no path."""
    try:
        work(root, config, project_id, asset)
    except ValueError:
        raise
    except Exception as e:
        print(f"Words were not heard or searched: {e}", file=sys.stderr)
        raise ValueError("the laptop could not hear this: see serve.log") from None


QUICK = 0.4  # seconds: a caption on screen for less is only a flash, and so is a gap between two
MOST = {"Clean": 8, "Punchy": 3, "Highlight": 5, "Word": 1}  # words a caption shows at once
# A line that ends on one of these leaves the reader waiting for the next.
HANGING = {"a", "an", "the", "to", "of", "in", "on", "at", "for", "with", "from", "by", "than", "and", "but", "or", "if", "that", "it", "is",
           "was", "are", "my", "your", "his", "her", "our", "their", "its", "he", "she", "we", "they", "i", "you", "this",
           "not", "so", "because", "as", "be", "can", "like", "thats", "were",
           "didnt", "dont", "doesnt", "cant", "wont", "isnt", "wasnt"}


OPENING = {**dict.fromkeys(("and", "but", "or", "so", "because", "that", "which", "who", "when", "where", "while", "if"), 0.5),
           **dict.fromkeys(("to", "of", "in", "on", "at", "for", "with", "from", "by", "as", "than"), 2.5)}  # a part begins here


def run(clips, n):
    """(in_ms, out_ms) of the unbroken stretch of the recording around clip n: a split alone does not end a caption."""
    def joined(a, b):
        return (a["asset_id"] == b["asset_id"] and a["out_ms"] == b["in_ms"]
                and all(a["props"].get(k) == b["props"].get(k) for k in projects.CAPTION_PROPS))

    first = last = n
    while first and joined(clips[first - 1], clips[first]):
        first -= 1
    while last + 1 < len(clips) and joined(clips[last], clips[last + 1]):
        last += 1
    return clips[first]["in_ms"], clips[last]["out_ms"]


def lines(words, in_ms, out_ms, style="Clean", pieces=()):
    """Caption lines for one stretch of a file, counted from its start: [{"text", "start_ms", "end_ms", "from_ms", "to_ms",
    "piece", "props", "words": [{"text", "start_ms", "at_ms"}]}]. from_ms, to_ms and at_ms are times in the file.

    pieces are the captions set apart (projects._piece) of this file: each is one line, and has a look of its own in
    "props". One with "captions" "Off" is there too, so that the editor can show it again."""
    begins, ends = round(in_ms * clip.FPS / 1000), round(out_ms * clip.FPS / 1000)
    phrases, before = [], None
    for word, at in words:
        if not word or not begins <= round((at / 1000 + 0.05) * clip.FPS) < ends:
            continue
        piece = next((p for p in pieces if p["from_ms"] <= at < p["to_ms"]), None)
        said = (word, round(max(0, at * clip.FPS / 1000 - begins) / clip.FPS, 3), at)
        if (not phrases or piece is not before
                or piece is None and (phrases[-1][1][-1][0][-1:] in ".!?" or said[1] - phrases[-1][1][-1][1] > 1.2)):
            phrases.append((piece, []))
        phrases[-1][1].append(said)
        before = piece
    made = []
    for piece, said in phrases:
        edges = [0, len(said)] if piece else _breaks(said, MOST[style])
        made += [(piece, said[a:b]) for a, b in zip(edges, edges[1:])]
    for i in range(len(made) - 2, -1, -1):  # words said too quickly to read alone are shown with the next ones
        if (made[i][0] is made[i + 1][0] is None and made[i + 1][1][0][1] - made[i][1][0][1] < (QUICK / 2 if style == "Word" else QUICK)
                and len(made[i][1]) + len(made[i + 1][1]) <= 2 * MOST[style]):  # or quick speech would join them all
            made[i:i + 2] = [(None, made[i][1] + made[i + 1][1])]
    out, seconds = [], (ends - begins) / clip.FPS
    for n, (piece, said) in enumerate(made):
        after = made[n + 1][1][0][1] if n + 1 < len(made) else seconds
        end = said[-1][1] + 1.2
        shown = [[w, t, at] for w, t, at in said]
        if n == 0 and shown[0][1] < QUICK:  # at a cut the next words take over at once, so that captions do not blink
            shown[0][1] = 0
        if piece and piece.get("text"):
            shown = _worded(piece["text"].split(), shown)
        out.append({"text": " ".join(w for w, _, _ in shown), "start_ms": round(shown[0][1] * 1000),
                    "end_ms": round((after if after - end < QUICK else end) * 1000),
                    "from_ms": piece["from_ms"] if piece else said[0][2], "to_ms": piece["to_ms"] if piece else said[-1][2] + 1,
                    "piece": piece and piece["id"], "props": dict(piece["props"]) if piece else {},
                    "words": [{"text": w, "start_ms": round(t * 1000), "at_ms": at} for w, t, at in shown]})
    return out


def _worded(text, said):
    """The author's own wording with the times of the words it stands for, spread evenly when there are more or fewer."""
    spread = [said[round(k * (len(said) - 1) / max(1, len(text) - 1))] for k in range(len(text))]
    return [[word, t, at] for word, (_, t, at) in zip(text, spread)]


def _breaks(said, most):
    """Where a phrase is divided: lines about as long as each other, that end where the sentence takes a breath. One more
    line than it needs is fine when that keeps its parts whole."""
    count = -(-len(said) // most)
    return min((_divided(said, most, len(said) / n, n) for n in (count, count + 1)))[1]


def _divided(said, most, even, bad):
    best = [(0, [0])]  # for the first n words: (how bad, the edges)
    for n in range(1, len(said) + 1):
        word = said[n - 1][0]
        ends = (0 if n == len(said) or word[-1:] in ",;:" else 6 if clip._plain(word) in HANGING
                else OPENING.get(clip._plain(said[n][0]), 3))
        best.append(min((best[a][0] + (n - a - even) ** 2 / 2 + ends, [*best[a][1], n]) for a in range(max(0, n - most), n)))
    return best[-1][0] + bad, best[-1][1]
