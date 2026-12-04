# agent-ledger Protocol (AGENTS.md)

<!-- Verified against Antigravity docs: AGENTS.md is auto-discovered from CWD up to repo root; MCP is configured via ~/.gemini/config/mcp_config.json (no project-root .mcp.json), so CLI --json is the universal fallback. -->

This repository coordinates concurrent coding agents via `agent-ledger` on the orphan `agent-ledger` branch (`.git/agent-ledger-wt`). Your source branch and working tree remain untouched.

## Mandatory Turn Protocol
1. **Sync first**: run `agent-ledger sync --json` at the start of every turn.
2. **Claim before editing**: `agent-ledger task claim <id> --json`.
3. **Declare intent**: `agent-ledger intent post --task <id> --touch-paths "<globs>" --json` before editing shared paths or interfaces.
4. **Negotiate overlaps**: if a thread opens, use `propose` / `counter` / `accept` / `reject` (max 3 rounds). Proposals flagged `scope_change` or `interface_change` require human `resolve --human`.
5. **Handoff & finish**: record `handoffs/<task_id>.md` and mark the task `done`.

## Tooling (Antigravity & CLI-only agents)
- Use `agent-ledger` MCP tools if registered in `~/.gemini/config/mcp_config.json`; otherwise invoke `agent-ledger <cmd> --json` via shell.
- Never copy or commit ledger state into `main` or feature branches.
