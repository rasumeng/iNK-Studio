import json
import subprocess

import pytest

from ink import tailnet


class FakeTailscale:
    def __init__(self, state="Running", dns="laptop.tail1234.ts.net.", serve=None, serve_rc=0):
        self.state, self.dns, self.serve, self.serve_rc = state, dns, serve, serve_rc
        self.calls = []

    def __call__(self, cmd, **kw):
        args = cmd[1:]
        self.calls.append(args)
        if args == ["status", "--json"]:
            out = json.dumps({"BackendState": self.state, "Self": {"DNSName": self.dns}})
        elif args == ["serve", "status", "--json"]:
            out = json.dumps(self.serve or {})
        elif args[:2] == ["serve", "--bg"]:
            if self.serve_rc:
                return subprocess.CompletedProcess(cmd, self.serve_rc, "", "Serve is not enabled on your tailnet")
            self.serve = {"Web": {"laptop.tail1234.ts.net:443": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{args[2]}"}}}}}
            out = ""
        else:
            raise AssertionError(args)
        return subprocess.CompletedProcess(cmd, 0, out, "")


@pytest.fixture
def fake(monkeypatch):
    ts = FakeTailscale()
    monkeypatch.setattr(tailnet, "find_exe", lambda: "tailscale")
    monkeypatch.setattr(tailnet.subprocess, "run", ts)
    return ts


def test_finds_the_name_and_shares_the_port(fake):
    url, notes = tailnet.setup(8765)
    assert url == "https://laptop.tail1234.ts.net"
    assert ["serve", "--bg", "8765"] in fake.calls
    assert not any("funnel" in " ".join(c) for c in fake.calls)  # never opens it to the internet
    fake.calls.clear()
    assert tailnet.setup(8765)[0] == url
    assert ["serve", "--bg", "8765"] not in fake.calls  # already shared, nothing to run


def test_does_not_share_without_auto(fake):
    url, notes = tailnet.setup(8765, auto=False)
    assert url is None and "tailscale serve --bg 8765" in notes[-1]
    assert ["serve", "--bg", "8765"] not in fake.calls


def test_reports_a_stopped_tailscale(fake):
    fake.state = "Stopped"
    url, notes = tailnet.setup(8765)
    assert url is None and "Stopped" in notes[0]


def test_reports_a_failed_serve(fake):
    fake.serve_rc = 1
    url, notes = tailnet.setup(8765)
    assert url is None and "not enabled" in notes[-1]


def test_warns_about_funnel(fake):
    fake.serve = {"AllowFunnel": {"laptop.tail1234.ts.net:443": True},
                  "Web": {"x": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8765"}}}}}
    url, notes = tailnet.setup(8765)
    assert url and "Funnel is on" in notes[0]


def test_missing_tailscale(monkeypatch):
    monkeypatch.setattr(tailnet, "find_exe", lambda: None)
    url, notes = tailnet.setup(8765)
    assert url is None and "not installed" in notes[0]
