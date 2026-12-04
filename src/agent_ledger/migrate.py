"""Ledger format versioning and migrations.

`ledger.json` carries `version` (missing means 1). This tool understands formats up to FORMAT_VERSION.
- Ledger NEWER than the tool: every operation refuses (LedgerTooNew). We never guess at unknown formats.
- Ledger OLDER than the tool: writes refuse (LedgerOutdated) until the lead runs `agent-ledger migrate`;
  nothing is rewritten behind anyone's back.
- A migration is a function `step(tx) -> None` registered under the version it upgrades FROM. It runs in
  one transaction together with the version bump, so it is atomic and safe to race: a second migrator
  re-reads, sees the new version, and does nothing.

To change the format: bump FORMAT_VERSION, add `MIGRATIONS[old] = step`, add a test, document it in
docs/DESIGN.md. Never edit an existing step after release.
"""
from __future__ import annotations

from typing import Callable

from .backend import Tx, iso
from .errors import LedgerOutdated, LedgerTooNew

FORMAT_VERSION = 1
MIGRATIONS: dict[int, Callable[[Tx], None]] = {}  # N -> step upgrading format N to N+1


def version_of(rec: dict | None) -> int:
    return int((rec or {}).get("version", 1))


def status(rec: dict | None) -> dict:
    v, want = version_of(rec), FORMAT_VERSION
    return {"ledger_version": v, "tool_version": want,
            "state": "too_new" if v > want else "outdated" if v < want else "current"}


def check(rec: dict | None, *, allow_outdated: bool = False) -> None:
    """Raise if this tool must not operate on the ledger. No record at all is fine (ledger not created yet)."""
    if rec is None:
        return
    s = status(rec)
    if s["state"] == "too_new":
        raise LedgerTooNew(f"This ledger is format v{s['ledger_version']}; this agent-ledger understands up to "
                           f"v{s['tool_version']}. Upgrade agent-ledger (uv tool upgrade agent-ledger-git).")
    if s["state"] == "outdated" and not allow_outdated:
        raise LedgerOutdated(f"This ledger is format v{s['ledger_version']}; this agent-ledger expects "
                             f"v{s['tool_version']}. Ask the lead to run `agent-ledger migrate`.")


def migrate_tx(tx: Tx, actor: str, registry: dict[int, Callable[[Tx], None]] | None = None,
               target: int | None = None) -> dict:
    """Upgrade the ledger to `target` (default FORMAT_VERSION) inside the caller's transaction."""
    reg = MIGRATIONS if registry is None else registry
    want = FORMAT_VERSION if target is None else target
    rec = tx.get("ledger", "ledger")
    if rec is None:
        return {"from": None, "to": None, "changed": False}
    check(rec, allow_outdated=True)
    cur = start = version_of(rec)
    if cur > want:
        raise LedgerTooNew(f"ledger is v{cur}, newer than target v{want}")
    while cur < want:
        step = reg.get(cur)
        if step is None:
            raise LedgerOutdated(f"no migration registered from v{cur} to v{cur + 1}")
        step(tx)
        cur += 1
    if cur != start:
        rec = {**tx.get("ledger", "ledger"), "version": cur, "migrated": iso(tx.now)}
        tx.put("ledger", "ledger", rec)
        tx.emit(actor, "migrated", "ledger", {"from": start, "to": cur})
    return {"from": start, "to": cur, "changed": cur != start}
