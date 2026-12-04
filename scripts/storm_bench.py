"""Push-storm benchmark: N writers x E events concurrently against one bare remote.

Reports exact push/rejection counts from the backends and the report module's
event-based retry estimate. Local temp dirs only; nothing leaves the machine.
Usage: python scripts/storm_bench.py N [EVENTS_PER_WRITER]
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent_ledger import CloneBackend, Ledger  # noqa: E402
from agent_ledger.report import summarize_events  # noqa: E402

NAMES = ["alice", "bob", "chen", "dana", "eli", "fatima", "gus", "hana", "ivan", "jo"]


def main(n: int, per: int) -> dict:
    root = Path(tempfile.mkdtemp(prefix="storm-"))
    bare = str(root / "remote.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "agent-ledger", bare], check=True)
    ledgers, backends = {}, {}
    for i, h in enumerate(NAMES[:n]):
        kw = {k: float(os.environ[e]) for k, e in (('base_delay', 'AL_BASE'), ('max_delay', 'AL_CAP'), ('deadline_s', 'AL_DEADLINE')) if e in os.environ}
        b = CloneBackend.open(bare, str(root / h), seed=i, **kw)
        for k, v in (("user.email", f"{h}@x.test"), ("user.name", h)):
            subprocess.run(["git", "config", k, v], cwd=b.path, check=True)
        backends[h], ledgers[h] = b, Ledger(b, h)
        ledgers[h].add_member(email=f"{h}@x.test")
    base = {k: sum(b.stats[k] for b in backends.values()) for k in ("pushes", "rejected")}
    errors = []

    def writer(h):
        for i in range(per):
            try:
                backends[h].transact("e", lambda tx, i=i: tx.emit(h, "storm", f"{h}-{i}"))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{h}-{i}: {e}")
    t0 = time.monotonic()
    ts = [threading.Thread(target=writer, args=(h,)) for h in ledgers]
    [t.start() for t in ts]
    [t.join() for t in ts]
    dt = time.monotonic() - t0
    st = {k: sum(b.stats[k] for b in backends.values()) - base[k] for k in ("pushes", "rejected")}
    ev = [e for e in ledgers["alice"].events() if e["kind"] == "storm"]
    est = summarize_events(ev)["retries"]
    out = {"n": n, "events_per_writer": per, "events_expected": n * per, "events_present": len(ev),
           "errors": len(errors), "pushes": st["pushes"], "rejected": st["rejected"],
           "rejection_rate": round(st["rejected"] / st["pushes"], 3), "seconds": round(dt, 1),
           "events_per_s": round(len(ev) / dt, 1), "max_retries_one_write": est["max_retries_one_write"],
           "report_estimated_rejection_rate": est["estimated_rejection_rate"]}
    print(json.dumps(out))
    return out


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 50)
