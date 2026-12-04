"""TEMPORARY STUB of the lead's core (DESIGN.md section 4). DELETE when the lead merges.

Replacement contract: the lead's package must export, from `agent_ledger.backend`
(see backend.py shim), the names listed there. Everything here is deliberately
small and only as faithful as phase 2 needs. Not production code.
"""
from __future__ import annotations

import copy
import json
import random
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol, TypeVar

T = TypeVar("T")
MAX_TRIES = 8


class Abort(Exception):
    def __init__(self, reason: str = ""):
        super().__init__(reason)
        self.reason = reason


class LedgerBusyError(Exception):
    pass


class BackendError(Exception):
    pass


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


class Tx:
    """Operates on fresh state inside a transaction."""

    def __init__(self, store: "_Store"):
        self._s = store

    def read(self, kind: str, id: str) -> dict | None:
        return self._s.read(kind, id)

    def list(self, kind: str) -> list[dict]:
        return self._s.list(kind)

    def put(self, kind: str, id: str, obj: dict) -> None:
        self._s.put(kind, id, obj)

    def delete(self, kind: str, id: str) -> None:
        self._s.delete(kind, id)


class _Store(Protocol):
    def read(self, kind: str, id: str) -> dict | None: ...
    def list(self, kind: str) -> list[dict]: ...
    def put(self, kind: str, id: str, obj: dict) -> None: ...
    def delete(self, kind: str, id: str) -> None: ...


class LedgerBackend(Protocol):
    def sync(self) -> None: ...
    def read(self, kind: str, id: str) -> dict | None: ...
    def list(self, kind: str) -> list[dict]: ...
    def transact(self, message: str, fn: Callable[[Tx], T]) -> T: ...
    def now(self) -> datetime: ...


def add_event(tx: Tx, now: datetime, actor: str, kind: str, subject: str, data: dict | None = None) -> dict:
    eid = new_id("ev")
    ts = iso(now)
    ev = {"id": eid, "ts": ts, "actor": actor, "kind": kind, "subject": subject, "data": data or {}}
    tx.put("events", f"{ts[:10].replace('-', '')}/{ts.replace('-', '').replace(':', '')}-{eid}", ev)
    return ev


# ---------------------------------------------------------------- memory

class MemoryRemote:
    """Shared 'remote'; commit succeeds only if version unchanged (push rejection)."""

    def __init__(self, clock: Callable[[], datetime] | None = None):
        self.data: dict[tuple[str, str], dict] = {}
        self.version = 0
        self.lock = threading.Lock()
        self.clock = clock or (lambda: datetime.now(timezone.utc))


class _MemStore:
    def __init__(self, data: dict):
        self.d = data

    def read(self, kind, id):
        v = self.d.get((kind, id))
        return copy.deepcopy(v) if v is not None else None

    def list(self, kind):
        return [copy.deepcopy(v) for (k, _), v in sorted(self.d.items()) if k == kind]

    def put(self, kind, id, obj):
        self.d[(kind, id)] = copy.deepcopy(obj)

    def delete(self, kind, id):
        self.d.pop((kind, id), None)


class MemoryBackend:
    def __init__(self, remote: MemoryRemote | None = None):
        self.remote = remote or MemoryRemote()
        self.rejections = 0

    def sync(self) -> None:
        pass

    def read(self, kind, id):
        return _MemStore(self.remote.data).read(kind, id)

    def list(self, kind):
        return _MemStore(self.remote.data).list(kind)

    def now(self):
        return self.remote.clock()

    def transact(self, message, fn):
        for _ in range(MAX_TRIES):
            with self.remote.lock:
                ver, snap = self.remote.version, copy.deepcopy(self.remote.data)
            result = fn(Tx(_MemStore(snap)))  # Abort propagates, nothing committed
            with self.remote.lock:
                if self.remote.version == ver:
                    self.remote.data = snap
                    self.remote.version += 1
                    return result
            self.rejections += 1
        raise LedgerBusyError(message)


# ------------------------------------------------------------------- git

def _git(cwd: Path | str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise BackendError(f"git {' '.join(args)}: {r.stderr.strip() or r.stdout.strip()}")
    return r


class _FsStore:
    def __init__(self, root: Path):
        self.root = root

    def _p(self, kind: str, id: str) -> Path:
        return self.root / ("ledger.json" if kind == "ledger" else f"{kind}/{id}.json")

    def read(self, kind, id):
        p = self._p(kind, id)
        return json.loads(p.read_text()) if p.exists() else None

    def list(self, kind):
        if kind == "ledger":
            o = self.read("ledger", "ledger")
            return [o] if o else []
        d = self.root / kind
        return [json.loads(p.read_text()) for p in sorted(d.rglob("*.json"))] if d.exists() else []

    def put(self, kind, id, obj):
        p = self._p(kind, id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")

    def delete(self, kind, id):
        self._p(kind, id).unlink(missing_ok=True)


class GitBackend:
    """Worktree at <git-common-dir>/agent-ledger-wt on branch `branch`; push-rejection retries."""

    def __init__(self, repo: Path | str, branch: str = "agent-ledger", remote: str = "origin"):
        self.repo = Path(repo)
        self.branch = branch
        self.remote = remote
        common = _git(self.repo, "rev-parse", "--git-common-dir").stdout.strip()
        self.git_dir = (self.repo / common).resolve()
        self.wt = self.git_dir / "agent-ledger-wt"
        self._fs = _FsStore(self.wt)

    # --- lifecycle helpers (init / join / doctor)
    def remote_url(self) -> str | None:
        r = _git(self.repo, "remote", "get-url", self.remote, check=False)
        return r.stdout.strip() if r.returncode == 0 else None

    def remote_has_branch(self) -> bool:
        r = _git(self.repo, "ls-remote", "--heads", self.remote, self.branch, check=False)
        if r.returncode != 0:
            raise BackendError(f"cannot reach remote '{self.remote}': {r.stderr.strip()}")
        return bool(r.stdout.strip())

    def attached(self) -> bool:
        return (self.wt / ".git").exists()

    def create_branch(self) -> None:
        """Orphan branch with an empty root commit, pushed to remote, worktree attached."""
        empty = subprocess.run(["git", "mktree"], cwd=self.repo, input="", capture_output=True, text=True).stdout.strip()
        c = _git(self.repo, "commit-tree", empty, "-m", "agent-ledger: init").stdout.strip()
        _git(self.repo, "update-ref", f"refs/heads/{self.branch}", c)
        _git(self.repo, "push", "-q", self.remote, f"{self.branch}:{self.branch}")
        _git(self.repo, "fetch", "-q", self.remote, self.branch)
        _git(self.repo, "branch", "-q", "--set-upstream-to", f"{self.remote}/{self.branch}", self.branch)
        self._add_worktree()

    def attach(self) -> None:
        """Fetch remote branch and attach worktree (join / re-attach)."""
        _git(self.repo, "fetch", "-q", self.remote, f"{self.branch}:refs/remotes/{self.remote}/{self.branch}")
        if self.attached():
            return
        _git(self.repo, "branch", "-q", "-f", self.branch, f"{self.remote}/{self.branch}")
        self._add_worktree()

    def _add_worktree(self) -> None:
        if not self.attached():
            _git(self.repo, "worktree", "prune")
            _git(self.repo, "worktree", "add", "-q", str(self.wt), self.branch)
        # worktree is gitdir-scoped; local commit identity falls back to repo config

    # --- LedgerBackend
    def sync(self) -> None:
        _git(self.wt, "fetch", "-q", self.remote, self.branch)
        _git(self.wt, "reset", "-q", "--hard", f"{self.remote}/{self.branch}")

    def read(self, kind, id):
        self.sync()
        return self._fs.read(kind, id)

    def list(self, kind):
        self.sync()
        return self._fs.list(kind)

    def now(self):
        return datetime.now(timezone.utc)

    def transact(self, message, fn):
        last = ""
        for i in range(MAX_TRIES):
            self.sync()
            try:
                result = fn(Tx(self._fs))
            except BaseException:
                self._clean()
                raise
            _git(self.wt, "add", "-A")
            if not _git(self.wt, "status", "--porcelain").stdout.strip():
                return result
            _git(self.wt, "commit", "-q", "-m", message)
            r = _git(self.wt, "push", "-q", self.remote, f"HEAD:{self.branch}", check=False)
            if r.returncode == 0:
                return result
            last = r.stderr.strip()
            if not re.search(r"rejected|fetch first|non-fast-forward|stale", last):
                self._clean()
                raise BackendError(f"push failed: {last}")
            time.sleep(random.uniform(0, min(1.6, 0.05 * 2 ** i)))
        self._clean()
        raise LedgerBusyError(f"{message}: {last}")

    def _clean(self) -> None:
        _git(self.wt, "reset", "-q", "--hard", "HEAD", check=False)
        _git(self.wt, "clean", "-qfd", check=False)
