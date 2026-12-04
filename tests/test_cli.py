"""End-to-end CLI over real git: bare remote + 3 clones. Never touches a non-test remote."""
import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_ledger import gh as ghmod
from agent_ledger.cli import app

R = CliRunner()


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True)


@pytest.fixture
def world(tmp_path):
    bare = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(bare), str(seed))
    for k, v in (("user.email", "lead@x.io"), ("user.name", "lead")):
        git(seed, "config", k, v)
    (seed / "README").write_text("hi\n")
    git(seed, "add", ".")
    git(seed, "commit", "-qm", "init")
    git(seed, "push", "-q", "origin", "HEAD:main")
    clones = {"lead": seed}
    for n in ("bob", "eve"):
        d = tmp_path / n
        git(tmp_path, "clone", "-q", str(bare), str(d))
        git(d, "config", "user.email", f"{n}@x.io")
        git(d, "config", "user.name", n)
        clones[n] = d
    return bare, clones


def run(repo, *args, ok=True):
    r = R.invoke(app, [*args, "-C", str(repo), "--json"])
    out = json.loads(r.stdout) if r.stdout.strip().startswith(("{", "[")) else {"raw": r.stdout}
    assert (r.exit_code == 0) == ok, (args, r.stdout, r.stderr if hasattr(r, "stderr") else "")
    return out


def test_full_flow(world):
    bare, c = world
    out = run(c["lead"], "init")
    assert out["ok"] and out["handle"] == "lead"
    assert run(c["lead"], "init", ok=False)["error"]["code"] == "already_initialized"
    # user's working branch untouched
    assert git(c["lead"], "status", "--porcelain").stdout == ""
    assert git(c["lead"], "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() in ("main", "HEAD")

    code = run(c["lead"], "invite")["code"]
    assert run(c["bob"], "join", code)["member"]["handle"] == "bob"
    # single use
    assert run(c["eve"], "join", code, ok=False)["error"]["code"] == "invalid_invite"
    # forged
    forged = run(c["eve"], "join", "AAAA", ok=False)["error"]["message"]
    assert forged == "Invalid or expired invite."
    # already member
    assert run(c["bob"], "join", code, ok=False)["error"]["code"] == "already_member"

    st = run(c["bob"], "status")["status"]
    assert {m["handle"] for m in st["members"]} == {"lead", "bob"}
    invs = run(c["lead"], "invites")["invites"]
    assert invs[0]["status"] == "accepted" and invs[0]["accepted_by"] == "bob"

    inv2 = run(c["lead"], "invite")
    rid = inv2["invite"]["id"]
    assert run(c["lead"], "invite", "revoke", rid)["invite"]["status"] == "revoked"
    assert run(c["eve"], "join", inv2["code"], ok=False)["error"]["message"].endswith("revoked.")

    docs = run(c["bob"], "doctor")["checks"]
    assert all(d["status"] != "fail" for d in docs), docs

    assert run(c["bob"], "leave", "--yes")["handle"] == "bob"
    assert run(c["bob"], "status", ok=False)["error"]["code"] == "not_member"
    # lead is the last lead
    assert run(c["lead"], "leave", "--yes", ok=False)["error"]["code"] == "permission_denied"
    # ledger branch on remote has one file per object
    files = git(bare, "ls-tree", "-r", "--name-only", "agent-ledger").stdout.split()
    assert "ledger.json" in files and "members/lead.json" in files and "members/bob.json" not in files


def test_human_output_and_doctor_failure(world):
    _, c = world
    r = R.invoke(app, ["doctor", "-C", str(c["eve"])])
    assert r.exit_code == 1 and "FAIL" in r.stdout and "agent-ledger init" in r.stdout
    r = R.invoke(app, ["init", "-C", str(c["lead"])])
    assert r.exit_code == 0 and "lead" in r.stdout
    r = R.invoke(app, ["status", "-C", str(c["lead"])])
    assert "Members: lead[lead]" in r.stdout


def test_join_wrong_origin(world, tmp_path):
    _, c = world
    run(c["lead"], "init")
    code = run(c["lead"], "invite")["code"]
    other = tmp_path / "other.git"
    git(tmp_path, "init", "-q", "--bare", str(other))
    git(c["eve"], "remote", "set-url", "origin", str(other))
    assert run(c["eve"], "join", code, ok=False)["error"]["message"] == "Invalid or expired invite."


def test_grant_access_command_and_confirm(world, monkeypatch):
    _, c = world
    run(c["lead"], "init")
    cmd = ghmod.grant_command("https://github.com/acme/app.git", "octo-cat")
    assert cmd == ["gh", "api", "-X", "PUT", "repos/acme/app/collaborators/octo-cat", "-f", "permission=push"]
    assert ghmod.grant_command("git@github.com:acme/app.git", "u")[4] == "repos/acme/app/collaborators/u"
    with pytest.raises(Exception):
        ghmod.grant_command("https://github.com/acme/app", "bad user; rm")
    with pytest.raises(Exception):
        ghmod.grant_command("/local/path.git", "u")
    # local remote is not github: command refused, no invite created
    r = run(c["lead"], "invite", "--grant-access", "--github-user", "octo", ok=False)
    assert r["error"]["code"] == "grant_unsupported"
    assert run(c["lead"], "invites")["invites"] == []


def test_grant_access_prompt(world, monkeypatch):
    _, c = world
    run(c["lead"], "init")
    calls = []
    real = ghmod.grant_command
    monkeypatch.setattr(ghmod, "run_grant", lambda cmd: calls.append(cmd) or "")
    monkeypatch.setattr(ghmod, "grant_command", lambda url, u: real("https://github.com/acme/app", u))
    r = R.invoke(app, ["invite", "--grant-access", "--github-user", "octo", "-C", str(c["lead"])], input="n\n")
    assert r.exit_code == 0 and "gh api -X PUT repos/acme/app/collaborators/octo -f permission=push" in r.stdout
    assert calls == []
    r = R.invoke(app, ["invite", "--grant-access", "--github-user", "octo", "-C", str(c["lead"])], input="y\n")
    assert len(calls) == 1 and "Access granted" in r.stdout
    # --json without --yes never runs
    out = run(c["lead"], "invite", "--grant-access", "--github-user", "octo")
    assert out["grant"]["ran"] is False and len(calls) == 1


def test_git_join_race_single_winner(world, tmp_path):
    import threading
    from agent_ledger import membership as ms
    from agent_ledger.backend import GitBackend
    from agent_ledger.errors import InvalidInvite
    bare, c = world
    run(c["lead"], "init")
    code = run(c["lead"], "invite")["code"]
    names = ["bob", "eve"]
    for n in ("c3", "c4", "c5"):
        d = tmp_path / n
        git(tmp_path, "clone", "-q", str(bare), str(d))
        git(d, "config", "user.email", f"{n}@x.io")
        git(d, "config", "user.name", n)
        c[n] = d
        names.append(n)
    res = []

    def go(n):
        be = GitBackend(c[n])
        be.attach()
        try:
            res.append(ms.join_ledger(be, code, email=f"{n}@x.io")["handle"])
        except InvalidInvite:
            res.append(None)
    ts = [threading.Thread(target=go, args=(n,)) for n in names]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len([r for r in res if r]) == 1, res
    files = git(bare, "ls-tree", "-r", "--name-only", "agent-ledger").stdout.split()
    assert len([f for f in files if f.startswith("members/")]) == 2
