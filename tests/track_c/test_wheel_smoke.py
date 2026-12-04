"""C5: build the wheel, install it in a clean venv, run the quickstart. Skips without uv or network."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.slow


def sh(*a, cwd=None, env=None, ok=True):
    r = subprocess.run(a, cwd=cwd, env=env, capture_output=True, text=True, timeout=300)
    assert (r.returncode == 0) == ok, (a, r.stdout[-800:], r.stderr[-800:])
    return r


def test_wheel_install_and_quickstart(tmp_path):
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("uv not installed")
    dist = tmp_path / "dist"
    sh(uv, "build", "--wheel", "--out-dir", str(dist), cwd=ROOT)
    wheel = next(dist.glob("agent_ledger_git-*.whl"))
    venv = tmp_path / "venv"
    sh(uv, "venv", "-q", str(venv))
    inst = subprocess.run([uv, "pip", "install", "-q", "--python", str(venv / "bin" / "python"), f"{wheel}[mcp]"],
                          capture_output=True, text=True, timeout=300)
    if inst.returncode != 0 and any(w in inst.stderr.lower() for w in ("resolve", "network", "connect", "dns")):
        pytest.skip(f"no network for dependencies: {inst.stderr[-200:]}")
    assert inst.returncode == 0, inst.stderr
    # only the clean venv + system tools on PATH: the repo's own venv must not leak in
    env = {**os.environ, "PATH": f"{venv / 'bin'}:/usr/bin:/bin", "PYTHONPATH": ""}
    env.pop("VIRTUAL_ENV", None)
    exe = shutil.which("agent-ledger", path=env["PATH"])
    assert exe and exe.startswith(str(venv))
    assert "Git-backed" in sh("agent-ledger", "--help", env=env).stdout
    # the MCP extra imports and the server module loads
    sh(str(venv / "bin" / "python"), "-I", "-c", "import mcp, agent_ledger.mcp_server", env=env)
    # quickstart against a local bare remote
    bare, w = tmp_path / "r.git", tmp_path / "w"
    sh("git", "init", "-q", "--bare", "-b", "main", str(bare))
    sh("git", "clone", "-q", str(bare), str(w))
    for k, v in (("user.email", "q@example.com"), ("user.name", "q")):
        sh("git", "config", k, v, cwd=w)
    (w / "README").write_text("x\n")
    sh("git", "add", ".", cwd=w)
    sh("git", "commit", "-qm", "i", cwd=w)
    sh("git", "push", "-q", "origin", "HEAD:main", cwd=w)
    out = json.loads(sh("agent-ledger", "setup", "--yes", "--json", cwd=w, env=env).stdout)
    assert out["ok"]
    sh("agent-ledger", "task", "create", "--id", "T1", "--title", "smoke", "--json", cwd=w, env=env)
    st = json.loads(sh("agent-ledger", "status", "--json", cwd=w, env=env).stdout)["status"]
    assert st["tasks"]["total"] == 1
    assert all(c["status"] != "fail" for c in json.loads(sh("agent-ledger", "doctor", "--json", cwd=w, env=env).stdout)["checks"])
