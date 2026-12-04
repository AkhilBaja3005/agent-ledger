# agent-ledger Protocol (CLAUDE.md)

This repository coordinates concurrent coding agents via `agent-ledger` on an orphan git branch (`agent-ledger`) mounted at `.git/agent-ledger-wt`. Your working tree stays untouched.

## Mandatory Turn Protocol
1. **Sync first**: run `agent-ledger sync --json` at the start of every turn.
2. **Claim before editing**: `agent-ledger task claim <id> --json` (one owner per task).
3. **Declare intent**: `agent-ledger intent post --task <id> --touch-paths "<globs>" --json` before modifying files.
4. **Negotiate overlaps**: if an intent opens a thread, respond via `propose` / `counter` / `accept` / `reject` (max 3 rounds). Never auto-accept `scope_change` or `interface_change`—escalate to a human (`resolve --human`).
5. **Handoff & finish**: write `handoffs/<task_id>.md` and mark `done` when complete.

## Tooling
- Prefer `agent-ledger` MCP tools if configured; otherwise run `agent-ledger <cmd> --json`.
- Never commit `.git/agent-ledger-wt` files into `main` or feature branches.
