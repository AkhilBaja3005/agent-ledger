"""Compaction: move old events, finished threads and dead intents into monthly archive files.

Layout: archive/events-YYYYMM.jsonl, archive/threads-YYYYMM.jsonl, archive/intents-YYYYMM.jsonl
(one JSON object per line, sorted, deduplicated by id). Decisions and handoffs are never archived:
humans read those. One transaction, safe to race: a concurrent compactor loses the push, re-reads and
finds nothing left to do.
"""
from __future__ import annotations

import json
from datetime import timedelta

from .backend import Tx, iso, parse


def _month(ts: str) -> str:
    return ts[:7].replace("-", "")


def read_archive(tx: Tx, kind: str) -> list[dict]:
    out = []
    for p in tx.paths(f"archive/{kind}-"):
        for line in (tx.get_text(p) or "").splitlines():
            if line.strip():
                out.append(json.loads(line))
    return out


def _append(tx: Tx, kind: str, month: str, rows: list[dict]) -> None:
    path = f"archive/{kind}-{month}.jsonl"
    have = {r["id"]: r for r in (json.loads(l) for l in (tx.get_text(path) or "").splitlines() if l.strip())}
    for r in rows:
        have[r["id"]] = r
    tx.put_text(path, "\n".join(json.dumps(have[i], sort_keys=True) for i in sorted(have)) + "\n")


def compact_tx(tx: Tx, actor: str, older_than_days: int = 30) -> dict:
    cutoff = iso(tx.now - timedelta(days=older_than_days))
    ev: dict[str, list[dict]] = {}
    for p in tx.paths("events/"):
        if p.endswith(".json"):
            e = json.loads(tx.get_text(p))
            if e["ts"] < cutoff:
                ev.setdefault(_month(e["ts"]), []).append(e)
                tx.pending[p] = None
    th: dict[str, list[dict]] = {}
    for t in tx.list("threads"):
        if t["status"] == "resolved" and t.get("resolved", t["updated"]) < cutoff:
            th.setdefault(_month(t["created"]), []).append(t)
            tx.delete("threads", t["id"])
    it: dict[str, list[dict]] = {}
    for i in tx.list("intents"):
        if i["status"] != "active" and i["expires"] < cutoff:
            it.setdefault(_month(i["created"]), []).append(i)
            tx.delete("intents", i["id"])
    for kind, groups in (("events", ev), ("threads", th), ("intents", it)):
        for month, rows in groups.items():
            _append(tx, kind, month, rows)
    n = {"events": sum(map(len, ev.values())), "threads": sum(map(len, th.values())),
         "intents": sum(map(len, it.values()))}
    if any(n.values()):
        tx.emit(actor, "compacted", "ledger", n)
    return n
