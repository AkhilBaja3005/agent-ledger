import asyncio
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import git
from typer.testing import CliRunner

from agent_ledger import hooks, membership as ms
from agent_ledger.backend import MemoryBackend, MemoryRemote
from agent_ledger.cli import app

R = CliRunner()


def test_glob():
    m = hooks.path_matches
    assert m("src/**", "src/a/b.py") and m("src/*.py", "src/a.py") and not m("src/*.py", "src/a/b.py")
    assert m("**/x.py", "x.py") and m("**/x.py", "a/b/x.py") and m("api/", "api/v1/z.go")
    assert not m("src/**", "other/a.py") and not m("a.py", "ba.py")


def test_find_conflicts_memory():
    be = MemoryBackend()
    ms.init_ledger(be, email="a@x.io", remote="r", branch="b")
    now = be.now()
    be.transact("seed", lambda tx: (
        tx.put("intents", "i1", {"id": "i1", "owner": "bob", "status": "active", "touch_paths": ["src/auth/**"],
                                 "expires": ms.iso(now + timedelta(hours=1))}),
        tx.put("intents", "i2", {"id": "i2", "owner": "bob", "status": "withdrawn", "touch_paths": ["lib/**"]}),
        tx.put("intents", "i3", {"id": "i3", "owner": "bob", "status": "active", "touch_paths": ["old/**"],
                                 "expires": ms.iso(now - timedelta(hours=1))}),
        tx.put("intents", "i4", {"id": "i4", "owner": "a", "status": "active", "touch_paths": ["mine/**"]})))
    a = ms.Actor("a")
    c = hooks.find_conflicts(be, a, ["src/auth/login.py", "lib/x", "old/y", "mine/z"])
    assert [(x["path"], x["owner"]) for x in c] == [("src/auth/login.py", "bob")]
    assert "Warning only" in hooks.format_warning(c)


def _intent(clone, owner="bob"):
    """Write an active intent straight into the ledger as `owner`."""
    from agent_ledger.backend import GitBackend
    be = GitBackend(clone)
    be.attach()
    be.transact("seed intent", lambda tx: tx.put("intents", "i1", {
        "id": "i1", "owner": owner, "status": "active", "touch_paths": ["src/**"]}))


@pytest.fixture
def team(world):
    bare, c = world
    assert R.invoke(app, ["init", "-C", str(c["lead"])]).exit_code == 0
    code = json.loads(R.invoke(app, ["invite", "-C", str(c["lead"]), "--json"]).stdout)["code"]
    assert R.invoke(app, ["join", code, "-C", str(c["bob"])]).exit_code == 0
    _intent(c["bob"], "bob")
    return c


def test_claude_hook_warns_and_never_blocks(team):
    c = team
    ev = json.dumps({"cwd": str(c["lead"]), "tool_name": "Edit",
                     "tool_input": {"file_path": str(c["lead"] / "src" / "a.py")}})
    r = R.invoke(app, ["hook", "claude-pretool"], input=ev)
    out = json.loads(r.stdout)
    assert r.exit_code == 0 and "bob" in out["systemMessage"]
    assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert "permissionDecision" not in out["hookSpecificOutput"]
    # no conflict, garbage input, outside repo, bob editing own path: silent exit 0
    for payload in (json.dumps({"cwd": str(c["lead"]), "tool_input": {"file_path": str(c["lead"] / "docs/x.md")}}),
                    "not json", "", json.dumps({"cwd": "/tmp", "tool_input": {"file_path": "/tmp/x"}})):
        r = R.invoke(app, ["hook", "claude-pretool"], input=payload)
        assert r.exit_code == 0 and r.stdout.strip() == ""
    own = json.dumps({"cwd": str(c["bob"]), "tool_input": {"file_path": str(c["bob"] / "src/a.py")}})
    assert R.invoke(app, ["hook", "claude-pretool"], input=own).stdout.strip() == ""


def test_precommit_warns_exit0(team, monkeypatch):
    c = team
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    (c["lead"] / "src").mkdir()
    (c["lead"] / "src" / "a.py").write_text("x")
    git(c["lead"], "add", "src/a.py")
    assert R.invoke(app, ["hook", "install", "-C", str(c["lead"])]).exit_code == 0
    r = git(c["lead"], "commit", "-m", "wip")  # real hook runs; commit must succeed
    assert "bob's active intent" in r.stderr
    assert git(c["lead"], "log", "-1", "--format=%s").stdout.strip() == "wip"


def test_precommit_missing_binary_is_silent(world, monkeypatch):
    _, c = world
    assert R.invoke(app, ["hook", "install", "--no-claude", "-C", str(c["eve"])]).exit_code == 0
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    (c["eve"] / "f").write_text("x")
    git(c["eve"], "add", "f")
    r = git(c["eve"], "commit", "-m", "x")
    assert r.returncode == 0 and r.stderr == ""


def test_install_idempotent_and_uninstall(world):
    _, c = world
    top = c["eve"]
    (top / ".claude").mkdir()
    (top / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}}))
    hp = top / ".git" / "hooks" / "pre-commit"
    hp.write_text("#!/bin/sh\necho mine\n")
    for _ in range(2):
        assert R.invoke(app, ["hook", "install", "-C", str(top)]).exit_code == 0
    cfg = json.loads((top / ".claude" / "settings.json").read_text())
    assert cfg["permissions"]["allow"] == ["Bash(ls)"]
    assert len(cfg["hooks"]["PreToolUse"]) == 1 and hp.read_text().count("agent-ledger-begin") == 1
    assert "echo mine" in hp.read_text() and os.access(hp, os.X_OK)
    assert R.invoke(app, ["hook", "uninstall", "-C", str(top)]).exit_code == 0
    cfg = json.loads((top / ".claude" / "settings.json").read_text())
    assert "hooks" not in cfg and hp.read_text().strip().endswith("echo mine")


def test_connect_commands():
    r = R.invoke(app, ["connect", "claude-code", "--json"])
    assert json.loads(r.stdout)["command"] == ["claude", "mcp", "add", "-s", "project", "agent-ledger", "--",
                                              "agent-ledger", "mcp"]
    r = R.invoke(app, ["connect", "antigravity", "--json"])
    assert json.loads(r.stdout)["command"] == ["agy", "mcp", "add", "agent-ledger", "agent-ledger", "mcp"]
    assert R.invoke(app, ["connect", "vim", "--json"]).exit_code == 1


def test_mcp_stdio_end_to_end(team):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    c = team
    exe = str(Path(sys.executable).parent / "agent-ledger")
    params = StdioServerParameters(command=exe, args=["mcp"],
                                   env={**os.environ, "AGENT_LEDGER_REPO": str(c["lead"])})

    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                res = {}
                for name, args in [("ledger_status", {}), ("check_conflicts", {"paths": ["src/a.py", "z"]}),
                                   ("ledger_list", {"kind": "intents"}), ("invite_create", {}),
                                   ("ledger_leave", {}), ("ledger_doctor", {})]:
                    out = await s.call_tool(name, args)
                    res[name] = json.loads(out.content[0].text)
                return names, res
    names, res = asyncio.run(go())
    assert {"ledger_status", "check_conflicts", "invite_create", "invite_revoke", "ledger_leave"} <= names
    assert res["ledger_status"]["status"]["you"] == "lead"
    assert res["check_conflicts"]["conflicts"][0]["owner"] == "bob" and not res["check_conflicts"]["clear"]
    assert len(res["ledger_list"]["items"]) == 1
    assert res["invite_create"]["code"]
    assert res["ledger_leave"]["error"]["code"] == "bad_args"
    assert all(ch["status"] != "fail" for ch in res["ledger_doctor"]["checks"])
