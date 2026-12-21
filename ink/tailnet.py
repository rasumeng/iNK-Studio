"""Find this laptop's Tailscale address and share the studio with your own devices only.

This uses `tailscale serve`, which is reachable only from devices signed in to your tailnet.
It never uses `tailscale funnel`, which would put the studio on the public internet.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

WINDOWS_EXE = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"


def find_exe():
    found = shutil.which("tailscale")
    if found:
        return found
    if WINDOWS_EXE.is_file():
        return str(WINDOWS_EXE)
    return None


def _run(exe, *args, timeout=15):
    return subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")


def status(exe):
    """Return (hostname, problem). hostname is like 'laptop.tail1234.ts.net' when Tailscale is up."""
    try:
        out = _run(exe, "status", "--json")
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"could not run tailscale: {e}"
    try:
        data = json.loads(out.stdout)
    except ValueError:
        return None, (out.stderr or out.stdout).strip() or "tailscale gave no status"
    state = data.get("BackendState")
    if state != "Running":
        return None, f"Tailscale is {state or 'not running'}; open it and sign in"
    name = ((data.get("Self") or {}).get("DNSName") or "").rstrip(".")
    if not name:
        return None, "Tailscale has no name for this laptop yet (turn on MagicDNS in the admin console)"
    return name, None


def serve_state(exe, port):
    """Return (shared, funnel): whether tailscale serve already points at this port, and whether
    any of it is open to the public internet through Funnel."""
    try:
        out = _run(exe, "serve", "status", "--json")
        data = json.loads(out.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False, False
    text = json.dumps(data)
    shared = f"127.0.0.1:{port}" in text or f"localhost:{port}" in text
    funnel = any(bool(v) for v in (data.get("AllowFunnel") or {}).values())
    return shared, funnel


def share(exe, port):
    """Run `tailscale serve --bg <port>`. Returns None on success, else what tailscale said."""
    try:
        out = _run(exe, "serve", "--bg", str(port), timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"could not run tailscale serve: {e}"
    if out.returncode != 0:
        return (out.stderr or out.stdout).strip() or f"tailscale serve failed ({out.returncode})"
    return None


def setup(port, auto=True):
    """Find the tailnet URL for the studio, sharing the port first if needed.

    Returns (url, notes): url is None when the phone cannot reach the studio yet, and notes says why.
    """
    exe = find_exe()
    if not exe:
        return None, ["Tailscale is not installed on this laptop. See 'Phone setup' in the README."]
    name, problem = status(exe)
    if problem:
        return None, [problem]
    shared, funnel = serve_state(exe, port)
    notes = []
    if funnel:
        notes.append("WARNING: Tailscale Funnel is on, so something on this laptop is public. "
                     "Turn it off with: tailscale funnel reset")
    if not shared:
        if not auto:
            return None, notes + [f"Share the studio with your devices: tailscale serve --bg {port}"]
        problem = share(exe, port)
        if problem:
            return None, notes + [f"tailscale serve did not start: {problem}"]
        notes.append(f"Shared port {port} with your tailnet (tailscale serve, not public).")
    return f"https://{name}", notes
