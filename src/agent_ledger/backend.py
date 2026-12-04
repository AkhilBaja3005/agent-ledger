"""LedgerBackend interface plus MemoryBackend and GitBackend.

All negotiation logic depends only on `LedgerBackend.transact`: it re-reads fresh
state, runs a callback that reads and stages writes, then commits atomically.
For git the atomic primitive is push rejection (non-fast-forward).
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable, Protocol, TypeVar

from .errors import LedgerBusyError

T = TypeVar("T")
Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


class _Base(Protocol):
    def get(self, path: str) -> str | None: ...
    def paths(self, prefix: str) -> list[str]: ...


class Tx:
    """One transaction view: reads see staged writes; nothing persists until commit."""

    def __init__(self, base: _Base, now: datetime):
        self._base = base
        self.now = now
        self.pending: dict[str, str | None] = {}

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

    # json records: <kind>/<id>.json
    def get(self, kind: str, id: str) -> dict | None:
        t = self.get_text(f"{kind}/{id}.json")
        return json.loads(t) if t is not None else None

    def put(self, kind: str, id: str, obj: dict) -> None:
        self.put_text(f"{kind}/{id}.json", json.dumps(obj, indent=2, sort_keys=True) + "\n")

    def delete(self, kind: str, id: str) -> None:
        self.pending[f"{kind}/{id}.json"] = None

    def list(self, kind: str) -> list[dict]:
        out = []
        for p in self.paths(f"{kind}/"):
            if p.endswith(".json"):
                out.append(json.loads(self.get_text(p)))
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
                        "subject": subject, "data": data or {}}, sort_keys=True) + "\n",
        )

    def dirty(self) -> bool:
        return bool(self.pending)


class LedgerBackend(Protocol):
    stats: dict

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


class MemoryBackend:
    def __init__(self, store: MemoryStore | None = None):
        self.store = store or MemoryStore()
        self.stats = {"transactions": 0, "commits": 0, "pushes": 0, "rejected": 0}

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


class GitBackend:
    """Ledger on a dedicated branch, checked out in its own worktree/clone at `path`.

    Never touches the user's working branch: `path` is a separate checkout.
    """

    def __init__(self, path: str, branch: str = "agent-ledger", remote: str = "origin",
                 clock: Clock = utcnow, max_tries: int = 25, base_delay: float = 0.1,
                 max_delay: float = 2.0, seed: int | None = None):
        self.path, self.branch, self.remote = path, branch, remote
        self.clock, self.max_tries = clock, max_tries
        self.base_delay, self.max_delay = base_delay, max_delay
        self._rng = random.Random(seed)
        self.stats = {"transactions": 0, "commits": 0, "pushes": 0, "rejected": 0}
        self._lock = threading.RLock()

    # -- setup helpers (Phase 2 CLI wraps these)
    @classmethod
    def open(cls, remote_url: str, path: str, branch: str = "agent-ledger", **kw) -> "GitBackend":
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
            _git(self.path, "fetch", "-q", self.remote, check=False)
            if self._has_remote_branch():
                _git(self.path, "reset", "-q", "--hard", f"{self.remote}/{self.branch}")

    def read_tx(self) -> Tx:
        self.sync()
        return Tx(_FsBase(self.path), self.now())

    def _backoff(self, i: int) -> None:
        time.sleep(self._rng.uniform(0, min(self.max_delay, self.base_delay * 2 ** i)))

    def transact(self, message: str, fn: Callable[[Tx], T]) -> T:
        with self._lock:
            self.stats["transactions"] += 1
            for attempt in range(self.max_tries):
                self.sync()
                tx = Tx(_FsBase(self.path), self.now())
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
                f"ledger busy: push rejected {self.max_tries} times; retry in a moment")
