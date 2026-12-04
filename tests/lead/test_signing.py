"""SSH-signed ledger commits and verify_ledger (needs ssh-keygen and git >= 2.34)."""
import shutil
import subprocess

import pytest

from agent_ledger import CloneBackend, Ledger
from agent_ledger.signing import verify_ledger

pytestmark = pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="ssh-keygen missing")


def keygen(tmp_path, name):
    k = tmp_path / f"key_{name}"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(k)], check=True)
    return str(k), (tmp_path / f"key_{name}.pub").read_text().strip()


def clone(tmp_path, bare, handle, key=None, sign=False, email=None):
    b = CloneBackend.open(bare, str(tmp_path / handle), sign=sign, sign_key=key)
    for k, v in (("user.email", email or f"{handle}@x.test"), ("user.name", handle)):
        subprocess.run(["git", "config", k, v], cwd=b.path, check=True)
    return b


@pytest.fixture
def world(tmp_path):
    bare = str(tmp_path / "remote.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "agent-ledger", bare], check=True)
    ka, pa = keygen(tmp_path, "alice")
    kb, pb = keygen(tmp_path, "bob")
    ke, pe = keygen(tmp_path, "mallory")
    a = clone(tmp_path, bare, "alice", ka, True)
    La = Ledger(a, "alice")
    La.add_member(email="alice@x.test", role="lead", ssh_pubkey=pa)
    b = clone(tmp_path, bare, "bob", kb, True)
    Lb = Ledger(b, "bob")
    Lb.add_member(email="bob@x.test", ssh_pubkey=pb)
    return dict(tmp=tmp_path, bare=bare, a=a, b=b, La=La, Lb=Lb, keys=dict(alice=pa, bob=pb, mallory=pe),
                ke=ke)


def test_signed_history_verifies(world):
    world["La"].create_task("T1", "x")
    world["Lb"].create_task("T2", "y")
    world["a"].sync()
    r = verify_ledger(world["a"].path, use_cache=False)
    assert r["ok"], r
    assert r["checked"] == 4  # add alice, add bob, task T1, task T2


def test_unsigned_commit_is_flagged(world):
    # mallory has push access but no member key: her commit is unsigned
    m = clone(world["tmp"], world["bare"], "mallory")
    Ledger(m, "mallory").b.transact("x", lambda tx: tx.put("tasks", "EVIL", {"id": "EVIL"}))
    world["a"].sync()
    r = verify_ledger(world["a"].path, use_cache=False)
    assert not r["ok"] and len(r["bad"]) == 1


def test_signed_by_non_member_key_is_flagged(world):
    m = clone(world["tmp"], world["bare"], "mallory", world["ke"], True)
    m.transact("x", lambda tx: tx.put("tasks", "EVIL", {"id": "EVIL"}))
    world["a"].sync()
    r = verify_ledger(world["a"].path, use_cache=False)
    assert not r["ok"] and "not a member" in r["bad"][0]["reason"]


def test_member_key_swap_needs_old_key_or_lead(world):
    # bob replaces his own key with mallory's, signed by mallory's key: no old key, not lead -> flagged
    b = clone(world["tmp"], world["bare"], "bob2", world["ke"], True)
    subprocess.run(["git", "config", "user.email", "bob@x.test"], cwd=b.path, check=True)

    def swap(tx):
        m = tx.get("members", "bob")
        tx.put("members", "bob", {**m, "ssh_pubkey": world["keys"]["mallory"]})
    b.transact("swap", swap)
    world["a"].sync()
    r = verify_ledger(world["a"].path, use_cache=False)
    assert not r["ok"]


def test_unsigned_mode_default_is_unchanged(tmp_path):
    bare = str(tmp_path / "r.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "agent-ledger", bare], check=True)
    b = clone(tmp_path, bare, "alice")
    assert b.sign is False
    Ledger(b, "alice").add_member(email="alice@x.test")
    out = subprocess.run(["git", "log", "-1", "--format=%G?"], cwd=b.path, capture_output=True, text=True).stdout.strip()
    assert out == "N"


def test_verify_cache_skips_checked_commits(world):
    world["La"].create_task("T1", "x")
    world["a"].sync()
    first = verify_ledger(world["a"].path)
    second = verify_ledger(world["a"].path)
    assert first["ok"] and second["ok"] and second["checked"] == 0


def _unsigned_world(tmp_path):
    bare = str(tmp_path / "remote.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "agent-ledger", bare], check=True)
    ka, pa = keygen(tmp_path, "alice")
    a = clone(tmp_path, bare, "alice", ka, False)
    La = Ledger(a, "alice")
    La.add_member(email="alice@x.test", role="lead")  # no key: history starts unsigned
    La.create_task("OLD", "before signing")
    return bare, a, La, ka, pa


def test_enable_signing_on_existing_ledger_verifies_clean(tmp_path):
    bare, a, La, ka, pa = _unsigned_world(tmp_path)
    assert not verify_ledger(a.path, use_cache=False)["ok"]  # old unsigned history is flagged
    a2 = clone(tmp_path, bare, "alice2", ka, True, email="alice@x.test")
    L2 = Ledger(a2, "alice")
    L2.enable_signing(pa)
    L2.create_task("NEW", "after signing")
    a2.sync()
    r = verify_ledger(a2.path, use_cache=False)
    assert r["ok"], r
    assert r["checked"] == 2  # the cutoff commit and the task after it
    assert L2.enable_signing(pa)["by"] == "alice"  # idempotent


def test_unsigned_commit_after_cutoff_is_flagged(tmp_path):
    bare, a, La, ka, pa = _unsigned_world(tmp_path)
    a2 = clone(tmp_path, bare, "alice2", ka, True, email="alice@x.test")
    Ledger(a2, "alice").enable_signing(pa)
    m = clone(tmp_path, bare, "mallory")
    m.transact("x", lambda tx: tx.put("tasks", "EVIL", {"id": "EVIL"}))
    a2.sync()
    r = verify_ledger(a2.path, use_cache=False)
    assert not r["ok"] and len(r["bad"]) == 1


def test_only_lead_can_enable_signing(tmp_path):
    from agent_ledger.errors import AuthorityError
    bare, a, La, ka, pa = _unsigned_world(tmp_path)
    kb, pb = keygen(tmp_path, "bob")
    b = clone(tmp_path, bare, "bob", kb, False)
    Lb = Ledger(b, "bob")
    Lb.add_member(email="bob@x.test")
    with pytest.raises(AuthorityError):
        Lb.enable_signing(pb)


def test_cutoff_cannot_be_moved_or_removed(tmp_path):
    bare, a, La, ka, pa = _unsigned_world(tmp_path)
    a2 = clone(tmp_path, bare, "alice2", ka, True, email="alice@x.test")
    Ledger(a2, "alice").enable_signing(pa)

    def rm(tx):
        rec = tx.get("ledger", "ledger")
        rec.pop("signing_start")
        tx.put("ledger", "ledger", rec)
    a2.transact("remove cutoff", rm)
    a2.sync()
    r = verify_ledger(a2.path, use_cache=False)
    assert not r["ok"]
