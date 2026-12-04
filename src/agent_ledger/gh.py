"""GitHub collaborator grant via `gh api` (no `gh repo` collaborator subcommand exists; verified with gh --help)."""
from __future__ import annotations

import re
import shlex
import subprocess

from .errors import LedgerError

_USER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_REMOTE = [
    re.compile(r"^https?://(?:[^@/]+@)?github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$"),
    re.compile(r"^git@github\.com:([^/]+)/([^/]+?)(?:\.git)?$"),
    re.compile(r"^ssh://git@github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$"),
]


def parse_github_remote(url: str) -> tuple[str, str] | None:
    for rx in _REMOTE:
        m = rx.match(url.strip())
        if m:
            return m.group(1), m.group(2)
    return None


def grant_command(remote_url: str, gh_user: str, permission: str = "push") -> list[str]:
    parsed = parse_github_remote(remote_url)
    if not parsed:
        raise LedgerError("--grant-access needs a github.com origin remote.", "grant_unsupported")
    if not _USER.fullmatch(gh_user):
        raise LedgerError(f"'{gh_user}' is not a valid GitHub username.", "bad_github_user")
    owner, repo = parsed
    return ["gh", "api", "-X", "PUT", f"repos/{owner}/{repo}/collaborators/{gh_user}",
            "-f", f"permission={permission}"]


def render(cmd: list[str]) -> str:
    return " ".join(shlex.quote(c) for c in cmd)


def run_grant(cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise LedgerError(f"gh failed: {r.stderr.strip() or r.stdout.strip()}", "grant_failed")
    return r.stdout.strip()
