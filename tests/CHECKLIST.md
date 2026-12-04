# Brief Section 10 Acceptance Checklist

Every item from section 10 of the original brief, mapped to its automated test(s):

- [x] **Six-person end-to-end acceptance scenario** (`init`, 5 invites, overlapping intents, negotiation, decision, handoff, 7th member join, `report`): `tests/test_e2e_acceptance.py::test_six_person_end_to_end_acceptance_scenario`, `tests/test_e2e_acceptance.py::test_cli_negotiation_to_decision_and_handoff`
- [x] **Atomic claims under concurrency (N=2, 6, 10) with single winner**: `tests/test_concurrency.py::test_concurrent_same_task_claim_has_single_winner`, `tests/test_core.py::test_same_task_exactly_one_winner`
- [x] **Distinct concurrent claims all succeed (N=2, 6, 10)**: `tests/test_concurrency.py::test_concurrent_distinct_claims_all_succeed`, `tests/test_core.py::test_distinct_claims_all_succeed`
- [x] **Push storm (6 agents x 50 events = 300 events, zero lost)**: `tests/test_concurrency.py::test_push_storm_six_agents_fifty_events_each`
- [x] **Orphan ledger branch and untouched user `main` branch / working tree**: `tests/test_e2e_acceptance.py`, `tests/test_cli.py`, `tests/test_scenarios_cli.py` (`assert_orphan_ledger_branch`, `assert_all_main_untouched`)
- [x] **Single-use invites, no credentials in invite codes, generic error on forged codes**: `tests/test_invites.py`, `tests/test_membership.py`, `tests/harness.py::scan_for_credentials`
- [x] **Fatima goes offline mid-negotiation then rejoins and catches up**: `tests/test_scenarios_cli.py::test_fatima_offline_mid_negotiation_then_rejoin`, `tests/test_core.py::test_offline_member_escalates_not_hangs_and_rejoins`
- [x] **Backend swap (identical negotiation suite on `MemoryBackend` and `GitBackend`)**: `tests/test_backend_swap.py`
- [x] **Seventh member joins mid-project and sees full history**: `tests/test_scenarios_cli.py::test_seventh_member_joins_mid_project_and_sees_full_history`
- [x] **Three-party overlap and counter-proposal restart**: `tests/test_scenarios_cli.py::test_three_party_overlap_cli`, `tests/test_core.py::test_three_party_all_must_accept_counter_restarts`
- [x] **Chain dependencies unblocked in order via handoff**: `tests/test_scenarios_cli.py::test_chain_dependencies_cli`, `tests/test_core.py::test_chain_handoffs_in_order`
- [x] **Stale-state race rejected (`StaleStateError` / `code: stale`)**: `tests/test_scenarios_cli.py::test_stale_state_race_cli`, `tests/test_core.py::test_stale_accept_aborts`
- [x] **Round-cap escalation & human-only resolution (`resolve --human`)**: `tests/test_core.py::test_round_cap_escalates_to_lead_then_human_resolves`, `tests/test_core.py::test_scope_change_never_auto_accepted`
- [x] **Deterministic tie-break (earliest claim ts, then lowest handle)**: `tests/test_core.py::test_tiebreak_earliest_claim_then_handle`, `tests/test_core.py::test_tiebreak_equal_timestamp_lowest_handle`
- [x] **Fake-agent protocol compliance & report metrics**: `tests/test_fake_agent.py`, `tests/test_report.py`
