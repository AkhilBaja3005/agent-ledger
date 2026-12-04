"""C2: real-time warnings from the cache; block mode; dead network never fails a command."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import git
from agent_ledger import hooks

VENV = str(Path(sys.executable).parent)
ENV = {**os.environ, "PATH": os.pathsep.join([VENV, "/usr/bin", "/bin", "/usr/local/bin"])}


def cli(repo, *args, ok=True):
    r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=ENV)
    assert (r.returncode == 0) == ok, (args, r.stdout, r.stderr)
    return json.loads(r.stdout)


def commit(repo):
    return subprocess.run(["git", "commit", "-qm", "edit"], cwd=repo, capture_output=True, text=True, env=ENV)


def pretool(repo, rel="src/a.py"):
    ev = json.dumps({"tool_input": {"file_path": str(repo / rel)}, "cwd": str(repo)})
    t = time.perf_counter()
    r = subprocess.run(["agent-ledger", "hook", "claude-pretool"], input=ev, capture_output=True, text=True,
                       env=ENV, cwd=repo)
    return r, time.perf_counter() - t


@pytest.fixture
def team(world, monkeypatch):
    monkeypatch.setenv("PATH", ENV["PATH"])  # git hooks spawned by `git commit` must find agent-ledger
    _, c = world
    lead, bob = c["lead"], c["bob"]
    cli(lead, "setup", "--yes")  # init + hooks + primed cache
    code = cli(lead, "invite")["code"]
    cli(bob, "join", code)
    cli(lead, "task", "create", "--id", "T1", "--title", "lead work")
    cli(lead, "task", "create", "--id", "T3", "--title", "bob work")
    cli(bob, "task", "claim", "T3")
    cli(bob, "intent", "post", "--task", "T3", "--touch-paths", "src/**")
    cli(lead, "task", "claim", "T1")
    th = cli(lead, "intent", "post", "--task", "T1", "--touch-paths", "src/**")["thread_id"]
    assert th
    cli(lead, "sync")  # refreshes the cache
    (lead / "src").mkdir(exist_ok=True)
    return lead, bob, th


def test_warning_names_holder_task_thread(team):
    lead, _, th = team
    r, _ = pretool(lead)
    assert r.returncode == 0
    out = json.loads(r.stdout)
    msg = out["systemMessage"]
    assert "bob" in msg and "T3" in msg and th in msg
    assert "permissionDecision" not in out["hookSpecificOutput"]


def test_clear_path_is_silent(team):
    lead, _, _ = team
    r, _ = pretool(lead, "docs/readme.md")
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_block_mode_denies_and_precommit_blocks(team):
    lead, _, _ = team
    git(lead, "config", "agent-ledger.enforcement", "block")
    out = json.loads(pretool(lead)[0].stdout)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    (lead / "src" / "a.py").write_text("x=1\n")
    git(lead, "add", "src/a.py")
    r = commit(lead)
    assert r.returncode != 0 and "bob" in (r.stderr + r.stdout)
    git(lead, "config", "agent-ledger.enforcement", "warn")
    r = commit(lead)
    assert r.returncode == 0 and "bob" in (r.stderr + r.stdout)


def test_dead_network_never_fails(team):
    lead, _, _ = team
    git(lead, "remote", "set-url", "origin", str(lead / "nonexistent.git"))
    cache = hooks.cache_path(lead)
    d = json.loads(cache.read_text())
    d["fetched_at"] = time.time() - 3600  # stale: forces a background refresh that cannot reach origin
    cache.write_text(json.dumps(d))
    r, dt = pretool(lead)
    assert r.returncode == 0 and "bob" in r.stdout and dt < 6  # stale cache still warns
    time.sleep(2)  # let the background refresh finish; it must not corrupt the cache
    assert json.loads(cache.read_text())["intents"]
    cache.unlink()
    r, dt = pretool(lead)
    assert r.returncode == 0 and dt < 6
    (lead / "src" / "a.py").write_text("x=1\n")
    git(lead, "add", "src/a.py")
    assert commit(lead).returncode == 0


def test_garbage_input_and_corrupt_cache_never_fail(team):
    lead, _, _ = team
    r = subprocess.run(["agent-ledger", "hook", "claude-pretool"], input="not json", capture_output=True, text=True,
                       env=ENV, cwd=lead)
    assert r.returncode == 0 and r.stdout.strip() == ""
    hooks.cache_path(lead).write_text("{broken")
    assert pretool(lead)[0].returncode == 0


def test_latency_warm_cache(team):
    lead, _, _ = team
    pretool(lead)  # warm
    ts = sorted(pretool(lead)[1] for _ in range(7))
    median = ts[len(ts) // 2]
    print(f"\nhook latency warm cache: median {median*1000:.0f} ms, max {ts[-1]*1000:.0f} ms")
    assert median < 0.5  # loose CI bound; the measured number is recorded in docs/LIVE_VERIFY.md
