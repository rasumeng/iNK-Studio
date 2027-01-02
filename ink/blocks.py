"""Ready-made shots for the animated edit: the editor names one and the words, the studio writes the code.

So a style looks the same from one video to the next. The text is always the words that were said; the editor chooses
only which, and which of them stand out. The code is drawn like any other graphic (ink/motion.py): each word is timed by
var(--wN), N its number."""

import html

PAPER, PRINT = "#F3EEE2", "#1B1A17"  # a printed page is this whatever the style's colours are
KRAFT = "#D8CCB2"
BLOCKS = {  # name: (places it can take, the first is the usual one, most words, what the editor is told)
    "page": (("top", "away"), 36, "a printed page slides in with the words, and a highlighter crosses the gold ones as they "
             "are said. For a verse, a quote or the key line."),
    "verse": (("away",), 30, "the words fill the screen and arrive as they are said, the gold ones in the accent colour. "
              "For a verse or the line the video is about."),
    "notebook": (("over",), 16, "the video is seen through a tilted card on a cream page, with the words beside it. For a "
                 "thought the speaker should stay in view for."),
    "paper": (("away",), 8, "the speaker stands on a paper page and the words land on torn strips behind their head, the "
              "gold ones underlined by hand. For a list, a turn or a strong phrase."),
    "glow": (("over", "away"), 10, "one short glowing line. For a phrase that sets the scene."),
    "big": (("over",), 6, "one word, as wide as the screen, behind the speaker's head. From and to are the phrase it "
            "stays up for, and the word shown is the first gold one. For the one word a sentence is about."),
}


def told(names):
    """What the editor is told about the shots of a style."""
    rows = "\n".join(f'- "{n}" (place {" or ".join(BLOCKS[n][0])}, up to {BLOCKS[n][1]} words): {BLOCKS[n][2]}' for n in names)
    return f"""# The ready-made shots of this style
Use them for its main moments, and write a graphic of your own only for what they cannot show. Such a shot is
{{"from": word, "to": word, "block": name, "gold": [one or two word numbers], "title": "optional", "idea": "..."}} with no
html, css or js. It shows the words said from "from" to "to", and the captions are off meanwhile. "title" is a small line
above them, such as a verse reference, and like all words it must have been said.
{rows}"""


def _fit(text, wide, high, least, most):
    """A letter size in pixels at which text about fills wide x high."""
    return int(max(least, min(most, (wide * high / (max(1, len(text)) * 0.52 * 1.25)) ** 0.5)))


def _words(said, gold, cls="w"):
    return " ".join(f'<span class="{cls}{" gold" if n in gold else ""}" style="--at:var(--w{n})">{html.escape(w)}</span>'
                    for n, w in said)


def _title(title):
    return f"<p class='title'>{html.escape(title)}</p>" if title else ""


def _page(said, gold, title, canvas, place, mark, **_):
    width, height = canvas[0], canvas[1] // 2 if place == "top" else canvas[1]
    top, bottom = (0.12, 0.90) if place == "top" else (0.16, 0.74)
    size = _fit(" ".join(w for _, w in said), width * 0.72, height * (bottom - top) * (0.62 if title else 0.78), 42, 96)
    css = (f".sheet{{position:absolute;left:7%;right:7%;top:{top:.0%};height:{bottom - top:.0%};background:{PAPER};color:{PRINT};"
           "transform:rotate(-1.2deg);box-shadow:0 26px 60px rgba(0,0,0,.45);display:flex;flex-direction:column;justify-content:center;"
           "padding:0 6%;text-align:center;animation:in var(--enter) var(--ease) both}"
           "@keyframes in{from{translate:0 120%}}"
           ".title{font:700 40px var(--body);letter-spacing:.14em;text-transform:uppercase;padding-bottom:18px;margin-bottom:24px;"
           f"border-bottom:3px solid {PRINT}}}"
           f".text{{font:400 {size}px/1.28 var(--display)}}"
           f".gold{{background:linear-gradient({mark},{mark}) no-repeat left 62%/0% 74%;"
           "animation:mark var(--enter) var(--ease) var(--at) forwards}"
           "@keyframes mark{to{background-size:100% 74%}}")
    return f"<div class='sheet'>{_title(title)}<p class='text'>{_words(said, gold)}</p></div>", css


def _verse(said, gold, title, canvas, **_):
    size = _fit(" ".join(w for _, w in said), canvas[0] * 0.8, canvas[1] * 0.56, 64, 170)
    css = (".light{position:absolute;inset:0;background:radial-gradient(circle at 50% 38%,var(--accent),transparent 62%);opacity:.16}"
           ".mid{position:absolute;left:8%;right:8%;top:10%;bottom:20%;display:flex;flex-direction:column;justify-content:center;"
           "text-align:center}"
           ".title{font:700 46px var(--body);letter-spacing:.18em;text-transform:uppercase;color:var(--accent);margin-bottom:46px}"
           f".text{{font:400 {size}px/1.22 var(--display)}}"
           ".w{display:inline-block;animation:in var(--enter) var(--ease) var(--at) both}"
           "@keyframes in{from{opacity:0;translate:0 30px}}"
           ".gold{color:var(--accent)}"
           ".rule{width:150px;height:6px;margin:54px auto 0;background:var(--accent)}")
    return f"<div class='light'></div><div class='mid'>{_title(title)}<p class='text'>{_words(said, gold)}</p><div class='rule'></div></div>", css


def window(canvas, face):
    """(left, top, width, height) of the notebook card: around the speaker's face, or the middle when none was found."""
    width, height = canvas
    if face:
        cx, tall, brow = (face["left"] + face["right"]) / 2, face["bottom"] - face["top"], face["top"]
    else:
        cx, tall, brow = width / 2, height * 0.18, height * 0.36
    w = min(width * 0.78, max(width * 0.62, tall * 2))
    h = min(height * 0.48, max(height * 0.34, tall * 2.2))
    left = min(width - w - 40, max(40, cx - w / 2))
    top = max(brow - tall * 0.6, min(brow - tall * 0.35, height * 0.27))  # clear of the hair, with room for the words above
    top = min(height - h - height * 0.08, max(height * 0.04, top))
    return round(left), round(top), round(w), round(h)


def _notebook(said, gold, title, canvas, face, safe, **_):
    width, height = canvas
    x, y, w, h = window(canvas, face)
    lean = f"rotate(-2.5 {x + w / 2} {y + h / 2})"
    hole = (f"M{x + 28},{y}h{w - 56}a28,28 0 0 1 28,28v{h - 56}a28,28 0 0 1 -28,28h{-(w - 56)}a28,28 0 0 1 -28,-28v{-(h - 56)}"
            "a28,28 0 0 1 28,-28z")
    turn = f"transform='{lean}'"
    above, below = y - safe["top"], safe["bottom"] - (y + h)
    top, room = (safe["top"], above - 50) if above >= below else (y + h + 50, below - 60)
    size = _fit(" ".join(t for _, t in said), (safe["right"] - safe["left"]) * 0.9, max(90, room - (60 if title else 0)), 56, 110)
    lines = "".join(f"<path d='M0,{at}H{width}'/>" for at in range(120, height, 96))
    svg = (f"<svg class='paper' viewBox='0 0 {width} {height}' preserveAspectRatio='none'><defs><mask id='hole'>"
           f"<rect x='-200' y='-200' width='{width + 400}' height='{height + 400}' fill='white'/><path d='{hole}' {turn} fill='black'/></mask></defs>"
           f"<g mask='url(#hole)'><rect x='-200' y='-200' width='{width + 400}' height='{height + 400}' fill='var(--back)'/>"
           f"<g stroke='var(--ink)' stroke-width='2' opacity='.09'>{lines}</g></g>"
           f"<path d='{hole}' {turn} fill='none' stroke='#FFFFFF' stroke-width='22'/>"
           f"<path d='{hole}' {turn} fill='none' stroke='var(--ink)' stroke-width='3' opacity='.35'/></svg>")
    css = (".paper{position:absolute;inset:0;width:100%;height:100%;animation:in var(--enter) var(--ease) both}"
           "@keyframes in{from{opacity:0;scale:1.25}}"
           f".side{{position:absolute;left:{safe['left']}px;width:{safe['right'] - safe['left']}px;top:{round(top)}px;"
           f"height:{round(max(90, room))}px;display:flex;flex-direction:column;justify-content:center;text-align:center}}"
           ".title{font:700 36px var(--body);letter-spacing:.14em;text-transform:uppercase;color:var(--accent);margin-bottom:10px}"
           f".text{{font:400 {size}px/1.15 var(--display);color:var(--ink)}}"
           ".w{display:inline-block;animation:word var(--enter) var(--ease) var(--at) both}"
           "@keyframes word{from{opacity:0;translate:0 24px}}"
           ".gold{color:var(--accent);font-style:italic}")
    return f"{svg}<div class='side'>{_title(title)}<p class='text'>{_words(said, gold)}</p></div>", css


def _headroom(face, safe, need):
    """Whether there are this many pixels above the speaker's head for words they are then drawn in front of."""
    return not face or face["top"] - safe["top"] >= need


def _paper(said, gold, title, canvas, face, safe, **_):
    width = canvas[0]
    # Above the head, clear of the hair. Without that much room the strips have the screen to themselves.
    if face and _headroom(face, safe, 280):
        top, height = safe["top"] - 70, round(face["top"] - safe["top"] - (face["bottom"] - face["top"]) * 0.18) + 70
    else:
        top, height = round(canvas[1] * 0.2), round(canvas[1] * 0.5)
    rows = [[]]
    for n, word in said:  # strips of a few words
        if rows[-1] and (len(rows[-1]) == 5 or sum(len(w) + 1 for _, w in rows[-1]) + len(word) > 22):
            rows.append([])
        rows[-1].append((n, word))
    size = int(max(40, min(130, height / (len(rows) + bool(title)) / 1.45, width * 0.86 / (max(sum(len(w) + 1 for _, w in r) for r in rows) * 0.5))))
    tears = ("polygon(0 8%,14% 0,31% 6%,52% 1%,70% 7%,88% 0,100% 9%,98% 52%,100% 92%,83% 100%,61% 94%,43% 100%,22% 95%,0 100%,2% 47%)",
             "polygon(1% 0,19% 7%,40% 0,58% 6%,79% 1%,99% 7%,97% 45%,100% 100%,76% 93%,55% 100%,36% 94%,15% 100%,0 91%,3% 50%)")
    strips = "".join(f"<p class='strip' style='--at:var(--w{row[0][0]});rotate:{(-1) ** k * (1.5 + k % 3 * 0.5)}deg;clip-path:{tears[k % 2]}'>"
                     f"{_words(row, gold)}</p>" for k, row in enumerate(rows))
    css = (f".sheet{{position:absolute;inset:0;background:{KRAFT}}}"
           f".all{{position:absolute;left:6%;right:6%;top:{top}px;height:{height}px;display:flex;flex-direction:column;"
           f"align-items:center;justify-content:{'flex-end' if face else 'center'};gap:16px}}"
           f".strip{{background:var(--back);color:{PAPER};font:800 {size}px/1.2 var(--display);padding:.3em .6em;"
           "animation:in var(--enter) var(--ease) var(--at) both}"
           "@keyframes in{from{opacity:0;translate:0 -60px;scale:1.15}}"
           f".title{{font:600 56px var(--note);color:{PRINT}}}"
           ".gold{background:linear-gradient(var(--second),var(--second)) no-repeat left bottom/0% .14em;"
           "animation:line var(--enter) var(--ease) var(--at) forwards}"
           "@keyframes line{to{background-size:100% .14em}}")
    return f"<div class='sheet'></div><div class='all'>{_title(title)}{strips}</div>", css


def _clear(canvas, face, safe, above_only=False):
    """(top, height) of the larger room above or below the speaker's face, inside the part the app leaves free.

    above_only: down to the face, over the hair, for words the speaker is then drawn in front of."""
    if not face:
        return safe["top"], round(canvas[1] * 0.26)
    above, below = face["top"] - safe["top"], safe["bottom"] - face["bottom"]
    if above_only:
        return safe["top"], max(240, round(above))
    return (safe["top"], max(160, round(above) - 30)) if above >= below else (round(face["bottom"]) + 30, max(160, round(below) - 30))


def _glow(said, gold, title, canvas, place, face, safe, **_):
    top, room = (0, canvas[1]) if place == "away" else _clear(canvas, face, safe)
    size = _fit(" ".join(w for _, w in said), canvas[0] * 0.76, min(room, canvas[1] * 0.16) - (60 if title else 0), 48, 112)
    css = (f".line{{position:absolute;left:9%;right:9%;top:{top}px;height:{room}px;display:flex;flex-direction:column;"
           "justify-content:center;text-align:center}"
           ".title{font:700 38px var(--body);letter-spacing:.2em;text-transform:uppercase;color:var(--accent);margin-bottom:18px}"
           f".text{{font:700 {size}px/1.2 var(--display);color:var(--ink);text-shadow:0 0 .35em var(--accent),0 0 .1em #000000}}"
           ".w{display:inline-block;animation:in var(--enter) var(--ease) var(--at) both}"
           "@keyframes in{from{opacity:0;filter:blur(18px)}}"
           ".gold{color:var(--accent)}")
    return f"<div class='line'>{_title(title)}<p class='text'>{_words(said, gold)}</p></div>", css


def _big(said, gold, title, canvas, face, safe, **_):
    n, word = next((one for one in said if one[0] in gold), max(said, key=lambda one: len(one[1])))
    behind = _headroom(face, safe, 200)  # room above the head: the word goes behind it
    top, room = _clear(canvas, face, safe, behind)
    wide = canvas[0] * 0.94 / (max(2, len(word)) * 0.55)
    if behind and face:
        # The hair starts about a fifth of a face above it. The head hides the foot of the letters, a third of their
        # height at most, which is what puts the word behind it and leaves it readable.
        hair = face["top"] - (face["bottom"] - face["top"]) * 0.2
        size = int(min(wide, (hair - safe["top"]) / 0.62, 640))
        room = round(hair + max(size * 0.3, (face["bottom"] - face["top"]) * 0.28)) - top  # a long word is small: lower still
    else:
        size = int(min(wide, room / 0.95, 640))
    css = (f".huge{{position:absolute;left:0;right:0;top:{top}px;height:{room}px;display:flex;justify-content:center;"
           f"align-items:{'flex-end' if behind else 'center'}}}"
           f".w{{white-space:nowrap;font:400 {size}px/1 var(--display);text-transform:uppercase;color:var(--ink);"
           "text-shadow:0 12px 40px rgba(0,0,0,.5);animation:in var(--enter) var(--ease) var(--at) both}"
           "@keyframes in{from{opacity:0;scale:1.5}}"
           ".gold{color:var(--accent)}")
    # it arrives with the phrase, not with its own word, so that it is there long enough to be read
    return f"<div class='huge'>{_words([(n, word)], gold).replace(f'--at:var(--w{n})', f'--at:var(--w{said[0][0]})')}</div>", css


MAKE = {"page": _page, "verse": _verse, "notebook": _notebook, "paper": _paper, "glow": _glow, "big": _big}


def build(shot, said, canvas, face, safe, mark):
    """The shot with its code, made from a {"block", "from", "to", "gold", "title", "place"} one. said: the words of the
    video, as the plan numbers them. "from" and "to" are already checked."""
    name = shot.get("block")
    if name not in list(BLOCKS):
        raise ValueError(f"block must be one of: {', '.join(BLOCKS)}")
    places, most, _ = BLOCKS[name]
    first, last = shot["from"], shot["to"]
    if last - first >= most:
        raise ValueError(f'a "{name}" shows up to {most} words, not {last - first + 1}')
    gold = shot.get("gold") or []
    if not isinstance(gold, list) or not all(type(n) is int for n in gold):
        raise ValueError("gold must be a list of word numbers")
    title = " ".join(str(shot.get("title") or "").split())[:60]
    place = shot.get("place") if shot.get("place") in places else places[0]
    markup, css = MAKE[name]([(n, said[n]["word"]) for n in range(first, last + 1)], set(gold), title,
                             canvas=canvas, place=place, face=face, safe=safe, mark=mark)
    return {**shot, "html": markup, "css": css, "js": "", "place": place, "captions": False, "zoom": 1,
            "behind": name == "big" and _headroom(face, safe, 200) or name == "paper" and _headroom(face, safe, 280)}
