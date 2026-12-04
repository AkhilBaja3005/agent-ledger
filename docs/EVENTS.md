# Event and API contract (v1, frozen at commit of this file)

Events are append-only files `events/<yyyymmdd>/<stamp>-<id>.json`:
`{id, ts (UTC ISO ms, trailing Z), actor, kind, subject, data}`.
Every event's `data` also carries `attempt` (int): the number of rejected pushes before the write succeeded.
Changing a kind or a field below needs a line in `docs/handoff/REQUESTS.md` and a bump of the version in this file.

## Kinds written by core (`core.py`)

| kind | subject | data |
|---|---|---|
| `configure` | `ledger` | the changed settings |
| `member_joined` | handle | `invited_by` |
| `task_created` | task id | `deps` (list of task ids) |
| `claim` | task id | none |
| `claim_renewed` | task id | none |
| `claim_lost` | task id | `held_by` (written best-effort in a second transaction) |
| `claim_expired` | task id | `owner` |
| `release` | task id | none |
| `leave` | handle | `released` (task ids) |
| `key_set` | handle | none (the key itself is in `members/<handle>.json` as `ssh_pubkey`, never in events) |
| `compacted` | `ledger` | `events`, `threads`, `intents` (counts archived) |
| `migrated` | `ledger` | `from`, `to` (format versions) |
| `signing_enabled` | `ledger` | `by` (the lead; history before this commit is treated as known-unsigned by `verify`) |
| `lead_transferred` | `ledger` | `from`, `to` (handles), `retargeted` (escalated thread ids moved to the new lead) |
| `intent` | task id | none |
| `conflict` | task id | `with` (handles), `thread`, `tasks`, `reasons` |
| `negotiation_opened` | thread id | `participants`, `tasks` |
| `thread_joined` | thread id | none |
| `propose` | thread id | `round` |
| `accept`, `reject`, `counter` | thread id | `round` (round after the response) |
| `escalated` | thread id | `reason`, `round` (actor may be `system`) |
| `resolved` | thread id | `outcome` (`accepted`, `tie-break`, or a human text), `decision`, `rounds`, `human` (bool), `tasks` |
| `handoff` | task id | `unblocked` (task ids newly ready) |
| `sweep` | `ledger` | counts of `released`, `escalated`, `tiebroken` |

## Kinds written by membership (`membership.py`)
`ledger.init` (subject ledger id), `invite.create` (invite id; `role`), `invite.revoke` (invite id), `member.join` (handle; `invite`), `member.leave` (handle; released/withdrawn lists).

Known inconsistency: membership uses dotted names, core uses underscores. Do not rename without a REQUESTS entry; `report` and consumers must accept both until a migration is agreed.

## Archive
`archive/{events,threads,intents}-YYYYMM.jsonl` hold compacted records (one JSON per line). `Ledger.events()` and `Ledger.thread()` read them transparently; code that reads `events/` directly (e.g. `report.load_events_from_dir`) must also read `archive/events-*.jsonl`.

## Record files (one JSON per object)
`ledger.json`, `members/<handle>.json`, `invites/<id>.json`, `tasks/<id>.json`, `intents/<id>.json`, `threads/<id>.json`, `decisions/<id>.json` plus `.md`, `handoffs/<task>.json` plus `.md`, `events/...`.
Fields are as written by `core.py` and `membership.py` today; read them with `Ledger` or `Tx`, do not parse paths elsewhere.

## Stable Python API
`Ledger(backend, handle)`: `create_task`, `claim`, `release`, `leave`, `post_intent`, `check_conflicts`, `propose`, `respond`, `escalate`, `resolve_human`, `tiebreak`, `sweep`, `handoff`, `get_handoff`, `threads`, `thread`, `decisions`, `events`, `board`, `configure`, `add_member`.
`ops.py` functions mirror these for CLI and MCP and return plain dicts. Errors are `LedgerError` subclasses with a stable `code`.
`LedgerBackend`: `now`, `sync`, `read_tx`, `read`, `list`, `transact`; stats dict `{transactions, commits, pushes, rejected}`.

## Validation
`scripts/check_events.py <ledger-dir>` checks every event file against this table; `tests/lead/test_events_contract.py` runs it over a scripted scenario. Update the `SPEC` table there when you change a kind.
