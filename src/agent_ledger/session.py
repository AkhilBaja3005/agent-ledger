"""Repo/identity resolution shared by CLI, MCP and hooks."""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import membership as ms
from .backend import GitBackend
from .errors import LedgerError, NotInitialized

DEFAULT_BRANCH = "agent-ledger"


def git(repo: Path, *a: str) -> str:
    r = subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def toplevel(repo: Path | None) -> Path:
    p = repo or Path.cwd()
    top = git(p, "rev-parse", "--show-toplevel")
    if not top:
        raise LedgerError(f"{p} is not inside a git repository.", "not_git")
    return Path(top)


def user_email(repo: Path) -> str:
    e = git(repo, "config", "user.email")
    if not e:
        raise LedgerError("git user.email is not set.", "no_identity")
    return e


def configured_branch(repo: Path) -> str:
    return git(repo, "config", "agent-ledger.branch") or DEFAULT_BRANCH


def remember_branch(repo: Path, branch: str) -> None:
    subprocess.run(["git", "config", "agent-ledger.branch", branch], cwd=repo, check=True)


def open_ledger(repo_opt: Path | None, allow_outdated: bool = False):
    """(backend, email, actor) for an initialised repo; attaches the worktree if needed."""
    repo = toplevel(repo_opt)
    be = GitBackend(repo, branch=configured_branch(repo))
    if not be.attached():
        if be.remote_url() and be.remote_has_branch():
            be.attach()
        else:
            raise NotInitialized("No ledger on this repo. Run `agent-ledger init` or `agent-ledger join <code>`.")
    email = user_email(repo)
    return be, email, ms.resolve_actor(be, email, allow_outdated)


def signing_pubkey(repo: Path) -> str | None:
    """Public SSH key from `git config user.signingkey`: a literal key, `key::<key>`, a .pub path, or a private
    key path whose .pub sits next to it. Only ever reads public keys. None if nothing usable."""
    v = git(repo, "config", "user.signingkey")
    if not v:
        return None
    if v.startswith("key::"):
        v = v[5:]
    if v.startswith("ssh-") or v.startswith("ecdsa-") or v.startswith("sk-"):
        return " ".join(v.split()[:2]) if len(v.split()) >= 2 else None
    path = Path(v).expanduser()
    for cand in (path, path.with_name(path.name + ".pub")):
        try:
            if cand.suffix == ".pub" and cand.is_file():
                parts = cand.read_text().split()
                if len(parts) >= 2 and parts[0].startswith(("ssh-", "ecdsa-", "sk-")):
                    return " ".join(parts[:2])
        except OSError:
            pass
    return None
