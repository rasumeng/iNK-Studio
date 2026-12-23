import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("codex_ui", Path(__file__).parent.parent / "tools" / "codex_ui.py")
codex_ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(codex_ui)


def test_read_events_keeps_the_last_message_usage_and_errors():
    events = [
        {"type": "thread.started", "thread_id": "abc"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "looking"}},
        {"type": "item.completed", "item": {"type": "command_execution"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}},
        {"type": "turn.completed", "usage": {"input_tokens": 5}},
        {"type": "turn.failed", "error": {"message": "limit"}},
    ]
    lines = ["not json", *map(json.dumps, events)]
    assert codex_ui.read_events(lines) == ("abc", "done", {"input_tokens": 5}, ['{"message": "limit"}'])


def test_plan_limits_reads_the_latest_figures(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    day = tmp_path / "sessions" / "2026" / "01" / "02"
    day.mkdir(parents=True)
    rows = [{"payload": {"rate_limits": {"primary": {"used_percent": n}, "secondary": None}}} for n in (3, 4)]
    (day / "rollout-x-abc.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    assert codex_ui.plan_limits("abc") == [4, None]
    assert codex_ui.plan_limits("missing") is None
