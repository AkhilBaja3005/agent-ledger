"""C3: hooks match files really changed in the checkout against peer intents, even if never declared. No network."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import git

VENV = str(Path(sys.executable).parent)
ENV = {**os.environ, "PATH": os.pathsep.join([VENV, "/usr/bin", "/bin"])}


def cli(repo, *args, ok=True):
    r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=ENV)
    assert (r.returncode == 0) == ok, (args, r.stdout, r.stderr)
    return json.loads(r.stdout)


def pretool(repo, rel):
    ev = json.dumps({"tool_input": {"file_path": str(repo / rel)}, "cwd": str(repo)})
    return subprocess.run(["agent-ledger", "hook", "claude-pretool"], input=ev, capture_output=True, text=True,
                          env=ENV, cwd=repo)


def msg(r):
    return json.loads(r.stdout)["systemMessage"] if r.stdout.strip() else ""


@pytest.fixture
def team(world, monkeypatch):
    monkeypatch.setenv("PATH", ENV["PATH"])
    _, c = world
    lead, bob = c["lead"], c["bob"]
    cli(lead, "setup", "--yes")
    cli(bob, "join", cli(lead, "invite")["code"])
    cli(lead, "task", "create", "--id", "T1", "--title", "lead work")
    cli(lead, "task", "create", "--id", "T3", "--title", "bob work")
    cli(bob, "task", "claim", "T3")
    cli(bob, "intent", "post", "--task", "T3", "--touch-paths", "src/a/**")
    cli(lead, "sync")  # primes the cache; lead (editing agent) never declares anything
    for d in ("src/a", "src/b"):
        (lead / d).mkdir(parents=True, exist_ok=True)
    return lead, bob


def test_undeclared_edit_warns(team):
    lead, _ = team
    r = pretool(lead, "src/a/x.py")
    assert r.returncode == 0 and "src/a/x.py" in msg(r) and "bob" in msg(r) and "T3" in msg(r)


def test_pretool_also_flags_already_changed_file(team):
    lead, _ = team
    (lead / "src/a/y.py").write_text("changed outside the hook\n")  # e.g. written by a shell command
    r = pretool(lead, "src/b/z.py")  # the file being edited is clear
    m = msg(r)
    assert "src/a/y.py" in m and "already changed" in m and "src/b/z.py" not in m


def test_pretool_clear_when_nothing_matches(team):
    lead, _ = team
    (lead / "src/b/q.py").write_text("x\n")
    assert pretool(lead, "src/b/z.py").stdout.strip() == ""


def test_precommit_warns_for_unstaged_and_untracked_overlap(team):
    lead, _ = team
    (lead / "src/b/z.py").write_text("ok\n")
    (lead / "src/a/x.py").write_text("sneaky\n")  # never staged, never declared
    git(lead, "add", "src/b/z.py")
    r = subprocess.run(["git", "commit", "-qm", "b only"], cwd=lead, capture_output=True, text=True, env=ENV)
    assert r.returncode == 0  # warn-only
    assert "src/a/x.py" in r.stderr + r.stdout and "bob" in r.stderr + r.stdout


def test_works_with_dead_network(team):
    """Hook path is cache + local git only: unreachable origin changes nothing."""
    lead, _ = team
    git(lead, "remote", "set-url", "origin", "/nonexistent/remote.git")
    (lead / "src/a/y.py").write_text("c\n")
    r = pretool(lead, "src/b/z.py")
    assert r.returncode == 0 and "src/a/y.py" in msg(r)


def test_local_changes_uses_only_local_git(team, monkeypatch):
    from agent_ledger import hooks
    lead, _ = team
    calls = []
    real = subprocess.run

    def spy(cmd, *a, **k):
        calls.append(cmd)
        return real(cmd, *a, **k)
    monkeypatch.setattr(subprocess, "run", spy)
    (lead / "src/a/y.py").write_text("c\n")
    assert "src/a/y.py" in hooks.local_changes(lead)
    assert calls and all(c[0] == "git" and c[1] in ("diff", "ls-files") for c in calls), calls
