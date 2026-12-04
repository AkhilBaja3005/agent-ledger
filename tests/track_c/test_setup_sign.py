"""C5: `setup --sign`: plan, find/create SSH key (never overwrite, never read private key), register pubkey. Temp HOME."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import git
from agent_ledger import setup as setupmod

pytestmark = pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="needs ssh-keygen")
VENV = str(Path(sys.executable).parent)


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    return {**os.environ, "HOME": str(home), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
            "PATH": os.pathsep.join([VENV, "/usr/bin", "/bin"])}, home


def cli(repo, env, *args, ok=True):
    r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=env)
    assert (r.returncode == 0) == ok, (args, r.stdout, r.stderr)
    return json.loads(r.stdout), r


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def checks(repo, env):
    r = subprocess.run(["agent-ledger", "doctor", "-C", str(repo), "--json"], capture_output=True, text=True, env=env)
    return {c["name"]: c for c in json.loads(r.stdout)["checks"]}


def keygen(path: Path):
    path.parent.mkdir(exist_ok=True, mode=0o700)
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)], check=True)


def test_creates_key_signs_and_verifies(world, env):
    e, home = env
    _, c = world
    lead = c["lead"]
    out, r = cli(lead, e, "setup", "--sign", "--yes")
    names = {a["name"]: a for a in out["actions"]}
    assert names["signing key"]["status"] == "done" and names["ledger"]["status"] == "done"
    priv = home / ".ssh" / "agent-ledger_ed25519"
    assert priv.is_file() and (priv.with_name(priv.name + ".pub")).is_file()
    assert oct(priv.stat().st_mode & 0o777) == "0o600"
    assert git(lead, "config", "agent-ledger.sign").stdout.strip() == "true"
    assert git(lead, "config", "user.signingkey").stdout.strip() == str(priv)
    # private key never echoed
    body = priv.read_text().splitlines()[1]
    assert "PRIVATE KEY" not in r.stdout + r.stderr and body not in r.stdout + r.stderr
    # member record has the public key; history verifies
    st, _ = cli(lead, e, "verify")
    assert st["verify"]["ok"], st
    ck = checks(lead, e)
    assert ck["signing"]["status"] == "ok" and "registered" in ck["signing"]["detail"]
    assert ck["signature history"]["status"] == "ok"


def test_uses_existing_key_untouched(world, env):
    e, home = env
    lead = world[1]["lead"]
    keygen(home / ".ssh" / "id_ed25519")
    before = (sha(home / ".ssh" / "id_ed25519"), sha(home / ".ssh" / "id_ed25519.pub"))
    out, _ = cli(lead, e, "setup", "--sign", "--yes")
    assert out["ok"]
    assert not (home / ".ssh" / "agent-ledger_ed25519").exists()
    assert before == (sha(home / ".ssh" / "id_ed25519"), sha(home / ".ssh" / "id_ed25519.pub"))
    assert git(lead, "config", "user.signingkey").stdout.strip() == str(home / ".ssh" / "id_ed25519")
    assert cli(lead, e, "verify")[0]["verify"]["ok"]


def test_never_overwrites_existing_target(world, env):
    e, home = env
    lead = world[1]["lead"]
    target = home / ".ssh" / "agent-ledger_ed25519"
    target.parent.mkdir(mode=0o700)
    target.write_text("precious\n")  # private-only leftover: no .pub, so plan is "create"
    out, _ = cli(lead, e, "setup", "--sign", "--yes", ok=False)
    assert not out["ok"] and out["actions"][0]["code"] == "key_exists"
    assert target.read_text() == "precious\n"
    unset = subprocess.run(["git", "config", "agent-ledger.sign"], cwd=lead, capture_output=True, text=True)
    assert unset.returncode == 1  # failed before enabling signing


def test_declined_changes_nothing(world, env, monkeypatch):
    e, home = env
    lead = world[1]["lead"]
    for k, v in e.items():
        monkeypatch.setenv(k, v)
    asked = []
    shown = []
    r = setupmod.run_setup(lead, None, sign=True, say=shown.append, ask=lambda m: (asked.append(m), False)[1])
    assert any("signing key" in m for m in asked)
    assert not (home / ".ssh").exists()
    assert subprocess.run(["git", "config", "agent-ledger.sign"], cwd=lead, capture_output=True, text=True).stdout == ""
    assert any("Signing plan" in m and "create a new ed25519 key" in m for m in shown)
    assert r["ok"] is False


def test_existing_unsigned_member_gets_key_registered(world, env):
    e, home = env
    lead = world[1]["lead"]
    cli(lead, e, "setup", "--yes")  # unsigned setup first
    out, _ = cli(lead, e, "setup", "--sign", "--yes")
    names = {a["name"]: a for a in out["actions"]}
    assert names["register signing key"]["status"] == "done"
    ck = checks(lead, e)
    assert ck["signing"]["status"] == "ok"
    # idempotent
    out2, _ = cli(lead, e, "setup", "--sign", "--yes")
    assert {a["name"]: a for a in out2["actions"]}["register signing key"]["status"] == "skipped"


def test_doctor_reports_signing_off(world, env):
    e, _ = env
    lead = world[1]["lead"]
    cli(lead, e, "setup", "--yes")
    ck = checks(lead, e)
    assert ck["signing"]["status"] == "ok" and "off" in ck["signing"]["detail"] and "--sign" in ck["signing"]["fix"]
