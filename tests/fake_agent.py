"""Deterministic scripted fake agent (no LLM) for agent-ledger QA.

Drives a member through claim -> intent -> negotiation -> handoff -> done
using deterministic policies, either through the public core API (any
LedgerBackend) or the `agent-ledger --json` CLI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

NegotiationPolicy = Literal[
    "accept_all",
    "reject_then_accept",
    "counter_once",
    "always_reject",
    "propose_scope_change",
    "propose_interface_change",
    "silent",
]


@dataclass(frozen=True)
class AgentAction:
    kind: Literal[
        "sync",
        "claim",
        "intent",
        "propose",
        "respond",
        "handoff",
        "done",
        "release",
    ]
    task_id: str = ""
    thread_id: str = ""
    touch_paths: tuple[str, ...] = ()
    touch_interfaces: tuple[str, ...] = ()
    avoid_paths: tuple[str, ...] = ()
    plan: dict[str, Any] = field(default_factory=dict)
    flags: dict[str, bool] = field(default_factory=dict)
    rationale: str = "deterministic test action"
    summary: str = ""


class AgentDriver(Protocol):
    """Abstraction over Core API or CLI `--json` for the fake agent."""

    def sync(self) -> Any: ...
    def claim(self, task_id: str) -> Any: ...
    def release(self, task_id: str) -> Any: ...
    def post_intent(
        self,
        task_id: str,
        touch_paths: list[str],
        touch_interfaces: list[str],
        avoid_paths: list[str],
    ) -> Any: ...
    def propose(
        self,
        thread_id: str,
        plan: dict[str, Any],
        flags: dict[str, bool],
        rationale: str,
    ) -> Any: ...
    def counter(
        self,
        thread_id: str,
        plan: dict[str, Any],
        flags: dict[str, bool],
        rationale: str,
    ) -> Any: ...
    def accept(self, thread_id: str, proposal_id: str, proposal_rev: str, rationale: str) -> Any: ...
    def reject(self, thread_id: str, proposal_id: str, proposal_rev: str, rationale: str) -> Any: ...
    def read_thread(self, thread_id: str) -> dict[str, Any] | None: ...
    def write_handoff(self, task_id: str, summary: str) -> Any: ...
    def mark_done(self, task_id: str) -> Any: ...


@dataclass
class TraceEntry:
    handle: str
    step_index: int
    action: str
    outcome: str
    detail: Any = None


@dataclass
class FakeAgent:
    handle: str
    driver: AgentDriver
    policy: NegotiationPolicy = "accept_all"
    trace: list[TraceEntry] = field(default_factory=list)
    _countered_threads: set[str] = field(default_factory=set)
    _rejected_rounds: dict[str, int] = field(default_factory=dict)

    def step(self, action: AgentAction, index: int = 0) -> Any:
        try:
            result = self._execute(action)
            self.trace.append(TraceEntry(self.handle, index, action.kind, "ok", result))
            return result
        except Exception as exc:
            self.trace.append(TraceEntry(self.handle, index, action.kind, "error", repr(exc)))
            raise

    def run_script(self, actions: list[AgentAction]) -> list[TraceEntry]:
        for idx, action in enumerate(actions):
            self.step(action, index=idx)
        return list(self.trace)

    def _execute(self, action: AgentAction) -> Any:
        if action.kind == "sync":
            return self.driver.sync()
        if action.kind == "claim":
            return self.driver.claim(action.task_id)
        if action.kind == "release":
            return self.driver.release(action.task_id)
        if action.kind == "intent":
            return self.driver.post_intent(
                action.task_id,
                list(action.touch_paths),
                list(action.touch_interfaces),
                list(action.avoid_paths),
            )
        if action.kind == "propose":
            flags = dict(action.flags)
            if self.policy == "propose_scope_change":
                flags["scope_change"] = True
            elif self.policy == "propose_interface_change":
                flags["interface_change"] = True
            return self.driver.propose(action.thread_id, dict(action.plan), flags, action.rationale)
        if action.kind == "respond":
            return self._respond_to_thread(action.thread_id, action.rationale)
        if action.kind == "handoff":
            return self.driver.write_handoff(action.task_id, action.summary or f"handoff by {self.handle}")
        if action.kind == "done":
            return self.driver.mark_done(action.task_id)
        raise ValueError(f"Unknown action kind: {action.kind!r}")

    def _respond_to_thread(self, thread_id: str, rationale: str) -> Any:
        if self.policy == "silent":
            return {"action": "silent"}

        thread = self.driver.read_thread(thread_id)
        if thread is None:
            raise ValueError(f"Thread {thread_id!r} not found")
        if thread.get("status") != "open":
            return {"action": "noop", "status": thread.get("status")}

        messages = thread.get("messages", [])
        open_proposals = [m for m in messages if m.get("type") in ("propose", "counter")]
        if not open_proposals:
            return {"action": "noop", "reason": "no_proposal"}

        latest = open_proposals[-1]
        prop_id = latest["id"]
        prop_rev = latest["proposal_rev"] if "proposal_rev" in latest else latest.get("rev", prop_id)
        current_round = int(thread.get("rounds", latest.get("round", 1)))

        if self.policy == "always_reject":
            return self.driver.reject(thread_id, prop_id, prop_rev, f"{self.handle}: always_reject")

        if self.policy == "reject_then_accept":
            prev_rejected = self._rejected_rounds.get(thread_id, 0)
            if current_round == 1 and prev_rejected == 0:
                self._rejected_rounds[thread_id] = current_round
                return self.driver.reject(thread_id, prop_id, prop_rev, f"{self.handle}: reject round 1")
            return self.driver.accept(thread_id, prop_id, prop_rev, f"{self.handle}: accept round {current_round}")

        if self.policy == "counter_once" and thread_id not in self._countered_threads:
            self._countered_threads.add(thread_id)
            plan = dict(latest.get("plan", {}))
            for task_id, entry in list(plan.items()):
                if isinstance(entry, dict) and entry.get("owner") != self.handle:
                    plan[task_id] = {**entry, "action": "defer"}
            return self.driver.counter(
                thread_id,
                plan,
                {"scope_change": False, "interface_change": False},
                f"{self.handle}: deterministic counter",
            )

        return self.driver.accept(thread_id, prop_id, prop_rev, rationale)
