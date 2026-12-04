# Live verification (C3)

Run 2026-12-04, macOS (Darwin 27.2.0), Python 3.14, `mcp` SDK 2.3.0, agent-ledger 0.1.0 (branch v2-cli).
Sandbox: temp repo + local bare remote, two members (lead and bob). No secrets involved.

## Claude Code 2.1.336 — PASS

| Check | Result | Evidence |
|---|---|---|
| `agent-ledger setup --yes` registers the server | PASS | `.mcp.json` written by `claude mcp add -s project`; rerun reports "already registered" |
| Server connects in a real session | PASS | headless `claude -p --mcp-config .mcp.json` init event: `agent-ledger: connected` |
| All MCP tools listed | PASS | 16/16: check_conflicts, claim_task, get_board_state, invite_create, invite_revoke, invites_list, ledger_doctor, ledger_leave, ledger_list, ledger_status, post_intent, propose, record_resolution, respond, submit_handoff, sync_ledger |
| Tools callable from the real model | PASS | model called `ledger_status` and `get_board_state`; both returned `ok: true` |
| Every tool callable over stdio MCP client | PASS | 16/16 returned a structured result (8 `ok`, 8 expected domain errors from dummy args: not_found, bad_args, invalid_state, authority) |
| PreToolUse hook fires on a real Edit | PASS | `hook_response PreToolUse:Edit exit 0` with warning naming bob, task T3, intent `int-207145cb`; model relayed it; edit still allowed (warn mode) |
| Hook added latency | FAIL vs target | 0.65 s cold per call (target 150 ms). Addressed in C2 (cache) |
| Warning names the thread id | FAIL | text names holder, intent and task only. Addressed in C2 |

Notes:
- Project-scoped MCP servers show "Pending approval" until the user approves once in an interactive `claude` session. `setup` prints this.
- MCP SDK 2.x renamed `CallToolResult.isError` to `is_error`; `mcp_server.py` does not use it.

## Antigravity (`agy`) 1.5.24 — PARTIAL

`agy mcp add --help` was read first: syntax is `agy mcp add [flags] <name> <commandOrUrl> [args...]`, flags before the name. `connect.py` already matches.

| Check | Result | Evidence |
|---|---|---|
| `agy mcp add agent-ledger agent-ledger mcp` | PASS | exit 0 via `setup`; `agy mcp list` shows `agent-ledger stdio enabled agent-ledger mcp` |
| Rerun is idempotent | PASS | `agy mcp add` is add-or-update |
| Tools listed by agy | NOT TESTED | headless `agy -p` cannot show the list without an MCP permission |
| Tools callable from agy | NOT TESTED | headless mode auto-denies: "a tool required the 'mcp' permission that headless mode cannot prompt for". Needs an interactive approval, or a scoped `permissions.allow` rule `mcp(<target>)`. `--dangerously-skip-permissions` was deliberately not used |
| Hooks | N/A | no verified hook system; AGENTS.md protocol + MCP only |

To finish: open `agy` in a repo set up with `agent-ledger setup`, approve the MCP prompt, ask it to call `ledger_status`.
