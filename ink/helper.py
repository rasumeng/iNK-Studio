"""Asks Claude or Codex, through their own programs on this laptop.

The author signs in to Claude Code or Codex themselves, with a subscription, or saves an API key with `ink editor`. The
studio never sees a sign-in: it runs the program as it was installed and reads the answer. Both run without tools, so an
answer is only text. What is sent is the author's request, the words of the video and some still pictures."""

import base64
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

NAMES = {"claude": "Claude", "codex": "Codex"}
KEYS = {"claude": ("claude_key", "ANTHROPIC_API_KEY"), "codex": ("openai_key", "CODEX_API_KEY")}
# With a + the first model writes the creative direction and the second one makes it (see ink/editor.py).
# What the author may choose from, and what the page says about each.
MODELS = {"claude": [
    {"id": "claude-sonnet-5-6", "name": "Sonnet", "about": "Clean and simple, for about a third of what Opus uses."},
    {"id": "claude-opus-5-6+claude-sonnet-5-6", "name": "Both", "about": "Opus thinks of the ideas and Sonnet draws them, for a bit over half of what Opus uses."},
    {"id": "claude-opus-5-6", "name": "Opus", "about": "The cleanest result. Uses the most of your plan."}],
    "codex": [  # the names Codex itself lists (`codex debug models`, version 0.180)
    {"id": "gpt-6-luna", "name": "Luna", "about": "OpenAI's fastest and cheapest. Expect simpler edits."},
    {"id": "gpt-6.2-sol", "name": "Sol", "about": "OpenAI's everyday model, and the usual one here."},
    {"id": "gpt-6.3-astra", "name": "Astra", "about": "OpenAI's most capable. Uses more of your plan, if your plan has it."}]}
USUAL = {"claude": "claude-sonnet-5-6", "codex": "gpt-6.2-sol"}
OWN = {"claude": "editor_model", "codex": "codex_model"}  # config.json may name another model
PATIENCE = 1500  # seconds for one answer


def _program(who):
    found = shutil.which(who)
    if found:
        return found
    for path in (Path.home() / ".local" / "bin" / f"{who}.exe", Path.home() / ".local" / "bin" / who):
        if path.is_file():  # installed since this terminal was opened
            return str(path)
    return None


def models(who, config):
    """(the models to choose from, the one to start with). config.json may name any other: editor_model for Claude,
    codex_model for Codex."""
    own, listed = config.get(OWN[who]) or "", MODELS[who]
    if own and own not in [m["id"] for m in listed]:
        listed = [*listed, {"id": own, "name": own, "about": "The model named in config.json."}]
    return listed, own or USUAL[who]


def installed(config=None):
    """[{"id", "name", "models", "model"}] of the helpers on this laptop."""
    return [{"id": who, "name": name, **dict(zip(("models", "model"), models(who, config or {})))}
            for who, name in NAMES.items() if _program(who)]


def ask(who, prompt, pictures, config, model=""):
    """(answer, {"input", "output", "dollars"}). dollars is None when nobody said what it cost."""
    program = _program(who)
    if not program:
        raise ValueError(f"{NAMES[who]} is not installed on the laptop")
    # A studio started from inside Claude Code must not look like a part of that conversation.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDECODE", "CLAUDE_CODE_"))}
    setting, variable = KEYS[who]
    env.pop(variable, None)  # a key left in the environment for something else must not be billed for this
    if config.get(setting):
        env[variable] = config[setting]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as empty:  # it starts where there is nothing to read
        model = model or models(who, config)[1]
        command, given = (_claude if who == "claude" else _codex)(program, model, prompt, pictures, Path(empty))
        try:
            done = subprocess.run(command, input=given.encode("utf-8"), capture_output=True, cwd=empty, env=env,
                                  timeout=PATIENCE)
        except subprocess.TimeoutExpired:
            raise ValueError(f"{NAMES[who]} took too long to answer. Try again.") from None
    events = []
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    text, usage, problem = (_read_claude if who == "claude" else _read_codex)([e for e in events if isinstance(e, dict)])
    if problem or not text:
        raise ValueError(_plain(who, problem or done.stderr.decode("utf-8", "replace").strip()[-300:]))
    return text, usage


def _plain(who, problem):
    """What went wrong, in words that say what to do."""
    name, low = NAMES[who], problem.lower()
    if any(w in low for w in ("authenticat", "log in", "login", "logged in", "signed in", "401", "api key")):
        start = "claude" if who == "claude" else "codex login"
        return f"{name} is not signed in on the laptop: open a terminal there, run `{start}` and sign in, then try again"
    if any(w in low for w in ("limit", "429", "quota", "credit")):
        return f"{name} says you have reached a limit: {problem[:200]}"
    if any(w in low for w in ("econn", "enotfound", "eai_again", "connection refused", "connection error", "unable to connect", "fetch failed", "stream disconnected")):
        return f"{name} could not be reached: check the laptop's internet, then try again"
    return f"{name} could not answer: {problem[:300] or 'it said nothing'}"


def _claude(program, model, prompt, pictures, folder):
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.b64encode(p).decode()}} for p in pictures]
    message = {"type": "user", "message": {"role": "user", "content": [*content, {"type": "text", "text": prompt}]}}
    return [program, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--restricted", "--tools", "", "--strict-mcp-config", "--disable-slash-commands", "--setting-sources", "",
            "--no-session-persistence", "--model", model, "--effort", "medium",
            "--system-prompt", "You are a senior video editor and motion designer. Answer in the form you are asked for."
            ], json.dumps(message) + "\n"


def _read_claude(events):
    end = next((e for e in reversed(events) if e.get("type") == "result"), None)
    if not end:
        return "", {}, ""
    used = end.get("usage") or {}
    count = sum(used.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    usage = {"input": count, "output": used.get("output_tokens") or 0, "dollars": end.get("total_cost_usd")}
    text = end.get("result") or ""
    return ("", usage, text or str(end.get("subtype"))) if end.get("is_error") else (text, usage, "")


def _codex(program, model, prompt, pictures, folder):
    images = []
    for i, picture in enumerate(pictures):
        (folder / f"{i + 1}.jpg").write_bytes(picture)
        images += ["-i", str(folder / f"{i + 1}.jpg")]
    # -i takes several values, so another flag has to come between the pictures and the "-" for the prompt.
    return [program, "exec", *images, "--json", "--ignore-user-config", "--skip-git-repo-check", "--ephemeral",
            "-C", str(folder), "-s", "read-only", "-c", "approval_policy=never", "--disable", "shell_tool",
            "-c", "model_reasoning_effort=medium", "-m", model, "-"], prompt


def _read_codex(events):
    text, usage, problem = "", {}, ""
    for e in events:
        if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") == "agent_message":
            text = e["item"].get("text", "")
        elif e.get("type") == "turn.completed":
            used = e.get("usage") or {}
            usage = {"input": used.get("input_tokens", 0), "output": used.get("output_tokens", 0), "dollars": None}
        elif e.get("type") in ("turn.failed", "error"):
            about = e.get("error") or e.get("message") or ""
            problem = about.get("message", "") if isinstance(about, dict) else str(about)
    return text, usage, "" if text else problem
