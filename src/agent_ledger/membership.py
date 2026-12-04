"""Phase 2 core API: init, join, invite, leave, status. Logic lives here; CLI/MCP only wrap it."""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from datetime import timedelta

from .backend import Abort, LedgerBackend, Tx, add_event, iso, new_id, parse_iso
from .errors import (AlreadyInitialized, HandleTaken, InvalidInvite, NotFound, NotInitialized,
                     NotMember, PermissionDenied)

LEDGER_VERSION = 1
ROLES = ("member", "lead")
INVITE_POLICIES = ("members", "lead")
DEFAULT_INVITE_TTL = timedelta(days=7)


@dataclass(frozen=True)
class Actor:
    handle: str


def handle_from_email(email: str) -> str:
    h = re.sub(r"[^a-z0-9-]+", "-", email.split("@")[0].lower()).strip("-")
    return h or "agent"


def valid_handle(h: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", h))


def get_ledger(be: LedgerBackend, allow_outdated: bool = False) -> dict:
    rec = be.read("ledger", "ledger")
    if not rec:
        raise NotInitialized("No ledger on this repo. Run `agent-ledger init` (or `join`).")
    from . import migrate  # refuses a ledger newer than this tool (and older, unless allowed)
    migrate.check(rec, allow_outdated=allow_outdated)
    return rec


def resolve_actor(be: LedgerBackend, email: str, allow_outdated: bool = False) -> Actor:
    """DESIGN 5: handle = members/*.json entry whose email matches git user.email."""
    get_ledger(be, allow_outdated)
    for m in be.list("members"):
        if m.get("email", "").lower() == email.lower():
            return Actor(m["handle"])
    raise NotMember(f"git user.email '{email}' is not a ledger member. Use `agent-ledger join`.")


# ------------------------------------------------------------------ init

def init_ledger(be: LedgerBackend, *, email: str, handle: str | None = None, tool: str = "unknown",
                remote: str, branch: str, invite_policy: str = "members",
                enforcement: str = "warn", ssh_pubkey: str | None = None) -> dict:
    handle = handle or handle_from_email(email)
    if not valid_handle(handle):
        raise HandleTaken(f"Invalid handle '{handle}' (use a-z, 0-9, '-').")
    if invite_policy not in INVITE_POLICIES:
        raise PermissionDenied(f"invite_policy must be one of {INVITE_POLICIES}")

    def fn(tx: Tx) -> dict:
        if tx.read("ledger", "ledger"):
            raise Abort("exists")
        now = be.now()
        ledger = {"id": new_id("L"), "version": LEDGER_VERSION, "created": iso(now), "remote": remote,
                  "branch": branch, "settings": {"invite_policy": invite_policy, "enforcement": enforcement,
                                                 "lead": handle}}
        tx.put("ledger", "ledger", ledger)
        tx.put("members", handle, _member(handle, email, tool, "lead", None, now, ssh_pubkey))
        add_event(tx, now, handle, "ledger.init", ledger["id"])
        return ledger

    try:
        return be.transact(f"init ledger ({handle})", fn)
    except Abort:
        raise AlreadyInitialized("Ledger already initialised. Use `agent-ledger join`.")


def _member(handle, email, tool, role, invited_by, now, ssh_pubkey=None) -> dict:
    m = {"handle": handle, "email": email, "tool": tool, "role": role,
         "last_seen": iso(now), "invited_by": invited_by}
    if ssh_pubkey:  # a PUBLIC key, used by signing.verify_ledger
        m["ssh_pubkey"] = ssh_pubkey
    return m


# ---------------------------------------------------------------- invites

def encode_code(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_code(code: str) -> dict:
    try:
        raw = base64.urlsafe_b64decode(code.strip() + "=" * (-len(code.strip()) % 4))
        p = json.loads(raw)
        need = ("v", "ledger_id", "remote", "branch", "invite_id", "inviter", "expires", "role")
        if not isinstance(p, dict) or p.get("v") != 1 or any(k not in p for k in need):
            raise ValueError
        if not all(isinstance(p[k], str) for k in need if k != "v"):
            raise ValueError
        parse_iso(p["expires"])
        return p
    except Exception:
        raise InvalidInvite()


def create_invite(be: LedgerBackend, actor: Actor, *, role: str = "member", email: str | None = None,
                  ttl: timedelta = DEFAULT_INVITE_TTL) -> tuple[str, dict]:
    if role not in ROLES:
        raise PermissionDenied(f"role must be one of {ROLES}")

    def fn(tx: Tx):
        ledger = tx.read("ledger", "ledger")
        if not ledger:
            raise Abort("noledger")
        me = tx.read("members", actor.handle)
        if not me:
            raise Abort("notmember")
        if ledger["settings"]["invite_policy"] == "lead" and me["role"] != "lead":
            raise Abort("lead")
        if role == "lead" and me["role"] != "lead":
            raise Abort("leadrole")
        now = be.now()
        rec = {"id": new_id("inv"), "inviter": actor.handle, "email": email, "role": role,
               "expires": iso(now + ttl), "status": "pending", "accepted_by": None, "created": iso(now)}
        tx.put("invites", rec["id"], rec)
        add_event(tx, now, actor.handle, "invite.create", rec["id"], {"role": role})
        payload = {"v": 1, "ledger_id": ledger["id"], "remote": ledger["remote"], "branch": ledger["branch"],
                   "invite_id": rec["id"], "inviter": actor.handle, "expires": rec["expires"], "role": role}
        if email:
            payload["email"] = email
        return encode_code(payload), rec

    try:
        return be.transact(f"invite by {actor.handle}", fn)
    except Abort as a:
        raise {"noledger": NotInitialized("No ledger."),
               "notmember": NotMember(f"'{actor.handle}' is not a member."),
               "lead": PermissionDenied("Ledger invite_policy is 'lead': only the lead can invite."),
               "leadrole": PermissionDenied("Only a lead can invite another lead.")}[a.reason]


def join_ledger(be: LedgerBackend, code: str, *, email: str, handle: str | None = None,
                tool: str = "unknown", ssh_pubkey: str | None = None) -> dict:
    """Accept invite. Ledger record is the source of truth; the code is only a pointer."""
    p = decode_code(code)
    handle = handle or handle_from_email(email)
    if not valid_handle(handle):
        raise HandleTaken(f"Invalid handle '{handle}' (use a-z, 0-9, '-').")

    def fn(tx: Tx):
        ledger = tx.read("ledger", "ledger")
        rec = tx.read("invites", p["invite_id"])
        if not ledger or not rec:
            raise Abort("generic")
        # every field of the code must match the record: otherwise forged
        if (ledger["id"] != p["ledger_id"] or rec["inviter"] != p["inviter"] or rec["role"] != p["role"]
                or rec["expires"] != p["expires"] or (rec.get("email") or None) != (p.get("email") or None)
                or ledger["branch"] != p["branch"]):
            raise Abort("generic")
        # authentic code from here on: specific, helpful reasons are safe
        if rec["status"] == "accepted":
            raise Abort("used")
        if rec["status"] == "revoked":
            raise Abort("revoked")
        now = be.now()
        if rec["status"] != "pending" or parse_iso(rec["expires"]) <= now:
            raise Abort("expired")
        if rec.get("email") and rec["email"].lower() != email.lower():
            raise Abort("email")
        if tx.read("members", handle):
            raise Abort("handle")
        rec.update(status="accepted", accepted_by=handle, accepted_at=iso(now))
        tx.put("invites", rec["id"], rec)
        m = _member(handle, email, tool, rec["role"], rec["inviter"], now, ssh_pubkey)
        tx.put("members", handle, m)
        add_event(tx, now, handle, "member.join", handle, {"invite": rec["id"]})
        return m

    try:
        return be.transact(f"join {handle}", fn)
    except Abort as a:
        msgs = {"used": "This invite was already used.", "revoked": "This invite was revoked.",
                "expired": "This invite has expired.", "email": "This invite is for a different email address.",
                "handle": None}
        if a.reason == "handle":
            raise HandleTaken(f"Handle '{handle}' is taken. Pass --handle.")
        raise InvalidInvite(msgs.get(a.reason))


def list_invites(be: LedgerBackend) -> list[dict]:
    get_ledger(be)
    now = be.now()
    out = []
    for r in be.list("invites"):
        r = dict(r)
        if r["status"] == "pending" and parse_iso(r["expires"]) <= now:
            r["status"] = "expired"  # evaluated at read time (DESIGN 3)
        out.append(r)
    return sorted(out, key=lambda r: r.get("created", ""))


def revoke_invite(be: LedgerBackend, actor: Actor, invite_id: str) -> dict:
    def fn(tx: Tx):
        rec = tx.read("invites", invite_id)
        me = tx.read("members", actor.handle)
        if not me:
            raise Abort("notmember")
        if not rec:
            raise Abort("nf")
        if rec["inviter"] != actor.handle and me["role"] != "lead":
            raise Abort("perm")
        if rec["status"] != "pending":
            raise Abort("notpending")
        rec["status"] = "revoked"
        tx.put("invites", invite_id, rec)
        add_event(tx, be.now(), actor.handle, "invite.revoke", invite_id)
        return rec

    try:
        return be.transact(f"revoke {invite_id}", fn)
    except Abort as a:
        raise {"notmember": NotMember("Not a member."), "nf": NotFound(f"No invite '{invite_id}'."),
               "perm": PermissionDenied("Only the inviter or the lead can revoke."),
               "notpending": PermissionDenied("Invite is not pending.")}[a.reason]


# ------------------------------------------------------------------ leave

def leave_ledger(be: LedgerBackend, actor: Actor) -> dict:
    """Remove member; release their claims; withdraw their active intents. One commit."""
    def fn(tx: Tx):
        me = tx.read("members", actor.handle)
        if not me:
            raise Abort("notmember")
        ledger = tx.read("ledger", "ledger")
        if ledger["settings"].get("lead") == actor.handle:
            others = [m for m in tx.list("members") if m["handle"] != actor.handle and m["role"] == "lead"]
            if not others:
                raise Abort("lastlead")
        now = be.now()
        released, withdrawn = [], []
        for t in tx.list("tasks"):
            c = t.get("claim")
            if c and c.get("owner") == actor.handle and t.get("status") in ("claimed", "in_progress"):
                t["claim"], t["status"] = None, "open"
                tx.put("tasks", t["id"], t)
                released.append(t["id"])
        for i in tx.list("intents"):
            if i.get("owner") == actor.handle and i.get("status", "active") == "active":
                i["status"] = "withdrawn"
                tx.put("intents", i["id"], i)
                withdrawn.append(i["id"])
        tx.delete("members", actor.handle)
        add_event(tx, now, actor.handle, "member.leave", actor.handle,
                  {"released_tasks": released, "withdrawn_intents": withdrawn})
        return {"handle": actor.handle, "released_tasks": released, "withdrawn_intents": withdrawn}

    try:
        return be.transact(f"leave {actor.handle}", fn)
    except Abort as a:
        raise {"notmember": NotMember("Not a member."),
               "lastlead": PermissionDenied("You are the only lead. Invite another lead first.")}[a.reason]


# ----------------------------------------------------------------- status

def ledger_status(be: LedgerBackend, actor: Actor | None) -> dict:
    ledger = get_ledger(be)
    now = be.now()
    tasks = be.list("tasks")

    def eff(t: dict) -> str:
        c = t.get("claim")
        if c and c.get("expires") and parse_iso(c["expires"]) <= now and t["status"] in ("claimed", "in_progress"):
            return "open"
        return t["status"]

    by: dict[str, int] = {}
    for t in tasks:
        by[eff(t)] = by.get(eff(t), 0) + 1
    done = {t["id"] for t in tasks if t["status"] == "done"}
    blocked = sum(1 for t in tasks if eff(t) == "open" and any(d not in done for d in t.get("deps", [])))
    threads = [t for t in be.list("threads") if t.get("status") == "open"]
    esc = [t for t in be.list("threads") if t.get("status") == "escalated"]
    return {
        "ledger_id": ledger["id"], "remote": ledger["remote"], "branch": ledger["branch"],
        "settings": ledger["settings"], "you": actor.handle if actor else None,
        "members": [{k: m.get(k) for k in ("handle", "tool", "role", "last_seen")} for m in be.list("members")],
        "tasks": {"total": len(tasks), "by_status": by, "blocked": blocked},
        "my_claims": [t["id"] for t in tasks if actor and (t.get("claim") or {}).get("owner") == actor.handle
                      and eff(t) in ("claimed", "in_progress")],
        "active_intents": sum(1 for i in be.list("intents") if i.get("status", "active") == "active"),
        "open_threads": len(threads), "escalated_threads": len(esc),
        "pending_invites": sum(1 for r in list_invites(be) if r["status"] == "pending"),
    }
