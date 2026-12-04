"""Negotiation state-machine tests across MemoryBackend and GitBackend (DESIGN.md sections 4-8)."""

from __future__ import annotations

import pytest


@pytest.mark.core
def test_overlapping_intents_open_thread(backend_kind: str, require_core: dict) -> None:
    """Overlapping touch_paths (glob match) or touch_interfaces open a thread."""
    pytest.fail(f"Wire to core Negotiation API on {backend_kind} once merged")


@pytest.mark.core
def test_round_acceptance_writes_decision_and_events_atomically(
    backend_kind: str,
    require_core: dict,
) -> None:
    """All participants accept current proposal_rev -> resolved + decisions/<id>.md + events."""
    pytest.fail(f"Wire to core Negotiation API on {backend_kind} once merged")


@pytest.mark.core
def test_stale_proposal_rev_aborts(backend_kind: str, require_core: dict) -> None:
    """Accept/reject with stale proposal_rev must abort without mutating thread."""
    pytest.fail(f"Wire to core Negotiation API on {backend_kind} once merged")


@pytest.mark.core
def test_counter_advances_round_and_exceeding_three_escalates(
    backend_kind: str,
    require_core: dict,
) -> None:
    """Round > 3 transitions thread to escalated (to lead or humans)."""
    pytest.fail(f"Wire to core Negotiation API on {backend_kind} once merged")


@pytest.mark.core
def test_scope_or_interface_change_escalates_immediately_and_requires_human(
    backend_kind: str,
    require_core: dict,
) -> None:
    """Flagged scope_change/interface_change skips agent accept; only resolve --human succeeds."""
    pytest.fail(f"Wire to core Negotiation API on {backend_kind} once merged")


@pytest.mark.core
def test_offline_participant_escalates_after_thread_ttl(
    backend_kind: str,
    require_core: dict,
) -> None:
    """Participant with no presence and expired claims triggers escalation after thread_ttl."""
    pytest.fail(f"Wire to core Negotiation API on {backend_kind} once merged")


@pytest.mark.core
def test_deterministic_tie_break_on_escalation_ttl(
    backend_kind: str,
    require_core: dict,
) -> None:
    """Earliest claim timestamp wins; ties broken by lowest handle alphabetically."""
    pytest.fail(f"Wire to core Negotiation API on {backend_kind} once merged")


@pytest.mark.core
def test_actor_authority_rejects_impersonation_and_foreign_claim(
    backend_kind: str,
    require_core: dict,
) -> None:
    """Core functions reject author != actor.handle and acting on another member's claim."""
    pytest.fail(f"Wire to core Negotiation API on {backend_kind} once merged")
