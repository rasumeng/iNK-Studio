"""The local server: one job queue, the vault, and the phone web app, behind a token.

It listens on 127.0.0.1 only. `tailscale serve` passes your tailnet's HTTPS traffic to it, so the
phone reaches it privately and nothing is exposed to the internet. Every /api call needs the token,
sent as `Authorization: Bearer <token>` or as the cookie a device gets when it opens a pairing link.
A pairing link carries a short code, not the token: each code works once and expires after 10 minutes.
"""

import hashlib
import json
import os
import queue
import secrets
import sys
import tempfile
import threading
import time
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import ClientDisconnect

from ink import buffer, clip, cutout, editor, frame, framing, helper, jobs, live, llm, moments, motion, music, notify, poem, profile, projects, proposals, recording, reel, scene, sequence, shelf, speak, stock, usual, vault, voice, words

WEB = Path(__file__).parent / "web"
FONTS = Path(__file__).parent / "fonts"
DESIGN = Path(__file__).parent / "templates"
COOKIE = "ink_token"
API_VERSION = 36  # bump together with API_VERSION in web/app.js when the page needs new fields
MAX_POEM = 20_000  # characters
STAGE_LABELS = {
    "listen": "Listening to your video",
    "look": "Working out what kind of video it is",
    "frame": "Finding the speaker",
    "finds": "Looking for clips",
    "analysis": "Checking spelling",
    "storyboard": "Choosing slide breaks",
    "plan": "Planning the scenes",
    "voice": "Timing the words to the voice",
    "slides": "Rendering slides",
    "caption": "Writing the caption",
    "edit": "Editing your video",
    "songs": "Picking songs",
}


def load_token(root):
    """The token lives in the jobs folder, outside the repo, and is made on first start."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / ".server-token"
    if path.is_file():
        token = path.read_text(encoding="utf-8").strip()
        if len(token) >= 32:
            return token
    token = secrets.token_urlsafe(32)
    path.write_text(token + "\n", encoding="utf-8")
    return token


UNFINISHED = ".unfinished.json"  # in the jobs folder: what is queued or running now


def unfinished(root, config):
    """The jobs that were cut short when the studio last closed."""
    try:
        names = json.loads((Path(root) / UNFINISHED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found = []
    for name in names if isinstance(names, list) else []:
        try:
            job = jobs.job_folder(root, name)
            if not jobs.is_current(job, config):
                found.append({"slug": job.name, "title": jobs.read_job(job)["title"]})
        except (OSError, ValueError, TypeError):
            continue
    return found


PAIR_TTL = 600  # seconds a pairing code stays valid


class Pairing:
    """Short pairing codes for QR links. Each works once and expires, so a photo of an old QR is useless."""

    def __init__(self, ttl=PAIR_TTL, clock=time.monotonic):
        self.ttl = ttl
        self.clock = clock
        self.codes = {}
        self.lock = threading.Lock()

    def new_code(self):
        code = secrets.token_urlsafe(12)  # 96 bits
        with self.lock:
            now = self.clock()
            self.codes = {c: t for c, t in self.codes.items() if t > now}
            self.codes[code] = now + self.ttl
        return code

    def redeem(self, code):
        with self.lock:
            expires = self.codes.pop(code, None) if isinstance(code, str) else None
        return expires is not None and expires > self.clock()


PAIR_FAILED = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>iNK Studio</title><body style="font-family:-apple-system,sans-serif;padding:24px;background:#f6f1e7;color:#1d1c1a">
<h1 style="font-family:Georgia,serif">This pairing code has expired</h1>
<p>Each code works once, for 10 minutes. On the laptop, press Enter in the <b>ink serve</b> window
to get a new QR code, then scan it again.</p></body>"""


class Worker:
    """Runs one job at a time, so the GPU and Chromium are never shared."""

    def __init__(self, config, run=None, on_finish=None):
        self.config = config
        self.run = run or jobs.run_job
        self.on_finish = on_finish  # called with (folders, batch, seconds) once a whole batch is done
        self.batches = {}  # name -> {"open": slugs still to do, "done": folders, "since": time}
        self.batch_of = {}  # slug -> name
        self.queue = queue.Queue()
        self.progress = {}  # slug -> {"state", "stage", "label", "error", "updated"}
        self.stops = {}  # task name -> set to cancel it
        self.version = 0
        self.changed = threading.Condition()  # its lock can be taken again by the same thread
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _set(self, slug, **fields):
        with self.changed:
            entry = self.progress.setdefault(slug, {})
            entry.update(fields, updated=time.time())
            self.version += 1
            self.changed.notify_all()

    def submit(self, *folders, batch=None):
        """Queue jobs. Those with the same batch count as one thing: it is finished when all of them are."""
        with self.changed:
            new = [Path(job) for job in folders
                   if self.progress.get(Path(job).name, {}).get("state") not in ("queued", "running")]
            for job in new:
                name = f"batch {batch}" if batch else job.name
                self.batch_of[job.name] = name
                self.batches.setdefault(name, {"open": set(), "done": [], "since": time.monotonic()})["open"].add(job.name)
                self._set(job.name, state="queued", stage=None, label="Queued", error=None)
            self._note_open()
        for job in new:
            self.queue.put(job)

    def _note_open(self):
        """Keep the names of unfinished jobs, so that the next start knows what closing the studio cut short."""
        try:
            jobs._write(jobs.jobs_dir(self.config) / UNFINISHED, jobs._dump(sorted(self.batch_of)))
        except OSError:
            pass

    def _close(self, job):
        """Take a job off its batch. Returns what on_finish needs once that was the last one."""
        with self.changed:
            name = self.batch_of.pop(job.name)
            batch = self.batches[name]
            batch["open"].discard(job.name)
            batch["done"].append(job)
            self._note_open()
            if batch["open"]:
                return None
            del self.batches[name]
        return batch["done"], name.removeprefix("batch ") if name != job.name else None, time.monotonic() - batch["since"]

    def wait_change(self, version, timeout):
        with self.changed:
            self.changed.wait_for(lambda: self.version != version, timeout=timeout)
            return self.version

    def task(self, name, run):
        """Queue work that is not a job, in the same line. run takes a function it tells how far it is.

        name has a ':' so that no job can have it. No notification, and nothing to resume after a restart."""
        with self.changed:
            if self.progress.get(name, {}).get("state") in ("queued", "running"):
                return
            self._set(name, state="queued", error=None, share=None)
            stop = self.stops[name] = threading.Event()
        self.queue.put((name, run, stop))

    def cancel(self, name):
        """A waiting task is not run; a running one stops the next time it says how far it is."""
        with self.changed:
            if name in self.stops:
                self.stops.pop(name).set()
            self.forget(name)

    def _do(self, name, run, stop):
        def update(**fields):
            with self.changed:  # a cancelled task says nothing: its name may be queued again
                if not stop.is_set():
                    self._set(name, **fields)

        def tell(share):
            if stop.is_set():
                raise sequence.Cancelled()
            share = round(share, 2)
            if self.progress.get(name, {}).get("share") != share:
                update(share=share)

        if stop.is_set():
            return
        try:
            update(state="running")
            run(tell)
            update(state="done")
        except Exception as e:
            update(state="error", error=str(e))

    def touch(self):
        """Something else changed (a saved project): tell the open pages."""
        with self.changed:
            self.version += 1
            self.changed.notify_all()

    def forget(self, slug):
        """A deleted job, so that a new one with its name starts clean."""
        with self.changed:
            self.progress.pop(slug, None)
            self.version += 1
            self.changed.notify_all()

    def idle(self):
        return self.queue.unfinished_tasks == 0

    def _loop(self):
        while True:
            job = self.queue.get()
            if isinstance(job, tuple):
                self._do(*job)
                self.queue.task_done()
                continue
            slug = job.name
            try:
                self._set(slug, state="running", label="Starting")

                def on_stage(stage, share=None, slug=slug):
                    label = STAGE_LABELS.get(stage, stage)
                    if stage == "slides" and (job / "job.json").is_file() and jobs.is_reel(job):
                        label = "Making the video"
                    share = share and round(share, 2)
                    if share is None or self.progress[slug].get("share") != share:  # a slow stage tells often
                        self._set(slug, stage=stage, label=label, share=share)

                self.run(job, self.config, on_stage=on_stage)
                end = {"state": "done", "label": "Done"}
            except Exception as e:  # report every failure to the phone instead of dying
                end = {"state": "error", "label": "Failed", "error": str(e)}
            finished = self._close(job)  # before the job can be queued again
            self._set(slug, stage=None, **end)
            try:
                if finished and self.on_finish:
                    self.on_finish(*finished)
            except Exception as e:  # a missed notification must never stop the queue
                print(f"A notification was not sent: {e}", file=sys.stderr)
            self.queue.task_done()


def _read_text(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _rev(folder, names):
    """Changes whenever any slide file is rewritten, so the phone knows to fetch them again."""
    stamps = []
    for name in names:
        try:
            st = (folder / name).stat()
        except OSError:
            continue
        stamps.append(f"{name}:{st.st_mtime_ns}:{st.st_size}")
    return hashlib.sha256("|".join(stamps).encode()).hexdigest()[:16] if stamps else ""


_views = {}  # (folder, listing) -> (what it was made from, view)


def _stamps(folder):
    """Every file in a folder with its time and size, without reading any."""
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_dir():
                    found += _stamps(entry.path)
                else:
                    about = entry.stat()
                    found.append((entry.path, about.st_mtime_ns, about.st_size))
    except OSError:
        pass  # deleted meanwhile
    return sorted(found)


def job_view(job, config, worker, listing=False):
    """What the page shows of a job. Kept until something it was made from changes: working it out for a
    recording takes long enough to make every tab slow. listing leaves out the words of an edited video."""
    job = Path(job)
    try:
        data = jobs.read_job(job)
        outside = [job.parent / profile.FILE, jobs._signature_image(config),
                   job.parent / data["from"] / "job.json" if data.get("from") else None]
    except (OSError, ValueError):
        return _view(job, config, worker, listing)
    made_from = (_stamps(job), [p and p.is_file() and (p.stat().st_mtime_ns, p.stat().st_size) for p in outside],
                 dict(worker.progress.get(job.name, {})), dict(config))
    kept = _views.get((job, listing))
    if not kept or kept[0] != made_from:
        kept = _views[job, listing] = made_from, _view(job, config, worker, listing)
    return dict(kept[1])


def _view(job, config, worker, listing):
    data = jobs.read_job(job)
    progress = dict(worker.progress.get(job.name, {}))
    analysis = {}
    if (job / "analysis.json").is_file():
        try:
            analysis = json.loads((job / "analysis.json").read_text(encoding="utf-8"))
        except ValueError:
            analysis = {}
    slides = sorted(p.name for p in (job / "slides").glob("*.png")) if (job / "slides").is_dir() else []
    video = "reel.mp4" if (job / "slides" / "reel.mp4").is_file() else ""
    try:
        stale = jobs._stale(job, data, config)  # once: it plans a whole edit for a video
    except (OSError, ValueError):
        if listing:
            raise  # a broken job is left out of lists
        stale = None
    current = stale == []
    planned = jobs.has_plan(data) and stale == ["slides"]
    if video and planned:
        video = ""  # it was drawn from an earlier plan
    busy = progress.get("state") in ("queued", "running")
    unsure = [u for u in analysis.get("unsure", []) if u["word"].lower() not in data["fixes"]]
    if busy:
        state = progress["state"]
    elif progress.get("state") == "error":
        state = "error"
    elif not current:
        state = "planned" if planned else "needs run"
    elif data.get("approved"):
        state = "approved"
    elif unsure:
        state = "needs you"
    else:
        state = "ready"
    return {
        "slug": job.name,
        "title": data["title"],
        "number": data["number"],
        "changed": (job / "job.json").stat().st_mtime,  # cards and videos have no number to sort by
        "content_type": data.get("content_type", "post.carousel.text"),
        "template": data.get("template", "ivory"),
        "account": profile.account_name(job.parent, data.get("account")),
        "quote": analysis.get("quote", ""),
        "caption_by": data.get("caption_by", ""),
        "editor": data.get("edit", {}).get("who", ""),
        "state": state,
        "progress": progress,
        "fixed": analysis.get("fixed", []),
        "unsure": unsure,
        **({"scene": _scene_view(job, data, config)} if data.get("content_type") == jobs.SCENE and not busy else {}),
        **({"clip": _clip_view(job, data, config)} if data.get("content_type") == jobs.CLIP and not busy and not listing else {}),
        "slides": slides if not busy else [],
        "slide_rev": _rev(job / "slides", slides + [video] * bool(video)) if not busy else "",
        "video": video if not busy else "",
        "reel": data.get("reel", {}),
        "caption": _read_text(job / "caption.txt") if not busy else "",
        "songs": [s for s in _read_text(job / "songs.txt").splitlines() if s] if not busy else [],
        "approved": bool(data.get("approved")),
        "recording": data.get("content_type") == jobs.CLIP and bool(jobs.clips(job)),  # it gives clips
        **({"from": data["from"]} if data.get("from") and (job.parent / data["from"] / "job.json").is_file() else {}),
        **_layout(job, data, config),
    }


def _scene_view(job, data, config):
    """The plan of a generated reel, with the author's own choices marked kept."""
    try:
        texts = jobs.edit_texts(jobs._read_json(job, "storyboard.json"), data)
        plan, wanted = jobs._read_json(job, "plan.json"), data.get("scene", {})
        lines, heard = jobs.scene_lines(job, data, texts), jobs._scene_voice(job, texts)
        film = jobs._scene_film(job, data, texts)
    except (OSError, ValueError) as e:
        return {"feel": data.get("scene", {}).get("feel", ""), "lines": [], "problem": str(e)}
    ends = [line["at"] for line in film["lines"]][1:] + [film["total"]]
    return {"feel": wanted.get("feel", ""), "by": plan.get("by", "rules"),
            "loose": bool(wanted.get("feel")) and plan.get("scene") == "drift",  # nothing fitted the prompt well
            "pace": wanted.get("pace") or plan["pace"],
            "lines": [{**line, "kept": str(i) in wanted.get("lines", {}), "at": film["lines"][i]["at"],
                       "seconds": round(ends[i] - film["lines"][i]["at"], 1)} for i, line in enumerate(lines)],
            "seconds": film["total"],
            "speaker": data.get("speaker"),  # with no voice, the computer voice could not read it
            "voice": {"seconds": heard["seconds"], "matched": heard["matched"],
                      "poor": heard["matched"] is not None and heard["matched"] < voice.GOOD_MATCH} if heard else None}


def _clip_view(job, data, config):
    """An edited video: what was heard, the suggested style and cuts, and the author's own choices."""
    try:
        heard = jobs.clip_heard(job)
        film = jobs.clip_film(heard, data)
        view = jobs.clip_view(job, data)
    except (OSError, ValueError) as e:
        return {"problem": str(e), "words": [], "cuts": [], "captions": [], "parts": []}
    fixed, only_clips = data["clip"].get("words", {}), jobs._only_clips(data)
    if only_clips:  # nobody edits two hours word by word, and sending them would make every screen slow
        heard = {**heard, "words": [], "quiet": []}
    return {**film, "view": view, "only_clips": only_clips, "kind": heard.get("kind", ""), "suggested": heard["style"], "why": heard["why"],
            "captions_on": data["clip"].get("captions", True), "fps": clip.FPS, "original_seconds": heard["seconds"],
            "edit": _edit_view(heard.get("edit"), data.get("edit")), "shots": [], "moments": _moments(job, heard), "clipping": bool(data.get("clipping")), "whole": not data["clip"].get("part"),
            "chosen": data["clip"].get("shows", []), "stock": bool(config.get("pixabay_key")),
            "ideas": clip.ideas([[fixed.get(str(i), w), at] for i, (w, at) in enumerate(heard["words"])]),
            "words": [{"text": fixed.get(str(i), w), "heard": w, "at": at} for i, (w, at) in enumerate(heard["words"])]}


def _edit_view(edit, asked):
    """What the author sees of an edit by Claude or Codex. Its code stays on the laptop: the phone gets the video."""
    if not edit or not asked:
        return None
    return {"by": asked["who"], "model": edit.get("model", ""), "say": edit["say"], "unsaid": edit.get("unsaid", []), "graphics": len(edit["shots"]),
            "asks": [a for a in asked["asks"] if a]}


def _moments(job, heard):
    """[[start, end]] of the clips that were found, or what a video from before clips had."""
    return [c["part"] for c in jobs.clips(job)] or heard.get("moments", [])


def _clips_view(job, config, worker):
    """The clips of a recording, to keep, skip or make."""
    heard, data = jobs.clip_heard(job), jobs.read_job(job)
    fixed = data["clip"].get("words", {})
    lasts = jobs.clip_length(heard, data["clip"])
    rows = []
    for row in jobs.clips(job):
        start, end = row["part"]
        said = [fixed.get(str(i), w) for i, (w, at) in enumerate(heard["words"]) if start <= at + 0.05 < end]
        made = job_view(job.parent / row["job"], config, worker) if row["job"] else None
        rows.append({**row, "opening": " ".join(filter(None, said[:24])),
                     "seconds": lasts(start, end),
                     "made": made and {k: made[k] for k in ("title", "state", "progress", "slide_rev", "video")}})
    return {"clips": rows, "clipping": bool(data.get("clipping")), "minute": bool(data.get("minute")),
            "original_seconds": heard["seconds"]}


def _layout(job, data, config):
    """What the editor on the review screen needs: the lines, where slides start now, and the author's edits."""
    units, writing, starts, splitter, texts, times = [], "", [], "", [], []
    try:
        found = jobs._read_json(job, "analysis.json")["units"]
        units, writing = [u["text"] for u in found], jobs.units_text(found)
        board = jobs._read_json(job, "storyboard.json")
        splitter = board.get("splitter", "rules")
        n = 0
        for slide in board["slides"]:
            starts.append(n)
            n += len(slide)
        final = jobs.final_slides(board, data)
        texts = jobs.edit_texts(board, data)
        if data.get("content_type") == jobs.REEL:
            options = data.get("reel", {})
            counts = reel.frame_counts(final, options.get("pace", "natural"), options.get("pauses", ()))
            times = [round(sum(counts[:i]) / reel.FPS, 2) for i in range(len(counts) + 1)]
    except (OSError, ValueError):
        pass
    return {"units": units, "writing": writing, "starts": starts, "splitter": splitter, "slide_texts": texts,
            "screen_times": times,  # a reel: when each screen starts, in seconds, then the length
            "own_text": bool(data.get("own_slides") or data.get("slide_text")),
            "edited_slides": sorted(int(k) for k in (data.get("slide_text") or {})),
            "look": data.get("look") or {},
            "own_caption": bool(data.get("caption")), "note": data.get("note") or "",
            "has_model": bool(data.get("model"))}


def create_app(config=None, run=None, token=None, pairing=None):
    config = jobs.load_config() if config is None else config
    root = jobs.jobs_dir(config)
    root.mkdir(parents=True, exist_ok=True)
    vroot = vault.vault_dir(config)
    token = token or load_token(root)
    push = notify.Push(root, token)

    def tell(folders, batch, seconds):
        if seconds < notify.SLOW or not push.devices():
            return
        posts = [job_view(job, config, worker) for job in folders]
        recording = {"slug": batch, "title": jobs.read_job(root / batch)["title"]} if batch else None
        push.tell(notify.finished(posts, recording))

    cut_short = unfinished(root, config)
    worker = Worker(config, run, tell)
    if cut_short:
        push.tell(notify.interrupted(cut_short))
        worker.submit()  # forget them, so that this is said once
    app = FastAPI(title="iNK Studio", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.worker, app.state.config = worker, config
    app.state.push = push
    app.state.token = token
    pairing = pairing or Pairing()
    clips_lock, live_lock = threading.Lock(), threading.Lock()
    app.state.pairing = pairing

    def _authorised(request):
        header = request.headers.get("authorization", "")
        given = header[7:] if header.lower().startswith("bearer ") else request.cookies.get(COOKIE, "")
        return secrets.compare_digest(given.encode(), token.encode())

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.url.path != "/api/health":
            if not _authorised(request):
                return JSONResponse({"error": "not paired: open the pairing link from `ink serve`"},
                                    status_code=401)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    def _job(slug):
        try:
            return jobs.job_folder(root, slug)
        except ValueError as e:
            raise HTTPException(404, str(e)) from None

    def _item(item_id):
        try:
            return vault.item_folder(vroot, item_id)
        except ValueError as e:
            raise HTTPException(404, str(e)) from None

    def _post_view(post):
        """A vault item with its account's name in place of the id."""
        return {**post, "account": profile.account_name(root, post.get("account"))}

    def _profile(change, *args, **fields):
        try:
            return change(root, *args, **fields)
        except profile.UnknownAccount as e:
            raise HTTPException(404, str(e)) from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    def _account_for(payload):
        """The account id for a new job: the one asked for, or the default."""
        wanted = payload.get("account")
        try:
            data = profile.load(root)
        except ValueError as e:
            if wanted is None:
                return None  # a damaged profile must not stop a new post
            raise HTTPException(400, str(e)) from None
        if wanted is None:
            return data["default"]
        if wanted not in [a["id"] for a in data["accounts"]]:
            raise HTTPException(400, "there is no such account")
        return wanted

    def _from_this_laptop(request):
        """Only who can read the token file sends it as a header: a paired device only holds a cookie."""
        if not request.headers.get("authorization"):
            raise HTTPException(403, "only the laptop can ask for that")

    @app.post("/api/pair-code")
    def pair_code(request: Request):
        _from_this_laptop(request)
        return {"code": pairing.new_code()}

    @app.post("/api/quit")
    def quit_studio(request: Request):
        _from_this_laptop(request)
        stop = getattr(app.state, "stop", None)
        if not stop:
            raise HTTPException(409, "close the window the studio is running in")
        stop()
        return {"ok": True}

    def _buffer_channels():
        key = config.get("buffer_key", "")
        if not key:
            return {"key": False, "channels": [], "error": ""}
        try:
            return {"key": True, "channels": buffer.channels(key), "error": ""}
        except ValueError as e:
            return {"key": True, "channels": [], "error": str(e)}

    @app.get("/api/buffer")
    def buffer_state():
        return _buffer_channels()

    @app.post("/api/buffer/key")
    def buffer_key(payload: dict = Body(...)):
        """Check the author's Buffer key and keep it in config.json; an empty one removes it. Never sent back."""
        key = payload.get("key")
        if not isinstance(key, str) or len(key) > 500 or any(c.isspace() for c in key.strip()):
            raise HTTPException(400, "paste the key as Buffer shows it")
        key = key.strip()
        if key:
            try:
                buffer.channels(key)
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
        jobs.save_setting("buffer_key", key)
        config["buffer_key"] = key
        return _buffer_channels()

    @app.get("/api/sends")
    def buffer_sends():
        return buffer.sends(root)

    @app.post("/api/vault/{item_id}/send")
    def vault_send(item_id: str, payload: dict = Body(...)):
        _item(item_id)
        flags = {k: payload.get(k) is True for k in ("remind", "ai", "paid", "again")}
        try:
            return buffer.send(root, vroot, config.get("buffer_key", ""), item_id, payload.get("channel"),
                               payload.get("when", "now"), payload.get("due"), **flags)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.get("/pair")
    def pair(request: Request):
        if not pairing.redeem(request.query_params.get("code", "")):
            return HTMLResponse(PAIR_FAILED, status_code=401)
        response = RedirectResponse("/", status_code=303)
        secure = (request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
                  or request.url.hostname.endswith(".ts.net"))
        response.set_cookie(COOKIE, token, max_age=400 * 24 * 3600, httponly=True, secure=secure,
                            samesite="strict")
        return response

    @app.get("/api/health")
    def health():
        return {"ok": True, "api": API_VERSION}

    @app.get("/api/me")
    def me():
        return {"paired": True}

    @app.get("/api/profile")
    def get_profile():
        return _profile(profile.load)

    @app.post("/api/profile/accounts")
    def add_account(payload: dict = Body(...)):
        return _profile(profile.add_account, payload.get("name"), payload.get("platform"),
                        payload.get("handle") or "")

    @app.post("/api/profile/accounts/{account_id}")
    def update_account(account_id: str, payload: dict = Body(...)):
        fields = {k: payload[k] for k in ("name", "platform", "handle") if payload.get(k) is not None}
        return _profile(profile.update_account, account_id, **fields)

    @app.delete("/api/profile/accounts/{account_id}")
    def remove_account(account_id: str):
        return _profile(profile.remove_account, account_id)

    @app.post("/api/profile/default")
    def set_default(payload: dict = Body(...)):
        return _profile(profile.set_default, payload.get("id"))

    @app.get("/api/notify")
    def notify_key():
        """What a browser needs to sign up. No key means the package is not installed on the laptop."""
        return {"key": push.key() if notify.installed() else ""}

    @app.post("/api/notify")
    def notify_on(payload: dict = Body(...)):
        """Notify this device from now on. With hello it gets one now, which shows that it works."""
        if not notify.installed():
            raise HTTPException(409, "notifications are not installed on the laptop yet")
        try:
            device = push.add(payload.get("device"))
            if payload.get("hello") is True and not push.send(device, notify.HELLO):
                push.remove(device["endpoint"])
                raise HTTPException(502, "the laptop could not reach the push service; check its internet connection")
        except notify.Refused as e:
            push.remove(device["endpoint"])
            raise HTTPException(502, str(e)) from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return {"on": True}

    @app.post("/api/notify/off")
    def notify_off(payload: dict = Body(...)):
        if notify.installed():
            push.remove(payload.get("endpoint"))
        return {"on": False}

    @app.get("/api/jobs")
    def list_jobs():
        rows = []
        for job in jobs._job_dirs(root):
            try:
                rows.append(job_view(job, config, worker, listing=True))
            except (OSError, ValueError):
                continue
        return sorted(rows, key=lambda r: (r["number"] is None, r["number"] or 0, r["slug"]))

    def _title(title, text):
        """The author's title, or the first line of the text."""
        if title.strip():
            return title.strip()
        first = next(line for line in text.splitlines() if line.strip())
        return poem.fix_spelling(first, {})[0].strip().rstrip(".,;:!?")[:60]  # spelling only, as in the text itself

    @app.post("/api/jobs")
    def new_job(payload: dict = Body(...)):
        text = payload.get("text")
        title = (payload.get("title") or "").strip()
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(400, "the text is empty")
        if len(text) > MAX_POEM:
            raise HTTPException(413, f"the text is longer than {MAX_POEM} characters")
        title = _title(title, text)
        options = {k: payload[k] for k in ("content_type", "template", "feel") if payload.get(k) is not None}
        if not all(isinstance(v, str) for v in options.values()):
            raise HTTPException(400, "content_type, template and feel must be text")
        account = _account_for(payload)
        try:
            job = jobs.create_job(root, text, title, config.get("model", ""), {}, account=account, **options)
        except FileExistsError as e:
            raise HTTPException(409, str(e)) from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return job_view(job, config, worker)

    @app.post("/api/posts")
    def new_posts(payload: dict = Body(...)):
        """The same words in several formats at once: {"text", "title", "formats": content types}."""
        text, title, kinds = payload.get("text"), payload.get("title") or "", payload.get("formats")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(400, "the text is empty")
        if len(text) > MAX_POEM:
            raise HTTPException(413, f"the text is longer than {MAX_POEM} characters")
        if not isinstance(title, str) or not isinstance(kinds, list) or not all(isinstance(k, str) for k in kinds):
            raise HTTPException(400, "title or formats has the wrong type")
        try:
            made = jobs.create_posts(root, text, _title(title, text), config.get("model", ""), kinds, _account_for(payload))
        except FileExistsError as e:
            raise HTTPException(409, str(e)) from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        for job in made:
            worker.submit(job)
        return {"jobs": [job_view(job, config, worker) for job in made]}

    @app.get("/api/usual")
    def get_usual():
        """The look every new recording starts with."""
        return usual.load(root)

    @app.post("/api/usual")
    def set_usual(payload: dict = Body(...)):
        try:
            return usual.save(root, payload)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    def _live(step):
        try:
            with live_lock:
                return step(root)
        except live.Problem as e:
            raise HTTPException(409, str(e)) from None

    @app.get("/api/live")
    def live_status():
        """What OBS is doing on the laptop, and the moments marked so far."""
        return _live(live.status)

    @app.post("/api/live/start")
    def live_start():
        return _live(live.start)

    @app.post("/api/live/mark")
    def live_mark():
        return _live(live.mark)

    @app.post("/api/live/unmark")
    def live_unmark():
        return _live(live.unmark)

    @app.post("/api/live/forget")
    def live_forget():
        """Leave a finished recording alone. The file stays where OBS put it."""
        with live_lock:
            live.forget(root)
        return _live(live.status)

    @app.post("/api/live/finish")
    def live_finish(payload: dict = Body(default={})):
        """Stop, and look for clips: the marked moments come first."""
        title = payload.get("title") or time.strftime("Recording %B %#d" if sys.platform == "win32" else "Recording %B %-d")
        if not isinstance(title, str):
            raise HTTPException(400, "the title has the wrong type")
        account = _account_for(payload)

        def finish(root):
            path, marks = live.finish(root)
            job = jobs.create_clip(root, path, title, config.get("model", ""), account, stays=True, marks=marks)
            live.forget(root)
            return job
        try:
            job = _live(finish)
        except (OSError, ValueError) as e:
            raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return job_view(job, config, worker)

    @app.get("/api/jobs/{slug}")
    def get_job(slug: str):
        return job_view(_job(slug), config, worker)

    @app.post("/api/jobs/{slug}/fixes")
    def set_fixes(slug: str, payload: dict = Body(...)):
        job = _job(slug)
        fixes = payload.get("fixes")
        if not isinstance(fixes, dict) or not fixes or not all(
                isinstance(k, str) and isinstance(v, str) and k and v for k, v in fixes.items()):
            raise HTTPException(400, "fixes must map each word to its replacement")
        jobs.update_options(job, fixes={k.lower(): v for k, v in fixes.items()})
        worker.submit(job)
        return job_view(job, config, worker)

    def _changes(payload, **kinds):
        """The fields of an edit that were sent, with their types checked."""
        fields = {}
        for key, kind in kinds.items():
            if payload.get(key) is not None:
                if not isinstance(payload[key], kind):
                    raise HTTPException(400, f"{key} has the wrong type")
                fields[{"look": "look_changes", "reel": "reel_options", "scene": "scene_options",
                         "clip": "clip_options"}.get(key, key)] = payload[key]
        return fields

    @app.post("/api/jobs/{slug}/preview")
    def preview(slug: str, payload: dict = Body(default={})):
        """The pages as they would be drawn with these edits. Nothing is saved."""
        job = _job(slug)
        if worker.progress.get(slug, {}).get("state") in ("queued", "running"):
            raise HTTPException(409, "still working on it")
        fields = _changes(payload, title=str, breaks=list, slide_text=dict, slides=list, template=str, look=dict,
                          reel=dict, scene=dict, clip=dict)
        try:
            return jobs.preview(job, config, **fields)
        except FileNotFoundError:
            raise HTTPException(409, "this post has not finished running yet") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.post("/api/jobs/{slug}/changes")
    def request_changes(slug: str, payload: dict = Body(...)):
        job = _job(slug)
        if worker.progress.get(slug, {}).get("state") in ("queued", "running"):
            raise HTTPException(409, "still working on it")
        fields = _changes(payload, title=str, caption=str, note=str, breaks=list, slide_text=dict, slides=list,
                          template=str, look=dict, reel=dict, scene=dict, clip=dict)
        try:
            jobs.request_changes(job, reset_breaks=payload.get("reset_breaks") is True, **fields)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return job_view(job, config, worker)

    @app.get("/api/scenes")
    def scenes():
        """The menu a generated reel is planned from."""
        return {"scenes": [{"id": k, "name": v[0], "fits": v[1]} for k, v in scene.SCENES.items()],
                "moves": [{"id": k, "name": v[0]} for k, v in scene.MOVES.items()], "paces": list(scene.PACES),
                "voices": [{"id": k, **v} for k, v in speak.VOICES.items()] if speak.installed() else []}

    @app.get("/api/clip-styles")
    def clip_styles():
        """The editing styles an uploaded video can have."""
        return {"styles": [{"id": k, "name": s["name"], "about": s["about"]} for k, s in clip.STYLES.items()]}

    @app.post("/api/clips")
    async def new_clip(request: Request, title: str = "", account: str | None = None):
        """A recorded video, sent as the plain body."""
        account = _account_for({"account": account})
        # Kept next to the jobs, so moving it into its job folder is instant.
        with tempfile.TemporaryDirectory(dir=root, prefix=".upload-", ignore_cleanup_errors=True) as tmp:
            path, size = Path(tmp) / "video", 0
            with path.open("wb") as f:
                try:
                    async for part in request.stream():
                        size += len(part)
                        if size > clip.MAX_BYTES:
                            raise HTTPException(413, "that video is too large")
                        await run_in_threadpool(f.write, part)
                except ClientDisconnect:  # the author pressed Cancel; nobody is left to answer
                    return Response(status_code=499)
            try:
                job = await run_in_threadpool(jobs.create_clip, root, path, title, config.get("model", ""), account)
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return await run_in_threadpool(job_view, job, config, worker)

    def _folders(videos):
        return [{"id": key, "name": place.name or str(place), "path": str(place), "missing": not place.is_dir(),
                 "count": sum(v["folder"] == key for v in videos)}
                for place in recording.folders(config) for key in [recording.folder_key(place)]]

    @app.get("/api/videos")
    def laptop_videos():
        """Every video in the watched folders, newest first, so a long one needs no upload."""
        busy = {slug for slug, p in list(worker.progress.items()) if p.get("state") in ("queued", "running")}
        videos = shelf.listing(root, vroot, config, busy)
        folders = _folders(videos)
        return {"folder": folders[0]["name"] if folders else "", "folders": folders, "videos": videos}

    def _video(wanted):
        try:
            return recording.find_video(config, wanted)
        except (OSError, ValueError) as e:
            raise HTTPException(404, str(e)) from None

    @app.get("/api/videos/picture")
    def video_picture(id: str):
        out = shelf.picture(root, _video(id))
        if not out:
            raise HTTPException(404, "no picture for this video")
        return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})

    @app.get("/api/videos/info")
    def video_info(id: str):
        return {"seconds": shelf.seconds(root, _video(id))}

    @app.get("/api/videos/file")
    def video_file(id: str):
        """The video itself, to play it on the Videos page."""
        return FileResponse(_video(id))

    def _keep_folders(places):
        jobs.save_setting("video_dirs", [str(p) for p in places])
        config["video_dirs"] = [str(p) for p in places]
        return laptop_videos()

    @app.post("/api/videos/folders")
    def watch_folder(payload: dict = Body(...)):
        """Also show the videos in this folder on the laptop."""
        given = payload.get("path")
        if not isinstance(given, str) or not given.strip().strip('"'):
            raise HTTPException(400, "type or paste the folder's path")
        place = Path(given.strip().strip('"')).expanduser()  # Windows copies a path with quotes
        if not place.is_absolute() or not place.is_dir():
            raise HTTPException(400, "there is no folder at that path")
        place, places = place.resolve(), recording.folders(config)
        return _keep_folders(places if place in places else [*places, place])

    @app.post("/api/videos/folders/remove")
    def unwatch_folder(payload: dict = Body(...)):
        """Stop showing a folder. Nothing in it is touched."""
        return _keep_folders([p for p in recording.folders(config) if recording.folder_key(p) != payload.get("id")])

    @app.post("/api/videos/add")
    async def add_video(request: Request, name: str):
        """A video dropped on the page, kept in the first watched folder. Nothing is made from it yet."""
        places = recording.folders(config)
        if not places or not places[0].is_dir():
            raise HTTPException(409, "choose a folder for your videos first")
        given = Path(name.replace("\\", "/")).name
        stem = "".join(c for c in Path(given).stem if c.isalnum() or c in " -_.()").strip(" .")[:80] or "video"
        ending = Path(given).suffix.lower()
        if ending not in recording.ENDINGS:
            raise HTTPException(400, "that is not a video the studio can read")
        out, n = places[0] / f"{stem}{ending}", 1
        while out.exists():
            n += 1
            out = places[0] / f"{stem} ({n}){ending}"
        part, size = out.with_name(f".{out.name}.part"), 0
        try:
            with part.open("wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > clip.MAX_BYTES:
                        raise HTTPException(413, "that video is too large")
                    await run_in_threadpool(f.write, chunk)
            if await run_in_threadpool(shelf.seconds, root, part) is None:
                raise HTTPException(400, "that file is not a video the studio can read")
            part.replace(out)
        except ClientDisconnect:
            return Response(status_code=499)
        finally:
            part.unlink(missing_ok=True)
        return {"name": out.name}

    @app.post("/api/videos")
    def use_video(payload: dict = Body(...)):
        """Start from one of those. It stays where it is."""
        title = payload.get("title") or ""
        if not isinstance(title, str):
            raise HTTPException(400, "the title has the wrong type")
        account = _account_for(payload)
        try:
            job = jobs.create_clip(root, recording.find_video(config, payload.get("id")), title, config.get("model", ""),
                                   account, stays=True)
        except (OSError, ValueError) as e:
            raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return job_view(job, config, worker)

    @app.delete("/api/jobs/{slug}")
    def remove_job(slug: str):
        """Delete a post that is not wanted. What was approved stays in the vault."""
        with clips_lock:
            job = _idle(slug)
            try:
                jobs.remove_job(job)
            except (OSError, ValueError) as e:
                raise HTTPException(409, str(e)) from None
        worker.forget(slug)
        return {"removed": slug}

    @app.get("/api/jobs/{slug}/clips")
    def get_clips(slug: str):
        try:
            return _clips_view(_job(slug), config, worker)
        except (OSError, ValueError, KeyError):
            raise HTTPException(409, "this video has not been listened to yet") from None

    def _parts(parts):
        if not isinstance(parts, list) or not all(
                isinstance(p, list) and len(p) == 2 and all(type(n) in (int, float) for n in p) for p in parts):
            raise HTTPException(400, "a clip is [start, end] in seconds")
        return parts

    @app.post("/api/jobs/{slug}/clips")
    def make_clips(slug: str, payload: dict = Body(...)):
        """Each part becomes a post of its own. With make false it is only opened, to be edited first."""
        parts, make = _parts(payload.get("parts")), payload.get("make", True) is not False
        with clips_lock:  # a second tap must not make them twice
            job = _idle(slug)
            try:
                made = jobs.make_clips(job, parts, make)
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
        worker.submit(*made, batch=job.name)
        return {**_clips_view(job, config, worker), "jobs": [one.name for one in made]}

    @app.post("/api/jobs/{slug}/clips/pick")
    def pick_clip(slug: str, payload: dict = Body(...)):
        [part] = _parts([payload.get("part")])
        with clips_lock:
            job = _idle(slug)
            try:
                jobs.pick_clip(job, part, payload.get("pick"))
            except (OSError, ValueError, KeyError) as e:
                raise HTTPException(400, str(e)) from None
        return _clips_view(job, config, worker)

    @app.post("/api/jobs/{slug}/clips/find")
    def find_clips(slug: str, payload: dict = Body({})):
        """Look for clips in a video from before the studio did so by itself, or again with minute: only over a minute."""
        minute = payload.get("minute")
        if minute is not None and not isinstance(minute, bool):
            raise HTTPException(400, "minute is true or false")
        job = _idle(slug)
        try:
            jobs.find_clips(job, minute)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return job_view(job, config, worker)

    @app.get("/api/jobs/{slug}/still")
    def still(slug: str, at: float = 0):
        """One small picture of the recording, for the list of clips."""
        path = _job(slug) / jobs.BASE
        if not path.is_file() or not 0 <= at <= clip.MAX_SECONDS:
            raise HTTPException(404, "no picture")
        try:
            data = moments.still(path, at)
        except RuntimeError:
            data = b""
        if not data:
            raise HTTPException(404, "no picture")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/jobs/{slug}/source")
    def clip_source(slug: str):
        """The whole recording as the editor plays it, before any cut."""
        path = _job(slug) / jobs.BASE
        if not path.is_file():
            raise HTTPException(404, "no video")
        return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "private, no-cache"})

    @app.post("/api/jobs/{slug}/pictures")
    async def add_picture(slug: str, request: Request):
        """A picture to put over the video, sent as the plain body. It shows once a change names it."""
        job, data = _job(slug), bytearray()
        async for part in request.stream():
            data += part
            if len(data) > clip.MAX_PICTURE:
                raise HTTPException(413, "a picture can be up to 20 MB")
        try:
            return {"picture": await run_in_threadpool(jobs.add_picture, job, bytes(data))}
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.post("/api/stock/search")
    def stock_search(payload: dict = Body(...)):
        """Free pictures or clips for the words the author typed. Posted, so the words stay out of addresses."""
        words, page = payload.get("words"), payload.get("page", 1)
        if not isinstance(words, str) or type(page) is not int:
            raise HTTPException(400, "words and page have the wrong type")
        try:
            return stock.search(config.get("pixabay_key", ""), payload.get("kind"), words, page)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.post("/api/jobs/{slug}/stock")
    def stock_pick(slug: str, payload: dict = Body(...)):
        """Download one search result into the job. It shows once a change names it."""
        job, kind = _job(slug), payload.get("kind")
        try:
            data, page = stock.fetch(kind, payload.get("id") if type(payload.get("id")) is int else None)
            return {"picture": jobs.add_picture(job, data, moving=kind == "clip", source=page)}
        except (ValueError, RuntimeError) as e:
            raise HTTPException(400, str(e)) from None

    @app.get("/api/jobs/{slug}/pictures/{name}")
    def get_picture(slug: str, name: str):
        folder = _job(slug) / "pictures"
        if not folder.is_dir() or name not in [p.name for p in folder.iterdir()]:
            raise HTTPException(404, "no picture")
        return FileResponse(folder / name, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.post("/api/jobs/{slug}/make")
    def make(slug: str):
        """Draw the video from the plan as it is now."""
        job = _idle(slug)
        if not jobs.is_planned(job, config):
            raise HTTPException(409, "there is no finished plan to make a video from")
        try:
            jobs.make_video(job)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return job_view(job, config, worker)

    @app.get("/api/editors")
    def editors():
        """Which of Claude and Codex are on the laptop."""
        return {"editors": helper.installed(config), "longest": editor.MAX_SECONDS}

    @app.post("/api/jobs/{slug}/edit")
    def ask_editor(slug: str, payload: dict = Body(...)):
        """Claude or Codex edits the video, or changes its edit. Sends the words and some stills to that service."""
        job, who, text, model = _idle(slug), payload.get("who"), payload.get("text", ""), payload.get("model", "")
        if not all(isinstance(v, str) for v in (who, text, model)):
            raise HTTPException(400, "who, text and model must be text")
        if who not in [e["id"] for e in helper.installed()]:
            raise HTTPException(400, "that editor is not installed on the laptop")
        if model and model not in [m["id"] for m in helper.models(who, config)[0]]:
            raise HTTPException(400, "that model is not one to choose from")
        try:
            jobs.ask_editor(job, who, text, model)
        except FileNotFoundError:
            raise HTTPException(409, "this video has not been listened to yet") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return job_view(job, config, worker)

    @app.delete("/api/jobs/{slug}/edit")
    def drop_edit(slug: str):
        job = _idle(slug)
        try:
            jobs.drop_edit(job)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return job_view(job, config, worker)

    @app.post("/api/jobs/{slug}/voice")
    async def set_voice(slug: str, request: Request):
        """The author's recording, sent as the plain body in whatever format the browser records."""
        job, sound = _idle(slug), bytearray()
        async for part in request.stream():
            sound += part
            if len(sound) > voice.MAX_BYTES:
                raise HTTPException(413, "that recording is too large")
        return await run_in_threadpool(_recording, job, bytes(sound))

    @app.delete("/api/jobs/{slug}/voice")
    def remove_voice(slug: str):
        return _recording(_idle(slug), None)

    @app.post("/api/jobs/{slug}/speak")
    def read_aloud(slug: str, payload: dict = Body(...)):
        """A computer voice reads the text."""
        if not isinstance(payload.get("voice"), str) or not speak.installed():
            raise HTTPException(400, "that voice is not installed on the laptop")
        return _recording(_idle(slug), None, payload["voice"])

    @app.get("/api/jobs/{slug}/voice")
    def get_voice(slug: str):
        path = _job(slug) / jobs.RECORDING
        if not path.is_file():
            raise HTTPException(404, "no recording")
        return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "private, no-cache"})

    def _recording(job, sound, speaker=None):
        try:
            jobs.set_recording(job, sound, speaker)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        worker.submit(job)
        return job_view(job, config, worker)

    def _idle(slug):
        job = _job(slug)
        if worker.progress.get(slug, {}).get("state") in ("queued", "running"):
            raise HTTPException(409, "still working on it")
        return job

    @app.post("/api/jobs/{slug}/run")
    def rerun(slug: str):
        job = _job(slug)
        worker.submit(job)
        return job_view(job, config, worker)

    @app.post("/api/jobs/{slug}/approve")
    def approve(slug: str):
        job = _job(slug)
        if worker.progress.get(slug, {}).get("state") in ("queued", "running"):
            raise HTTPException(409, "still working on it")
        if job_view(job, config, worker)["unsure"]:
            raise HTTPException(409, "check the unsure words first")
        try:
            jobs.approve(job, config)
            folder = vault.add(job, config)
        except ValueError as e:
            raise HTTPException(409, str(e)) from None
        return _post_view(vault.read_item(folder))

    @app.get("/api/jobs/{slug}/slides/{name}")
    def job_slide(slug: str, name: str, v: str = ""):
        return _png(_job(slug) / "slides", name, versioned=bool(v))

    @app.get("/api/jobs/{slug}/video")
    def job_video(slug: str):
        return _mp4(_job(slug))

    @app.get("/api/vault")
    def vault_list():
        return vault.list_items(vroot)

    @app.get("/api/vault/{item_id}")
    def vault_item(item_id: str):
        folder = _item(item_id)
        post = _post_view(vault.read_item(folder))
        post["caption"] = _read_text(folder / "caption.txt")
        post["text"] = _read_text(folder / "poem.txt").strip()  # to use the same words again
        post["songs"] = [s for s in _read_text(folder / "songs.txt").splitlines() if s]
        return post

    @app.post("/api/vault/{item_id}/posted")
    def vault_posted(item_id: str, payload: dict = Body(default={})):
        _item(item_id)
        return _post_view(vault.mark_posted(vroot, item_id, payload.get("posted", True) is not False))

    @app.get("/api/vault/{item_id}/slides/{name}")
    def vault_slide(item_id: str, name: str, v: str = ""):
        return _png(_item(item_id) / "slides", name, versioned=bool(v))

    @app.get("/api/vault/{item_id}/video")
    def vault_video(item_id: str):
        return _mp4(_item(item_id))

    def _project(step, *args, changed=False):
        try:
            out = step(*args)
        except projects.Conflict as e:
            body = {"detail": str(e), **({"current_revision": e.current} if e.current else {})}
            return JSONResponse(body, status_code=409)
        except projects.Unsupported as e:
            raise HTTPException(415, str(e)) from None
        except LookupError as e:
            raise HTTPException(404, str(e)) from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        except OSError:
            raise HTTPException(500, "the laptop could not read or write the project") from None
        if changed:
            worker.touch()
        return out

    @app.get("/api/projects/capabilities")
    def project_capabilities():
        return {**projects.capabilities(), "stock": bool(config.get("pixabay_key"))}

    @app.get("/api/projects")
    def project_list():
        return _project(projects.listing, root)

    @app.post("/api/projects")
    def project_create(payload: dict = Body(default={})):
        if set(payload) - {"name", "ratio"}:
            raise HTTPException(400, "a new project takes a name and a ratio")
        return _project(lambda: projects.create(root, **payload), changed=True)

    @app.get("/api/projects/deleted")
    def projects_deleted():
        return _project(projects.deleted, root)

    @app.delete("/api/projects/deleted/{project_id}")
    def project_remove(project_id: str):
        return _project(projects.remove, root, project_id, changed=True)

    @app.post("/api/projects/deleted/{project_id}/restore")
    def project_undelete(project_id: str):
        return _project(projects.undelete, root, project_id, changed=True)

    @app.delete("/api/projects/{project_id}")
    def project_delete(project_id: str):
        if any(f":{project_id}:" in name and p.get("state") in ("queued", "running") for name, p in list(worker.progress.items())):
            raise HTTPException(409, "the studio is still working on this project: wait until it is done, then delete it")
        return _project(projects.delete, root, project_id, changed=True)

    @app.get("/api/projects/{project_id}")
    def project_load(project_id: str):
        return _project(projects.load, root, config, project_id)

    @app.put("/api/projects/{project_id}")
    def project_save(project_id: str, payload: dict = Body(...)):
        return _project(projects.save, root, config, project_id, payload, changed=True)

    @app.get("/api/projects/{project_id}/revisions")
    def project_revisions(project_id: str):
        return _project(projects.revisions, root, project_id)

    @app.get("/api/projects/{project_id}/revisions/{number}")
    def project_revision(project_id: str, number: int):
        return _project(projects.revision, root, project_id, number)

    @app.post("/api/projects/{project_id}/revisions/{number}/restore")
    def project_restore(project_id: str, number: int, payload: dict = Body(...)):
        return _project(projects.restore, root, config, project_id, number, payload.get("base_revision"), changed=True)

    @app.post("/api/projects/{project_id}/assets")
    async def project_import(project_id: str, request: Request, name: str = ""):
        """A file the author chose, sent as the plain body."""
        await run_in_threadpool(_project, projects.revisions, root, project_id)  # an unknown project takes no upload
        with tempfile.TemporaryDirectory(dir=root, prefix=".upload-", ignore_cleanup_errors=True) as tmp:
            path, size = Path(tmp) / "asset", 0
            with path.open("wb") as f:
                try:
                    async for part in request.stream():
                        size += len(part)
                        if size > projects.MAX_IMPORT:
                            raise HTTPException(413, "that file is too large: add it to a videos folder instead")
                        await run_in_threadpool(f.write, part)
                except ClientDisconnect:
                    return Response(status_code=499)
            return await run_in_threadpool(
                lambda: _project(projects.import_asset, root, config, project_id, path, name, changed=True))

    @app.post("/api/projects/{project_id}/assets/stock")
    def project_stock(project_id: str, payload: dict = Body(...)):
        """Download one search result into the project, with the page it came from."""
        _project(projects.revisions, root, project_id)
        kind, chosen = payload.get("kind"), payload.get("id")
        try:
            data, page = stock.fetch(kind, chosen if type(chosen) is int else None)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        with tempfile.TemporaryDirectory(dir=root, prefix=".upload-", ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "asset"
            path.write_bytes(data)
            return _project(projects.import_asset, root, config, project_id, path, f"Pixabay {kind} {chosen}", page, changed=True)

    @app.get("/api/projects/{project_id}/music")
    def project_music(project_id: str, mood: str | None = None, page: int = 1):
        """Songs that fit what the project says, or the mood the author chose."""
        return _project(music.suggest, root, config, project_id, mood, page)

    @app.post("/api/projects/{project_id}/music")
    def project_song(project_id: str, payload: dict = Body(...)):
        """Download one song into the project, with its credit and the volume that keeps it under the speech."""
        if set(payload) != {"song"} or not isinstance(payload["song"], str):
            raise HTTPException(400, "give the id of a song")
        return _project(music.add, root, config, project_id, payload["song"], changed=True)

    @app.get("/api/music/{song_id}")
    def music_listen(song_id: str):
        found = _project(music.file, root, song_id)
        return FileResponse(found[0], media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/projects/{project_id}/assets/reference")
    def project_reference(project_id: str, payload: dict = Body(...)):
        return _project(projects.reference, root, config, project_id, payload, changed=True)

    @app.get("/api/projects/{project_id}/assets/{asset_id}/media")
    def project_media(project_id: str, asset_id: str):
        found = _project(projects.media, root, config, project_id, asset_id)
        return FileResponse(found[0], media_type=found[1], headers={"Cache-Control": "private, no-cache"})

    @app.get("/api/projects/{project_id}/assets/{asset_id}/thumb")
    def project_thumb(project_id: str, asset_id: str, at_ms: int = 0):
        found = _project(projects.thumb, root, config, project_id, asset_id, at_ms)
        return FileResponse(found, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})

    @app.get("/api/projects/{project_id}/assets/{asset_id}/strip")
    def project_strip(project_id: str, asset_id: str, every_ms: int, part: int):
        found = _project(projects.strip, root, config, project_id, asset_id, every_ms, part)
        return FileResponse(found, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    def _words_of(project_id, asset_id):
        asset = _project(words.asset, root, project_id, asset_id)
        return asset, f"words:{project_id}:{asset_id}"

    def _words_view(project_id, asset, name):
        return words.view(root, project_id, asset, dict(worker.progress.get(name, {})))

    @app.get("/api/projects/{project_id}/assets/{asset_id}/words")
    def project_words(project_id: str, asset_id: str):
        return _words_view(project_id, *_words_of(project_id, asset_id))

    @app.post("/api/projects/{project_id}/assets/{asset_id}/words")
    def project_listen(project_id: str, asset_id: str):
        asset, name = _words_of(project_id, asset_id)
        if words.cached(root, project_id, asset) is None:
            worker.task(name, lambda tell: words.start(root, config, project_id, asset, lambda *about: words.listen(*about, tell)))
        return _words_view(project_id, asset, name)

    @app.put("/api/projects/{project_id}/assets/{asset_id}/words")
    def project_fix_word(project_id: str, asset_id: str, payload: dict = Body(...)):
        asset, name = _words_of(project_id, asset_id)
        out = _project(words.fix, root, project_id, asset, payload, changed=True)
        return out if isinstance(out, Response) else _words_view(project_id, asset, name)

    def _framing_view(project_id, asset, ratio, progress=None):
        name = f"framing:{project_id}:{asset['id']}"
        return _project(framing.view, root, project_id, asset,
                        progress or dict(worker.progress.get(name, {})), ratio)

    @app.get("/api/projects/{project_id}/assets/{asset_id}/framing")
    def project_framing(project_id: str, asset_id: str, ratio: str = "9:16"):
        return _framing_view(project_id, _words_of(project_id, asset_id)[0], ratio)

    @app.post("/api/projects/{project_id}/assets/{asset_id}/framing")
    def project_find_speaker(project_id: str, asset_id: str, ratio: str = "9:16"):
        asset = _words_of(project_id, asset_id)[0]
        before = _framing_view(project_id, asset, ratio)  # refuses a sound or a ratio there is not
        if isinstance(before, Response) or before["state"] == "ready":
            return before
        if not frame.installed():
            return _framing_view(project_id, asset, ratio, {"state": "error", "error": framing.MISSING})
        worker.task(f"framing:{project_id}:{asset_id}",
                    lambda tell: framing.start(root, config, project_id, asset, tell))
        return _framing_view(project_id, asset, ratio)

    def _cutout_view(project_id, asset_id, start, end):
        asset = _words_of(project_id, asset_id)[0]
        getting = dict(worker.progress.get("cutout:model", {}))
        busy = getting.get("state") in ("queued", "running", "error") and not cutout.model_path()
        name = f"cutout:{project_id}:{asset_id}:{start}:{end}"
        return asset, name, _project(cutout.view, root, project_id, asset, start, end,
                                     getting if busy else dict(worker.progress.get(name, {})))

    @app.post("/api/cutout/model")
    def cutout_model():
        """Get the model that cuts people out, because the author pressed the button for it."""
        if not frame.installed():
            raise HTTPException(400, framing.MISSING)
        if not cutout.model_path():
            worker.task("cutout:model", cutout.fetch)
        return {"ok": True}

    @app.get("/api/projects/{project_id}/assets/{asset_id}/cutout")
    def project_cutout(project_id: str, asset_id: str, from_ms: int, to_ms: int):
        return _cutout_view(project_id, asset_id, from_ms, to_ms)[2]

    @app.post("/api/projects/{project_id}/assets/{asset_id}/cutout")
    def project_cut_out(project_id: str, asset_id: str, from_ms: int, to_ms: int):
        asset, name, before = _cutout_view(project_id, asset_id, from_ms, to_ms)
        if isinstance(before, Response) or before["state"] in ("ready", "missing") or not cutout.model_path():
            return before
        worker.task(name, lambda tell: cutout.start(root, config, project_id, asset, from_ms, to_ms, tell))
        return _cutout_view(project_id, asset_id, from_ms, to_ms)[2]

    @app.get("/api/projects/{project_id}/assets/{asset_id}/cutout/video")
    def project_cutout_video(project_id: str, asset_id: str, from_ms: int, to_ms: int):
        found = _project(cutout.shown, root, project_id, _words_of(project_id, asset_id)[0], from_ms, to_ms)
        return FileResponse(found, media_type="video/mp4", headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/projects/{project_id}/assets/{asset_id}/captions")
    def project_captions(project_id: str, asset_id: str, payload: dict = Body(...)):
        asset, name = _words_of(project_id, asset_id)
        return _project(words.stretch, root, project_id, asset, dict(worker.progress.get(name, {})), payload)

    def _moments_view(project_id, asset):
        name = f"moments:{project_id}:{asset['id']}"
        return words.moments_view(root, project_id, asset, dict(worker.progress.get(name, {})))

    @app.get("/api/projects/{project_id}/assets/{asset_id}/moments")
    def project_moments(project_id: str, asset_id: str):
        return _moments_view(project_id, _words_of(project_id, asset_id)[0])

    @app.post("/api/projects/{project_id}/assets/{asset_id}/moments")
    def project_find_moments(project_id: str, asset_id: str):
        asset = _words_of(project_id, asset_id)[0]
        worker.task(f"moments:{project_id}:{asset_id}", lambda tell: words.start(
            root, config, project_id, asset, lambda *about: words.find_moments(*about, tell)))
        return _moments_view(project_id, asset)

    @app.post("/api/projects/{project_id}/tools/extract")
    def project_extract(project_id: str, payload: dict = Body(...)):
        return _project(projects.extract, root, config, project_id, payload, changed=True)

    @app.post("/api/projects/{project_id}/tools/pauses")
    def project_pauses(project_id: str, payload: dict = Body(...)):
        record = _project(proposals.prepare_pauses, root, project_id, payload, changed=True)
        if isinstance(record, Response):
            return record
        worker.task(f"proposal:{project_id}:{record['id']}",
                    lambda tell: proposals.pauses(root, config, project_id, record))
        return _proposal_view(project_id, record)

    @app.delete("/api/projects/{project_id}/renders/{render_id}")
    def project_render_remove(project_id: str, render_id: str):
        _project(sequence.read, root, project_id, render_id)  # only a render there is can be cancelled
        worker.cancel(f"render:{project_id}:{render_id}")
        out = _project(sequence.remove, root, project_id, render_id, changed=True)
        return out if isinstance(out, Response) else Response(status_code=204)

    def _render_view(project_id, record):
        progress = dict(worker.progress.get(f"render:{project_id}:{record['id']}", {}))
        try:
            sequence.video_path(root, project_id, record["id"])
            made = True
        except LookupError:
            made = False
        return sequence.view(project_id, record, progress, made)

    @app.post("/api/projects/{project_id}/renders")
    def project_render(project_id: str, payload: dict = Body(...)):
        """Draw a saved revision: a preview, or an export to download. Nothing is approved or sent."""
        if set(payload) - {"revision", "kind", "own_audio", "mark"}:
            raise HTTPException(400, "a render takes a revision, a kind, own_audio and mark")
        record = _project(sequence.prepare, root, config, project_id, payload.get("revision"), payload.get("kind"),
                          payload.get("own_audio", []), payload.get("mark", False))
        if isinstance(record, Response):
            return record
        view = _render_view(project_id, record)
        if view["state"] not in ("done", "queued", "running"):
            worker.task(f"render:{project_id}:{record['id']}",
                        lambda tell: sequence.render(root, config, project_id, record, tell))
            view = _render_view(project_id, record)
        return view

    @app.get("/api/projects/{project_id}/renders")
    def project_renders(project_id: str):
        return [_render_view(project_id, r) for r in _project(sequence.records, root, project_id)]

    @app.get("/api/projects/{project_id}/renders/{render_id}")
    def project_render_state(project_id: str, render_id: str):
        return _render_view(project_id, _project(sequence.read, root, project_id, render_id))

    @app.get("/api/projects/{project_id}/renders/{render_id}/video")
    def project_render_video(project_id: str, render_id: str, download: bool = False):
        path = _project(sequence.video_path, root, project_id, render_id)
        record = sequence.read(root, project_id, render_id)
        # The file name says nothing about the author or the text.
        name = f"sequence-v{record['revision']}{'-preview' if record['kind'] == 'preview' else ''}.mp4"
        return FileResponse(path, media_type="video/mp4", filename=name if download else None,
                            headers={"Cache-Control": "private, no-cache"})

    def _proposal_view(project_id, record):
        return proposals.view(root, project_id, record, dict(worker.progress.get(f"proposal:{project_id}:{record['id']}", {})))

    @app.post("/api/projects/{project_id}/proposals")
    def proposal_new(project_id: str, payload: dict = Body(...)):
        """Changes to look over: from Claude or Codex when the author asks, or from operations the page sends."""
        asking = "who" in payload
        if asking:
            who, model = payload.get("who"), payload.get("model", "")
            if who not in [e["id"] for e in helper.installed()]:
                raise HTTPException(400, "that editor is not installed on the laptop")
            if model and model not in [m["id"] for m in helper.models(who, config)[0]]:
                raise HTTPException(400, "that model is not one to choose from")
        record = _project(proposals.prepare if asking else proposals.propose, root, project_id, payload, changed=True)
        if isinstance(record, Response):
            return record
        if asking:
            name = f"proposal:{project_id}:{record['id']}"
            worker.task(name, lambda tell: motion.run(root, config, project_id, record, tell) if record["animate"]
                        else proposals.run(root, config, project_id, record))
        return _proposal_view(project_id, record)

    @app.get("/api/projects/{project_id}/proposals")
    def proposal_list(project_id: str):
        return [_proposal_view(project_id, r) for r in _project(proposals.records, root, project_id)]

    @app.get("/api/projects/{project_id}/proposals/{proposal_id}")
    def proposal_one(project_id: str, proposal_id: str):
        return _proposal_view(project_id, _project(proposals.read, root, project_id, proposal_id))

    @app.post("/api/projects/{project_id}/proposals/{proposal_id}/apply")
    def proposal_apply(project_id: str, proposal_id: str, payload: dict = Body({})):
        over = payload.get("base_revision")
        if over is not None and type(over) is not int:
            return JSONResponse({"detail": "base_revision is the saved revision to replace"}, 400)
        out = _project(proposals.decide, root, config, project_id, proposal_id, True, over, changed=True)
        return out if isinstance(out, Response) else {"proposal": out[0], "project": out[1]}

    @app.post("/api/projects/{project_id}/proposals/{proposal_id}/reject")
    def proposal_reject(project_id: str, proposal_id: str):
        _project(proposals.read, root, project_id, proposal_id)  # only a proposal there is can be stopped
        worker.cancel(f"proposal:{project_id}:{proposal_id}")
        out = _project(proposals.decide, root, config, project_id, proposal_id, False, changed=True)
        return out if isinstance(out, Response) else {"proposal": out[0], "project": None}

    @app.get("/api/events")
    def events():
        def stream():
            version = worker.version
            yield f"data: {json.dumps({'version': version})}\n\n"
            deadline = time.time() + 300  # the page reconnects; keeps idle connections short
            while time.time() < deadline:
                new = worker.wait_change(version, timeout=15)
                if new == version:
                    yield ": still here\n\n"  # a comment keeps the connection open without a redraw
                else:
                    version = new
                    yield f"data: {json.dumps({'version': version})}\n\n"
        return StreamingResponse(stream(), media_type="text/event-stream")

    def _mp4(folder):
        path = folder / "slides" / "reel.mp4"
        if not path.is_file():
            raise HTTPException(404, "no video")
        return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "private, no-cache"})

    def _png(folder, name, versioned=False):
        if not (name.endswith(".png") and name[:-4].isdigit() and len(name) <= 8):
            raise HTTPException(404, "no such slide")
        path = folder / name
        if not path.is_file():
            raise HTTPException(404, "no such slide")
        response = FileResponse(path, media_type="image/png")
        # A slide URL carries ?v=<version>, so the phone can keep it and only fetch it once.
        # Without one, the phone must check with the laptop first (the ETag makes that cheap).
        response.headers["Cache-Control"] = ("private, max-age=31536000, immutable" if versioned
                                             else "private, no-cache")
        return response

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html", media_type="text/html")

    @app.get("/sw.js")
    def service_worker():
        """Shows the notifications. Served from the top, because a worker only covers the pages below it."""
        return FileResponse(WEB / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/template/slide.html")
    def slide_page():
        """The slide page the renderer uses plus look.js, for the editor's live preview (an iframe)."""
        return _template("ivory.html")

    @app.get("/template/reel.html")
    def reel_page():
        return _template("reel.html")

    @app.get("/template/scene.html")
    def scene_page():
        """The page a generated reel is drawn from, so the plan can be watched before the video is made."""
        return FileResponse(DESIGN / "scene.html", media_type="text/html")

    @app.get("/template/clip.html")
    def clip_page():
        """The captions of an edited video, drawn over the recording in the editor."""
        return FileResponse(DESIGN / "clip.html", media_type="text/html")

    def _template(name):
        html = (DESIGN / name).read_text(encoding="utf-8")
        script = "\n".join((DESIGN / js).read_text(encoding="utf-8") for js in ("look.js", "edit.js"))
        # On its own layer the paper is painted once, not again on every move or keystroke.
        style = "<style>.grain { will-change: transform; }</style>"
        return HTMLResponse(html.replace("</body>", f"{style}\n<script>\n{script}</script>\n</body>"))

    app.mount("/fonts", StaticFiles(directory=FONTS), name="fonts")
    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app


def print_qr(url, out=None):
    import qrcode

    out = out or sys.stdout
    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_L)
    qr.add_data(url)
    qr.make(fit=True)
    try:
        qr.print_ascii(out=out, invert=True)
    except UnicodeEncodeError:  # an old console without block characters
        print("(this terminal cannot draw the QR code; type the link instead)", file=out)


def _show_pairing(pairing, local, phone):
    code = pairing.new_code()
    print()
    if phone:
        link = f"{phone}/pair?code={code}"
        print("Scan this with the iPhone camera to pair it (works once, for 10 minutes):")
        print_qr(link)
        print(f"  {link}")
    print(f"Pair a browser on this laptop: {local}/pair?code={code}")
    print("Press Enter for a new code. Press Ctrl+C to stop.")


def serve(host="127.0.0.1", port=8765, tailscale=True):
    import uvicorn

    from ink import tailnet

    config = jobs.load_config()
    root = jobs.jobs_dir(config)
    token = load_token(root)
    pairing = Pairing()
    local = f"http://{host}:{port}"
    phone, notes = tailnet.setup(port, auto=tailscale) if tailscale else (None, ["Tailscale skipped."])
    if config.get("model") and not llm.start_ollama():
        notes.append("Ollama did not start, so posts use the simple slide breaks and captions until you open it.")
    print(f"iNK Studio is running on {local}")
    if phone:
        print(f"Your phone reaches it at {phone} (only devices on your tailnet can open it).")
    for note in notes:
        print(note)
    if not phone:
        print("The phone cannot reach the studio yet. See 'Phone setup' in the README.")
    _show_pairing(pairing, local, phone)

    def keys():
        try:
            while True:
                input()
                _show_pairing(pairing, local, phone)
        except (EOFError, OSError):
            return

    if sys.stdin and sys.stdin.isatty():
        threading.Thread(target=keys, daemon=True).start()
    app = create_app(config, token=token, pairing=pairing)
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning",
                                           timeout_graceful_shutdown=2))  # open pages must not hold it up
    app.state.stop = lambda: setattr(server, "should_exit", True)
    server.run()
