# Cross-track requests

One line per request. Format: `YYYY-MM-DD | from | to | file | what | why | status`.
The file owner (see docs/ROADMAP.md section 1) does it or writes "declined: reason". Do not edit files you do not own.

2026-12-04 | lead | track C | membership.py, cli.py | At join, record the member's SSH public key (from `git config user.signingkey` .pub file if present) as `ssh_pubkey` in members/<handle>.json | needed by signing.verify_ledger | open
2026-12-04 | lead | track C | cli.py, mcp_server.py | Add `agent-ledger verify` (--json) wrapping `agent_ledger.signing.verify_ledger(GitBackend(...).wt)`; doctor should warn when `require_signatures` is set but a member has no ssh_pubkey | C7 | open
2026-12-04 | lead | track A | .github/workflows | Add a nightly workflow_dispatch job running `python scripts/storm_bench.py 10 50` on an idle runner and upload the JSON line as an artifact | local machine is too noisy to tune retry timing | open
2026-12-04 | A | L | src/agent_ledger/backend.py | Tx.get/Tx.list should skip corrupted JSON files with a clear error instead of raising JSONDecodeError | tests/chaos/test_corrupt_json.py::test_ledger_readers_skip_corrupted_task_json_without_crashing | done: list reads skip with a warning, single reads raise CorruptRecordError (lead)
- C -> A: tests/test_cli.py:70 asserts the v1 'Members: lead[lead]' line of `status`; v2 status keeps that line, please keep it or tell C before changing.
- C -> A: add .github/workflows/release.yml from docs/snippets/release.yml.draft (manual dispatch, TestPyPI first, trusted publishing, pin SHAs). Do not enable until the user approves publishing; distribution name is agent-ledger-git because agent-ledger is taken on PyPI.
