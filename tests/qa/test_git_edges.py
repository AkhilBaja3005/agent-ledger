"""QA tests for git edge cases against the CLI (Task A4)."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_ledger.cli import app

R = CliRunner()


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _init_bare(path: Path) -> Path:
    _git(path.parent, "init", "-q", "--bare", "-b", "main", str(path))
    return path


def _clone_user(bare: Path, dst: Path, email: str, name: str) -> Path:
    _git(dst.parent, "clone", "-q", str(bare), str(dst))
    _git(dst, "config", "user.email", email)
    _git(dst, "config", "user.name", name)
    return dst


def _seed_bare_with_commit(tmp_path: Path, bare: Path) -> None:
    seed = tmp_path / "_seed"
    _git(tmp_path, "clone", "-q", str(bare), str(seed))
    _git(seed, "config", "user.email", "seed@x.test")
    _git(seed, "config", "user.name", "seed")
    (seed / "README.md").write_text("hi\n", encoding="utf-8")
    _git(seed, "add", "README.md")
    _git(seed, "commit", "-q", "-m", "init")
    _git(seed, "push", "-q", "origin", "HEAD:main")


def _invoke(repo: Path, *args: str, use_json: bool = True):
    cmd = [*args, "-C", str(repo)]
    if use_json:
        cmd.append("--json")
    return R.invoke(app, cmd)


def _has_unhandled_exception(res) -> bool:
    return res.exception is not None and not isinstance(res.exception, SystemExit)


def test_no_origin_remote_returns_clear_error(tmp_path: Path) -> None:
    repo = tmp_path / "no_origin"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "alice@x.test")
    _git(repo, "config", "user.name", "alice")

    res = _invoke(repo, "init")
    assert res.exit_code != 0
    assert not _has_unhandled_exception(res), f"Unhandled exception: {res.exception!r}"
    assert "origin" in res.output.lower() or "remote" in res.output.lower()

    doc = _invoke(repo, "doctor")
    assert not _has_unhandled_exception(doc), f"Unhandled exception in doctor: {doc.exception!r}"


def test_two_remotes_uses_origin_cleanly(tmp_path: Path) -> None:
    bare = _init_bare(tmp_path / "bare.git")
    _seed_bare_with_commit(tmp_path, bare)
    other = _init_bare(tmp_path / "other.git")

    alice = _clone_user(bare, tmp_path / "alice", "alice@x.test", "alice")
    _git(alice, "remote", "add", "upstream", str(other))

    res = _invoke(alice, "init")
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["ok"] is True

    # A repo with only 'upstream' and no 'origin' should fail clearly
    only_up = tmp_path / "only_up"
    _git(tmp_path, "clone", "-q", str(bare), str(only_up))
    _git(only_up, "config", "user.email", "bob@x.test")
    _git(only_up, "config", "user.name", "bob")
    _git(only_up, "remote", "rename", "origin", "upstream")
    res2 = _invoke(only_up, "status")
    assert res2.exit_code != 0
    assert not _has_unhandled_exception(res2), f"Unhandled exception: {res2.exception!r}"


@pytest.mark.xfail(
    strict=True,
    reason="GitBackend.create_branch() raises unhandled CalledProcessError on "
    "`git branch --set-upstream-to` in a shallow clone (see docs/handoff/REQUESTS.md)",
)
def test_shallow_clone_init_and_operations(tmp_path: Path) -> None:
    bare = _init_bare(tmp_path / "bare.git")
    _seed_bare_with_commit(tmp_path, bare)

    # Second commit so --depth 1 is genuinely shallow
    seed2 = tmp_path / "_seed2"
    _git(tmp_path, "clone", "-q", str(bare), str(seed2))
    _git(seed2, "config", "user.email", "seed@x.test")
    _git(seed2, "config", "user.name", "seed")
    (seed2 / "f2.txt").write_text("2\n", encoding="utf-8")
    _git(seed2, "add", "f2.txt")
    _git(seed2, "commit", "-q", "-m", "second")
    _git(seed2, "push", "-q", "origin", "HEAD:main")

    # file:// URL is required for git clone --depth 1 on local paths
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", f"file://{bare}", str(shallow))
    _git(shallow, "config", "user.email", "alice@x.test")
    _git(shallow, "config", "user.name", "alice")

    res = _invoke(shallow, "init")
    assert res.exit_code == 0, res.output
    t = _invoke(shallow, "task", "create", "--id", "T-1", "--title", "shallow task")
    assert t.exit_code == 0, t.output
    st = _invoke(shallow, "status")
    assert st.exit_code == 0, st.output


def test_two_worktrees_of_one_repo_using_ledger(tmp_path: Path) -> None:
    bare = _init_bare(tmp_path / "bare.git")
    _seed_bare_with_commit(tmp_path, bare)

    wt1 = _clone_user(bare, tmp_path / "wt1", "alice@x.test", "alice")
    assert _invoke(wt1, "init").exit_code == 0

    wt2 = tmp_path / "wt2"
    _git(wt1, "worktree", "add", "-q", "-b", "feature", str(wt2))

    # Both worktrees resolve the same git-common-dir/agent-ledger-wt
    t = _invoke(wt2, "task", "create", "--id", "T-WT", "--title", "from second worktree")
    assert t.exit_code == 0, t.output
    cl = _invoke(wt1, "task", "claim", "T-WT")
    assert cl.exit_code == 0, cl.output
    assert json.loads(cl.stdout)["task"]["id"] == "T-WT"


def test_case_insensitive_handle_clash(tmp_path: Path) -> None:
    bare = _init_bare(tmp_path / "bare.git")
    _seed_bare_with_commit(tmp_path, bare)

    alice_upper = _clone_user(bare, tmp_path / "alice_upper", "Alice@x.com", "Alice")
    r1 = _invoke(alice_upper, "init")
    assert r1.exit_code == 0, r1.output
    h1 = json.loads(r1.stdout)["handle"]

    inv = json.loads(_invoke(alice_upper, "invite").stdout)
    alice_lower = _clone_user(bare, tmp_path / "alice_lower", "alice@x.com", "alice")
    r2 = _invoke(alice_lower, "join", inv["code"])
    assert not _has_unhandled_exception(r2), f"Unhandled exception on handle clash: {r2.exception!r}"
    # Both Alice@x.com and alice@x.com derive handle "alice" -> rejected as already_member
    assert r2.exit_code != 0
    err = json.loads(r2.stdout)["error"]
    assert err["code"] == "already_member"
    assert h1 == "alice"


def test_unicode_and_spaces_in_paths(tmp_path: Path) -> None:
    bare = _init_bare(tmp_path / "bare café.git")
    _seed_bare_with_commit(tmp_path, bare)

    repo = _clone_user(bare, tmp_path / "repo café", "alice@x.test", "alice")
    r_init = _invoke(repo, "init")
    assert r_init.exit_code == 0, r_init.output

    r_task = _invoke(repo, "task", "create", "--id", "T-UNI", "--title", "unicode path task")
    assert r_task.exit_code == 0, r_task.output

    r_claim = _invoke(repo, "task", "claim", "T-UNI")
    assert r_claim.exit_code == 0, r_claim.output

    r_intent = _invoke(repo, "intent", "post", "--task", "T-UNI", "--touch-paths", "docs/résumé final.md")
    assert r_intent.exit_code == 0, r_intent.output

    r_st = _invoke(repo, "status")
    assert r_st.exit_code == 0, r_st.output


def test_remote_without_push_access_returns_clear_error(tmp_path: Path) -> None:
    bare = _init_bare(tmp_path / "bare.git")
    _seed_bare_with_commit(tmp_path, bare)

    alice = _clone_user(bare, tmp_path / "alice", "alice@x.test", "alice")
    assert _invoke(alice, "init").exit_code == 0
    inv = json.loads(_invoke(alice, "invite").stdout)

    bob = _clone_user(bare, tmp_path / "bob", "bob@x.test", "bob")

    # Install a pre-receive hook on bare remote that denies all pushes
    hook = bare / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'permission denied: read-only remote' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    # Note: bob join will retry until deadline if push is rejected; use short deadline via env or expect failure
    # Wait: let's check if LedgerBusyError is raised after deadline_s=90s!
    # To avoid a 90s wait in unit tests, we can test with a CloneBackend/GitBackend short deadline or monkeypatch.
    from agent_ledger import GitBackend
    orig_init = GitBackend.__init__

    def fast_init(self, repo, branch="agent-ledger", remote="origin", **kw):
        kw.setdefault("deadline_s", 0.15)
        kw.setdefault("base_delay", 0.01)
        kw.setdefault("max_delay", 0.02)
        orig_init(self, repo, branch=branch, remote=remote, **kw)

    mp = pytest.MonkeyPatch()
    mp.setattr(GitBackend, "__init__", fast_init)
    try:
        res = _invoke(bob, "join", inv["code"])
        assert res.exit_code != 0
        assert not _has_unhandled_exception(res), f"Unhandled exception: {res.exception!r}"
        assert "busy" in res.output.lower() or "rejected" in res.output.lower() or "denied" in res.output.lower()
    finally:
        mp.undo()
