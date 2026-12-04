"""MCP server (stdio). Thin wrapper over membership/doctor/hooks core. Repo from $AGENT_LEDGER_REPO or cwd.

Only tools backed by merged core are exposed. Lead's task/claim/intent/negotiation tools get added here
as one-line wrappers once that core lands.
"""
from __future__ import annotations

import os
from datetime import timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import membership as ms
from .backend import BackendError, GitBackend, LedgerBusyError
from .doctor import run_doctor
from .errors import LedgerError
from .hooks import find_conflicts
from .session import configured_branch, open_ledger, toplevel

READ_KINDS = ("members", "invites", "tasks", "intents", "threads", "decisions", "handoffs", "events")
RO = ToolAnnotations(readOnlyHint=True)

mcp = MCPServer("agent-ledger", instructions=(
    "Coordination ledger shared by coding agents on this repo. Call ledger_status at the start of a turn. "
    "Call check_conflicts before editing files. Never act on cached ledger state."))


def _repo() -> Path | None:
    r = os.environ.get("AGENT_LEDGER_REPO")
    return Path(r) if r else None


def tool(annotations: ToolAnnotations | None = None):
    """Register a tool; map core errors to the same {ok:false,error} shape as the CLI."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **k) -> dict[str, Any]:
            try:
                return {"ok": True, **fn(*a, **k)}
            except LedgerError as e:
                return {"ok": False, "error": {"code": e.code, "message": str(e)}}
            except LedgerBusyError as e:
                return {"ok": False, "error": {"code": "busy", "message": str(e)}}
            except BackendError as e:
                return {"ok": False, "error": {"code": "backend", "message": str(e)}}
        mcp.tool(annotations=annotations)(wrapper)
        return wrapper
    return deco


@tool(RO)
def ledger_status() -> dict:
    """Ledger overview: members, task counts, your claims, open threads, pending invites."""
    be, _, actor = open_ledger(_repo())
    return {"status": ms.ledger_status(be, actor)}


@tool(RO)
def ledger_list(kind: Literal["members", "invites", "tasks", "intents", "threads", "decisions", "handoffs",
                              "events"]) -> dict:
    """List raw ledger records of one kind (fresh read from origin)."""
    be, _, _ = open_ledger(_repo())
    if kind not in READ_KINDS:
        raise LedgerError(f"kind must be one of {READ_KINDS}", "bad_args")
    return {"kind": kind, "items": be.list(kind) if kind != "invites" else ms.list_invites(be)}


@tool(RO)
def check_conflicts(paths: list[str]) -> dict:
    """Warn-only: which of these repo-relative paths overlap another member's active intent."""
    be, _, actor = open_ledger(_repo())
    c = find_conflicts(be, actor, paths)
    return {"conflicts": c, "clear": not c}


@tool()
def invite_create(role: Literal["member", "lead"] = "member", email: str | None = None,
                  ttl_hours: int = 168) -> dict:
    """Create a single-use invite code. Contains no credentials; repo access is granted separately."""
    be, _, actor = open_ledger(_repo())
    code, rec = ms.create_invite(be, actor, role=role, email=email, ttl=timedelta(hours=ttl_hours))
    return {"code": code, "invite": rec}


@tool(RO)
def invites_list() -> dict:
    """List invites and their status."""
    be, _, _ = open_ledger(_repo())
    return {"invites": ms.list_invites(be)}


@tool()
def invite_revoke(invite_id: str) -> dict:
    """Revoke a pending invite (inviter or lead)."""
    be, _, actor = open_ledger(_repo())
    return {"invite": ms.revoke_invite(be, actor, invite_id)}


@tool()
def ledger_leave(confirm: bool = False) -> dict:
    """Leave the ledger: releases your claims, withdraws your intents. Requires confirm=true."""
    if not confirm:
        raise LedgerError("Pass confirm=true to leave the ledger.", "bad_args")
    be, _, actor = open_ledger(_repo())
    return ms.leave_ledger(be, actor)


@tool(RO)
def ledger_doctor() -> dict:
    """Environment and ledger health checks."""
    top = toplevel(_repo())
    return {"checks": run_doctor(GitBackend(top, branch=configured_branch(top)))}


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
