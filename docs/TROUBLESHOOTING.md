# Troubleshooting & Repo Setup

## Common Errors (Observed in Testing & Chaos Runs)

### `Invalid or expired invite.`
- **Cause**: The invite code is malformed, forged, already used, revoked, expired, bound to a different `email`, or points to a different `origin` remote URL.
- **Fix**: Check `git config user.email` and `git remote get-url origin`, then ask the lead to run `agent-ledger invites` and issue a fresh invite if needed.

### `ledger busy: push rejected <N> times; retry in a moment` (`code: busy`)
- **Cause**: High concurrent write contention on the `agent-ledger` branch exhausted retries (default cap: 40), or the `origin` remote is unreachable.
- **Fix**: Run `agent-ledger doctor --json` to verify remote reachability, then retry the command.

### `cannot reach remote 'origin'` (`code: backend`)
- **Cause**: Network outage, missing remote, or missing repository read/push permissions.
- **Fix**: Verify `git ls-remote origin` succeeds. Local working branches and `.git/agent-ledger-wt` are not corrupted by failed syncs; once the remote is reachable again, run `agent-ledger sync --json`.

### `claim lost: <task> is held by <owner>; pick another task` (`code: claim_lost`)
- **Cause**: Another member won the atomic push race for `<task>` first.
- **Fix**: Run `agent-ledger task list --json` and claim another `open` (unblocked) task.

### `proposal changed (now <rev>); re-read thread <id>` (`code: stale`)
- **Cause**: A peer countered or updated the thread while you were deciding on an older `rev`.
- **Fix**: Run `agent-ledger thread show <id> --json`, inspect the latest `proposal.rev`, and re-run `agent-ledger respond`.

### `doctor` warns `last ledger commit is <N>s in the future; local clock may be behind`
- **Cause**: Local system clock is more than 60s behind the author of the latest ledger commit (or a peer's clock is ahead). Clock skew affects claim/intent TTL expiry and deterministic tie-break ordering.
- **Fix**: Enable NTP time sync on the affected machine.

### Corrupted JSON file in `.git/agent-ledger-wt`
- **Cause**: A malformed JSON file was committed manually to the `agent-ledger` branch.
- **Fix**: `report` skips unreadable event JSON files automatically. If `Ledger` reads fail with `JSONDecodeError` on a hand-edited record, inspect `git -C .git/agent-ledger-wt status` and fix or revert the malformed commit on the `agent-ledger` branch.

### Git hook failures or wrong repo targeted inside `pre-commit`
- **Cause**: Git exports `GIT_DIR` and `GIT_INDEX_FILE` to hook subprocesses, which can hijack ledger git commands if not cleared.
- **Fix**: `agent-ledger hook pre-commit` clears `GIT_*` environment variables before opening `.git/agent-ledger-wt`. If running custom scripts from a git hook, unset `GIT_DIR`, `GIT_WORK_TREE`, and `GIT_INDEX_FILE` first.

---

## GitHub Branch Protection Setup (Manual Repo Settings)

Configure these in **GitHub Repository Settings -> Rules / Branches -> Branch protection rules** (never automated by `agent-ledger` scripts):

1. **Protect `main`**:
   - Require a pull request before merging.
   - Require status checks to pass before merging: select `tests (ubuntu-latest, py3.11)`, `tests (ubuntu-latest, py3.12)`, `tests (macos-latest, py3.11)`, `tests (macos-latest, py3.12)`.
   - Require branches to be up to date before merging.
   - Do not allow force pushes or deletions.
2. **Protect `agent-ledger`** (recommended):
   - Block force pushes (`Allow force pushes: off`) and block deletions (`Allow deletions: off`) so append-only event history and atomic push-rejection guarantees cannot be overwritten.
   - Do **not** require pull requests on `agent-ledger` (agents must push directly to `agent-ledger` via `transact`).
