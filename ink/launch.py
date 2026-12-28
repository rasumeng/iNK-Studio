"""Open the studio like a website: start the server in the background if needed, then a paired browser page.

`ink open` is what the shortcut runs, so no command has to be typed. The server it starts writes to
`<jobs>/serve.log`. Only someone who can read the token file can ask it for a pairing code or to stop.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from ink import jobs
from ink.server import API_VERSION, load_token

PORT = 8765
URL = f"http://127.0.0.1:{PORT}"
WINDOWS = os.name == "nt"
_web = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this laptop only, never through a proxy


def _ask(path, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(URL + path, headers=headers, method="POST" if token else "GET")
    with _web.open(request, timeout=5) as response:
        return json.loads(response.read())


def running():
    """The API version of the studio that is running, or None."""
    try:
        return _ask("/api/health")["api"]
    except (OSError, ValueError, KeyError):
        return None


def stop(token):
    """True when nothing is running afterwards."""
    if running() is None:
        return True
    try:
        _ask("/api/quit", token)
    except (OSError, ValueError):
        return False  # a studio from before it could be asked to stop
    for _ in range(40):
        if running() is None:
            return True
        time.sleep(0.25)
    return False


def start(root):
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    apart = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS \
        else {"start_new_session": True}
    with open(root / "serve.log", "w", encoding="utf-8") as log:
        subprocess.Popen([str(python), "-u", "-m", "ink.cli", "serve"], cwd=jobs.ROOT, stdin=subprocess.DEVNULL,
                         stdout=log, stderr=log, **apart)
    for _ in range(360):  # Ollama and Tailscale can take a while
        if running() is not None:
            return
        time.sleep(0.25)
    raise ValueError(f"the studio did not start; see {root / 'serve.log'}")


def open_studio(config, browser=True):
    root = jobs.jobs_dir(config)
    token = load_token(root)
    version = running()
    if version is not None and version < API_VERSION and not stop(token):
        raise ValueError("an older studio is still running: close its window, then open the studio again")
    if running() is None:
        start(root)
    if browser:
        webbrowser.open(f"{URL}/pair?code={_ask('/api/pair-code', token)['code']}")


def make_shortcuts(at_login=True):
    """A desktop icon that opens the studio, and one that starts it quietly when you sign in to Windows."""
    if not WINDOWS:
        raise ValueError("shortcuts are made on Windows only; use `ink open`")
    script = ("$shell = New-Object -ComObject WScript.Shell; "
              "$link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($env:INK_PLACE)) 'iNK Studio.lnk')); "
              "$link.TargetPath = $env:INK_PYTHON; $link.Arguments = $env:INK_ARGS; "
              "$link.WorkingDirectory = $env:INK_FOLDER; $link.Save()")
    places = [("Desktop", "-m ink.cli open")] + ([("Startup", "-m ink.cli open --no-browser")] if at_login else [])
    for place, arguments in places:
        env = {**os.environ, "INK_PLACE": place, "INK_ARGS": arguments, "INK_FOLDER": str(jobs.ROOT),
               "INK_PYTHON": str(Path(sys.executable).with_name("pythonw.exe"))}
        done = subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, capture_output=True, text=True)
        if done.returncode:
            raise ValueError(f"could not make the {place} shortcut: {done.stderr.strip()[:300]}")
