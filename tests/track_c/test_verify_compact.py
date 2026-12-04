"""C7: verify / compact / key wrappers; ssh_pubkey recorded at init and join; doctor signing warning."""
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


def keygen(tmp, name):
    (tmp / "keys").mkdir(exist_ok=True)
    k = tmp / "keys" / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(k)], check=True)
    return k


@pytest.fixture
def signed_team(world, tmp_path):
    _, c = world
    lead, bob = c["lead"], c["bob"]
    for repo, n in ((lead, "lead"), (bob, "bob")):
        k = keygen(tmp_path, n)
        git(repo, "config", "user.signingkey", str(k) + ".pub")  # public key path
        git(repo, "config", "gpg.format", "ssh")
        git(repo, "config", "user.signingkey", str(k))  # private path: signing uses it; we must find the .pub
        git(repo, "config", "agent-ledger.sign", "true")
    return lead, bob, tmp_path


def test_pubkey_recorded_at_init_and_join_and_verify_ok(signed_team):
    lead, bob, tmp = signed_team
    cli(lead, "init")
    cli(bob, "join", cli(lead, "invite")["code"])
    cli(lead, "sync")  # fetch bob's join into lead's ledger worktree
    wt = lead / ".git" / "agent-ledger-wt" / "members"
    keys = {p.stem: json.loads(p.read_text()).get("ssh_pubkey") for p in wt.glob("*.json")}
    assert keys["lead"].startswith("ssh-ed25519 ") and keys["bob"].startswith("ssh-ed25519 ")
    assert "PRIVATE" not in json.dumps(keys)
    v = cli(lead, "verify")["verify"]
    assert v["ok"] and v["checked"] >= 2 and v["bad"] == []


def test_verify_reports_unsigned_commit_and_exit_code(world):
    _, c = world
    cli(c["lead"], "init")  # no signing configured: commits unsigned
    r = cli(c["lead"], "verify", ok=False)
    assert r["ok"] is False and r["verify"]["bad"]
    out = subprocess.run(["agent-ledger", "verify", "-C", str(c["lead"])], capture_output=True, text=True, env=ENV)
    assert out.returncode == 1 and "FAILED" in out.stdout


def test_doctor_warns_when_signing_on_and_key_missing(world, tmp_path):
    _, c = world
    lead = c["lead"]
    cli(lead, "init")  # no key at init
    git(lead, "config", "agent-ledger.sign", "true")
    d = cli(lead, "doctor")
    w = [x for x in d["checks"] if x["name"] == "signing keys"]
    assert w and w[0]["status"] == "warn" and "lead" in w[0]["detail"]
    k = keygen(tmp_path, "lead")
    git(lead, "config", "user.signingkey", str(k) + ".pub")
    assert cli(lead, "key", "set")["ssh_pubkey_set"]
    d = cli(lead, "doctor")
    assert [x for x in d["checks"] if x["name"] == "signing keys"][0]["status"] == "ok"


def test_key_set_without_key_fails_cleanly(world):
    _, c = world
    cli(c["lead"], "init")
    assert cli(c["lead"], "key", "set", ok=False)["error"]["code"] == "no_key"


def test_compact_cli_idempotent(world):
    _, c = world
    cli(c["lead"], "init")
    cli(c["lead"], "task", "create", "--id", "T1", "--title", "x")
    a = cli(c["lead"], "compact", "--older-than-days", "0")["compact"]
    b = cli(c["lead"], "compact", "--older-than-days", "0")["compact"]
    assert a["events"] >= 1
    assert b["events"] <= 1 and b["threads"] == 0  # a 0-day cutoff may also take the previous compact's own event
    assert cli(c["lead"], "task", "list")["tasks"]  # still readable


def test_mcp_exposes_verify_and_compact():
    pytest.importorskip("mcp")
    from agent_ledger import mcp_server
    import asyncio
    tools = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert {"ledger_verify", "ledger_compact"} <= tools
