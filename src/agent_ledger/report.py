"""Local metrics from the append-only event log. Nothing leaves the machine.

Every number is derived from events written by core.py / membership.py:
claim, claim_renewed, claim_lost, claim_expired, release, task_created, intent, conflict,
negotiation_opened, thread_joined, propose, accept, reject, counter, escalated, resolved, handoff.
`data.attempt` on an event = rejected pushes before that write succeeded (a retry count).
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


def load_events_from_dir(ledger_dir: Path) -> list[dict[str, Any]]:
    """Read all JSON event files under `events/` and `archive/events-*.jsonl`, sorted and deduplicated."""
    events: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _add(data: Any) -> None:
        if not isinstance(data, dict):
            return
        eid = data.get("id")
        if eid is not None:
            key = str(eid)
            if key in seen_ids:
                return
            seen_ids.add(key)
        events.append(data)

    root = ledger_dir / "events"
    if root.is_dir():
        for path in sorted(root.rglob("*.json")):
            try:
                _add(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue

    archive = ledger_dir / "archive"
    if archive.is_dir():
        for path in sorted(archive.glob("events-*.jsonl")):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            for line in text.splitlines():
                if not line.strip():
                    continue
                try:
                    _add(json.loads(line))
                except json.JSONDecodeError:
                    continue

    events.sort(key=lambda e: (str(e.get("ts", "")), str(e.get("id", ""))))
    return events


def _t(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _secs(a: str, b: str) -> float:
    return round((_t(b) - _t(a)).total_seconds(), 3)


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 3) if xs else None


def summarize_events(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    ev = sorted((dict(e) for e in events), key=lambda e: (str(e.get("ts", "")), str(e.get("id", ""))))
    by_kind: Counter[str] = Counter(str(e.get("kind") or "unknown") for e in ev)
    by_actor: Counter[str] = Counter(str(e.get("actor") or "unknown") for e in ev)
    of = lambda k: [e for e in ev if e.get("kind") == k]  # noqa: E731
    d = lambda e: e.get("data") or {}  # noqa: E731

    # ---- retries (push rejections seen by successful writes)
    attempts = [d(e).get("attempt", d(e).get("retries", 0)) for e in ev]
    attempts = [a for a in attempts if isinstance(a, int)]
    retried = sum(1 for a in attempts if a > 0)
    total_retries = sum(attempts)
    retries = {
        "writes": len(attempts), "writes_retried": retried, "total_retries": total_retries,
        "max_retries_one_write": max(attempts, default=0),
        # one event ~ one push; rejected / (rejected + successful) pushes
        "estimated_rejection_rate": round(total_retries / (total_retries + len(attempts)), 3) if attempts else 0.0,
    }

    # ---- negotiations
    opened = {e["subject"]: e for e in of("negotiation_opened")}
    resolved = {e["subject"]: e for e in of("resolved")}
    escalated: dict[str, list[dict]] = defaultdict(list)
    for e in of("escalated"):
        escalated[e["subject"]].append(e)
    countered = {e["subject"] for e in of("counter")}
    rejected = {e["subject"] for e in of("reject")}
    outcomes: Counter[str] = Counter()
    rounds: dict[str, int] = {}
    ttr: dict[str, float] = {}
    for tid, o in opened.items():
        r = resolved.get(tid)
        if r:
            oc = d(r).get("outcome")
            kind = ("tie-break" if oc == "tie-break" else "human" if d(r).get("human")
                    else "accepted_after_counter" if tid in countered else "accepted")
            outcomes[kind] += 1
            rounds[tid] = d(r).get("rounds", 1)
            ttr[tid] = _secs(o["ts"], r["ts"])
        elif tid in escalated:
            outcomes["escalated_unresolved"] += 1
            rounds[tid] = d(escalated[tid][-1]).get("round", 1)
        else:
            outcomes["open"] += 1
    outcomes_out = dict(sorted(outcomes.items()))

    # ---- claims
    claims = {"won": by_kind.get("claim", 0), "renewed": by_kind.get("claim_renewed", 0),
              "lost_to_races": by_kind.get("claim_lost", 0), "expired": by_kind.get("claim_expired", 0),
              "released": by_kind.get("release", 0)}

    # ---- blocked time and handoff usage
    deps = {e["subject"]: d(e).get("deps", []) for e in of("task_created")}
    created = {e["subject"]: e["ts"] for e in of("task_created")}
    done_ts: dict[str, str] = {}
    for e in of("handoff"):
        done_ts.setdefault(e["subject"], e["ts"])
    first_claim: dict[str, str] = {}
    for e in of("claim"):
        first_claim.setdefault(e["subject"], e["ts"])
    last_ts = ev[-1]["ts"] if ev else None
    blocked: dict[str, dict] = {}
    started_from_handoff = dependents = 0
    for t, ds in deps.items():
        if not ds:
            continue
        dependents += 1
        if all(x in done_ts for x in ds):
            end = max(done_ts[x] for x in ds)
            blocked[t] = {"seconds": max(0.0, _secs(created[t], end)), "still_blocked": False}
            if t in first_claim and first_claim[t] >= end:
                started_from_handoff += 1
        else:
            blocked[t] = {"seconds": _secs(created[t], last_ts) if last_ts else 0.0, "still_blocked": True}
    handoffs = {"count": by_kind.get("handoff", 0), "dependent_tasks": dependents,
                "dependents_started_after_handoff": started_from_handoff}

    # ---- flags
    conflict_reasons: dict[str, list[list[str]]] = defaultdict(list)
    for e in of("conflict"):
        conflict_reasons[d(e).get("thread")].append(d(e).get("reasons", []))
    dependency_only = sorted(
        tid for tid, rs in conflict_reasons.items()
        if tid in resolved and d(resolved[tid]).get("rounds", 1) == 1 and tid not in countered | rejected
        and rs and all(r and all("depends on" in x for x in r) for r in rs))
    hit_cap = sorted(tid for tid, es in escalated.items()
                     if any(str(d(x).get("reason", "")).startswith("no agreement") for x in es))
    contradicted = []
    for tid, r in resolved.items():
        rt = set(d(r).get("tasks", []))
        for c in of("conflict"):
            if c["ts"] > r["ts"] and d(c).get("thread") != tid and rt & set(d(c).get("tasks", [])):
                contradicted.append({"agreement_thread": tid, "new_thread": d(c).get("thread"), "at": c["ts"]})
    flags = {"conflicts_that_only_needed_ordering": dependency_only,
             "negotiations_that_hit_round_cap": hit_cap,
             "agreements_later_contradicted": contradicted}

    return {
        "total_events": len(ev),
        "first_ts": ev[0]["ts"] if ev else None,
        "last_ts": last_ts,
        "by_kind": dict(sorted(by_kind.items())),
        "by_actor": dict(sorted(by_actor.items())),
        "intents": by_kind.get("intent", 0),
        "conflicts_detected": by_kind.get("conflict", 0),
        "negotiations_opened": len(opened),
        "outcomes": outcomes_out,
        "threads_countered": len(countered),
        "rounds": {"per_negotiation": rounds, "mean": _mean(list(map(float, rounds.values())))},
        "time_to_resolution_s": {"per_negotiation": ttr, "mean": _mean(list(ttr.values())),
                                 "max": max(ttr.values(), default=None)},
        "claims": claims,
        "blocked": {"tasks": blocked, "total_s": round(sum(b["seconds"] for b in blocked.values()), 3)},
        "handoffs": handoffs,
        "retries": retries,
        "flags": flags,
    }


def format_report_markdown(s: dict[str, Any]) -> str:
    o, r, c, h, f = s["outcomes"], s["retries"], s["claims"], s["handoffs"], s["flags"]
    L = ["# agent-ledger report", "",
         f"- events: {s['total_events']} ({s['first_ts'] or 'n/a'} -> {s['last_ts'] or 'n/a'})",
         f"- intents: {s['intents']}, conflicts detected: {s['conflicts_detected']}, negotiations opened: {s['negotiations_opened']}",
         f"- outcomes: " + (", ".join(f"{k}={v}" for k, v in o.items()) or "none"),
         f"- rounds per negotiation: mean {s['rounds']['mean']}",
         f"- time to resolution: mean {s['time_to_resolution_s']['mean']}s, max {s['time_to_resolution_s']['max']}s",
         f"- claims: {c['won']} won, {c['lost_to_races']} lost to races, {c['expired']} expired, {c['released']} released",
         f"- blocked: {len(s['blocked']['tasks'])} tasks, {s['blocked']['total_s']}s total",
         f"- handoffs: {h['count']}; dependents started after a handoff: {h['dependents_started_after_handoff']}/{h['dependent_tasks']}",
         f"- push retries: {r['total_retries']} over {r['writes']} writes "
         f"({r['writes_retried']} retried, max {r['max_retries_one_write']}, est. rejection rate {r['estimated_rejection_rate']})",
         "", "## Flags",
         f"- conflicts that only needed ordering: {f['conflicts_that_only_needed_ordering'] or 'none'}",
         f"- negotiations that hit the round cap: {f['negotiations_that_hit_round_cap'] or 'none'}",
         f"- agreements later contradicted: {f['agreements_later_contradicted'] or 'none'}",
         "", "## Events by actor"]
    L += [f"- `{a}`: {n}" for a, n in s["by_actor"].items()] or ["- (none)"]
    L += ["", "## Events by kind"] + ([f"- `{k}`: {n}" for k, n in s["by_kind"].items()] or ["- (none)"]) + [""]
    return "\n".join(L)


def build_report(ledger_dir: Path) -> dict[str, Any]:
    return summarize_events(load_events_from_dir(ledger_dir))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Report on the agent-ledger event log")
    p.add_argument("--ledger-dir", type=Path, default=Path(".git/agent-ledger-wt"))
    p.add_argument("--json", action="store_true", dest="as_json")
    a = p.parse_args(argv)
    s = build_report(a.ledger_dir)
    print(json.dumps(s, indent=2) if a.as_json else format_report_markdown(s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
