"""Validate event files against docs/EVENTS.md. Usage: python scripts/check_events.py <ledger-dir>

Exit 1 and print one line per problem. Used by tests/lead/test_events_contract.py.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
# kind -> required data keys (all kinds also carry `attempt`)
SPEC: dict[str, set[str]] = {
    "configure": set(), "member_joined": {"invited_by"}, "task_created": {"deps"},
    "claim": set(), "claim_renewed": set(), "claim_lost": {"held_by"}, "claim_expired": {"owner"},
    "release": set(), "leave": {"released"}, "key_set": set(), "signing_enabled": {"by"}, "compacted": {"events", "threads", "intents"}, "migrated": {"from", "to"}, "lead_transferred": {"from", "to", "retargeted"}, "intent": set(),
    "conflict": {"with", "thread", "tasks", "reasons"},
    "negotiation_opened": {"participants", "tasks"}, "thread_joined": set(),
    "propose": {"round"}, "accept": {"round"}, "reject": {"round"}, "counter": {"round"},
    "escalated": {"reason", "round"},
    "resolved": {"outcome", "decision", "rounds", "human", "tasks"},
    "handoff": {"unblocked"}, "sweep": set(),
    # membership (dotted names, see EVENTS.md)
    "ledger.init": set(), "invite.create": {"role"}, "invite.revoke": set(),
    "member.join": {"invite"}, "member.leave": set(),
}
FREE_FORM = {"storm"}  # load-test kinds emitted via `event emit`; any data allowed


def check_event(e: dict) -> list[str]:
    errs = []
    for k in ("id", "ts", "actor", "kind", "subject", "data"):
        if k not in e:
            errs.append(f"missing field {k}")
    if errs:
        return errs
    if not TS.match(str(e["ts"])):
        errs.append(f"bad ts {e['ts']!r}")
    if not isinstance(e["data"], dict):
        return errs + ["data is not an object"]
    if not isinstance(e["data"].get("attempt"), int):
        errs.append("data.attempt missing or not int")
    kind = e["kind"]
    if kind in FREE_FORM or kind.startswith("storm"):
        return errs
    if kind not in SPEC:
        return errs + [f"unknown kind {kind!r}"]
    missing = SPEC[kind] - set(e["data"])
    if missing:
        errs.append(f"{kind}: missing data {sorted(missing)}")
    return errs


def check_dir(ledger_dir: Path) -> list[str]:
    out = []
    for p in sorted((ledger_dir / "events").rglob("*.json")):
        try:
            e = json.loads(p.read_text())
        except ValueError:
            out.append(f"{p.name}: not valid JSON")
            continue
        out += [f"{p.name}: {m}" for m in check_event(e)]
    return out


if __name__ == "__main__":
    problems = check_dir(Path(sys.argv[1]))
    print("\n".join(problems) or "ok")
    sys.exit(1 if problems else 0)
