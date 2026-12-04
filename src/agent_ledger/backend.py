"""LedgerBackend interface plus MemoryBackend and GitBackend.

All negotiation logic depends only on `LedgerBackend.transact`: it re-reads fresh
state, runs a callback that reads and stages writes, then commits atomically.
For git the atomic primitive is push rejection (non-fast-forward).
"""
from __future__ import annotations

import json
import os
import sys
import random
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable, Protocol, TypeVar

from .errors import Abort, BackendError, CorruptRecordError, LedgerBusyError  # noqa: F401

T = TypeVar("T")
Clock = Callable[[], datetime]


def add_event(tx: "Tx", now: datetime, actor: str, kind: str, subject: str, data: dict | None = None) -> dict:
    """Compat helper used by membership code: append an event via the transaction."""
    tx.now = now
    tx.emit(actor, kind, subject, data)
    return {"actor": actor, "kind": kind, "subject": subject}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


parse_iso = parse


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


class _Base(Protocol):
    def get(self, path: str) -> str | None: ...
    def paths(self, prefix: str) -> list[str]: ...


class Tx:
    """One transaction view: reads see staged writes; nothing persists until commit."""

    def __init__(self, base: _Base, now: datetime):
        self._base = base
        self.now = now
        self.pending: dict[str, str | None] = {}
        self.attempt = 0  # number of rejected pushes before this try; recorded in events

    # raw text
    def get_text(self, path: str) -> str | None:
        if path in self.pending:
            return self.pending[path]
        return self._base.get(path)

    def put_text(self, path: str, text: str) -> None:
        self.pending[path] = text

    def paths(self, prefix: str) -> list[str]:
        found = set(self._base.paths(prefix))
        for p, v in self.pending.items():
            if p.startswith(prefix):
                (found.add if v is not None else found.discard)(p)
        return sorted(found)

    # json records: <kind>/<id>.json ; the single "ledger" record lives at ledger.json
    @staticmethod
    def _p(kind: str, id: str) -> str:
        return "ledger.json" if kind == "ledger" else f"{kind}/{id}.json"

    def get(self, kind: str, id: str) -> dict | None:
        path = self._p(kind, id)
        t = self.get_text(path)
        if t is None:
            return None
        try:
            return json.loads(t)
        except ValueError:
            # never treat as "missing": a writer could then overwrite evidence of tampering
            raise CorruptRecordError(f"{path} is not valid JSON; fix or remove it on the ledger branch")

    read = get

    def put(self, kind: str, id: str, obj: dict) -> None:
        self.put_text(self._p(kind, id), json.dumps(obj, indent=2, sort_keys=True) + "\n")

    def delete(self, kind: str, id: str) -> None:
        self.pending[self._p(kind, id)] = None

    def list(self, kind: str) -> list[dict]:
        if kind == "ledger":
            o = self.get("ledger", "ledger")
            return [o] if o else []
        out = []
        for p in self.paths(f"{kind}/"):
            if p.endswith(".json"):
                try:
                    out.append(json.loads(self.get_text(p)))
                except ValueError:
                    print(f"agent-ledger: skipping corrupt record {p} (not valid JSON)", file=sys.stderr)
        return out

    def emit(self, actor: str, kind: str, subject: str, data: dict | None = None) -> None:
        """Append-only event; one file per event so merges never conflict."""
        eid = uuid.uuid4().hex[:8]
        ts = iso(self.now)
        day = ts[:10].replace("-", "")
        stamp = ts.replace(":", "").replace("-", "").replace(".", "").replace("+0000", "Z")
        self.put_text(
            f"events/{day}/{stamp}-{eid}.json",
            json.dumps({"id": eid, "ts": ts, "actor": actor, "kind": kind,
                        "subject": subject, "data": {**(data or {}), "attempt": self.attempt}},
                       sort_keys=True) + "\n",
        )

    def dirty(self) -> bool:
        return bool(self.pending)


class LedgerBackend(Protocol):
    stats: dict

    def read(self, kind: str, id: str) -> dict | None: ...
    def list(self, kind: str) -> list[dict]: ...

    def now(self) -> datetime: ...
    def sync(self) -> None: ...
    def read_tx(self) -> Tx: ...
    def transact(self, message: str, fn: Callable[[Tx], T]) -> T: ...


# ---------------------------------------------------------------- memory

class MemoryStore:
    """Shared state for several MemoryBackend 'clients' (simulates the remote)."""

    def __init__(self, clock: Clock = utcnow):
        self.files: dict[str, str] = {}
        self.lock = threading.RLock()
        self.clock = clock


class _DictBase:
    def __init__(self, files: dict[str, str]):
        self.files = files

    def get(self, path):
        return self.files.get(path)

    def paths(self, prefix):
        return [p for p in self.files if p.startswith(prefix)]


MemoryRemote = MemoryStore  # name used by the CLI layer


class MemoryBackend:
    def __init__(self, store: MemoryStore | None = None):
        self.store = store or MemoryStore()
        self.stats = {"transactions": 0, "commits": 0, "pushes": 0, "rejected": 0}

    def read(self, kind: str, id: str) -> dict | None:
        return self.read_tx().get(kind, id)

    def list(self, kind: str) -> list[dict]:
        return self.read_tx().list(kind)

    def now(self) -> datetime:
        return self.store.clock()

    def sync(self) -> None:
        pass

    def read_tx(self) -> Tx:
        with self.store.lock:
            return Tx(_DictBase(dict(self.store.files)), self.now())

    def transact(self, message: str, fn: Callable[[Tx], T]) -> T:
        with self.store.lock:
            self.stats["transactions"] += 1
            tx = Tx(_DictBase(self.store.files), self.now())
            result = fn(tx)  # exceptions propagate; nothing applied
            if tx.dirty():
                for p, v in tx.pending.items():
                    if v is None:
                        self.store.files.pop(p, None)
                    else:
                        self.store.files[p] = v
                self.stats["commits"] += 1
                self.stats["pushes"] += 1
            return result


# ---------------------------------------------------------------- git

def _git(cwd: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


class _FsBase:
    def __init__(self, root: str):
        self.root = root

    def get(self, path):
        fp = os.path.join(self.root, path)
        if not os.path.isfile(fp):
            return None
        with open(fp, encoding="utf-8") as f:
            return f.read()

    def paths(self, prefix):
        out = []
        top = os.path.join(self.root, prefix.rstrip("/").split("/")[0]) if prefix else self.root
        for dp, dns, fns in os.walk(top):
            dns[:] = [d for d in dns if d != ".git"]
            for fn in fns:
                rel = os.path.relpath(os.path.join(dp, fn), self.root)
                if rel.startswith(prefix):
                    out.append(rel)
        return out


class CloneBackend:
    """Ledger on a dedicated branch, checked out in its own worktree/clone at `path`.

    Never touches the user's working branch: `path` is a separate checkout.
    """

    def __init__(self, path: str, branch: str = "agent-ledger", remote: str = "origin",
                 clock: Clock = utcnow, max_tries: int = 500, base_delay: float = 0.1,
                 max_delay: float = 2.0, deadline_s: float = 90.0, seed: int | None = None,
                 sign: bool | None = None, sign_key: str | None = None):
        self.path, self.branch, self.remote = path, branch, remote
        self.clock, self.max_tries = clock, max_tries
        self.base_delay, self.max_delay, self.deadline_s = base_delay, max_delay, deadline_s
        if sign is None:
            cwd = path if os.path.isdir(path) else None  # worktree may not exist yet (init)
            sign = _git(cwd, "config", "agent-ledger.sign", check=False).stdout.strip() == "true"
        self.sign, self.sign_key = sign, sign_key
        self._rng = random.Random(seed)
        self.stats = {"transactions": 0, "commits": 0, "pushes": 0, "rejected": 0}
        self._lock = threading.RLock()

    # -- setup helpers (Phase 2 CLI wraps these)
    @classmethod
    def open(cls, remote_url: str, path: str, branch: str = "agent-ledger", **kw) -> "CloneBackend":
        """Clone `remote_url` into `path`, check out the ledger branch, creating it (orphan) if absent."""
        if not os.path.isdir(os.path.join(path, ".git")) and not os.path.exists(os.path.join(path, ".git")):
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            subprocess.run(["git", "clone", "-q", "--no-checkout", remote_url, path],
                           capture_output=True, text=True, check=True)
        have = _git(path, "ls-remote", "--heads", "origin", branch).stdout.strip()
        if have:
            _git(path, "fetch", "-q", "origin", branch)
            _git(path, "checkout", "-q", "-B", branch, f"origin/{branch}")
        else:
            _git(path, "checkout", "-q", "--orphan", branch)
            _git(path, "rm", "-rfq", "--ignore-unmatch", ".", check=False)
        return cls(path, branch=branch, **kw)

    def now(self) -> datetime:
        return self.clock()

    def _has_remote_branch(self) -> bool:
        return _git(self.path, "rev-parse", "--verify", "-q", f"refs/remotes/{self.remote}/{self.branch}",
                    check=False).returncode == 0

    def sync(self) -> None:
        with self._lock:
            _git(self.path, "fetch", "-q", self.remote,
                 f"+refs/heads/{self.branch}:refs/remotes/{self.remote}/{self.branch}", check=False)
            if self._has_remote_branch():
                _git(self.path, "reset", "-q", "--hard", f"{self.remote}/{self.branch}")
                _git(self.path, "clean", "-fdq")  # drop untracked leftovers of a killed write

    def read_tx(self) -> Tx:
        self.sync()
        return Tx(_FsBase(self.path), self.now())

    def read(self, kind: str, id: str) -> dict | None:
        return self.read_tx().get(kind, id)

    def list(self, kind: str) -> list[dict]:
        return self.read_tx().list(kind)

    def _backoff(self, i: int) -> None:
        time.sleep(self._rng.uniform(0, min(self.max_delay, self.base_delay * 2 ** i)))

    def transact(self, message: str, fn: Callable[[Tx], T]) -> T:
        with self._lock:
            self.stats["transactions"] += 1
            started = time.monotonic()
            for attempt in range(self.max_tries):
                if attempt and time.monotonic() - started > self.deadline_s:
                    break
                self.sync()
                tx = Tx(_FsBase(self.path), self.now())
                tx.attempt = attempt
                result = fn(tx)  # re-run on fresh state each attempt
                if not tx.dirty():
                    return result
                for p, v in tx.pending.items():
                    fp = os.path.join(self.path, p)
                    if v is None:
                        if os.path.exists(fp):
                            os.remove(fp)
                    else:
                        os.makedirs(os.path.dirname(fp), exist_ok=True)
                        with open(fp, "w", encoding="utf-8") as f:
                            f.write(v)
                _git(self.path, "add", "-A")
                if self.sign:  # opt-in SSH-signed commits (see signing.py)
                    key = ["-c", f"user.signingkey={self.sign_key}"] if self.sign_key else []
                    _git(self.path, "-c", "gpg.format=ssh", *key, "commit", "-q", "-S", "-m", message)
                else:
                    _git(self.path, "commit", "-q", "-m", message)
                self.stats["commits"] += 1
                self.stats["pushes"] += 1
                r = _git(self.path, "push", "-q", self.remote, f"HEAD:{self.branch}", check=False)
                if r.returncode == 0:
                    return result
                self.stats["rejected"] += 1
                self._backoff(attempt)
            self.sync()
            raise LedgerBusyError(
                f"ledger busy: push rejected {attempt + 1} times in {time.monotonic() - started:.0f}s; retry in a moment")


# ---------------------------------------------------------------- repo-attached git backend (CLI)

class GitBackend(CloneBackend):
    """Ledger worktree at <git-common-dir>/agent-ledger-wt inside the user's repo.

    The user's working branch is never touched. Adds lifecycle helpers used by
    init / join / doctor on top of CloneBackend's transact machinery.
    """

    def __init__(self, repo, branch: str = "agent-ledger", remote: str = "origin", **kw):
        from pathlib import Path
        self.repo = Path(repo)
        if kw.get("sign") is None:
            kw["sign"] = _git(str(self.repo), "config", "agent-ledger.sign", check=False).stdout.strip() == "true"
        common = _git(str(self.repo), "rev-parse", "--git-common-dir").stdout.strip()
        self.git_dir = (self.repo / common).resolve()
        self.wt = self.git_dir / "agent-ledger-wt"
        super().__init__(str(self.wt), branch=branch, remote=remote, **kw)

    def remote_url(self) -> str | None:
        r = _git(str(self.repo), "remote", "get-url", self.remote, check=False)
        return r.stdout.strip() if r.returncode == 0 else None

    def remote_has_branch(self) -> bool:
        r = _git(str(self.repo), "ls-remote", "--heads", self.remote, self.branch, check=False)
        if r.returncode != 0:
            raise BackendError(f"cannot reach remote '{self.remote}': {r.stderr.strip()}")
        return bool(r.stdout.strip())

    def attached(self) -> bool:
        return (self.wt / ".git").exists()

    def create_branch(self) -> None:
        """Orphan branch with an empty root commit, pushed to the remote, worktree attached."""
        repo = str(self.repo)
        empty = subprocess.run(["git", "mktree"], cwd=repo, input="", capture_output=True, text=True).stdout.strip()
        c = _git(repo, "commit-tree", empty, "-m", "agent-ledger: init").stdout.strip()
        _git(repo, "update-ref", f"refs/heads/{self.branch}", c)
        _git(repo, "push", "-q", self.remote, f"{self.branch}:{self.branch}")
        _git(repo, "fetch", "-q", self.remote, f"+refs/heads/{self.branch}:refs/remotes/{self.remote}/{self.branch}")
        _git(repo, "branch", "-q", "--set-upstream-to", f"{self.remote}/{self.branch}", self.branch, check=False)
        self._add_worktree()

    def attach(self) -> None:
        """Fetch the remote branch and attach the worktree (join / re-attach)."""
        repo = str(self.repo)
        _git(repo, "fetch", "-q", self.remote, f"+refs/heads/{self.branch}:refs/remotes/{self.remote}/{self.branch}")
        if self.attached():
            return
        _git(repo, "branch", "-q", "-f", self.branch, f"{self.remote}/{self.branch}")
        self._add_worktree()

    def _add_worktree(self) -> None:
        if not self.attached():
            _git(str(self.repo), "worktree", "prune")
            _git(str(self.repo), "worktree", "add", "-q", str(self.wt), self.branch)
