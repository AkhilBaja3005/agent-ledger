"""C4: one POST per escalation/resolution, none on repeat sync; URL never in the ledger."""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

VENV = str(Path(sys.executable).parent)
ENV = {**os.environ, "PATH": os.pathsep.join([VENV, "/usr/bin", "/bin", "/usr/local/bin"])}
SECRET = "hook-secret-xyz123"


def cli(repo, *args, ok=True):
    r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=ENV)
    assert (r.returncode == 0) == ok, (args, r.stdout, r.stderr)
    return json.loads(r.stdout)


class Hook:
    def __init__(self):
        self.posts, self.status = [], 200
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.posts.append((self.path, json.loads(body)))
                self.send_response(outer.status)
                self.end_headers()

            def log_message(self, *a):
                pass
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/services/{SECRET}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture
def hook():
    h = Hook()
    yield h
    h.srv.shutdown()


@pytest.fixture
def team(world):
    _, c = world
    lead, bob = c["lead"], c["bob"]
    cli(lead, "init")
    cli(bob, "join", cli(lead, "invite")["code"])
    for t in ("T1", "T3"):
        cli(lead, "task", "create", "--id", t, "--title", t)
    cli(bob, "task", "claim", "T3")
    cli(bob, "intent", "post", "--task", "T3", "--touch-paths", "src/**")
    cli(lead, "task", "claim", "T1")
    th = cli(lead, "intent", "post", "--task", "T1", "--touch-paths", "src/**")["thread_id"]
    return lead, bob, th


def test_one_post_per_event_none_on_repeat(team, hook):
    lead, bob, th = team
    cli(lead, "notify", "set", "--provider", "webhook", "--url", hook.url)
    cli(lead, "sync")
    assert hook.posts == []  # nothing escalated yet
    cli(bob, "escalate", th, "--reason", "cannot agree on src layout")
    r = cli(lead, "sync")
    assert r["notified"]["sent"] == 1 and len(hook.posts) == 1
    path, body = hook.posts[0]
    assert path.endswith(SECRET)  # posted to the configured URL
    assert body["event"] == "escalated" and body["thread"] == th
    assert sorted(body["participants"]) == ["bob", "lead"] and "src layout" in body["rationale"]
    assert "text" in body and SECRET not in json.dumps(body)
    cli(lead, "sync")
    cli(lead, "sync")
    assert len(hook.posts) == 1  # repeat sync: no new POST
    cli(lead, "resolve", th, "--outcome", "bob goes first", "--rationale", "bob started earlier")
    cli(lead, "sync")
    cli(lead, "sync")
    assert [b["event"] for _, b in hook.posts] == ["escalated", "resolved"]
    assert "bob started earlier" in hook.posts[1][1]["rationale"]


def test_history_before_enable_not_announced(team, hook):
    lead, bob, th = team
    cli(bob, "escalate", th, "--reason", "old news")
    cli(lead, "notify", "set", "--provider", "webhook", "--url", hook.url)
    cli(lead, "sync")
    assert hook.posts == []


def test_url_never_in_ledger_or_output(team, hook):
    lead, bob, th = team
    shown = cli(lead, "notify", "set", "--provider", "webhook", "--url", hook.url)
    assert SECRET not in json.dumps(shown) and SECRET not in json.dumps(cli(lead, "notify", "show"))
    cli(bob, "escalate", th, "--reason", "x")
    out = json.dumps(cli(lead, "sync"))
    assert SECRET not in out
    wt = lead / ".git" / "agent-ledger-wt"
    hits = [str(p) for p in wt.rglob("*") if p.is_file() and ".git" not in p.parts[len(wt.parts):][:1]
            and SECRET.encode() in p.read_bytes()]
    assert hits == []
    cfg = (lead / ".git" / "config").read_text()
    assert SECRET in cfg  # the only place it lives
    # also not in the remote branch history
    bare = lead / ".git"
    log = subprocess.run(["git", "log", "--all", "-p"], cwd=lead, capture_output=True, text=True).stdout
    assert SECRET not in log


def test_failed_delivery_retries_and_never_fails_sync(team, hook):
    lead, bob, th = team
    cli(lead, "notify", "set", "--provider", "webhook", "--url", hook.url)
    cli(bob, "escalate", th, "--reason", "x")
    hook.status = 500
    r = cli(lead, "sync")  # sync itself still succeeds
    assert r["notified"]["sent"] == 0 and r["notified"]["failed"] and SECRET not in json.dumps(r)
    hook.status = 200
    r = cli(lead, "sync")
    assert r["notified"]["sent"] == 1
    cli(lead, "sync")
    assert len([p for p in hook.posts if p[1]["event"] == "escalated"]) == 2  # 500 attempt + 1 success
    # dead endpoint: still no failure
    hook.srv.shutdown()
    cli(lead, "sync")


def test_stdout_provider_returns_lines_and_off(team):
    lead, bob, th = team
    cli(lead, "notify", "set", "--provider", "stdout")
    cli(bob, "escalate", th, "--reason", "needs a human")
    r = cli(lead, "sync")
    assert len(r["notified"]["lines"]) == 1 and "ESCALATED" in r["notified"]["lines"][0]
    assert cli(lead, "sync")["notified"]["lines"] == []
    cli(lead, "notify", "off")
    assert cli(lead, "notify", "show")["notify"]["providers"] == []


def test_bad_config_rejected(team):
    lead, _, _ = team
    assert cli(lead, "notify", "set", "--provider", "webhook", ok=False)["error"]["code"] == "bad_args"
    assert cli(lead, "notify", "set", "--provider", "webhook", "--url", "ftp://x", ok=False)["ok"] is False
    assert cli(lead, "notify", "set", "--provider", "carrier-pigeon", ok=False)["ok"] is False


def test_gh_issue_comment_provider_with_fake_gh(team, tmp_path):
    lead, bob, th = team
    log = tmp_path / "gh.log"
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "gh").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> {log}\nexit 0\n')
    (fake / "gh").chmod(0o755)
    env = {**ENV, "PATH": f"{fake}{os.pathsep}{ENV['PATH']}"}

    def run(repo, *args):
        r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=env)
        assert r.returncode == 0, (args, r.stdout, r.stderr)
        return json.loads(r.stdout)
    run(lead, "notify", "set", "--provider", "gh-issue-comment", "--issue", "42")
    run(bob, "escalate", th, "--reason", "needs a human")
    run(lead, "sync")
    run(lead, "sync")
    args = log.read_text().split("\n")
    assert args[:3] == ["issue", "comment", "42"] and "--body" in args
    assert log.read_text().count("issue\ncomment") == 1  # once, not per sync
