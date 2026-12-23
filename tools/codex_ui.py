"""Hand one UI/UX task to Codex, then show what it changed and what it cost.

    python tools/codex_ui.py "Make the Vault empty state friendlier"
    python tools/codex_ui.py -m gpt-6-luna "Fix the focus ring on .tab"
    python tools/codex_ui.py --resume <session id> -i shot.png "The strip is too tight here"
    python tools/codex_ui.py --read-only "Critique the review screen at 390 px"

Uses the ChatGPT sign-in of the Codex CLI. Never commits; Claude reviews the diff.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LANE = "ink/web/"
RULES = f"""Follow AGENTS.md in this repo. Change files under {LANE} only.
Do not commit, push or install anything.

Task:
"""


def git(*args):
    return subprocess.run(["git", *args], cwd=REPO, check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout.splitlines()


def changed_files():
    return sorted({*git("diff", "--name-only", "HEAD"), *git("ls-files", "-o", "--exclude-standard")})


def read_events(lines):
    """Session id, last message, token usage and errors from `codex exec --json` output."""
    session, message, usage, errors = None, "", {}, []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "thread.started":
            session = event.get("thread_id")
        elif kind == "item.completed" and event["item"].get("type") == "agent_message":
            message = event["item"].get("text", "")
        elif kind == "turn.completed":
            usage = event.get("usage") or {}
        elif kind in ("turn.failed", "error"):
            errors.append(json.dumps(event.get("error") or event.get("message") or event))
    return session, message, usage, errors


def plan_limits(session):
    """Percent used of the 5-hour and weekly allowance, from Codex's own session file."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    limits = None
    for path in home.glob(f"sessions/*/*/*/*{session}.jsonl"):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if '"rate_limits"' in line:
                limits = (json.loads(line).get("payload") or {}).get("rate_limits") or limits
    return limits and [(limits.get(k) or {}).get("used_percent") for k in ("primary", "secondary")]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", help="the brief, or - to read it from stdin")
    ap.add_argument("-m", "--model", default="gpt-6.2-sol")
    ap.add_argument("-e", "--effort", default="low")
    ap.add_argument("-i", "--image", action="append", default=[], help="screenshot to look at")
    ap.add_argument("--resume", metavar="SESSION", help="continue an earlier run")
    ap.add_argument("--read-only", action="store_true", help="critique or plan, no edits")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")

    codex = shutil.which("codex")
    if not codex:
        sys.exit("Codex CLI not found. Install it, then run: codex login")
    before = changed_files()
    if before and not a.resume and not a.read_only:
        sys.exit("Commit or stash first, so Codex's changes can be told apart:\n  " + "\n  ".join(before))

    # Skipping the user config leaves out the desktop app's plugins and MCP servers, which cost tokens every turn.
    # -i takes several values, so images go before another flag, never right before the prompt.
    cmd = [codex, "exec", *(x for i in a.image for x in ("-i", str(Path(i).resolve()))), "--json",
           "--ignore-user-config", "-C", str(REPO), "-m", a.model, "--effort", a.effort,
           "-s", "read-only" if a.read_only else "workspace-write"]
    if os.name == "nt":
        cmd += ["-c", "windows.sandbox=elevated"]
    cmd += ["resume", a.resume, "-"] if a.resume else ["-"]
    task = sys.stdin.read() if a.task == "-" else a.task
    run = subprocess.run(cmd, input=task if a.resume else RULES + task, stdout=subprocess.PIPE,
                         text=True, encoding="utf-8")

    session, message, usage, errors = read_events(run.stdout.splitlines())
    print(message)
    for error in errors:
        print("ERROR", error)
    files = changed_files()
    outside = [f for f in files if not f.startswith(LANE) and f not in before]
    print(f"\nSession: {session}\nChanged: {', '.join(files) or 'nothing'}")
    if outside:
        print(f"OUTSIDE {LANE}: {', '.join(outside)}")
    print(f"Tokens: {usage.get('input_tokens', 0):,} in ({usage.get('cached_input_tokens', 0):,} cached), "
          f"{usage.get('output_tokens', 0):,} out, {a.model} {a.effort}")
    limits = session and plan_limits(session)
    if limits:
        print(f"Plan used: {limits[0]}% of 5 hours, {limits[1]}% of the week")
    sys.exit(run.returncode or bool(outside))


if __name__ == "__main__":
    main()
