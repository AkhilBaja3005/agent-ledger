"""Ledger core: tasks, claims, intents, conflicts, negotiation, decisions, handoffs.

Each public method is ONE backend transaction (read fresh -> check -> write -> push).
The actor is fixed at construction: an agent can never act for another handle.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta

from . import compact as _compact
from . import migrate as _migrate
from .backend import LedgerBackend, Tx, iso, parse
from .overlap import files_vs_intents, paths_overlap  # noqa: F401
from .errors import (AuthorityError, ClaimLost, InvalidStateError, NotFoundError,
                     StaleStateError)

MAX_TITLE = 500
DEFAULTS = {
    "lead": None,
    "round_cap": 3,
    "thread_ttl_s": 1800,       # open thread with no activity -> escalate
    "escalation_ttl_s": 3600,   # escalated with no human answer -> tie-break
    "claim_ttl_s": 4 * 3600,
    "intent_ttl_s": 4 * 3600,
}


def _hid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"




def _active(rec: dict, now) -> bool:
    return rec.get("status") == "active" and parse(rec["expires"]) > now


class Ledger:
    def __init__(self, backend: LedgerBackend, handle: str):
        self.b = backend
        self.me = handle

    # ------------------------------------------------------------ helpers
    def settings(self, tx: Tx) -> dict:
        rec = tx.get("ledger", "ledger") or {}
        out = {**DEFAULTS, **rec.get("settings", {})}
        if not out.get("lead"):
            out["lead"] = next((m["handle"] for m in tx.list("members") if m.get("role") == "lead"), None)
        return out

    def _member(self, tx: Tx, *, allow_outdated: bool = False) -> dict:
        _migrate.check(tx.get("ledger", "ledger"), allow_outdated=allow_outdated)
        m = tx.get("members", self.me)
        if not m:
            raise AuthorityError(f"{self.me} is not a member of this ledger")
        return m

    def _task(self, tx: Tx, task: str) -> dict:
        t = tx.get("tasks", task)
        if not t:
            raise NotFoundError(f"task {task} not found")
        return self._expire_claim(t, tx)

    @staticmethod
    def _expire_claim(t: dict, tx: Tx) -> dict:
        c = t.get("claim")
        if c and parse(c["expires"]) <= tx.now:
            t = {**t, "claim": None, "status": "open" if t["status"] in ("claimed", "in_progress") else t["status"]}
        return t

    def _blocked_by(self, tx: Tx, t: dict) -> list[str]:
        out = []
        for d in t.get("deps", []):
            dt = tx.get("tasks", d)
            if not dt or dt["status"] != "done":
                out.append(d)
        return out

    # ------------------------------------------------------------ admin
    def configure(self, **kw) -> dict:
        def fn(tx):
            rec = tx.get("ledger", "ledger") or {"id": "L-local", "version": 1, "settings": {}}
            rec["settings"] = {**rec.get("settings", {}), **kw}
            tx.put("ledger", "ledger", rec)
            tx.emit(self.me, "configure", "ledger", kw)
            return rec["settings"]
        return self.b.transact("configure", fn)

    def transfer_lead(self, new_handle: str) -> dict:
        """Hand the lead role to an existing member. Only the current lead may call it. Escalated threads that
        targeted the old lead retarget to the new one. One transaction, one `lead_transferred` event."""
        def fn(tx):
            self._member(tx)
            old = self.settings(tx)["lead"]
            if self.me != old:
                raise AuthorityError(f"only the current lead ({old}) can transfer the lead role")
            new = tx.get("members", new_handle)
            if not new:
                raise NotFoundError(f"{new_handle} is not a member of this ledger")
            if new_handle == old:
                raise InvalidStateError(f"{new_handle} is already the lead")
            rec = tx.get("ledger", "ledger") or {"id": "L-local", "version": 1, "settings": {}}
            rec["settings"] = {**rec.get("settings", {}), "lead": new_handle}
            tx.put("ledger", "ledger", rec)
            tx.put("members", old, {**tx.get("members", old), "role": "member"})
            tx.put("members", new_handle, {**new, "role": "lead"})
            moved = []
            for th in tx.list("threads"):
                if th["status"] == "escalated" and old in th.get("escalated_to", []):
                    th["escalated_to"] = [new_handle if h == old else h for h in th["escalated_to"]]
                    th["updated"] = iso(tx.now)
                    tx.put("threads", th["id"], th)
                    moved.append(th["id"])
            tx.emit(self.me, "lead_transferred", "ledger", {"from": old, "to": new_handle, "retargeted": moved})
            return {"from": old, "to": new_handle, "retargeted": moved}
        return self.b.transact(f"lead {self.me} -> {new_handle}", fn)

    def add_member(self, email: str = "", role: str = "member", tool: str = "cli",
                   invited_by: str | None = None, ssh_pubkey: str | None = None) -> dict:
        """Minimal registration (Phase 2 `join` wraps this with invites)."""
        def fn(tx):
            m = tx.get("members", self.me) or {
                "handle": self.me, "email": email, "tool": tool, "role": role,
                "invited_by": invited_by, "joined": iso(tx.now)}
            if ssh_pubkey:
                m["ssh_pubkey"] = ssh_pubkey.strip()
            m["last_seen"] = iso(tx.now)
            tx.put("members", self.me, m)
            tx.emit(self.me, "member_joined", self.me, {"invited_by": invited_by})
            return m
        return self.b.transact(f"member {self.me}", fn)

    def set_pubkey(self, pubkey: str) -> dict:
        """Register my SSH public key (used by signing.verify_ledger). Key text is not put in events."""
        def fn(tx):
            m = self._member(tx)
            m = {**m, "ssh_pubkey": pubkey.strip()}
            tx.put("members", self.me, m)
            tx.emit(self.me, "key_set", self.me)
            return m
        return self.b.transact(f"key {self.me}", fn)

    def enable_signing(self, pubkey: str | None = None) -> dict:
        """Lead only. Mark the point where signed commits start: `verify` treats history before this commit as
        known-unsigned and checks this commit (it must be signed by a lead key) and everything after it. Pass
        `pubkey` to register the lead's key in the same commit. Idempotent."""
        def fn(tx):
            m = self._member(tx)
            if self.me != self.settings(tx)["lead"]:
                raise AuthorityError("only the lead can enable signing on an existing ledger")
            rec = tx.get("ledger", "ledger") or {"id": "L-local", "version": 1, "settings": {}}
            if rec.get("signing_start"):
                return rec["signing_start"]
            key = (pubkey or m.get("ssh_pubkey") or "").strip()
            if not key:
                raise InvalidStateError("the lead needs a registered ssh public key (pass pubkey)")
            tx.put("members", self.me, {**m, "ssh_pubkey": key})
            rec["signing_start"] = {"by": self.me, "ts": iso(tx.now)}
            tx.put("ledger", "ledger", rec)
            tx.emit(self.me, "signing_enabled", "ledger", {"by": self.me})
            return rec["signing_start"]
        return self.b.transact("enable signing", fn)

    def create_task(self, id: str, title: str, deps: list[str] | None = None) -> dict:
        if len(title) > MAX_TITLE:
            raise InvalidStateError(f"task title too long ({len(title)} chars, max {MAX_TITLE})")

        def fn(tx):
            self._member(tx)
            if tx.get("tasks", id):
                return tx.get("tasks", id)  # idempotent
            t = {"id": id, "title": title, "deps": deps or [], "status": "open",
                 "claim": None, "handoff": None, "created_by": self.me}
            tx.put("tasks", id, t)
            tx.emit(self.me, "task_created", id, {"deps": deps or []})
            return t
        return self.b.transact(f"task {id}", fn)

    # ------------------------------------------------------------ claims
    def claim(self, task: str, ttl_s: int | None = None) -> dict:
        """Atomic via push rejection. Raises ClaimLost if another live claim exists."""
        def fn(tx):
            self._member(tx)
            t = self._task(tx, task)
            if t["status"] == "done":
                raise InvalidStateError(f"{task} is already done")
            c = t.get("claim")
            if c and c["owner"] != self.me:
                raise ClaimLost(task, c["owner"])
            ttl = ttl_s or self.settings(tx)["claim_ttl_s"]
            ts = c["ts"] if c else iso(tx.now)  # renewing keeps original timestamp
            t = {**t, "status": "claimed",
                 "claim": {"owner": self.me, "ts": ts, "expires": iso(tx.now + timedelta(seconds=ttl))}}
            tx.put("tasks", task, t)
            tx.emit(self.me, "claim_renewed" if c else "claim", task)
            return t
        try:
            return self.b.transact(f"claim {task} by {self.me}", fn)
        except ClaimLost as e:
            self._note("claim_lost", task, {"held_by": e.owner})
            raise

    def release(self, task: str) -> dict:
        def fn(tx):
            self._member(tx)
            t = self._task(tx, task)
            c = t.get("claim")
            if c and c["owner"] != self.me:
                raise AuthorityError(f"{task} is claimed by {c['owner']}, not {self.me}")
            t = {**t, "claim": None, "status": "open" if t["status"] != "done" else "done"}
            tx.put("tasks", task, t)
            tx.emit(self.me, "release", task)
            return t
        return self.b.transact(f"release {task}", fn)

    def leave(self) -> list[str]:
        """Release all my claims and withdraw my intents."""
        def fn(tx):
            freed = []
            for t in tx.list("tasks"):
                c = t.get("claim")
                if c and c["owner"] == self.me:
                    tx.put("tasks", t["id"], {**t, "claim": None, "status": "open"})
                    freed.append(t["id"])
            for i in tx.list("intents"):
                if i["owner"] == self.me and i["status"] == "active":
                    tx.put("intents", i["id"], {**i, "status": "withdrawn"})
            tx.emit(self.me, "leave", self.me, {"released": freed})
            return freed
        return self.b.transact(f"leave {self.me}", fn)

    def _note(self, kind: str, subject: str, data: dict) -> None:
        """Best-effort event after a rolled-back transaction (e.g. lost claim)."""
        try:
            self.b.transact(kind, lambda tx: tx.emit(self.me, kind, subject, data))
        except Exception:
            pass

    # ------------------------------------------------------------ intents & conflicts
    def _overlaps(self, tx: Tx, mine: dict) -> list[dict]:
        out = []
        for o in tx.list("intents"):
            if o["owner"] == self.me or not _active(o, tx.now) or o["id"] == mine["id"]:
                continue
            reasons = []
            for p in mine["touch_paths"]:
                for q in o["touch_paths"]:
                    if paths_overlap(p, q):
                        reasons.append(f"path {p} ~ {q}")
            for p in mine["touch_paths"]:
                for q in o.get("avoid_paths", []):
                    pass  # avoid_paths are declarations, informational only
            shared = set(mine["touch_interfaces"]) & set(o["touch_interfaces"])
            reasons += [f"interface {i}" for i in sorted(shared)]
            mt, ot = tx.get("tasks", mine["task"]) or {}, tx.get("tasks", o["task"]) or {}
            if o["task"] in mt.get("deps", []):
                reasons.append(f"{mine['task']} depends on {o['task']}")
            if mine["task"] in ot.get("deps", []):
                reasons.append(f"{o['task']} depends on {mine['task']}")
            if reasons:
                out.append({"intent": o["id"], "owner": o["owner"], "task": o["task"], "reasons": reasons})
        return out

    def check_conflicts(self, touch_paths=(), touch_interfaces=(), task: str = "") -> list[dict]:
        tx = self.b.read_tx()
        mine = {"id": "-", "task": task, "touch_paths": list(touch_paths),
                "touch_interfaces": list(touch_interfaces)}
        return self._overlaps(tx, mine)

    def post_intent(self, task: str, touch_paths=(), touch_interfaces=(), avoid_paths=(),
                    ttl_s: int | None = None) -> dict:
        """Post intent. If it overlaps a peer's, open (or join) a negotiation thread."""
        def fn(tx):
            self._member(tx)
            t = self._task(tx, task)
            c = t.get("claim")
            if not c or c["owner"] != self.me:
                raise AuthorityError(f"claim {task} before posting intent")
            s = self.settings(tx)
            ttl = ttl_s or s["intent_ttl_s"]
            # supersede my previous active intent on this task
            for i in tx.list("intents"):
                if i["owner"] == self.me and i["task"] == task and i["status"] == "active":
                    tx.put("intents", i["id"], {**i, "status": "withdrawn"})
            intent = {"id": _hid("int"), "task": task, "owner": self.me,
                      "touch_paths": list(touch_paths), "touch_interfaces": list(touch_interfaces),
                      "avoid_paths": list(avoid_paths), "created": iso(tx.now),
                      "expires": iso(tx.now + timedelta(seconds=ttl)), "status": "active"}
            tx.put("intents", intent["id"], intent)
            tx.emit(self.me, "intent", task)
            conflicts = self._overlaps(tx, intent)
            thread = None
            if conflicts:
                peers = {c_["owner"] for c_ in conflicts}
                tasks = {task} | {c_["task"] for c_ in conflicts}
                thread = self._open_or_join(tx, peers, tasks, conflicts)
                tx.emit(self.me, "conflict", task, {"with": sorted(peers), "thread": thread["id"],
                                                     "tasks": sorted(tasks),
                                                     "reasons": [r for c_ in conflicts for r in c_["reasons"]]})
            return {"intent": intent, "conflicts": conflicts, "thread": thread}
        return self.b.transact(f"intent {task} by {self.me}", fn)

    def _open_or_join(self, tx: Tx, peers: set, tasks: set, conflicts: list) -> dict:
        parts = peers | {self.me}
        for th in tx.list("threads"):
            if th["status"] == "open" and parts & set(th["participants"]):
                th["participants"] = sorted(set(th["participants"]) | parts)
                th["tasks"] = sorted(set(th["tasks"]) | tasks)
                th["updated"] = iso(tx.now)
                th["proposal"] = th["proposal"] and {**th["proposal"], "stale": True}
                self._msg(th, tx, "joined", self.me, "joined with new overlapping intent", tasks=sorted(tasks))
                tx.put("threads", th["id"], th)
                tx.emit(self.me, "thread_joined", th["id"])
                return th
        th = {"id": _hid("thr"), "participants": sorted(parts), "tasks": sorted(tasks),
              "status": "open", "round": 1, "messages": [], "proposal": None,
              "created": iso(tx.now), "updated": iso(tx.now),
              "reasons": [r for c_ in conflicts for r in c_["reasons"]]}
        tx.put("threads", th["id"], th)
        tx.emit(self.me, "negotiation_opened", th["id"], {"participants": th["participants"], "tasks": th["tasks"]})
        return th

    # ------------------------------------------------------------ negotiation
    @staticmethod
    def _msg(th: dict, tx: Tx, type_: str, author: str, rationale: str, **extra) -> dict:
        m = {"id": _hid("msg"), "type": type_, "author": author, "ts": iso(tx.now),
             "round": th["round"], "refs": th["tasks"], "rationale": rationale[:500], **extra}
        th["messages"].append(m)
        return m

    def _thread(self, tx: Tx, tid: str, *, need_open=True) -> dict:
        th = tx.get("threads", tid)
        if not th:
            raise NotFoundError(f"thread {tid} not found")
        if self.me not in th["participants"]:
            raise AuthorityError(f"{self.me} is not a participant of {tid}")
        if need_open and th["status"] != "open":
            raise InvalidStateError(f"thread {tid} is {th['status']}")
        return th

    @staticmethod
    def _rev(author: str, rnd: int, plan: dict, flags: dict) -> str:
        blob = json.dumps([author, rnd, plan, flags], sort_keys=True)
        return hashlib.sha1(blob.encode()).hexdigest()[:10]

    def _escalate(self, th: dict, tx: Tx, reason: str, author: str | None = None) -> None:
        s = self.settings(tx)
        to = [s["lead"]] if s["lead"] else list(th["participants"])
        th["status"] = "escalated"
        th["escalated_to"] = to
        th["escalated_at"] = iso(tx.now)
        th["proposal"] = None
        self._msg(th, tx, "escalate", author or self.me, reason, to=to)
        th["updated"] = iso(tx.now)
        tx.emit(author or self.me, "escalated", th["id"], {"reason": reason, "round": th["round"]})

    def _new_proposal(self, th, tx, plan, flags, rationale, type_):
        flags = {"scope_change": bool(flags.get("scope_change")),
                 "interface_change": bool(flags.get("interface_change"))}
        self._msg(th, tx, type_, self.me, rationale, plan=plan, flags=flags)
        if flags["scope_change"] or flags["interface_change"]:
            self._escalate(th, tx, "scope/interface change needs a human", author="system")
            return
        th["proposal"] = {"rev": self._rev(self.me, th["round"], plan, flags), "author": self.me,
                          "round": th["round"], "plan": plan, "flags": flags, "accepts": [self.me]}
        self._maybe_resolve(th, tx)

    def propose(self, thread: str, plan: dict, rationale: str, flags: dict | None = None) -> dict:
        def fn(tx):
            self._member(tx)
            th = self._thread(tx, thread)
            if th["proposal"] and not th["proposal"].get("stale"):
                raise InvalidStateError("a proposal is open; respond or counter")
            self._new_proposal(th, tx, plan, flags or {}, rationale, "propose")
            th["updated"] = iso(tx.now)
            tx.put("threads", th["id"], th)
            tx.emit(self.me, "propose", th["id"], {"round": th["round"]})
            return th
        return self.b.transact(f"propose {thread}", fn)

    def respond(self, thread: str, type: str, rationale: str, expect_rev: str,
                plan: dict | None = None, flags: dict | None = None) -> dict:
        """type: accept | reject | counter. `expect_rev` is the proposal rev the caller saw;
        if the proposal changed meanwhile, raise StaleStateError (re-read and decide again)."""
        if type not in ("accept", "reject", "counter"):
            raise InvalidStateError(f"bad response type {type}")

        def fn(tx):
            self._member(tx)
            th = self._thread(tx, thread)
            p = th["proposal"]
            if not p or p.get("stale") or p["rev"] != expect_rev:
                raise StaleStateError(f"proposal changed (now {p and p['rev']}); re-read thread {thread}")
            cap = self.settings(tx)["round_cap"]
            if type == "accept":
                if self.me in p["accepts"]:
                    return th
                p["accepts"].append(self.me)
                self._msg(th, tx, "accept", self.me, rationale, proposal=p["rev"])
                self._maybe_resolve(th, tx)
            else:
                self._msg(th, tx, type, self.me, rationale, proposal=p["rev"],
                          **({"plan": plan, "flags": flags or {}} if type == "counter" else {}))
                th["round"] += 1
                th["proposal"] = None
                if th["round"] > cap:
                    self._escalate(th, tx, f"no agreement after {cap} rounds")
                elif type == "counter":
                    if plan is None:
                        raise InvalidStateError("counter needs a plan")
                    # re-use the counter message already recorded; build the proposal
                    flags_ = {"scope_change": bool((flags or {}).get("scope_change")),
                              "interface_change": bool((flags or {}).get("interface_change"))}
                    if flags_["scope_change"] or flags_["interface_change"]:
                        self._escalate(th, tx, "scope/interface change needs a human", author="system")
                    else:
                        th["proposal"] = {"rev": self._rev(self.me, th["round"], plan, flags_),
                                          "author": self.me, "round": th["round"], "plan": plan,
                                          "flags": flags_, "accepts": [self.me]}
                        self._maybe_resolve(th, tx)
            th["updated"] = iso(tx.now)
            tx.put("threads", th["id"], th)
            tx.emit(self.me, type, th["id"], {"round": th["round"]})
            return th
        return self.b.transact(f"{type} {thread}", fn)

    def escalate(self, thread: str, reason: str) -> dict:
        def fn(tx):
            self._member(tx)
            th = self._thread(tx, thread)
            self._escalate(th, tx, reason)
            tx.put("threads", th["id"], th)
            return th
        return self.b.transact(f"escalate {thread}", fn)

    def _maybe_resolve(self, th: dict, tx: Tx) -> None:
        p = th["proposal"]
        if p and set(p["accepts"]) >= set(th["participants"]):
            self._resolve(th, tx, "accepted", p["plan"], p["accepts"], humans=False)

    def _apply_plan(self, tx: Tx, plan: dict) -> None:
        for task, step in (plan or {}).items():
            t = tx.get("tasks", task)
            if not t:
                continue
            if step.get("action") == "defer":
                until = step.get("until")
                if until and until not in t["deps"]:
                    t["deps"] = t["deps"] + [until]
                tx.put("tasks", task, t)
                for i in tx.list("intents"):
                    if i["task"] == task and i["status"] == "active":
                        tx.put("intents", i["id"], {**i, "status": "deferred"})

    def _resolve(self, th: dict, tx: Tx, outcome: str, plan: dict | None, agreed: list,
                 humans: bool, rationale: str = "") -> dict:
        self._apply_plan(tx, plan or {})
        alts = [{"by": m["author"], "type": m["type"], "plan": m.get("plan"), "why": m["rationale"]}
                for m in th["messages"] if m["type"] in ("propose", "counter", "reject")]
        why = rationale or "; ".join(m["rationale"] for m in th["messages"] if m["type"] in ("propose", "accept", "counter"))
        did = _hid("dec")
        rec = {"id": did, "thread": th["id"], "outcome": outcome, "rationale": why,
               "alternatives": alts, "affected_tasks": th["tasks"], "plan": plan or {},
               "participants": [{"handle": h, "email": (tx.get("members", h) or {}).get("email"),
                                 "agreed": h in agreed} for h in th["participants"]],
               "decided_by_human": humans, "ts": iso(tx.now), "rounds": th["round"]}
        tx.put("decisions", did, rec)
        tx.put_text(f"decisions/{did}.md", self._decision_md(rec))
        th["status"] = "resolved"
        th["decision"] = did
        th["proposal"] = None
        th["resolved"] = iso(tx.now)
        tx.emit(self.me, "resolved", th["id"], {"outcome": outcome, "decision": did, "rounds": th["round"],
                                                "human": humans, "tasks": th["tasks"]})
        return rec

    @staticmethod
    def _decision_md(r: dict) -> str:
        lines = [f"# Decision {r['id']}", "", f"- thread: {r['thread']}", f"- outcome: {r['outcome']}",
                 f"- rounds: {r['rounds']}", f"- decided by human: {r['decided_by_human']}",
                 f"- affected tasks: {', '.join(r['affected_tasks'])}", "",
                 "## Rationale", r["rationale"] or "(none)", "", "## Plan", "```json",
                 json.dumps(r["plan"], indent=2, sort_keys=True), "```", "", "## Participants"]
        lines += [f"- {p['handle']} <{p['email'] or '?'}> agreed={p['agreed']}" for p in r["participants"]]
        lines += ["", "## Alternatives considered"]
        lines += [f"- {a['by']} ({a['type']}): {a['why']}" for a in r["alternatives"]] or ["- none"]
        return "\n".join(lines) + "\n"

    def resolve_human(self, thread: str, outcome: str, rationale: str, plan: dict | None = None) -> dict:
        """Human decision on an escalated thread. Only the lead or an escalation target may use it."""
        def fn(tx):
            self._member(tx)
            th = tx.get("threads", thread)
            if not th:
                raise NotFoundError(f"thread {thread} not found")
            if th["status"] != "escalated":
                raise InvalidStateError(f"thread {thread} is {th['status']}, not escalated")
            s = self.settings(tx)
            if self.me != s["lead"] and self.me not in th.get("escalated_to", []):
                raise AuthorityError(f"{self.me} may not resolve {thread}")
            rec = self._resolve(th, tx, outcome, plan, [self.me], humans=True, rationale=rationale)
            tx.put("threads", th["id"], th)
            return rec
        return self.b.transact(f"resolve {thread}", fn)

    def tiebreak(self, thread: str, force: bool = False) -> dict:
        """Deterministic: earliest claim timestamp wins; equal -> lowest handle."""
        def fn(tx):
            self._member(tx)
            th = tx.get("threads", thread)
            if not th:
                raise NotFoundError(f"thread {thread} not found")
            if th["status"] not in ("escalated", "open"):
                raise InvalidStateError(f"thread {thread} is {th['status']}")
            if not force:
                if th["status"] != "escalated":
                    raise InvalidStateError("tie-break only after escalation")
                due = parse(th["escalated_at"]) + timedelta(seconds=self.settings(tx)["escalation_ttl_s"])
                if tx.now < due:
                    raise InvalidStateError(f"humans still have until {iso(due)}")
            cands = []
            for tid in th["tasks"]:
                t = tx.get("tasks", tid)
                if not t:
                    continue
                owner = (t.get("claim") or {}).get("owner")
                ts = (t.get("claim") or {}).get("ts")
                if owner in th["participants"]:
                    cands.append((ts, owner, tid))
                else:  # claim expired: fall back to intent creation time
                    for i in tx.list("intents"):
                        if i["task"] == tid and i["owner"] in th["participants"]:
                            cands.append((i["created"], i["owner"], tid))
            if not cands:
                raise InvalidStateError("no candidates to tie-break")
            ts, winner, wtask = min(cands)
            plan = {}
            for _, owner, tid in cands:
                if tid != wtask:
                    plan[tid] = {"action": "defer", "until": wtask, "owner": owner}
            why = f"tie-break: {winner} wins {wtask} (earliest claim {ts}; ties -> lowest handle)"
            rec = self._resolve(th, tx, "tie-break", plan, [], humans=False, rationale=why)
            tx.put("threads", th["id"], th)
            return rec
        return self.b.transact(f"tiebreak {thread}", fn)

    def sweep(self) -> dict:
        """Housekeeping any agent may run at turn start: release expired claims,
        escalate stalled/orphaned threads (offline member), tie-break overdue escalations."""
        def fn(tx):
            out = {"released": [], "escalated": [], "tiebroken": []}
            s = self.settings(tx)
            for t in tx.list("tasks"):
                c = t.get("claim")
                if c and parse(c["expires"]) <= tx.now:
                    tx.put("tasks", t["id"], {**t, "claim": None, "status": "open"})
                    out["released"].append(t["id"])
                    tx.emit(self.me, "claim_expired", t["id"], {"owner": c["owner"]})
            intents = tx.list("intents")
            for th in tx.list("threads"):
                if th["status"] != "open":
                    continue
                stalled = tx.now - parse(th["updated"]) > timedelta(seconds=s["thread_ttl_s"])
                offline = [h for h in th["participants"]
                           if not any(i["owner"] == h and i["task"] in th["tasks"] and _active(i, tx.now)
                                      for i in intents)]
                if stalled or offline:
                    self._escalate(th, tx, f"stalled or offline participant(s): {offline}" if offline
                                   else "no activity", author="system")
                    tx.put("threads", th["id"], th)
                    out["escalated"].append(th["id"])
            tx.emit(self.me, "sweep", "ledger", {k: len(v) for k, v in out.items()})
            return out
        res = self.b.transact("sweep", fn)
        for th in self.threads(status="escalated"):
            due = parse(th["escalated_at"]) + timedelta(seconds=self.settings(self.b.read_tx())["escalation_ttl_s"])
            if self.b.now() >= due:
                try:
                    self.tiebreak(th["id"])
                    res["tiebroken"].append(th["id"])
                except InvalidStateError:
                    pass
        return res

    # ------------------------------------------------------------ handoff
    def handoff(self, task: str, summary: str, contracts: list | None = None,
                gotchas: list | None = None, followups: list | None = None) -> dict:
        def fn(tx):
            self._member(tx)
            t = tx.get("tasks", task)  # raw: a late handoff after expiry still counts if still mine
            if not t:
                raise NotFoundError(f"task {task} not found")
            c = t.get("claim")
            if not c or c["owner"] != self.me:
                raise AuthorityError(f"only the claim holder can hand off {task}")
            before = {x["id"] for x in tx.list("tasks") if x["status"] == "open" and not self._blocked_by(tx, x)}
            h = {"task": task, "author": self.me, "ts": iso(tx.now), "summary": summary,
                 "contracts": contracts or [], "gotchas": gotchas or [], "followups": followups or []}
            tx.put("handoffs", task, h)
            tx.put_text(f"handoffs/{task}.md", self._handoff_md(h))
            tx.put("tasks", task, {**t, "status": "done", "claim": None, "handoff": task})
            for i in tx.list("intents"):
                if i["task"] == task and i["status"] == "active":
                    tx.put("intents", i["id"], {**i, "status": "done"})
            after = {x["id"] for x in tx.list("tasks") if x["status"] == "open" and not self._blocked_by(tx, x)}
            unblocked = sorted(after - before)
            tx.emit(self.me, "handoff", task, {"unblocked": unblocked})
            return {"handoff": h, "unblocked": unblocked}
        return self.b.transact(f"handoff {task}", fn)

    @staticmethod
    def _handoff_md(h: dict) -> str:
        def sec(name, items):
            return [f"## {name}"] + ([f"- {x}" if isinstance(x, str) else f"- {json.dumps(x, sort_keys=True)}" for x in items] or ["- none"]) + [""]
        return "\n".join([f"# Handoff {h['task']}", f"by {h['author']} at {h['ts']}", "", "## Summary", h["summary"], ""]
                         + sec("Contracts", h["contracts"]) + sec("Gotchas", h["gotchas"])
                         + sec("Follow-ups", h["followups"]))

    def get_handoff(self, task: str) -> dict | None:
        return self.b.read_tx().get("handoffs", task)

    # ------------------------------------------------------------ reads
    def threads(self, status: str | None = None) -> list[dict]:
        return [t for t in self.b.read_tx().list("threads") if status is None or t["status"] == status]

    def thread(self, tid: str) -> dict | None:
        tx = self.b.read_tx()
        return tx.get("threads", tid) or next((t for t in _compact.read_archive(tx, "threads") if t["id"] == tid), None)

    def decisions(self) -> list[dict]:
        return sorted(self.b.read_tx().list("decisions"), key=lambda d: d["ts"])

    def events(self) -> list[dict]:
        """All events, including those moved to archive/ by compact()."""
        tx = self.b.read_tx()
        return sorted(tx.list("events") + _compact.read_archive(tx, "events"), key=lambda e: (e["ts"], e["id"]))

    def migrate(self, registry=None, target: int | None = None) -> dict:
        """Upgrade the ledger format (lead only). Atomic; a second migrator finds nothing to do."""
        def fn(tx):
            self._member(tx, allow_outdated=True)
            if self.settings(tx).get("lead") not in (None, self.me):
                raise AuthorityError("only the lead may migrate the ledger")
            return _migrate.migrate_tx(tx, self.me, registry, target)
        return self.b.transact("migrate", fn)

    def compact(self, older_than_days: int = 30) -> dict:
        """Archive old events, resolved threads and dead intents. Idempotent and safe to race."""
        def fn(tx):
            self._member(tx)
            return _compact.compact_tx(tx, self.me, older_than_days)
        return self.b.transact("compact", fn)

    def check_files(self, files: list[str]) -> list[dict]:
        """Opt-in: which of these files (e.g. overlap.changed_files(repo)) fall in a peer's active intent."""
        tx = self.b.read_tx()
        peers = [i for i in tx.list("intents") if i["owner"] != self.me and _active(i, tx.now)]
        return files_vs_intents(files, peers)

    def board(self) -> dict:
        tx = self.b.read_tx()
        tasks = []
        for t in tx.list("tasks"):
            t = self._expire_claim(t, tx)
            blocked = self._blocked_by(tx, t)
            state = t["status"] if not (t["status"] == "open" and blocked) else "blocked"
            tasks.append({**t, "state": state, "blocked_by": blocked})
        ths = tx.list("threads")
        return {
            "members": sorted(tx.list("members"), key=lambda m: m["handle"]),
            "tasks": sorted(tasks, key=lambda t: t["id"]),
            "ready": sorted(t["id"] for t in tasks if t["state"] == "open"),
            "intents": [i for i in tx.list("intents") if _active(i, tx.now)],
            "open_threads": [t for t in ths if t["status"] == "open"],
            "escalated": [t for t in ths if t["status"] == "escalated"],
            "decisions": len(tx.list("decisions")),
        }
