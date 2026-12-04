import threading

import pytest

from agent_ledger import migrate as mg
from agent_ledger.errors import AuthorityError, LedgerOutdated, LedgerTooNew
from tests.core_cluster import Cluster


@pytest.fixture(params=["memory", "git"])
def cl(request, tmp_path):
    return Cluster(request.param, tmp_path, 3)


def set_version(c, v):
    def fn(tx):
        rec = tx.get("ledger", "ledger")
        tx.put("ledger", "ledger", {**rec, "version": v})
    c.backends["alice"].transact("force version", fn)


def step_rename(tx):                      # fake v1 -> v2: add a field to every task
    for t in tx.list("tasks"):
        tx.put("tasks", t["id"], {**t, "migrated_field": True})


def test_current_ledger_is_untouched(cl):
    cl["alice"].create_task("T1", "x")
    r = cl["alice"].migrate()
    assert r == {"from": 1, "to": 1, "changed": False}
    assert mg.status(cl["alice"].b.read_tx().get("ledger", "ledger"))["state"] == "current"


def test_newer_ledger_refused_everywhere(cl):
    set_version(cl, 99)
    for who, op in (("alice", lambda L: L.create_task("T", "t")), ("bob", lambda L: L.claim("T")),
                    ("alice", lambda L: L.migrate())):
        with pytest.raises(LedgerTooNew):
            op(cl[who])


def test_outdated_ledger_blocks_writes_until_migrated(cl, monkeypatch):
    cl["alice"].create_task("T1", "x")
    monkeypatch.setattr(mg, "FORMAT_VERSION", 2)
    monkeypatch.setitem(mg.MIGRATIONS, 1, step_rename)
    with pytest.raises(LedgerOutdated):
        cl["bob"].claim("T1")                              # nobody writes on an old format
    r = cl["alice"].migrate()                              # lead migrates
    assert r == {"from": 1, "to": 2, "changed": True}
    tx = cl["bob"].b.read_tx()
    assert tx.get("tasks", "T1")["migrated_field"] is True and tx.get("ledger", "ledger")["version"] == 2
    cl["bob"].claim("T1")                                  # writes work again
    assert [e for e in cl["alice"].events() if e["kind"] == "migrated"][0]["data"]["to"] == 2


def test_only_lead_may_migrate(cl, monkeypatch):
    monkeypatch.setattr(mg, "FORMAT_VERSION", 2)
    monkeypatch.setitem(mg.MIGRATIONS, 1, step_rename)
    with pytest.raises(AuthorityError):
        cl["bob"].migrate()


def test_missing_step_fails_cleanly_and_writes_nothing(cl, monkeypatch):
    monkeypatch.setattr(mg, "FORMAT_VERSION", 3)
    monkeypatch.setitem(mg.MIGRATIONS, 1, step_rename)       # 2 -> 3 missing
    before = cl["alice"].b.read_tx().get("ledger", "ledger")
    with pytest.raises(LedgerOutdated):
        cl["alice"].migrate()
    assert cl["alice"].b.read_tx().get("ledger", "ledger") == before


def test_two_migrators_race_one_change(cl, monkeypatch):
    cl["alice"].create_task("T1", "x")
    monkeypatch.setattr(mg, "FORMAT_VERSION", 2)
    runs = []
    monkeypatch.setitem(mg.MIGRATIONS, 1, lambda tx: (runs.append(1), step_rename(tx)))
    cl["bob"].add_member  # noqa: B018
    # make bob a lead too so both may migrate
    cl["alice"].configure(lead="alice")
    out, errs = [], []

    def go(L):
        try:
            out.append(L.migrate())
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    # alice twice from two threads (same actor, two concurrent invocations)
    ts = [threading.Thread(target=go, args=(cl["alice"],)) for _ in range(2)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert errs == [] and sorted(o["changed"] for o in out) == [False, True]
    assert len([e for e in cl["alice"].events() if e["kind"] == "migrated"]) == 1


def test_unversioned_record_counts_as_v1():
    assert mg.version_of({"id": "L"}) == 1 and mg.version_of(None) == 1
    mg.check(None)                                          # no ledger yet: fine
