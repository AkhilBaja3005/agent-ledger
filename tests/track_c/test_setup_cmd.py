"""C1: `agent-ledger setup` end to end over real git with fake claude/agy binaries."""
import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import git

FAKE_CLAUDE = """#!/bin/sh
# fake claude: `mcp get NAME` -> rc 1 until .mcp.json exists; `mcp add ...` writes .mcp.json
if [ "$1 $2" = "mcp get" ]; then [ -f .mcp.json ] && exit 0 || exit 1; fi
if [ "$1 $2" = "mcp add" ]; then echo '{"mcpServers":{"agent-ledger":{}}}' > .mcp.json; exit 0; fi
exit 2
"""
FAKE_AGY = "#!/bin/sh\necho \"$@\" >> \"$AGY_LOG\"\nexit 0\n"


def _bin(tmp: Path, **scripts) -> Path:
    d = tmp / "fakebin"
    d.mkdir(exist_ok=True)
    for n, body in scripts.items():
        p = d / n
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return d


def _env(tmp, fakebin, with_tools=True):
    venv = str(Path(sys.executable).parent)
    path = os.pathsep.join(([str(fakebin)] if with_tools else []) + [venv, "/usr/bin", "/bin", "/usr/local/bin"])
    return {**os.environ, "PATH": path, "AGY_LOG": str(tmp / "agy.log")}


def cli(repo, env, *args, ok=True):
    r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=env)
    assert (r.returncode == 0) == ok, (args, r.stdout, r.stderr)
    return json.loads(r.stdout)


def snapshot(repo: Path) -> dict:
    out = {}
    for rel in ("CLAUDE.md", "AGENTS.md", ".mcp.json", ".claude/settings.json"):
        p = repo / rel
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
    hook = Path(git(repo, "rev-parse", "--git-path", "hooks/pre-commit").stdout.strip())
    hook = hook if hook.is_absolute() else repo / hook
    out["pre-commit"] = hashlib.sha256(hook.read_bytes()).hexdigest() if hook.exists() else None
    return out


def test_setup_init_green_and_idempotent(world, tmp_path):
    _, c = world
    lead = c["lead"]
    env = _env(tmp_path, _bin(tmp_path, claude=FAKE_CLAUDE, agy=FAKE_AGY))
    (lead / "CLAUDE.md").write_text("# mine\nkeep me\n")
    r1 = cli(lead, env, "setup", "--yes")
    assert r1["ok"] and not [c_ for c_ in r1["checks"] if c_["status"] == "fail"]
    names = {a["name"]: a["status"] for a in r1["actions"]}
    assert names["ledger"] == "done" and names["connect claude-code"] == "done" and names["connect antigravity"] == "done"
    txt = (lead / "CLAUDE.md").read_text()
    assert "keep me" in txt and txt.count("agent-ledger:begin") == 1
    assert (lead / "AGENTS.md").exists() and (lead / ".mcp.json").exists()
    assert "claude-pretool" in (lead / ".claude/settings.json").read_text()

    before = snapshot(lead)
    r2 = cli(lead, env, "setup", "--yes")
    assert r2["ok"]
    assert snapshot(lead) == before
    assert (lead / "CLAUDE.md").read_text().count("agent-ledger:begin") == 1
    s2 = {a["name"]: a["status"] for a in r2["actions"]}
    assert s2["ledger"] == "skipped" and s2["connect claude-code"] == "skipped" and s2["protocol"] == "skipped"


def test_setup_join_with_code_and_single_tool(world, tmp_path):
    _, c = world
    env = _env(tmp_path, _bin(tmp_path, agy=FAKE_AGY))  # only agy installed
    cli(c["lead"], env, "setup", "--yes")
    code = cli(c["lead"], env, "invite")["code"]
    r = cli(c["bob"], env, "setup", code, "--yes")
    assert r["ok"]
    names = [a["name"] for a in r["actions"]]
    assert "connect antigravity" in names and "connect claude-code" not in names
    assert cli(c["bob"], env, "setup", code, "--yes")["ok"]  # rerun: already member, not an error


def test_setup_no_tools_and_needs_invite(world, tmp_path):
    _, c = world
    env = _env(tmp_path, _bin(tmp_path), with_tools=False)
    cli(c["lead"], env, "setup", "--yes")
    r = cli(c["eve"], env, "setup", "--yes", ok=False)  # ledger exists, eve not a member, no code
    assert not r["ok"] and r["actions"][0]["code"] == "need_invite"
    r = cli(c["lead"], env, "setup", "--yes")
    assert any(a["name"] == "connect" and a["status"] == "skipped" for a in r["actions"])


def test_json_requires_yes(world, tmp_path):
    _, c = world
    env = _env(tmp_path, _bin(tmp_path))
    out = cli(c["lead"], env, "setup", ok=False)
    assert out["error"]["code"] == "bad_args"
