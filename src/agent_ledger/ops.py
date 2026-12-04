"""Core operations shared by CLI and MCP: one function per capability, returns plain dicts.

Both front-ends call these; no logic lives in cli.py / mcp_server.py.
"""
from __future__ import annotations

import json
from pathlib import Path

from .core import Ledger
from .errors import LedgerError
from .session import open_ledger


def _csv(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [x.strip() for item in v for x in str(item).split(",") if x.strip()]
    return [x.strip() for x in str(v).split(",") if x.strip()]


def _json(v, what: str):
    if v is None or isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except ValueError:
        raise LedgerError(f"{what} must be valid JSON", "bad_args")


def ledger(repo: Path | None) -> Ledger:
    be, _, actor = open_ledger(repo)
    return Ledger(be, actor.handle)


def task_create(repo, id, title, deps=None):
    return {"task": ledger(repo).create_task(id, title, _csv(deps))}


def task_claim(repo, id, ttl_s=None):
    t = ledger(repo).claim(id, ttl_s)
    return {"task": t, "status": t["status"]}


def task_release(repo, id):
    t = ledger(repo).release(id)
    return {"task": t, "status": t["status"]}


def task_list(repo):
    L = ledger(repo)
    return {"tasks": L.board()["tasks"]}


def intent_post(repo, task, touch_paths=None, touch_interfaces=None, avoid_paths=None, ttl_s=None):
    L = ledger(repo)
    r = L.post_intent(task, _csv(touch_paths), _csv(touch_interfaces), _csv(avoid_paths), ttl_s)
    return {"intent": r["intent"], "conflicts": r["conflicts"], "thread": r["thread"],
            "thread_id": r["thread"]["id"] if r["thread"] else None}


def check_conflicts(repo, paths=None, interfaces=None, task=""):
    c = ledger(repo).check_conflicts(_csv(paths), _csv(interfaces), task)
    return {"conflicts": c, "clear": not c}


def thread_show(repo, thread):
    th = ledger(repo).thread(thread)
    if not th:
        raise LedgerError(f"thread {thread} not found", "not_found")
    return {"thread": th}


def threads_list(repo, status=None):
    return {"threads": ledger(repo).threads(status)}


def propose(repo, thread, plan, rationale, scope_change=False, interface_change=False):
    th = ledger(repo).propose(thread, _json(plan, "plan") or {}, rationale,
                              {"scope_change": scope_change, "interface_change": interface_change})
    return {"thread": th, "status": th["status"], "rev": (th["proposal"] or {}).get("rev")}


def respond(repo, thread, type, rev, rationale="", plan=None, scope_change=False, interface_change=False):
    th = ledger(repo).respond(thread, type, rationale, rev, _json(plan, "plan"),
                              {"scope_change": scope_change, "interface_change": interface_change})
    return {"thread": th, "status": th["status"], "rev": (th["proposal"] or {}).get("rev")}


def escalate(repo, thread, reason):
    th = ledger(repo).escalate(thread, reason)
    return {"thread": th, "status": th["status"]}


def resolve(repo, thread, outcome, rationale, plan=None):
    return {"decision": ledger(repo).resolve_human(thread, outcome, rationale, _json(plan, "plan"))}


def tiebreak(repo, thread, force=False):
    return {"decision": ledger(repo).tiebreak(thread, force)}


def handoff(repo, task, summary, contracts=None, gotchas=None, followups=None):
    return ledger(repo).handoff(task, summary, list(contracts or []), list(gotchas or []), list(followups or []))


def sync(repo):
    L = ledger(repo)
    L.b.sync()
    res = L.sweep()
    return {"sweep": res, "board": {k: v for k, v in L.board().items() if k in ("ready", "decisions")}}


def board(repo):
    return {"board": ledger(repo).board()}


def decisions(repo):
    return {"decisions": ledger(repo).decisions()}


def report(repo):
    from .report import summarize_events
    L = ledger(repo)
    return summarize_events(L.events())


def event_emit(repo, kind, subject, data=None):
    L = ledger(repo)
    L.b.transact(f"event {kind}", lambda tx: tx.emit(L.me, kind, subject, _json(data, "data") or {}))
    return {"emitted": {"kind": kind, "subject": subject}}
