"""The author's saved style: what every animated edit looks like, whoever the AI is.

Fonts by job, colours, the captions' colours, how things move, and a few habits. The studio gives these to the editor and
holds its graphics to them, so one video looks like the next. <jobs>/style.json may change any part of it; without that
file, or when it cannot be used, the studio's "Calm" style is the one. Captions are in Bricolage Grotesque in every style:
sequence.html, motion.html and web/workspace.css name it."""

import json
import re
import sys
from pathlib import Path

from ink import blocks, editor

FILE = "style.json"  # in the jobs folder
CALM = {
    "name": "Calm",
    "colors": {"back": "#14130F", "ink": "#F6F1E7", "accent": "#FFB83D", "second": "#6FA8FF"},
    "fonts": {"headline": "Instrument Serif", "text": "Bricolage Grotesque", "note": "Caveat"},
    "captions": {"color": "#ffffff", "mark": "#ffb83d"},
    "motion": {"enter": 0.45, "exit": 0.3, "ease": "cubic-bezier(.16,1,.3,1)"},
    "habits": ["One large line in the headline font per graphic, at most.",
               "The note font is a short aside of a few words, at most twice in a video.",
               "The accent colour marks the one thing that matters in a picture, nothing else."],
}


# A colour written as #hex, and not an id that happens to look like one: #add{ }, url(#fade), querySelector("#bed").
NAMED_COLOUR = re.compile(r"""(?<!url\()(?<!href=["'])(?<!Selector\(["'])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})"""
                          r"""(?![0-9a-zA-Z_-])(?![^;{}()<'"]*\{)""")


def _preset(name, about, colors, headline="Instrument Serif", ready=False, needs=(), captions=None, **more):
    return {**CALM, "name": name, "about": about, "colors": dict(zip(("back", "ink", "accent", "second"), colors)),
            "fonts": {**CALM["fonts"], "headline": headline},
            "captions": {"color": "#ffffff", "mark": colors[2].lower(), **(captions or {})},
            "ready": ready, "needs": list(needs), "strict": True, **more}


# What ffmpeg does to the footage itself in a style: faded colour, grain, darker corners.
GRADES = {"documentary": "eq=saturation=0.8:contrast=1.08,vignette=PI/5",
          "slowed": "eq=saturation=0.35:contrast=1.08,noise=alls=9:allf=t,vignette=PI/5",
          "camcorder": "eq=saturation=0.75:contrast=0.92:brightness=0.02,colorbalance=rs=.05:bs=-.06,gblur=sigma=0.8,noise=alls=14:allf=t"}


def grade(chosen):
    return GRADES.get(chosen, "")


SPEEDS = {"slowed": 0.8}  # the whole video plays at this speed, words and graphics with it: 30 pictures a second become 24


def speed(chosen):
    return SPEEDS.get(chosen, 1)


# The styles the author can choose for a project. "ready" is whether its own look can be made yet.
STYLES = {
    "calm": {**CALM, "about": "Your own: serif titles, warm amber, quiet movement.", "ready": True, "needs": []},
    "behind": _preset("Word behind you", "One huge word behind your head for each idea.",
                      ("#101014", "#F4F1EA", "#FFB83D", "#6FA8FF"), "Anton", ready=True, needs=["cutout"], blocks=["big"],
                      habits=["The huge word is the main picture: a few times in a video, on the word that matters."]),
    "collage": _preset("Paper collage", "Torn paper, cut-out pictures and hand-drawn marks.",
                       ("#17171A", "#F4EFE3", "#F2C14E", "#E4572E"), "Bricolage Grotesque", ready=True, needs=["cutout", "stock"],
                       blocks=["paper", "page"], habits=["Flat paper shapes with torn edges, and marks that look drawn by hand.",
                                                        "Two colours on top of the paper at most."]),
    "page": _preset("Highlighted page", "A printed page slides in and a highlighter crosses the key line.",
                    ("#14130F", "#F6F1E7", "#FFD84D", "#6FA8FF"), ready=True, blocks=["page"],
                    habits=["The page with its highlighter is the main picture: two or three times in a video.",
                            "Between pages the speaker fills the screen. Little else is drawn."]),
    "documentary": _preset("Documentary", "Footage over the whole screen with a short glowing line.",
                           ("#05080D", "#EAF2F8", "#5FD3E8", "#FFB83D"), "Bricolage Grotesque", ready=True, needs=["stock"],
                           blocks=["glow"], motion={"enter": 0.8, "exit": 0.5, "ease": "cubic-bezier(.22,1,.36,1)"},
                           habits=["Slow and quiet: short glowing lines, and few of them.",
                                   "Full-screen pictures of places and things move slowly, never pop."]),
    "slowed": _preset("Slowed sermon", "One big word at a time on a faded, grainy picture, played a little slower.",
                      ("#0B0B0C", "#F2F0EB", "#E9E4D8", "#A8A29A"), "Anton", ready=True,
                      captions={"style": "Word", "place": "Free", "y": 66},
                      motion={"enter": 0.7, "exit": 0.5, "ease": "cubic-bezier(.22,1,.36,1)"},
                      habits=["No graphics: the words, one at a time, are the picture. Leave the shots to zooms.",
                              "Come closer (zoom 1.15 to 1.3, no html) on the lines that matter, and stay there for a sentence.",
                              "Cut no pause that gives a line its weight."]),
    "verse": _preset("Verse card", "The words fill the screen, one or two of them in gold.",
                     ("#0F1830", "#F6F1E7", "#E8B64C", "#8FA8D8"), "EB Garamond", ready=True, blocks=["verse"],
                     habits=["The verse card is for scripture and for the one or two lines the video is about.",
                             "One or two gold words on a card, the ones that carry it."]),
    "camcorder": _preset("Old camcorder", "Soft, faded picture with small yellow captions.",
                         ("#16140F", "#F3EBD8", "#FFE94D", "#E4572E"), "Bricolage Grotesque", ready=True,
                         captions={"color": "#ffe94d", "style": "Clean", "place": "Low", "size": 80},
                         habits=["It should feel filmed at home long ago: few graphics or none, plain small words.",
                                 "No slick movement."]),
    "notebook": _preset("Notebook card", "Your video in a card on a cream page, with words beside it.",
                        ("#F3EEE2", "#1B1A17", "#D9642C", "#2E6FD8"), ready=True, blocks=["notebook"],
                        captions={"color": "#1b1a17"},  # dark with a light edge: read on the page and on the video
                        habits=["The card comes three or four times, for a thought at a time, and the speaker fills the screen between.",
                                "Calm: nothing else moves while a card is up."]),
}


def captioned(props, style):
    """The captions' props in this style. What is usual, or what a style set before, gives way; other choices stay."""
    from ink import projects  # projects imports this module
    out = dict(props)
    for key in sorted({k for one in [CALM, *STYLES.values()] for k in one["captions"]}):
        name = f"caption_{key}"
        usual = projects.DEFAULT_PROPS[name]
        given = {one["captions"].get(key, usual) for one in STYLES.values()} | {usual}
        if str(out[name]).lower() in {str(v).lower() for v in given}:
            out[name] = style["captions"].get(key, usual)
    return out


def listed():
    """What the page needs to offer the styles."""
    return [{"id": i, **{k: s[k] for k in ("name", "about", "needs", "ready")}, "speed": speed(i)} for i, s in STYLES.items()]


def load(root, chosen="calm"):
    """The style a project chose. <jobs>/style.json changes the calm one only: it is the author's own."""
    if chosen != "calm" and chosen in STYLES:
        return dict(STYLES[chosen])
    try:
        return _clean(json.loads((Path(root) / FILE).read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:  # a damaged style must not stop an edit
        print(f"{FILE} was not used: {e}", file=sys.stderr)
    return _clean({})


def _clean(given):
    """CALM with the parts given put over it, checked: the values end up in the CSS of the graphics."""
    if not isinstance(given, dict) or set(given) - set(CALM):
        raise ValueError(f"a style has only: {', '.join(CALM)}")
    style = {}
    for key, usual in CALM.items():
        value = given.get(key, usual)
        if isinstance(usual, dict):
            if not isinstance(value, dict) or set(value) - set(usual):
                raise ValueError(f"{key} has only: {', '.join(usual)}")
            value = {**usual, **value}
        style[key] = value
    colours = [*style["colors"].values(), *style["captions"].values()]
    if not all(isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in colours):
        raise ValueError("a colour is written like #1A2B3C")
    if not all(f in list(editor.FONTS) for f in style["fonts"].values()):
        raise ValueError(f"a font is one of: {', '.join(editor.FONTS)}")
    motion = style["motion"]
    if not all(type(motion[k]) in (int, float) and 0.1 <= motion[k] <= 1.5 for k in ("enter", "exit")):
        raise ValueError("enter and exit are 0.1 to 1.5 seconds")
    if not isinstance(motion["ease"], str) or not re.fullmatch(r"cubic-bezier\([0-9., -]+\)", motion["ease"]):
        raise ValueError("ease is a cubic-bezier(...)")
    habits = style["habits"]
    if not isinstance(habits, list) or len(habits) > 20 or not all(isinstance(h, str) and len(h) <= 200 for h in habits):
        raise ValueError("habits is a list of up to 20 short sentences")
    style["name"] = str(style["name"])[:40]
    return style


def theme(style):
    """What a graphic plan calls its theme."""
    return {**style["colors"], "display": style["fonts"]["headline"], "body": style["fonts"]["text"],
            "note": style["fonts"]["note"]}


def told(style):
    """The part of the editor's instructions that is the author's style."""
    colours, fonts, motion = style["colors"], style["fonts"], style["motion"]
    return f"""# The author's style
Every video of theirs looks like this, so you choose no colours and no fonts. Use only these, by their names:
- var(--display), {fonts['headline']}: the opening title and the one big line.
- var(--body), {fonts['text']}: labels, numbers and everything else. The captions are in it too.
- var(--note), {fonts['note']}: a short handwritten aside.
- var(--back) {colours['back']} behind, var(--ink) {colours['ink']} for lines and text, var(--accent) {colours['accent']} for what
  matters, var(--second) {colours['second']} for the other side of a comparison. var(--on-accent) for text on the accent.
- Things arrive over var(--enter) ({motion['enter']}s) and leave over var(--exit) ({motion['exit']}s), eased with var(--ease).
  Write no cubic-bezier of your own.
{chr(10).join('- ' + h for h in style['habits'])}""" + "".join("\n\n" + part for part in (
        blocks.told(style["blocks"]) if style.get("blocks") else "", STOCK if "stock" in style.get("needs", ()) else "") if part)


STOCK = """# Real pictures for this style
In "stock", list up to four moments where a real picture or clip from a free library would fill the screen, each as
{"from": word, "to": word, "kind": "picture" or "clip", "words": "two to four plain English words for what is seen"}. The
author searches with them and picks. Give those moments no shot of their own."""


def owns(shots, style):
    """(the editor's own drawings that are more than this style takes, how many it takes). A style made by the studio is
    its ready-made shots: a drawing of the editor's own is the exception, one to every two of them."""
    if not style.get("strict"):
        return [], None
    most = sum(bool(s.get("block")) for s in shots) // 2
    return [s for s in shots if s["html"] and not s.get("block")][most:], most


def strays(code, style):
    """What in a graphic's code is not of the style, as sentences for the editor."""
    out = []
    known = {c.lower() for c in style["colors"].values()} | {"#000000", "#ffffff", "#111111"}
    for found in re.findall(NAMED_COLOUR, code):
        digits = found[1:] if len(found) > 5 else "".join(d * 2 for d in found[1:])
        if f"#{digits[:6]}".lower() not in known:
            out.append(f"the colour {found} is not in the style")
    if re.search(r"\b(?:rgb|hsl)a?\(\s*(?!0\s*[, ]\s*0\s*[, ]\s*0|255\s*[, ]\s*255\s*[, ]\s*255)[0-9]", code):
        out.append("a colour written as rgb or hsl is not in the style")
    if "cubic-bezier(" in code:
        out.append("use var(--ease) instead of your own cubic-bezier")
    families = re.findall(r"font(?:-family)?\s*:\s*([^;}\"<]*(?:[\"'][^;}]*)?)", code)
    if any(re.search("|".join(map(re.escape, editor.FONTS)) + r"|Arial|Helvetica|system-ui|Georgia|Impact", f, re.I)
           for f in families):
        out.append("name fonts only as var(--display), var(--body) or var(--note)")
    return list(dict.fromkeys(out))
