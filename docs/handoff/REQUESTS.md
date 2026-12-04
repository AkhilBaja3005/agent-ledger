# Cross-track requests

One line per request. Format: `YYYY-MM-DD | from | to | file | what | why | status`.
The file owner (see docs/ROADMAP.md section 1) does it or writes "declined: reason". Do not edit files you do not own.

2026-12-04 | lead | track C | membership.py, cli.py | At join, record the member's SSH public key (from `git config user.signingkey` .pub file if present) as `ssh_pubkey` in members/<handle>.json | needed by signing.verify_ledger | done: ops.init_repo/join_repo store ssh_pubkey from git config user.signingkey (public key only); `agent-ledger key set` for existing members (C)
2026-12-04 | lead | track C | cli.py, mcp_server.py | Add `agent-ledger verify` (--json) wrapping `agent_ledger.signing.verify_ledger(GitBackend(...).wt)`; doctor should warn when `require_signatures` is set but a member has no ssh_pubkey | C7 | done: `verify`, `compact`, `key set` CLI, MCP `ledger_verify`/`ledger_compact`, doctor `signing keys` warning (C)
2026-12-04 | lead | track A | .github/workflows | Add a nightly workflow_dispatch job running `python scripts/storm_bench.py 10 50` on an idle runner and upload the JSON line as an artifact | local machine is too noisy to tune retry timing | open
2026-12-04 | A | L | src/agent_ledger/backend.py | Tx.get/Tx.list should skip corrupted JSON files with a clear error instead of raising JSONDecodeError | tests/chaos/test_corrupt_json.py::test_ledger_readers_skip_corrupted_task_json_without_crashing | done: list reads skip with a warning, single reads raise CorruptRecordError (lead)
2026-12-04 | C | A | tests/test_cli.py | line 70 asserts the v1 'Members: lead[lead]' line of `status`; v2 `status` keeps that line, keep it or tell C before changing | contract between status output and test | open
2026-12-04 | C | A | .github/workflows/release.yml | add from docs/snippets/release.yml.draft (manual dispatch, TestPyPI first, trusted publishing, pin SHAs); do not enable until the user approves publishing; distribution name is agent-ledger-git because agent-ledger is taken on PyPI | C5 | open
2026-12-04 | A | L | src/agent_ledger/backend.py | CloneBackend.sync() should run `git clean -fdq` after `git reset -q --hard` so untracked files left by a SIGKILL after write (before git add) do not leak into subsequent transactions | tests/chaos/test_crash_recovery.py::test_sigkill_at_transaction_step_recovers[after_write] | open
