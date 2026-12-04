"""Tests verifying the deterministic fake agent's scripted behavior."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from tests.fake_agent import AgentAction, FakeAgent


@dataclass
class RecordingDriver:
    thread: dict[str, Any] = field(default_factory=lambda: {
        "id": "thr-11112222",
        "status": "open",
        "rounds": 1,
        "messages": [
            {
                "id": "msg-aaaa1111",
                "type": "propose",
                "author": "alice",
                "round": 1,
                "proposal_rev": "rev-1",
                "plan": {
                    "T-1": {"owner": "alice", "action": "keep", "paths": ["src/api.py"]},
                    "T-2": {"owner": "bob", "action": "keep", "paths": ["src/api.py"]},
                },
            }
        ],
    })
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def sync(self) -> None:
        self.calls.append(("sync", None))

    def claim(self, task_id: str) -> dict[str, str]:
        self.calls.append(("claim", task_id))
        return {"task": task_id}

    def release(self, task_id: str) -> dict[str, str]:
        self.calls.append(("release", task_id))
        return {"task": task_id}

    def post_intent(self, task_id: str, touch_paths: list[str], touch_interfaces: list[str], avoid_paths: list[str]) -> dict[str, Any]:
        self.calls.append(("intent", (task_id, touch_paths)))
        return {"task": task_id}

    def propose(self, thread_id: str, plan: dict[str, Any], flags: dict[str, bool], rationale: str) -> dict[str, Any]:
        self.calls.append(("propose", (thread_id, flags)))
        return {"thread": thread_id, "flags": flags}

    def counter(self, thread_id: str, plan: dict[str, Any], flags: dict[str, bool], rationale: str) -> dict[str, Any]:
        self.calls.append(("counter", (thread_id, plan)))
        self.thread["rounds"] += 1
        self.thread["messages"].append({
            "id": "msg-bbbb2222",
            "type": "counter",
            "author": "bob",
            "round": self.thread["rounds"],
            "proposal_rev": f"rev-{self.thread['rounds']}",
            "plan": plan,
        })
        return {"thread": thread_id, "round": self.thread["rounds"]}

    def accept(self, thread_id: str, proposal_id: str, proposal_rev: str, rationale: str) -> dict[str, Any]:
        self.calls.append(("accept", (thread_id, proposal_id, proposal_rev)))
        return {"accepted": proposal_id}

    def reject(self, thread_id: str, proposal_id: str, proposal_rev: str, rationale: str) -> dict[str, Any]:
        self.calls.append(("reject", (thread_id, proposal_id, proposal_rev)))
        self.thread["rounds"] += 1
        return {"rejected": proposal_id}

    def read_thread(self, thread_id: str) -> dict[str, Any] | None:
        return self.thread

    def write_handoff(self, task_id: str, summary: str) -> dict[str, str]:
        self.calls.append(("handoff", (task_id, summary)))
        return {"task": task_id}

    def mark_done(self, task_id: str) -> dict[str, str]:
        self.calls.append(("done", task_id))
        return {"task": task_id}


def test_fake_agent_counter_then_accept_is_deterministic() -> None:
    driver1 = RecordingDriver()
    driver2 = RecordingDriver()
    script = [
        AgentAction("sync"),
        AgentAction("claim", task_id="T-2"),
        AgentAction("intent", task_id="T-2", touch_paths=("src/api.py",)),
        AgentAction("respond", thread_id="thr-11112222"),
        AgentAction("respond", thread_id="thr-11112222"),
        AgentAction("handoff", task_id="T-2", summary="done"),
        AgentAction("done", task_id="T-2"),
    ]
    a1 = FakeAgent("bob", driver1, policy="counter_once")
    a2 = FakeAgent("bob", driver2, policy="counter_once")
    a1.run_script(script)
    a2.run_script(script)
    assert driver1.calls == driver2.calls
    assert [c[0] for c in driver1.calls] == ["sync", "claim", "intent", "counter", "accept", "handoff", "done"]


def test_fake_agent_reject_then_accept_and_silent() -> None:
    drv = RecordingDriver()
    agent = FakeAgent("chen", drv, policy="reject_then_accept")
    agent.step(AgentAction("respond", thread_id="thr-11112222"))
    agent.step(AgentAction("respond", thread_id="thr-11112222"))
    assert [c[0] for c in drv.calls] == ["reject", "accept"]

    silent_drv = RecordingDriver()
    silent = FakeAgent("dana", silent_drv, policy="silent")
    res = silent.step(AgentAction("respond", thread_id="thr-11112222"))
    assert res == {"action": "silent"}
    assert silent_drv.calls == []
