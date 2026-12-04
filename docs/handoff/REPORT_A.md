# Track A Report (V3 Pre-Pilot Hardening)

Branch: `v2-qa` (worktree `../agent-ledger-qa`, merged `main` at `486b512`).

## 1. What Changed (by task, in execution order)

- **A1 — Report reads the archive** (`971c78c`):
  - Updated `load_events_from_dir()` in `src/agent_ledger/report.py` to read both `events/**/*.json` and `archive/events-*.jsonl`, deduplicate by event `id`, sort by `(ts, id)`, and handle archive-only directories (no `events/` dir).
  - Added `tests/qa/test_report_archive.py` (2 tests): verifies pre-compact vs post-compact `build_report()` parity and deduplication/sorting/archive-only loading.
- **A3 — Crash-injection tests** (`e6514c9`):
  - Added `tests/chaos/test_crash_recovery.py` (5 parametrized tests): spawns a real Python subprocess running `CloneBackend.transact` and sends `SIGKILL` (`kill -9`) at `after_fetch`, `after_write`, `after_commit`, `before_push`, and `during_push`.
  - **Finding (bug):** `after_write` fails (`xfail(strict=True)`) because `CloneBackend.sync()` runs `git reset -q --hard` without `git clean -fdq`. Untracked files written before `git add` remain in the worktree and leak into the next transaction's commit. Filed in `docs/handoff/REQUESTS.md`.
- **A4 — Git edge cases** (`8c8a150`):
  - Added `tests/qa/test_git_edges.py` (7 tests): no `origin`, two remotes (`origin` + `upstream`, and `upstream`-only), shallow clone (`--depth 1`), two worktrees of one repo sharing `agent-ledger-wt`, case-insensitive handle clash (`Alice@x.com` vs `alice@x.com`), unicode/spaces in repo and intent paths, and remote without push access (`pre-receive` hook rejection).
  - **Finding (bug):** `test_shallow_clone_init_and_operations` fails (`xfail(strict=True)`) with an unhandled `subprocess.CalledProcessError(128, ['git', 'branch', '-q', '--set-upstream-to', 'origin/agent-ledger', 'agent-ledger'])` in `GitBackend.create_branch()`. Filed in `docs/handoff/REQUESTS.md`.
  - All other 6 edge cases return clean errors or succeed without stack traces.
- **A5 — Adversarial member tests** (`04dc829`):
  - Added `tests/chaos/test_adversarial.py` (6 tests) documenting current behaviour without modifying `core.py`:
    - **Event spam:** 50 rapid `create_task` calls all succeed; no rate limit or per-member quota.
    - **Claiming every task:** one member can hold 10/10 concurrent claims; no per-member claim cap.
    - **Auto-accept:** peer can immediately `accept` any proposal; proposer calling `respond("accept")` on their own proposal is a no-op (thread stays `open`).
    - **100 KB text:** `create_task` stores a 100 KB `title` verbatim; `core._msg` truncates negotiation `rationale` to 500 characters.
    - **Instruction-like text:** `propose` stores and returns raw instruction-like `rationale` unchanged at the `core` layer (framing is handled by Track C's C1).
    - **Hand-edited unsigned commit with signing on:** `verify_ledger(..., use_cache=False)` flags it (`ok=False`, `bad` lists the commit with signature reason).
  - Gaps logged in `docs/handoff/REQUESTS.md`.
- **A2 — Risk register** (`0ccc949`):
  - Created `docs/RISKS.md` with a single table covering all 11 risk groups from the lead's list (`built` / `planned` / `accepted`), aligned with current code and open requests.
  - Linked `docs/RISKS.md` from `README.md` under `## Limits you should know`.
- **A7 — Threat model** (`7efc7ce`):
  - Added `## 4. Threat Model` to `SECURITY.md` covering prompt injection, secrets in history, public repo exposure, malicious member, unpinned `main` install, and hook abuse, stating plainly what is mitigated vs not mitigated.
- **A6 — CI upgrade** (`034a052`):
  - Updated `.github/workflows/ci.yml`: kept `macos-latest` in the `test` matrix, added a non-blocking `pip-audit` job (`continue-on-error: true`), and updated `nightly` to write `storm_bench.json` to `$GITHUB_STEP_SUMMARY` and upload it via `actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02` (`v4.6.2`). All actions remain SHA-pinned.

## 2. Test Counts

- **Targeted runs (all green, with expected `xfail`s for the two out-of-scope `backend.py` bugs):**
  - `tests/test_report.py` + `tests/qa/test_report_archive.py`: `8 passed`
  - `tests/chaos/test_crash_recovery.py`: `4 passed, 1 xfailed`
  - `tests/qa/test_git_edges.py`: `6 passed, 1 xfailed`
  - `tests/chaos/test_adversarial.py`: `6 passed`
  - `tests/test_docs.py`: `2 passed`
- **Full suite** (`PATH=$PWD/.venv/bin:$PATH .venv/bin/python -m pytest -q -p no:cacheprovider -rs`):
  - Collected `194` tests (`189 passed, 2 xfailed, 3 failed` inside the network-isolated sandbox).
  - The 3 sandbox failures are all Track C tests requiring local HTTP / PyPI network access:
    - `tests/track_c/test_notify.py::test_one_post_per_event_none_on_repeat`
    - `tests/track_c/test_notify.py::test_failed_delivery_retries_and_never_fails_sync`
    - `tests/track_c/test_wheel_smoke.py::test_wheel_install_and_quickstart` (`uv build` 403 on `pypi.org/simple` in sandbox)
  - Re-running `tests/track_c/test_notify.py` + `tests/track_c/test_wheel_smoke.py` outside the sandbox (`BypassSandbox`) passed: `8 passed in 73.67s` (effective full-suite result: `192 passed, 2 xfailed`).

## 3. Skipped / Xfailed Items and Why

- `test_sigkill_at_transaction_step_recovers[after_write]` (`xfail(strict=True)`): `CloneBackend.sync()` lacks `git clean -fdq`, leaving untracked files after a crash between write and `git add`. Track A does not own `backend.py`; request filed in `docs/handoff/REQUESTS.md`.
- `test_shallow_clone_init_and_operations` (`xfail(strict=True)`): `GitBackend.create_branch()` raises unhandled `CalledProcessError` on `git branch --set-upstream-to` in a shallow clone. Track A does not own `backend.py`; request filed in `docs/handoff/REQUESTS.md`.
- `actionlint` was not installed in the local environment, so `.github/workflows/ci.yml` was not linted with `actionlint` (lead to verify on first CI run).

## 4. Open Questions

1. Should `CloneBackend.sync()` run `git clean -fdq` unconditionally, or are there any intentional untracked files ever kept in `agent-ledger-wt`?
2. For `GitBackend.create_branch()` on shallow clones, should `agent-ledger init` fetch with `--unshallow` / explicit refspec or skip `--set-upstream-to` when the remote-tracking ref is absent in single-branch clones?
3. Should `core.create_task()` cap `title` length (e.g. 500 chars like `core._msg` rationale) before pilot?
