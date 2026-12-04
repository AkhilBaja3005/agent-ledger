import subprocess
import threading

import pytest

from agent_ledger.overlap import changed_files, files_vs_intents, paths_overlap
from agent_ledger.report import summarize_events
from tests.core_cluster import Cluster


@pytest.fixture(params=["memory", "git"])
def cl(request, tmp_path):
    return Cluster(request.param, tmp_path, 3)


def seed_history(c, days=100):
    a, b = c["alice"], c["bob"]
    a.create_task("A", "a"); b.create_task("B", "b")
    a.claim("A", ttl_s=10**9); b.claim("B", ttl_s=10**9)
    a.post_intent("A", ["src/x/*"], ttl_s=86400)
    tid = b.post_intent("B", ["src/x/y.py"], ttl_s=86400)["thread"]["id"]
    th = b.propose(tid, {"B": {"action": "keep"}}, "p")
    a.respond(tid, "accept", "ok", th["proposal"]["rev"])
    for d in range(days):
        c.clock.advance(days=1)
        if d % 10 == 0:                       # a few synthetic events per period
            c.backends["alice"].transact("e", lambda tx, d=d: tx.emit("alice", "storm", f"s{d}"))
    return tid


def test_compact_preserves_report_and_shrinks(cl):
    c = cl
    tid = seed_history(c)
    before = c["alice"].events()
    n = c["alice"].compact(older_than_days=30)
    assert n["events"] > 0 and n["threads"] == 1
    after = c["alice"].events()
    assert [e["id"] for e in after if e["kind"] != "compacted"] == [e["id"] for e in before]
    s0 = summarize_events(before)
    s1 = summarize_events([e for e in after if e["kind"] != "compacted"])
    assert s0 == s1
    tx = c["alice"].b.read_tx()
    assert len([p for p in tx.paths("events/") if p.endswith(".json")]) == 4   # 3 recent storm events + the compacted event
    assert tx.get("threads", tid) is None and c["alice"].thread(tid)["status"] == "resolved"
    assert tx.paths("decisions/")                      # decisions stay readable files


def test_compact_idempotent(cl):
    seed_history(cl, days=60)
    first = cl["alice"].compact(30)
    second = cl["alice"].compact(30)
    assert first["events"] > 0 and second == {"events": 0, "threads": 0, "intents": 0}


def test_compact_races_with_claims(cl):
    c = cl
    seed_history(c, days=60)
    c["alice"].create_task("T9", "late")
    errs = []

    def comp():
        try:
            c["alice"].compact(30); c["bob"].compact(30)
        except Exception as e:  # noqa
            errs.append(e)

    def claim():
        try:
            c["chen"].claim("T9")
        except Exception as e:  # noqa
            errs.append(e)
    ts = [threading.Thread(target=f) for f in (comp, claim)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert errs == []
    assert [t for t in c["alice"].board()["tasks"] if t["id"] == "T9"][0]["claim"]["owner"] == "chen"


def test_many_events_collapse_to_few_files(tmp_path):
    c = Cluster("memory", tmp_path, 2)
    for i in range(1000):
        if i % 50 == 0:
            c.clock.advance(days=3)
        c.backends["alice"].transact("e", lambda tx, i=i: tx.emit("alice", "storm", f"s{i}"))
    c.clock.advance(days=60)
    c["alice"].compact(30)
    tx = c["alice"].b.read_tx()
    assert len(tx.paths("events/")) <= 3 and len(tx.paths("archive/")) <= 6
    assert len(c["alice"].events()) >= 1000


# ---------------------------------------------------------------- overlap
def test_paths_overlap_basics():
    assert paths_overlap("src/auth/*", "src/auth/login.py")
    assert paths_overlap("src/**", "src/a/b.py")
    assert not paths_overlap("src/auth/*", "src/api/*")


def test_diff_based_check_catches_undeclared_overlap(tmp_path):
    c = Cluster("memory", tmp_path, 2)
    a, b = c["alice"], c["bob"]
    a.create_task("A", "a"); b.create_task("B", "b")
    a.claim("A"); b.claim("B")
    a.post_intent("A", ["src/auth/*"])
    r = b.post_intent("B", ["src/ui/*"])                 # declared globs are disjoint
    assert r["conflicts"] == []
    hits = b.check_files(["src/ui/x.py", "src/auth/token.py"])   # but bob actually edited an auth file
    assert [(h["file"], h["owner"]) for h in hits] == [("src/auth/token.py", "alice")]
    assert files_vs_intents(["src/ui/x.py"], []) == []


def test_changed_files_from_real_git_repo(tmp_path):
    def g(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    g("init", "-q", "-b", "main"); g("config", "user.email", "a@x"); g("config", "user.name", "a")
    (tmp_path / "a.py").write_text("1"); g("add", "."); g("commit", "-qm", "i")
    (tmp_path / "a.py").write_text("2")                  # modified, unstaged
    (tmp_path / "new.py").write_text("x")                # untracked
    assert changed_files(str(tmp_path)) == ["a.py", "new.py"]
