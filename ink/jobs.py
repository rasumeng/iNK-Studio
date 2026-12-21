"""Job folders: one poem per folder, each stage rerun only when its inputs change."""

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from ink import extras, llm, poem, render

PKG = Path(__file__).resolve().parent
ROOT = PKG.parent
DEFAULTS = {"signature": "", "signature_image": "", "model": "", "jobs_dir": "", "vault_dir": ""}
STAGES = ["analysis", "storyboard", "slides", "caption", "songs"]
OUTPUTS = {
    "analysis": "analysis.json",
    "storyboard": "storyboard.json",
    "slides": "slides/01.png",
    "caption": "caption.txt",
    "songs": "songs.txt",
}
DESIGN_FILES = [PKG / "render.py", PKG / "templates" / "ivory.html"]
SONGS = PKG / "data" / "songs.json"
SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "with"}
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def load_config():
    config = dict(DEFAULTS)
    path = ROOT / "config.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ValueError(f"config.json is not valid JSON: {e}") from None
        if not isinstance(data, dict):
            raise ValueError("config.json must hold a JSON object")
        unknown = sorted(set(data) - set(DEFAULTS))
        if unknown:
            raise ValueError(f"config.json has unknown key(s): {', '.join(unknown)}")
        config.update(data)
    return config


def jobs_dir(config):
    env = os.environ.get("INK_JOBS_DIR")
    if env:
        return Path(env)
    if config.get("jobs_dir"):
        return ROOT / Path(config["jobs_dir"]).expanduser()
    return Path.home() / "ink-jobs"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _file_sha(path):
    return _sha(path.read_bytes()) if path.is_file() else None


def _json_hash(obj):
    return _sha(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def _dump(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def _write(path, text):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _normalise(text):
    return text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _slug(title):
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "untitled"
    return slug + "-poem" if slug in RESERVED else slug


def title_from(path):
    stem = Path(path).stem
    words = re.sub(r"[-_]+", " ", stem).split()
    if stem == stem.lower():
        last = len(words) - 1
        words = [w.capitalize() if i in (0, last) or w not in SMALL_WORDS else w for i, w in enumerate(words)]
    return " ".join(words)


def read_job(job):
    path = Path(job) / "job.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from None
    if not isinstance(data, dict) or not isinstance(data.get("number"), int) or not isinstance(data.get("title"), str):
        raise ValueError(f"{path} has the wrong shape")
    data.setdefault("model", "")
    data.setdefault("fixes", {})
    data.setdefault("done", {})
    data.setdefault("written", {})
    return data


def _save(job, data):
    _write(Path(job) / "job.json", _dump(data))


def _job_dirs(root):
    root = Path(root)
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if (p / "job.json").is_file())


def _next_number(root):
    numbers = []
    for job in _job_dirs(root):
        try:
            numbers.append(read_job(job)["number"])
        except (OSError, ValueError):
            pass
    return max(numbers, default=0) + 1


def job_folder(root, slug):
    if any(c in slug for c in "/\\:") or slug in ("", ".", ".."):
        raise ValueError(f"'{slug}' is not a job name")
    job = Path(root) / slug
    if not (job / "job.json").is_file():
        raise ValueError(f"no job named '{slug}'")
    return job


def create_job(root, text, title, model, fixes, number=None):
    text = _normalise(text)
    if not text.strip():
        raise ValueError("the poem is empty")
    job = Path(root) / _slug(title)
    if job.exists():
        raise FileExistsError(f"job '{job.name}' already exists; use `ink run {job.name}`")
    if number is None:
        number = _next_number(root)
    job.mkdir(parents=True)
    _write(job / "original.txt", text)
    _save(job, {"title": title, "number": number, "model": model, "fixes": dict(fixes),
                "approved": False, "done": {}, "written": {}})
    return job


def update_options(job, model=None, fixes=None):
    job = Path(job)
    data = read_job(job)
    if model is not None:
        data["model"] = model
    if fixes:
        data["fixes"].update(fixes)
    _save(job, data)


def _signature_image(config):
    rel = config.get("signature_image")
    if not rel:
        return None
    path = ROOT / rel
    if not path.is_file():
        raise ValueError(f"signature image not found: {path}")
    return path


def _unit_ok(unit, slide=False):
    ok = isinstance(unit, dict) and isinstance(unit.get("text"), str) and isinstance(unit.get("gap"), bool)
    return ok and (not slide or isinstance(unit.get("verse"), bool))


def _shape_ok(name, obj):
    if not isinstance(obj, dict):
        return False
    if name == "analysis.json":
        return (isinstance(obj.get("units"), list) and all(_unit_ok(u) for u in obj["units"])
                and isinstance(obj.get("verse"), bool) and isinstance(obj.get("moods"), list)
                and isinstance(obj.get("quote"), str))
    slides = obj.get("slides")
    return isinstance(slides, list) and all(
        isinstance(s, list) and all(_unit_ok(u, slide=True) for u in s) for s in slides)


def _read_json(job, name):
    path = Path(job) / name
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from None
    if not _shape_ok(name, obj):
        raise ValueError(f"{path} has the wrong shape; fix it, or delete it to rebuild it")
    return obj


def _is_verse(text):
    return any(sum(1 for line in block.splitlines() if line.strip()) > 1
               for block in re.split(r"\n\s*\n", text))


def _group(units, starts, verse):
    starts = sorted({0, *(s for s in starts if 0 <= s < len(units))}) if units else []
    ends = starts[1:] + [len(units)]
    return [[{"text": u["text"], "gap": u["gap"], "verse": verse} for u in units[a:b]]
            for a, b in zip(starts, ends)]


def _set(data, *keys):
    """The author's change requests that are set. Unset ones are left out so older jobs stay current."""
    return {k: data[k] for k in keys if data.get(k) not in (None, "")}


def _hashes(job, data, config):
    """Input hash of every stage, from what is on disk now (None if an upstream file is missing)."""
    job = Path(job)
    original = (job / "original.txt").read_text(encoding="utf-8-sig")
    analysis = _read_json(job, "analysis.json") if (job / "analysis.json").exists() else None
    storyboard = _read_json(job, "storyboard.json") if (job / "storyboard.json").exists() else None
    sig = config.get("signature", "")
    sig_img = _signature_image(config)
    return {
        "analysis": _json_hash({"text": original, "fixes": data["fixes"]}),
        "storyboard": _json_hash({"units": analysis["units"], "model": data["model"],
                                  **_set(data, "breaks", "note")}) if analysis else None,
        "slides": _json_hash({
            "slides": storyboard["slides"], "title": data["title"], "signature": sig,
            **_set(data, "slide_text"),
            "image": _file_sha(sig_img) if sig_img else None,
            "design": [_file_sha(p) for p in DESIGN_FILES],
        }) if storyboard else None,
        "caption": _json_hash({"number": data["number"], "title": data["title"],
                               "quote": analysis["quote"], "signature": sig,
                               **_set(data, "caption")}) if analysis else None,
        "songs": _json_hash({"moods": analysis["moods"], "songs": _file_sha(SONGS)}) if analysis else None,
    }


def _current(job, data, stage, digest):
    record = data["done"].get(stage)
    return (digest is not None and record is not None and record.get("in") == digest
            and (Path(job) / OUTPUTS[stage]).exists())


def _stale(job, data, config):
    hashes = _hashes(job, data, config)
    return [s for s in STAGES if not _current(job, data, s, hashes[s])]


def _backup(path):
    n = 1
    while True:
        tag = ".edited" + (str(n) if n > 1 else "")
        copy = path.with_name(path.stem + tag + path.suffix)
        if not copy.exists():
            shutil.copyfile(path, copy)
            return copy
        n += 1


def _put(job, data, name, text):
    """Write a stage output. A file the author changed since we wrote it is copied aside first."""
    path = Path(job) / name
    if path.exists() and _file_sha(path) != data["written"].get(name):
        _backup(path)
    _write(path, text)
    out = _sha(text.encode("utf-8"))
    data["written"][name] = out
    return out


def _done(job, data, ran, stage, digest=None, out=None):
    ran.append(stage)
    data["approved"] = False
    if digest is None:
        data["done"].pop(stage, None)
    else:
        record = {"in": digest}
        if out:
            record["out"] = out
        data["done"][stage] = record
    _save(job, data)


def run_job(job, config, on_stage=None):
    """Run every stale stage. on_stage(name) is called before each stage that runs."""
    job = Path(job)
    sig = config.get("signature", "")
    sig_img = _signature_image(config)
    for name in ("analysis.json", "storyboard.json"):
        if (job / name).exists():
            _read_json(job, name)  # hand edits are checked before anything is written
    data = read_job(job)
    ran = []

    for stage in STAGES:
        digest = _hashes(job, data, config)[stage]
        if _current(job, data, stage, digest):
            continue
        if on_stage:
            on_stage(stage)
        if stage == "analysis":
            original = (job / "original.txt").read_text(encoding="utf-8-sig")
            text, fixed, unsure = poem.fix_spelling(original, data["fixes"])
            units = poem.split_units(text)
            verse = _is_verse(text)
            analysis = {"text": text, "fixed": fixed, "unsure": unsure, "verse": verse, "units": units,
                        "moods": extras.moods(text), "quote": extras.pull_quote(units, verse)}
            out = _put(job, data, "analysis.json", _dump(analysis))
            _done(job, data, ran, stage, digest, out)
        elif stage == "storyboard":
            analysis = _read_json(job, "analysis.json")
            units, model, note = analysis["units"], data["model"], data.get("note") or ""
            splitter, starts = "rules", None
            if data.get("breaks") is not None:
                splitter, starts = "author", data["breaks"]
            elif model:
                starts = (llm.break_by_model(units, model, note=note) if note
                          else llm.break_by_model(units, model))
                if starts is not None:
                    splitter = model
            if starts is None:
                starts = poem.break_by_rules(units)
            slides = _group(units, starts, analysis["verse"])
            out = _put(job, data, "storyboard.json", _dump({"splitter": splitter, "slides": slides}))
            failed = bool(model) and splitter == "rules"  # no record, so the next run asks the model again
            _done(job, data, ran, stage, None if failed else digest, out)
        elif stage == "slides":
            storyboard = _read_json(job, "storyboard.json")
            render.render_slides(data["title"], final_slides(storyboard, data), job / "slides",
                                 signature=sig, signature_image=sig_img)
            _done(job, data, ran, stage, digest)
        elif stage == "caption":
            analysis = _read_json(job, "analysis.json")
            if data.get("caption"):
                text = data["caption"].rstrip() + "\n"  # the author's own caption, used as written
            else:
                text = extras.caption(data["number"], data["title"], analysis["quote"], sig)
            out = _put(job, data, "caption.txt", text)
            _done(job, data, ran, stage, digest, out)
        elif stage == "songs":
            analysis = _read_json(job, "analysis.json")
            text = "".join(line + "\n" for line in extras.songs_for(analysis["moods"]))
            out = _put(job, data, "songs.txt", text)
            _done(job, data, ran, stage, digest, out)

    storyboard = _read_json(job, "storyboard.json")
    return {"ran": ran, "analysis": _read_json(job, "analysis.json"),
            "splitter": storyboard.get("splitter", "rules")}


MAX_TITLE, MAX_CAPTION, MAX_NOTE, MAX_SLIDE = 80, 2200, 500, 1200


def text_units(text, verse=True):
    """Slide text typed by the author: each line is its own line on the slide, a blank line a gap.

    The lines keep the poem's own style (verse or prose), so a retyped slide looks like the rest.
    They are marked typed, so only the author's blank lines add space between them."""
    units, gap = [], False
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            gap = bool(units)
            continue
        units.append({"text": line.rstrip(), "gap": gap, "verse": verse, "typed": True})
        gap = False
    return units


def units_text(units):
    """The reverse of text_units, for showing a slide in an edit box."""
    out = []
    for i, u in enumerate(units):
        if u["gap"] and i:
            out.append("")
        out.append(u["text"])
    return "\n".join(out)


def final_slides(storyboard, data):
    """The slides as rendered: the storyboard, with any slide the author retyped by hand."""
    edits = data.get("slide_text") or {}
    return [text_units(edits[str(i)], verse=bool(slide and slide[0]["verse"])) if str(i) in edits else slide
            for i, slide in enumerate(storyboard["slides"])]


def request_changes(job, title=None, breaks=None, caption=None, note=None, reset_breaks=False,
                    slide_text=None):
    """Record the author's changes and return the request as logged in job.json.

    The author may retype a slide (slide_text: {slide index: text}, "" to go back to the poem's text);
    that text is used exactly as typed and only redraws the slides. Everything the studio does on its
    own still keeps the poem's words."""
    job = Path(job)
    data = read_job(job)
    request = {}
    if title is not None:
        title = " ".join(title.split())
        if not title or len(title) > MAX_TITLE:
            raise ValueError(f"the title must be 1 to {MAX_TITLE} characters")
        data["title"] = request["title"] = title
    if reset_breaks:
        data.pop("breaks", None)
        request["breaks"] = "automatic"
    elif breaks is not None:
        units = len(_read_json(job, "analysis.json")["units"])
        if not all(type(b) is int and 0 <= b < units for b in breaks):
            raise ValueError(f"each break must be a line number from 0 to {units - 1}")
        data["breaks"] = request["breaks"] = sorted({0, *breaks})
    if caption is not None:
        caption = caption.replace("\r\n", "\n").strip()
        if len(caption) > MAX_CAPTION:
            raise ValueError(f"the caption is longer than Instagram's {MAX_CAPTION} characters")
        data["caption"] = request["caption"] = caption  # empty means: write it for me again
    if note is not None:
        note = note.strip()
        if len(note) > MAX_NOTE:
            raise ValueError(f"the note is longer than {MAX_NOTE} characters")
        data["note"] = request["note"] = note
        if note and data.get("breaks") is not None and breaks is None:
            data.pop("breaks")  # a note asks the model to choose again
    moved = "breaks" in request or bool(request.get("note"))
    if moved and data.get("slide_text"):
        data.pop("slide_text")  # slides were regrouped, so the hand-typed ones no longer line up
        request["slide_text"] = "cleared because the breaks moved"
    if slide_text:
        if moved:
            raise ValueError("move the breaks and retype slides in two separate requests")
        count = len(_read_json(job, "storyboard.json")["slides"])
        edits = dict(data.get("slide_text") or {})
        for key, text in slide_text.items():
            if not (str(key).isdigit() and int(key) < count) or not isinstance(text, str):
                raise ValueError(f"there is no slide {key}")
            text = text.replace("\r\n", "\n").strip("\n")
            if len(text) > MAX_SLIDE:
                raise ValueError(f"slide {int(key) + 2} is longer than {MAX_SLIDE} characters")
            if text.strip():
                edits[str(int(key))] = text
            else:
                edits.pop(str(int(key)), None)  # back to the poem's own text
        data["slide_text"] = edits
        request["slide_text"] = {str(int(k)): v for k, v in slide_text.items()}
        if not edits:
            data.pop("slide_text")
    if not request:
        raise ValueError("there is nothing to change")
    data.setdefault("requests", []).append(request)
    data["approved"] = False
    _save(job, data)
    return request


def approve(job, config=None):
    config = load_config() if config is None else config
    job = Path(job)
    data = read_job(job)
    stale = _stale(job, data, config)
    if stale:
        raise ValueError(f"run `ink run {job.name}` first (out of date: {', '.join(stale)})")
    data["approved"] = True
    _save(job, data)


def is_current(job, config=None):
    """True when every stage is up to date."""
    config = load_config() if config is None else config
    return not _stale(Path(job), read_job(job), config)


def status(root, config):
    rows = []
    for job in _job_dirs(root):
        try:
            data = read_job(job)
            if _stale(job, data, config):
                state = "needs run"
            else:
                state = "approved" if data["approved"] else "ready"
            rows.append({"slug": job.name, "title": data["title"], "number": data["number"], "state": state})
        except (OSError, ValueError):
            rows.append({"slug": job.name, "title": job.name, "number": None, "state": "broken"})
    return sorted(rows, key=lambda r: (r["number"] is None, r["number"] or 0, r["slug"]))
