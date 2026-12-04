"""C2: secrets guard. Unit patterns, false positives, CLI and MCP refusal with override."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_ledger import secrets_scan as ss
from agent_ledger.errors import LedgerError

VENV = str(Path(sys.executable).parent)
ENV = {**os.environ, "PATH": os.pathsep.join([VENV, "/usr/bin", "/bin"])}
# Fake values built at runtime so no real-looking secret sits in the repo.
GHP = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
PAT = "github_pat_" + "11ABCDEFG0abcdefghij_klmnopqrstuvwxyz0123456789"
AKIA = "AKIA" + "IOSFODNN7EXAMPLE"
SK = "sk-" + "proj-abcdefghijklmnopqrstuvwxyz123456"
PEM = "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIE..."
B64 = "dGhpc2lzYXZlcnlsb25nc2VjcmV0dmFsdWUxMjM0NTY3ODkw"


@pytest.mark.parametrize("text,rule", [
    (f"use {GHP} for ci", "GitHub token"),
    (f"token {PAT}", "fine-grained"),
    (f"aws {AKIA}", "AWS"),
    (f"openai {SK}", "sk-"),
    (PEM, "private key"),
    ("set password=hunter2xyz in env", "password"),
    ('DB_PASSWORD: "s3cretPass99"', "password"),
    (f"api key: {B64}", "long token"),
    (f"SECRET={'ab12' * 10}", "long token"),
    (f"auth_token = {'f' * 40}", "long token"),
])
def test_patterns_hit(text, rule):
    hits = ss.scan(text)
    assert hits and any(rule in h for h in hits), hits


@pytest.mark.parametrize("text", [
    "Refactor the auth module and split the token parser into two files.",
    "We should rotate the key policy; password reset flow is out of scope.",
    "password: required field, see docs",
    "fixed in commit 9fceb02d0ae598e95dc970b74767f19372d61af7 and a1b2c3d",
    "merge 9fceb02d0ae598e95dc970b74767f19372d61af7 into main",
    "task id 123e4567-e89b-12d3-a456-426614174000 owns the key",
    "token 123e4567-e89b-12d3-a456-426614174000",
    "src/auth/token_store.py and keys/README.md",
    "skip the sk-learn step, use ask-me flow",
    "",
])
def test_no_false_positive(text):
    assert ss.scan(text) == []


def test_nested_and_guard():
    assert ss.scan({"T1": {"note": GHP}}, ["x"])
    ss.guard(False, "plain words")
    with pytest.raises(LedgerError) as e:
        ss.guard(False, GHP, what="handoff")
    assert e.value.code == "secret_detected" and GHP not in str(e.value)
    ss.guard(True, GHP)


def cli(repo, *args, ok=True):
    r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=ENV)
    assert (r.returncode == 0) == ok, (args, r.stdout, r.stderr)
    return json.loads(r.stdout)


def test_cli_handoff_and_intent(world):
    _, c = world
    lead = c["lead"]
    cli(lead, "init", "--handle", "lead")
    cli(lead, "task", "create", "--id", "t1", "--title", "x")
    cli(lead, "task", "claim", "t1")
    bad = cli(lead, "intent", "post", "--task", "t1", "--touch-paths", f"src/{GHP}/**", ok=False)
    assert bad["error"]["code"] == "secret_detected" and GHP not in json.dumps(bad)
    r = cli(lead, "handoff", "t1", "--summary", f"deploy with {GHP}", ok=False)
    assert r["error"]["code"] == "secret_detected"
    r = cli(lead, "handoff", "t1", "--summary", f"deploy with {GHP}", "--allow-secret")
    assert r["ok"]


def test_cli_propose_respond_resolve_refuse(world):
    _, c = world
    lead = c["lead"]
    cli(lead, "init", "--handle", "lead")
    for sub, extra in (
        (("propose", "th1", "--rationale", f"k {AKIA}"), None),
        (("respond", "th1", "accept", "--rev", "r", "--rationale", f"k {AKIA}"), None),
        (("resolve", "th1", "--outcome", "o", "--rationale", f"k {AKIA}"), None),
        (("escalate", "th1", "--reason", f"k {AKIA}"), None),
    ):
        r = cli(lead, *sub, ok=False)
        assert r["error"]["code"] == "secret_detected", sub


def test_mcp_allow_secret(world, monkeypatch):
    _, c = world
    lead = c["lead"]
    cli(lead, "init", "--handle", "lead")
    cli(lead, "task", "create", "--id", "t1", "--title", "x")
    cli(lead, "task", "claim", "t1")
    monkeypatch.setenv("AGENT_LEDGER_REPO", str(lead))
    from agent_ledger import mcp_server as m
    r = m.submit_handoff("t1", f"pw password=hunter2xyz")
    assert not r["ok"] and r["error"]["code"] == "secret_detected"
    r = m.post_intent("t1", [f"src/{SK}"])
    assert r["error"]["code"] == "secret_detected"
    r = m.propose("th1", {}, f"x {PAT}")
    assert r["error"]["code"] == "secret_detected"
    r = m.respond("th1", "accept", "r", f"x {PAT}")
    assert r["error"]["code"] == "secret_detected"
    r = m.record_resolution("th1", "o", f"x {PAT}")
    assert r["error"]["code"] == "secret_detected"
    r = m.submit_handoff("t1", "pw password=hunter2xyz", allow_secret=True)
    assert r["ok"]
