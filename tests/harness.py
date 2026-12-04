"""Simulation harness for agent-ledger QA.

Creates a local bare git remote and N member clones in temporary directories,
parameterised over N=2, 6, 10, with alice (lead), bob, chen, dana, eli, fatima,
plus a seventh member (gus) for mid-project join scenarios.

Never pushes outside the temporary bare remote.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROSTER: tuple[str, ...] = (
    "alice",
    "bob",
    "chen",
    "dana",
    "eli",
    "fatima",
    "gus",
    "hana",
    "ivan",
    "jo",
)
LEAD_HANDLE = "alice"
SEVENTH_HANDLE = "gus"

SENSITIVE_KEYS = frozenset({
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "client_secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "private_key",
    "ssh_key",
    "auth",
    "authorization",
    "credential",
    "credentials",
    "pat",
})

CREDENTIAL_VALUE_PATTERNS = (
    re.compile(r"ghp_[A-Za-z0-9]{10,}"),
    re.compile(r"gho_[A-Za-z0-9]{10,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{10,}"),
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{10,}"),
    re.compile(r"https?://[^/\s:@]+:[^/\s@]+@"),
)


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    # Prevent accidental global git config or credential prompts in tests
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
        env=env,
    )


def decode_invite_code(code: str) -> dict[str, Any]:
    """Decode a base64url-encoded invite payload per DESIGN.md section 9."""
    padded = code.strip()
    rem = len(padded) % 4
    if rem:
        padded += "=" * (4 - rem)
    raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Decoded invite payload must be a JSON object")
    return data


def scan_for_credentials(payload: Any, path: str = "") -> list[str]:
    """Return a list of findings if any key or value looks like a credential/secret."""
    findings: list[str] = []
    if isinstance(payload, dict):
        for k, v in payload.items():
            key_path = f"{path}.{k}" if path else str(k)
            if str(k).lower() in SENSITIVE_KEYS:
                findings.append(f"sensitive key at {key_path}")
            findings.extend(scan_for_credentials(v, key_path))
    elif isinstance(payload, list):
        for idx, item in enumerate(payload):
            findings.extend(scan_for_credentials(item, f"{path}[{idx}]"))
    elif isinstance(payload, str):
        for pat in CREDENTIAL_VALUE_PATTERNS:
            if pat.search(payload):
                findings.append(f"credential pattern {pat.pattern!r} matched at {path}")
    return findings


@dataclass
class MemberClone:
    handle: str
    email: str
    role: str
    repo_dir: Path
    ledger_branch: str = "agent-ledger"
    main_branch: str = "main"

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return _git(self.repo_dir, *args, check=check)

    def current_branch(self) -> str:
        return self.git("branch", "--show-current").stdout.strip()

    def status_porcelain(self) -> str:
        return self.git("status", "--porcelain").stdout.strip()

    def assert_main_untouched(self) -> None:
        assert self.current_branch() == self.main_branch, (
            f"{self.handle}: expected branch {self.main_branch!r}, got {self.current_branch()!r}"
        )
        assert self.status_porcelain() == "", (
            f"{self.handle}: working tree dirty: {self.status_porcelain()!r}"
        )

    def worktree_path(self) -> Path:
        return self.repo_dir / ".git" / "agent-ledger-wt"

    def run_cli(
        self,
        *args: str,
        check: bool = True,
        json_flag: bool = True,
    ) -> dict[str, Any] | list[Any] | subprocess.CompletedProcess[str]:
        """Run `agent-ledger` CLI inside this member's clone."""
        exe = shutil.which("agent-ledger")
        if exe is None:
            raise FileNotFoundError("agent-ledger CLI not found on PATH")
        cmd = [exe, *args]
        if json_flag and "--json" not in cmd:
            cmd.append("--json")
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        proc = subprocess.run(
            cmd,
            cwd=self.repo_dir,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        if check and proc.returncode != 0:
            raise RuntimeError(
                f"agent-ledger {' '.join(args)} failed ({proc.returncode}): "
                f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
            )
        if json_flag and proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout)
        return proc


@dataclass
class SimCluster:
    root: Path
    bare_remote: Path
    clones: dict[str, MemberClone] = field(default_factory=dict)
    ledger_branch: str = "agent-ledger"
    main_branch: str = "main"

    @classmethod
    def create(
        cls,
        root: Path,
        n: int = 6,
        ledger_branch: str = "agent-ledger",
        main_branch: str = "main",
    ) -> SimCluster:
        if n < 1 or n > len(ROSTER):
            raise ValueError(f"n must be between 1 and {len(ROSTER)}, got {n}")

        bare = root / "remote.git"
        _git(root, "init", "-q", "--bare", "-b", main_branch, str(bare))

        # Seed initial commit on main so all clones have a working tree
        seed = root / "_seed"
        _git(root, "clone", "-q", str(bare), str(seed))
        _git(seed, "config", "user.name", "seed")
        _git(seed, "config", "user.email", "seed@example.com")
        (seed / "README.md").write_text("# Simulated Project\n", encoding="utf-8")
        _git(seed, "add", "README.md")
        _git(seed, "commit", "-qm", "chore: initial commit")
        _git(seed, "push", "-q", "origin", main_branch)
        shutil.rmtree(seed)

        cluster = cls(
            root=root,
            bare_remote=bare,
            ledger_branch=ledger_branch,
            main_branch=main_branch,
        )
        for handle in ROSTER[:n]:
            role = "lead" if handle == LEAD_HANDLE else "member"
            cluster.add_clone(handle, role=role)
        return cluster

    def add_clone(self, handle: str, role: str = "member") -> MemberClone:
        if handle in self.clones:
            raise ValueError(f"Clone for {handle!r} already exists")
        clone_dir = self.root / handle
        _git(self.root, "clone", "-q", str(self.bare_remote), str(clone_dir))
        email = f"{handle}@example.com"
        _git(clone_dir, "config", "user.name", handle)
        _git(clone_dir, "config", "user.email", email)
        member = MemberClone(
            handle=handle,
            email=email,
            role=role,
            repo_dir=clone_dir,
            ledger_branch=self.ledger_branch,
            main_branch=self.main_branch,
        )
        self.clones[handle] = member
        return member

    @property
    def lead(self) -> MemberClone:
        return self.clones[LEAD_HANDLE]

    @property
    def members(self) -> list[MemberClone]:
        return list(self.clones.values())

    def remote_branches(self) -> list[str]:
        out = _git(self.bare_remote, "branch", "--list", "--format=%(refname:short)").stdout
        return [line.strip() for line in out.splitlines() if line.strip()]

    def assert_orphan_ledger_branch(self) -> None:
        branches = self.remote_branches()
        assert self.ledger_branch in branches, (
            f"Expected {self.ledger_branch!r} in remote branches {branches}"
        )
        res = _git(
            self.bare_remote,
            "merge-base",
            self.main_branch,
            self.ledger_branch,
            check=False,
        )
        assert res.returncode != 0, (
            f"Ledger branch {self.ledger_branch!r} must be an orphan with no common ancestor with {self.main_branch!r}"
        )

    def assert_all_main_untouched(self) -> None:
        for m in self.clones.values():
            m.assert_main_untouched()


def onboard(cluster: "SimCluster", handles: list[str] | None = None) -> None:
    """lead runs init; every other (or the given) member joins through a real invite."""
    lead = cluster.lead
    lead.run_cli("init", "--handle", lead.handle)
    for h in handles or [m.handle for m in cluster.members if m.handle != lead.handle]:
        inv = lead.run_cli("invite", "--role", "member", "--email", f"{h}@example.com")
        assert scan_for_credentials(decode_invite_code(inv["code"])) == []
        cluster.clones[h].run_cli("join", inv["code"])
