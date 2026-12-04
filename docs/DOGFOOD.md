# Dogfooding `agent-ledger`

This guide describes how to dogfood `agent-ledger` on a real multi-agent repository session and capture evidence using `agent-ledger report`.

## 1. Pre-flight

1. Confirm every participant has `git config user.name` and `git config user.email` set.
2. Lead initializes the ledger once:
   ```bash
   agent-ledger init --lead alice --json
   agent-ledger doctor --json
   ```
3. Lead generates single-use invites for teammates (no secrets are embedded in invite codes) and teammates join:
   ```bash
   agent-ledger invite create --role member --email bob@example.com --json
   # Teammate runs:
   agent-ledger join <invite-code> --json
   ```

## 2. Session Protocol Checklist

During the dogfooding session, verify that every agent follows the protocol:
- Run `agent-ledger sync --json` at the start of every turn.
- Claim a task before editing (`agent-ledger task claim <id> --json`).
- Post an intent declaring `touch_paths`, `touch_interfaces`, and `avoid_paths` before touching shared files.
- If an overlap opens a thread, negotiate via `propose` / `counter` / `accept` / `reject` (max 3 rounds). Flag `scope_change` or `interface_change` for human `resolve --human`.
- Write a handoff (`handoffs/<task_id>.md`) and mark the task `done` when finished.
- Confirm your `main` or feature branch working tree has zero ledger files (`git status` shows only your code changes).

## 3. Post-Session Report & Triage

Run the report command against the append-only event log:

```bash
agent-ledger report --json
# Or directly from the worktree:
python -m agent_ledger.report --ledger-dir .git/agent-ledger-wt --json
```

Record in your dogfooding log:
1. **Total events & active actors**: did every participating agent emit events?
2. **Thread outcomes**: how many threads opened, resolved, or escalated? Did any stall on offline participants?
3. **Push contention**: total observed push retries and any `LedgerBusyError` occurrences.
4. **Protocol friction**: any place where an agent forgot to sync, bypassed an intent, or hit a confusing CLI/MCP error.
