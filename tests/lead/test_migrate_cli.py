"""`agent-ledger migrate` and the version guard through the real CLI over real git."""
import json

from typer.testing import CliRunner

from agent_ledger.backend import GitBackend
from agent_ledger.cli import app
from conftest import git

R = CliRunner()


def run(repo, *args, ok=True):
    r = R.invoke(app, [*args, "-C", str(repo), "--json"])
    out = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"raw": r.stdout}
    assert (r.exit_code == 0) == ok, (args, r.stdout)
    return out


def test_migrate_check_and_too_new_guard(world):
    _, c = world
    run(c["lead"], "init")
    m = run(c["lead"], "migrate", "--check")["migration"]
    assert m["state"] == "current" and m["changed"] is False
    assert run(c["lead"], "migrate")["migration"]["changed"] is False       # nothing to do, no error

    # another (future) agent-ledger bumps the format
    be = GitBackend(c["lead"])
    be.transact("future", lambda tx: tx.put("ledger", "ledger", {**tx.get("ledger", "ledger"), "version": 99}))

    for cmd in ("status", "sync", "migrate"):
        out = run(c["lead"], cmd, ok=False)
        assert out["error"]["code"] == "ledger_too_new" and "Upgrade agent-ledger" in out["error"]["message"]
    doc = run(c["lead"], "doctor", ok=False)
    bad = [x for x in doc["checks"] if x["status"] == "fail" and x["name"] == "ledger.json"]
    assert bad and "newer than this tool" in bad[0]["detail"]
    assert git(c["lead"], "status", "--porcelain").stdout == ""             # user's tree untouched
