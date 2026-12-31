"""Marks good moments while OBS records on this laptop.

OBS (free) does the recording and says how far it is, so a press of the button on the phone lands in the right place.
Afterwards the recording becomes a normal video in the studio, and each mark its first clips. The studio never picks
moments by itself during the recording, and never streams anything. It talks to OBS on this computer only, through the
WebSocket server built into OBS, and reads that server's password from the settings OBS keeps, so there is none to type.
"""

import base64
import hashlib
import json
import os
import sys
import time
from pathlib import Path

from ink import clip, jobs, recording

FILE = ".live.json"  # in the jobs folder: when the recording began and its marks, so a restart loses none
WAIT = 4  # seconds for an answer from OBS
CONNECT = 0.3  # it is on this laptop; Windows takes 2 seconds to say that nothing listens
WAITS = (0, 1, 2, 4, 8)  # seconds before each look at a recording that was just stopped
AGAIN = 2  # seconds; a second press within these is the same one
HELP = {
    "missing": "Marking moments needs one more package on the laptop: run `pip install -e .` again.",
    "off": "OBS is closed, or its WebSocket server is off. In OBS, open Tools, then WebSocket Server Settings, "
           "and turn on Enable WebSocket server.",
    "locked": "OBS did not accept the password in its own settings. Restart OBS and try again.",
}


class Problem(ValueError):
    """OBS cannot be used right now. state is a key of HELP, or "" with its own words."""

    def __init__(self, state, text=""):
        super().__init__(text or HELP[state])
        self.state = state


def _settings():
    """(port, password) from the settings of OBS."""
    places = {"win32": os.environ.get("APPDATA", ""), "darwin": Path.home() / "Library" / "Application Support"}
    path = Path(places.get(sys.platform, Path.home() / ".config")) / "obs-studio/plugin_config/obs-websocket/config.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return 4455, ""
    return saved.get("server_port", 4455), saved.get("server_password", "") if saved.get("auth_required", True) else ""


def _answer(password, asked):
    def scramble(text):
        return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
    return scramble(scramble(password + asked["salt"]) + asked["challenge"])


def ask(request):
    """One question to OBS, such as "GetRecordStatus". Returns its answer."""
    try:
        import websocket
    except ImportError:
        raise Problem("missing") from None
    port, password = _settings()
    try:
        line = websocket.create_connection(f"ws://127.0.0.1:{port}", timeout=CONNECT, suppress_origin=True,
                                           http_no_proxy=["127.0.0.1"])
        line.settimeout(WAIT)
    except (OSError, websocket.WebSocketException):
        raise Problem("off") from None
    try:
        hello = json.loads(line.recv())["d"]
        asked = hello.get("authentication")
        line.send(json.dumps({"op": 1, "d": {"rpcVersion": 1, "eventSubscriptions": 0,
                                             **({"authentication": _answer(password, asked)} if asked else {})}}))
        try:
            known = json.loads(line.recv())["op"] == 2
        except (OSError, ValueError, KeyError, websocket.WebSocketException):  # OBS hangs up on a wrong password
            known = False
        if not known:
            raise Problem("locked")
        line.send(json.dumps({"op": 6, "d": {"requestType": request, "requestId": "ink"}}))
        done = json.loads(line.recv())["d"]
    except Problem:
        raise
    except (OSError, ValueError, KeyError, websocket.WebSocketException):
        raise Problem("off") from None
    finally:
        line.close()
    if not done["requestStatus"]["result"]:
        raise Problem("", f"OBS said no: {done['requestStatus'].get('comment') or request}")
    return done.get("responseData") or {}


def _load(root):
    try:
        saved = json.loads((Path(root) / FILE).read_text(encoding="utf-8"))
        return {"since": float(saved["since"]), "marks": [float(m) for m in saved["marks"]]}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _save(root, session):
    jobs._write(Path(root) / FILE, jobs._dump(session))


def forget(root):
    (Path(root) / FILE).unlink(missing_ok=True)


def _session(root, seconds):
    """The recording that runs now. One that began after the last marks is a new one."""
    session, since = _load(root), time.time() - seconds
    if session is None or since > session["since"] + 30 and seconds < max(session["marks"], default=0):
        session = {"since": since, "marks": []}
        _save(root, session)
    return session


def status(root):
    """{"state", "seconds", "marks", "problem"}. state is ready, recording, paused, stopped (a recording waits to be
    used) or the name of a problem."""
    try:
        now = ask("GetRecordStatus")
    except Problem as e:
        return {"state": e.state or "off", "seconds": 0, "marks": (_load(root) or {"marks": []})["marks"], "problem": str(e)}
    if now["outputActive"]:
        seconds = now["outputDuration"] / 1000
        return {"state": "paused" if now.get("outputPaused") else "recording", "seconds": seconds,
                "marks": _session(root, seconds)["marks"], "problem": ""}
    session = _load(root)
    return {"state": "stopped" if session else "ready", "seconds": 0, "marks": session["marks"] if session else [],
            "problem": ""}


def start(root):
    if not ask("GetRecordStatus")["outputActive"]:
        forget(root)
        ask("StartRecord")
        _save(root, {"since": time.time(), "marks": []})
    return status(root)


def mark(root):
    now = ask("GetRecordStatus")
    if not now["outputActive"]:
        raise Problem("", "OBS is not recording")
    seconds = now["outputDuration"] / 1000
    session = _session(root, seconds)
    if not session["marks"] or seconds - session["marks"][-1] >= AGAIN:
        session["marks"].append(round(seconds, 1))
        _save(root, session)
    return status(root)


def unmark(root):
    """Take back the last mark."""
    session = _load(root)
    if session and session["marks"]:
        session["marks"].pop()
        _save(root, session)
    return status(root)


def finish(root):
    """Stop the recording if it still runs. Returns (the video file, its marks)."""
    session, path = _load(root), None
    if ask("GetRecordStatus")["outputActive"]:
        path = ask("StopRecord").get("outputPath")
    if session is None and not path:
        raise Problem("", "there is no recording to use")
    session = session or {"since": time.time(), "marks": []}
    path = Path(path) if path else _newest(Path(ask("GetRecordDirectory")["recordDirectory"]), session["since"])
    for wait in WAITS:  # OBS is still writing the end of the file
        time.sleep(wait)
        try:
            clip.probe(path)
            return path, session["marks"]
        except ValueError as e:
            problem = e
    raise problem


def _newest(place, since):
    """The recording that OBS was stopped by hand, where it keeps them."""
    made = [p for p in place.iterdir() if p.suffix.lower() in recording.ENDINGS and p.stat().st_mtime >= since]
    if not made:
        raise Problem("", "the recording is not in the folder OBS records to: add it as a video instead")
    return max(made, key=lambda p: p.stat().st_mtime)
