# Cross-track requests

One line per request. Format: `YYYY-MM-DD | from | to | file | what | why | status`.
The file owner (see docs/ROADMAP.md section 1) does it or writes "declined: reason". Do not edit files you do not own.

2026-12-04 | A | L | src/agent_ledger/backend.py | Tx.get/Tx.list should skip corrupted JSON files with a clear error instead of raising JSONDecodeError | tests/chaos/test_corrupt_json.py::test_ledger_readers_skip_corrupted_task_json_without_crashing | open

