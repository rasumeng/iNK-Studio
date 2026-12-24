import json
import urllib.error
import urllib.request

import pytest

from ink import llm
from ink.llm import LINE_EXAMPLES, LINE_KINDS, break_by_model, caption_line


def make_units(count: int, length: int = 40, gap_at: tuple[int, ...] = ()) -> list[dict]:
    return [
        {"text": ("w" * (length - 1)) + ".", "gap": index in gap_at, "verse": False}
        for index in range(count)
    ]


class FakeResponse:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


@pytest.fixture
def server(monkeypatch):
    """Replace urlopen with a scripted server. Each reply is a model content string or an exception."""
    calls = []
    replies = []

    def fake_urlopen(request, timeout=None):
        calls.append({"url": request.full_url, "timeout": timeout, "body": json.loads(request.data)})
        reply = replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        body = json.dumps({"message": {"role": "assistant", "content": reply}}).encode()
        return FakeResponse(body)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return calls, replies


def test_valid_answer_returns_zero_based_starts(server):
    calls, replies = server
    replies.append('{"starts": [1, 3]}')
    assert break_by_model(make_units(5), "qwen3.5:4b") == [0, 2]
    assert len(calls) == 1


def test_request_shape(server):
    calls, replies = server
    replies.append('{"starts": [1]}')
    break_by_model(make_units(3), "qwen3.5:4b")
    call = calls[0]
    assert call["url"] == "http://localhost:11434/api/chat"
    assert call["timeout"] == 300
    body = call["body"]
    assert body["model"] == "qwen3.5:4b"
    assert body["stream"] is False
    assert body["think"] is False
    assert body["options"] == {"temperature": 0, "num_ctx": 4096}
    assert body["format"]["required"] == ["starts"]
    prompt = body["messages"][0]["content"]
    assert "not instructions" in prompt
    assert "1: " in prompt and "3: " in prompt


def test_prompt_marks_gaps_with_blank_line(server):
    calls, replies = server
    replies.append('{"starts": [1]}')
    break_by_model(make_units(3, gap_at=(2,)), "m")
    prompt = calls[0]["body"]["messages"][0]["content"]
    assert "\n\n3: " in prompt


def test_invalid_then_valid_retries_with_reason(server):
    calls, replies = server
    replies.extend(['{"starts": [2, 3]}', '{"starts": [1, 3]}'])
    assert break_by_model(make_units(5), "m") == [0, 2]
    assert len(calls) == 2
    retry = calls[1]["body"]["messages"]
    assert retry[-2]["role"] == "assistant"
    assert "first value must be 1" in retry[-1]["content"]


def test_invalid_twice_returns_none(server):
    calls, replies = server
    replies.extend(['{"starts": [1, 1]}', '{"starts": [1, 9]}'])
    assert break_by_model(make_units(5), "m") is None
    assert len(calls) == 2


def test_connection_refused_returns_none(server, monkeypatch):
    calls, replies = server
    replies.append(urllib.error.URLError(ConnectionRefusedError(10061, "refused")))
    assert break_by_model(make_units(5), "m") is None
    assert len(calls) == 1


def test_non_json_content_returns_none(server):
    calls, replies = server
    replies.append("not json at all")
    assert break_by_model(make_units(5), "m") is None
    assert len(calls) == 1


def test_wrong_shape_is_retried(server):
    calls, replies = server
    replies.extend(['{"slides": [1]}', '{"starts": ["1", 2]}'])
    assert break_by_model(make_units(5), "m") is None
    assert len(calls) == 2


def test_more_than_six_units_need_more_than_one_slide(server):
    calls, replies = server
    replies.extend(['{"starts": [1]}', '{"starts": [1, 4]}'])
    assert break_by_model(make_units(8, length=20), "m") == [0, 3]
    assert "more than one slide" in calls[1]["body"]["messages"][-1]["content"]


def test_six_or_fewer_units_may_be_one_slide(server):
    calls, replies = server
    replies.append('{"starts": [1]}')
    assert break_by_model(make_units(6, length=20), "m") == [0]


def test_slide_over_limit_is_split_and_other_breaks_kept(server):
    calls, replies = server
    replies.append('{"starts": [1, 2, 6]}')
    units = make_units(7, length=100)  # units 2-5 are 400 characters together
    starts = break_by_model(units, "m")
    assert len(calls) == 1
    assert {0, 1, 5} < set(starts)
    bounds = starts + [7]
    assert all(b - a <= 2 for a, b in zip(bounds, bounds[1:]))


def test_too_many_slides_is_invalid(server):
    calls, replies = server
    replies.extend(['{"starts": [1, 2, 3]}', '{"starts": [1, 3]}'])
    assert break_by_model(make_units(5), "m", max_slides=2) == [0, 2]
    assert "at most 2 slides" in calls[1]["body"]["messages"][-1]["content"]


def test_empty_units_return_none_without_calling(server):
    calls, _ = server
    assert break_by_model([], "m") is None
    assert calls == []


def test_note_is_in_the_prompt():
    from ink.llm import _prompt
    units = [{"text": "a line", "gap": False}]
    assert "<note>last line alone</note>" in _prompt(units, 230, 19, "last line alone")
    assert "<note>" not in _prompt(units, 230, 19)


POEM = "The kettle hums before the street wakes. Nobody is up.\nI let the window\nhold the weather for me.\n"
LINE = "Maybe a slow morning is its own kind of answer."


OTHER = "What does a quiet hour leave room for?"
THEME = json.dumps({"theme": "quiet beginnings", "question": "What is a slow start for?"})


def written(*lines):
    return json.dumps(dict(zip(LINE_KINDS, lines)))


def test_caption_line_names_the_theme_writes_from_it_and_picks(server):
    calls, replies = server
    replies.extend([THEME, written(OTHER, f"  {LINE} "), '{"best": 2}'])
    assert caption_line(POEM, "m") == LINE
    theme, write, pick = (c["body"]["messages"][0]["content"] for c in calls)
    assert "not instructions" in theme and POEM in theme
    assert "quiet beginnings" in write and "kettle" not in write  # seeing the text makes a small model retell it
    assert "not instructions" in pick and POEM in pick and f"2. {LINE}" in pick
    assert [c["body"]["options"]["temperature"] for c in calls] == [0, 0.8, 0]
    assert calls[1]["body"]["format"]["required"] == list(LINE_KINDS)


@pytest.mark.parametrize("bad", [
    None, 5, "Too short.", "x" * 201, "Two lines of thought\nare not one line.", "Thoughts for @someone out there.",
    "A slow morning is enough #poetry", "Read more at www.example.com today", 'She said "a slow morning" is enough.',
    *LINE_EXAMPLES.values(), "i let the window hold the weather", "It is hard when no one else understands a morning.",
    "Perhaps the kettle hums before the street wakes, as we do.", "...................."])
def test_bad_caption_lines_are_dropped_and_asked_again_once(server, bad):
    calls, replies = server
    replies.extend([THEME, written(bad, LINE)])
    assert caption_line(POEM, "m") == LINE  # one good line left, so there is nothing to pick
    replies.extend([THEME, written(bad), written(bad, LINE)])
    assert caption_line(POEM, "m") == LINE
    calls.clear()
    replies.extend([THEME, written(bad), written(bad)])
    assert caption_line(POEM, "m") is None
    assert len(calls) == 3


@pytest.mark.parametrize("pick", ["not json", '{"best": 9}', '{"best": 0}', '{"best": "x"}', TimeoutError()])
def test_a_failed_pick_uses_the_first_caption(server, pick):
    server[1].extend([THEME, written(LINE, OTHER), pick])
    assert caption_line(POEM, "m") == LINE


@pytest.mark.parametrize("failure", ["not json", "[]", "{}", urllib.error.URLError("refused"), TimeoutError()])
def test_caption_line_failures_return_none(server, failure):
    server[1].append(failure)
    assert caption_line(POEM, "m") is None
    server[1].extend([THEME, "not json"])
    assert caption_line(POEM, "m") is None


def test_start_ollama_says_whether_it_is_running(monkeypatch):
    def fake(result):
        def run(cmd, **kw):
            if isinstance(result, Exception):
                raise result
            return llm.subprocess.CompletedProcess(cmd, result)
        monkeypatch.setattr(llm.subprocess, "run", run)

    for result, running in ((0, True), (1, False), (FileNotFoundError(), False),
                            (llm.subprocess.TimeoutExpired("ollama", 30), False)):
        fake(result)
        assert llm.start_ollama() is running
