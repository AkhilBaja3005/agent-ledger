# Live verification (C3)

Run 2026-12-04, macOS (Darwin 27.2.0), Python 3.12.14, `mcp` SDK 2.3.0, agent-ledger 0.1.0 (branch v2-cli).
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
| Hook added latency | PASS after C2 | 0.65 s per call before C2 (network). With the C2 cache: median 138 ms, max 140 ms, warm cache, 7 runs, macOS arm64 (`test_latency_warm_cache`). Target 150 ms |
| Warning names the thread id | PASS after C2 | text now reads `... bob's active intent int-... (pattern src/**, task T3, thread th-...)` when a thread links the two members |

Notes:
- Project-scoped MCP servers show "Pending approval" until the user approves once in an interactive `claude` session. `setup` prints this.
- MCP SDK 2.x renamed `CallToolResult.isError` to `is_error`; `mcp_server.py` does not use it.

## Antigravity (`agy`) 1.5.24 — PASS (all 16 tools callable)

`agy mcp add --help` was read first: syntax is `agy mcp add [flags] <name> <commandOrUrl> [args...]`, flags before the name. `connect.py` already matches.
Sandbox: throwaway repo under the scratchpad, never a real project.

Permissions: headless `agy -p` cannot prompt, so MCP calls are auto-denied. Used a session-only rule (`--settings`, never saved) scoped to this one server, and NOT `--dangerously-skip-permissions`:

    agy --settings '{"permissions":{"allow":["mcp(agent-ledger/*)"]}}' -p='<prompt>'

Rule syntax found by trial (the error text only says `mcp(<target>)`): `mcp(agent-ledger/*)` works; `mcp(agent-ledger)`, `mcp(agent-ledger:*)` and `mcp(*agent-ledger*)` are all still denied. `-p` needs its prompt attached with `=`, and `--settings` must come before it.

| Check | Result | Evidence |
|---|---|---|
| `agy mcp add agent-ledger agent-ledger mcp` | PASS | exit 0 via `setup`; `agy mcp list` shows `agent-ledger stdio enabled agent-ledger mcp` |
| Rerun is idempotent | PASS | `agy mcp add` is add-or-update |
| Tools listed by agy | PASS | 16/16 (list below) |
| `ledger_status` callable | PASS | raw output below |
| All 16 tools callable | PASS | 11 returned `ok: true`; 5 returned `ok: false` with the expected domain error from deliberately fake args |
| Hooks | N/A | no verified hook system; AGENTS.md protocol + MCP only |

Tool list as reported by agy (16): ledger_status, ledger_list, check_conflicts, invite_create, invites_list, invite_revoke, ledger_leave, ledger_doctor, post_intent, claim_task, propose, respond, record_resolution, submit_handoff, get_board_state, sync_ledger.

Per-tool results (one call each, in this order):

| Tool | ok | error |
|---|---|---|
| ledger_status, ledger_list, check_conflicts, invites_list, ledger_doctor, get_board_state, sync_ledger | true | none |
| claim_task, post_intent, submit_handoff (on fresh task T5, in that order) | true | none |
| invite_create | true | none |
| invite_revoke (fake id) | false | not_found (expected) |
| ledger_leave (confirm=false) | false | bad_args (expected, refuses without confirm) |
| propose, respond, record_resolution (fake thread) | false | not_found (expected) |

No tool failed. `ledger_status` raw output (throwaway ledger):

```json
{"ok": true, "status": {"ledger_id": "L-bbe8d4a3", "remote": "<scratchpad>/live/r.git", "branch": "agent-ledger",
 "settings": {"enforcement": "warn", "invite_policy": "members", "lead": "live"}, "you": "live",
 "members": [{"handle": "bob", "tool": "unknown", "role": "member"}, {"handle": "live", "tool": "unknown", "role": "lead"}],
 "tasks": {"total": 3, "by_status": {"done": 2, "claimed": 1}, "blocked": 0}, "my_claims": [],
 "active_intents": 1, "open_threads": 0, "escalated_threads": 0, "pending_invites": 4}}
```
(timestamps trimmed; full output was pasted by agy unmodified.)

Side effect: `agent-ledger` is registered in the global Antigravity MCP config (`agy mcp remove agent-ledger` undoes it).
