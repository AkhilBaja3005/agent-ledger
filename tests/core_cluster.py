import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from agent_ledger import CloneBackend, Ledger, MemoryBackend, MemoryStore

NAMES = ["alice", "bob", "chen", "dana", "eli", "fatima", "gus", "hana", "ivan", "jo"]


class Clock:
    def __init__(self):
        self.t = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


class Cluster:
    def __init__(self, kind, tmp_path, n):
        self.clock, self.kind, self.backends, self.ledgers = Clock(), kind, {}, {}
        if kind == "git":
            bare = str(tmp_path / "remote.git")
            subprocess.run(["git", "init", "-q", "--bare", "-b", "agent-ledger", bare], check=True)
        else:
            store = MemoryStore(self.clock)
        self.tmp, self.n = tmp_path, n
        for i, h in enumerate(NAMES[:n]):
            if kind == "git":
                b = CloneBackend.open(bare, str(tmp_path / h), clock=self.clock, seed=i)
                for k, v in (("user.email", f"{h}@x.test"), ("user.name", h)):
                    subprocess.run(["git", "config", k, v], cwd=b.path, check=True)
            else:
                b = MemoryBackend(store)
            self.backends[h] = b
            self.ledgers[h] = Ledger(b, h)
            self.ledgers[h].add_member(email=f"{h}@x.test", role="lead" if h == "alice" else "member")
        self["alice"].configure(lead="alice")

    def __getitem__(self, h):
        return self.ledgers[h]


@pytest.fixture(params=["memory", "git"])
def make(request, tmp_path):
    def _make(n=6):
        return Cluster(request.param, tmp_path, n)
    return _make
