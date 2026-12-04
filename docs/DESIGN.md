# agent-ledger DESIGN (Phase 0)

## 1. Substrate decision

**Decision: build a minimal own substrate (one JSON file per object, push-rejection as the atomic primitive). Do not adopt Beads, dibs, tl or taskops.** Keep a `LedgerBackend` interface so a mature substrate can be adapted later.

Evaluation basis: READMEs and repo metadata read via `gh api` on 2026-12-04. The candidates were NOT installed or run. They are Go binaries (or need a server) and the install route is an unverified binary download. The own-substrate decision rests on the docs plus the push-rejection spike in section 2, not on running the candidates.

| Tool | Git-only, no server | 6 concurrent writers | CLI + JSON | Install for non-expert | Verdict |
|---|---|---|---|---|---|
| Beads (`bd`) | Partly. Dolt DB; sync via `refs/dolt/data` on the git remote. Default embedded mode is single-writer; multi-writer needs `dolt sql-server`. | Claim is atomic inside one DB, not across clones. Merge is Dolt cell-level, not push-rejection. | Yes | brew / npm / script; Go binary | Rejected: Dolt, not plain-text git; cross-machine claim atomicity unproven. |
| dibs | Local claim files under an advisory lock. Shares state via `git pull`; no cross-clone atomic claim. | Race window between clones. | Yes | `go install` / docker | Rejected as substrate. Good prior art for hooks and TTL claims. |
| tl | Files in `.tl/`, "no automatic push", leases. | Merge conflicts or double claims resolved by humans. | Yes | brew / script | Rejected: no push-rejection atomicity. |
| taskops | Needs `taskops serve`. | Server arbitrates. | Yes | `uv tool install` | Rejected: violates no-server. |
| grite, agent-sync, balls, Wasteland | Not evaluated in depth. Out of Phase 0 time; revisit if the own substrate hurts. | | | | Not evaluated. |

Why own: the product's novelty is the negotiation protocol, which needs claim and thread state changes to be atomic across clones. Only push rejection gives that with git alone. The substrate is about 300 lines (fetch, reset, check, write, commit, push, retry). Install is pure Python (`uv tool install`), no Go toolchain.

Risk of this choice: we own the claim, lease and presence code. Mitigation: `LedgerBackend` interface, tests parameterised over two backends.

## 2. Spike result (`spikes/push_claim_spike.py`)

Bare remote, N clones, threads. Phase A: all N claim `T-same`. Phase B: each claims `T-<self>`. Retry with jittered exponential backoff, up to 12 tries.

| N | exactly 1 winner | all distinct claims succeed | pushes | rejected | rejection rate | elapsed |
|---|---|---|---|---|---|---|
| 2 | yes | yes | 5 | 2 | 40% | 0.6s |
| 6 | yes | yes | 27 | 20 | 74% | 2.2s |
| 10 | yes | yes | 54 | 43 | 80% | 3.8s |

Single run each; not a statistical result. Takeaway: retries are the normal case at N=6, and correctness holds. Cap of 5 tries from the brief is too low for a simultaneous start of 6 distinct claims; DESIGN sets **max 8 tries**, base 50 ms, factor 2, full jitter, cap 1.6 s (to be confirmed in the Phase 4 push storm).

## 3. Architecture

- Shared branch `agent-ledger` (name configurable) on the repo's `origin`. Accessed through a git worktree at `<repo>/.git/agent-ledger-wt` (inside `.git`, so the user's tree and branch are untouched). Branch is an orphan: no source history mixed in.
- Python 3.11+, typer CLI, official MCP SDK. All logic in a `core` package; CLI and MCP are thin wrappers.
- Write protocol (`LedgerBackend.transact`): `fetch` -> `reset --hard origin/branch` -> run check+mutate callback on fresh state -> commit -> `push`. Rejected: loop with backoff. Callback may return ABORT (no commit). After max tries: `LedgerBusyError`.
- Reads: `sync()` = fetch + reset. Called at turn start, before claim, before intent, before acting on an accepted proposal. Never act on cached state: `transact` always re-reads.
- Two tiers: durable records (committed JSON/MD) and presence (`presence/<handle>.json`, TTL 90 s, written to the worktree but excluded from commits via `.gitignore` on the branch and shared only through a `presence` refs-free file push every ~60 s using `--force-with-lease` on a separate branch `agent-ledger-presence`). Presence loss is harmless; claims have their own TTL (default 4 h, renewable) and are what matters.
- One file per object; ids are `<prefix>-<8 hex>` (random), so concurrent creates never collide.
- Clock: all times UTC ISO8601 from local clock; `doctor` warns on skew > 60 s vs the git remote `Date` header or last commit. Expiry is evaluated at read time.

### Layout on the ledger branch
```
ledger.json                 # id, version, settings (invite_policy, enforcement, lead)
members/<handle>.json
invites/<id>.json
tasks/<id>.json             # id,title,deps[],status,claim{owner,ts,expires},handoff_id
intents/<id>.json
threads/<id>.json           # participants, rounds, status, messages[] (ordered)
decisions/<id>.md           # human-readable, front-matter + body
handoffs/<task_id>.md
events/<yyyymmdd>/<ts>-<id>.json   # append-only, one file per event
```

## 4. LedgerBackend interface

```python
class LedgerBackend(Protocol):
    def sync(self) -> None
    def read(self, kind: str, id: str) -> dict | None
    def list(self, kind: str) -> list[dict]
    def transact(self, message: str, fn: Callable[[Tx], T]) -> T   # atomic, retried
    # Tx: read/list/put/delete on fresh state; raise Abort(reason) to stop
    def now(self) -> datetime
```
Implementations: `GitBackend` (own substrate), `MemoryBackend` (tests; in-process lock simulating push rejection with a version counter). All negotiation logic depends only on this.

## 5. Identity and authority
Handle from `git config user.email` mapped through `members/*.json`. Every write goes through `Actor(handle)`; core functions take the actor and reject any message whose `author != actor.handle` or acts on another member's claim. Scoped authority: agent may swap/defer tasks; a message flagged `scope_change` or `interface_change` can only be resolved by a human (`resolve --human`), never auto-accepted. Note: no cryptographic signing; handles are trust-based inside the team (non-goal: auth).

## 6. Message schemas (JSON)
Common: `id, thread, type, author, ts, round, refs[task ids], rationale (<=500 chars)`.
- `propose`: `plan` (task id -> {owner, action: keep|defer|swap|split, paths}), `flags: {scope_change, interface_change}`
- `counter`: like propose, supersedes the open proposal
- `accept` / `reject`: `proposal` id, `proposal_rev` (hash of proposal; stale rev => abort)
- `escalate`: `to` handle(s), `reason`

Other records: Member `{handle,email,tool,role,last_seen,invited_by}`; Invite `{id,inviter,email?,role,expires,status,accepted_by?}`; Intent `{id,task,owner,touch_paths,touch_interfaces,avoid_paths,expires}`; Handoff `{task,author,summary,contracts,gotchas,followups}`; Decision `{id,thread,outcome,rationale,alternatives,affected_tasks,participants[{handle,human}]}`; Event `{id,ts,actor,kind,subject,data}`.

## 7. State machines
**Task**: `open -> claimed -> in_progress -> done`; `claimed -> open` on release/expiry; `blocked` is derived (any dep not `done`).
**Intent**: `active -> expired|withdrawn|done`.
**Thread**: `open(round r) -> resolved | escalated`.
- New intent overlaps (glob match on touch_paths or touch_interfaces; or dependency on peer's task) -> open thread, participants = owners of all overlapping active intents + poster.
- Round r: a proposal is open. Accepted when ALL participants have `accept` with the current `proposal_rev`. Any `reject` or `counter` -> round r+1 (counter becomes the new proposal). Round > 3 -> `escalated` to the lead (or to the participants' humans if no lead).
- Flagged scope/interface proposals: skip agent accept; status `escalated` immediately.
- Participant offline (no presence and claims expired): thread escalates after `thread_ttl` (default 30 min) instead of hanging.
- Resolution writes `decisions/<id>.md` + events in the same commit as the thread status change.

## 8. Tie-break (deterministic)
No agreement and no human answer within `escalation_ttl`: earliest claim timestamp wins the contested paths; equal timestamps -> lowest handle alphabetically. Losers' intents are marked `deferred` with the decision record citing the rule.

## 9. Invites
Code = base64url(JSON `{v,ledger_id,remote,branch,invite_id,inviter,expires,email?,role}`). No secrets. Ledger record is the source of truth: join checks `invites/<id>` exists, is `pending`, unexpired, and `ledger_id`/`inviter` match the record. Single-use: accepting is a `transact` that flips `pending -> accepted` and creates `members/<handle>`; races lose via push rejection. Errors for forged codes are one generic message. `--grant-access` shows the `gh api` call and requires confirmation; verify flags with `gh --help` at implementation time.

## 10. Risks
1. Push contention at scale: ~75% rejection at N=6 in a burst; fine functionally, costs seconds. Mitigation: backoff tuning, batching events per transaction.
2. Own substrate maintenance burden and bugs in lease/expiry logic; adapter allows replacement.
3. Trust-based identity: any member can edit raw files in the ledger branch directly; handles are not enforced cryptographically.
4. Clock skew affects TTL and tie-break; `doctor` check only warns.
5. Presence design (separate branch) is the least validated part; if it misbehaves, fall back to claims-only liveness.
6. Antigravity CLI MCP and AGENTS.md support unverified; CLI-only fallback required.

## 11. Open items for later phases
Verify Antigravity docs; verify `gh` collaborator flags; decide presence implementation after prototyping.

## Deviations (core build)
- **Retry cap raised to 25** (base 100 ms, full jitter, cap 2 s), not 5/8. With 6 writers each emitting 10 events, 12 tries left 10 of 60 events unwritten (`LedgerBusyError`). At 25: 60/60 events, 108 pushes, 41 rejected (38%), ~12 s, two identical runs. Cause: unfair backoff; a writer can lose repeatedly. A fairer scheme (queue/lock hint) is a possible later fix.
- `LedgerBackend` is `now / sync / read_tx / transact`; records are `<kind>/<id>.json`, with `.md` copies for decisions and handoffs.
- Presence tier (section 3) is NOT implemented yet; liveness comes from claim and intent TTLs only.
- Threads merge: a new overlapping intent joins an existing open thread sharing any participant; the open proposal is marked stale so everyone re-accepts.
- Claim `ts` is kept on renewal so tie-break uses the first claim time.
- `claim_lost` events are written in a second best-effort transaction (the first rolls back).

## Deviations
Added by the phase2-3-cli session (2026-12-04). None change the architecture; all are additions or clarifications.

1. **Invite error disclosure (section 9).** Forged, malformed, unknown-id and field-mismatched codes all return the single message `Invalid or expired invite.` Once every code field (ledger_id, inviter, role, expires, email, branch) matches the ledger record, the code is authentic, and specific reasons are returned (already used, revoked, expired, wrong email). Rationale: only a real code holder sees them.
2. **`--grant-access` command.** `gh` has no collaborator subcommand. The command is `gh api -X PUT repos/<owner>/<repo>/collaborators/<user> -f permission=push` (flags checked against `gh api --help`; the endpoint itself is GitHub REST, not verified against a live repo). Requires `--github-user`; with `--json` it runs only when `--yes` is also given. github.com remotes only.
3. **Settings.** `ledger.json` settings carry `invite_policy` (`members` default | `lead`) and `enforcement`. `invite --role lead` is lead-only. The last lead cannot `leave`.
4. **Worktree creation.** Orphan branch is made with `git mktree` + `commit-tree` (no `git worktree add --orphan`, which needs git >= 2.42). `doctor` requires git >= 2.25.
5. **Per-repo config.** The ledger branch name is stored in `git config agent-ledger.branch` after `init`/`join`.
6. **Event paths.** `events` ids are `<yyyymmdd>/<ts>-<id>`, so the backend must support slashes in ids for that kind.
7. **Temporary backend.** `src/agent_ledger/_temp_backend.py` stubs the section 4 interface. Lead replaces it by editing `backend.py` only. Extra GitBackend methods phase 2 needs: `remote_url`, `remote_has_branch`, `attached`, `create_branch`, `attach`, plus `branch`, `repo`, `wt` attributes.
8. **Antigravity (verified 2026-12-04 from antigravity.google/docs and local `agy` 's `--help`).** MCP supported: `agy mcp add <name> <cmd> [args]`, or JSON `mcpServers` in `~/.gemini/config/mcp_config.json` / workspace `.agents/mcp_config.json`. AGENTS.md is read from the launch folder up to the repo root. No hook system verified; hooks stay Claude Code + git only.

### Phase 3 deviations
9. **MCP SDK.** Official `mcp` 2.x (`mcp.server.mcpserver.MCPServer`; FastMCP was renamed). Optional extra: `agent-ledger[mcp]`. Server is `agent-ledger mcp` (stdio); repo from `$AGENT_LEDGER_REPO` or cwd. Tools shipped now: `ledger_status`, `ledger_list`, `check_conflicts`, `invite_create`, `invites_list`, `invite_revoke`, `ledger_leave` (needs `confirm=true`), `ledger_doctor`. Task/claim/intent/negotiation tools are NOT exposed yet: they need the lead's core.
10. **Hooks are warn-only and Claude Code + git only.** Claude Code: PreToolUse on `Edit|Write|MultiEdit`, prints `systemMessage` + `additionalContext` and never a `permissionDecision` (format checked against code.claude.com hooks docs, 2026-12-04). git: `pre-commit` block between `# agent-ledger-begin/end` markers, always exit 0, silent if the binary is missing. Hooks have a 6 s timeout and swallow all errors. Conflict = another member's active, unexpired intent whose `touch_paths`/`avoid_paths` glob matches (`**` supported). Install: `agent-ledger hook install|uninstall`.
11. **`connect`.** `agent-ledger connect claude-code|antigravity [--run]` prints (or runs after confirmation) `claude mcp add -s project agent-ledger -- agent-ledger mcp` or `agy mcp add agent-ledger agent-ledger mcp`.
12. **Env hardening needed in GitBackend.** Git exports `GIT_DIR`/`GIT_INDEX_FILE` to hooks. Any ledger git call made from inside a hook must clear `GIT_*` env first (the hook entry does this; the lead's GitBackend should pass a scrubbed env itself).

## Measured push-retry rates (Phase 5)
`scripts/storm_bench.py N 50`: N writers, 50 events each, all concurrent, one bare remote on the local disk, one macOS machine, one run per cell (not statistics). Retry cap 25 for the first table, 40 for the second.

| N | cap | events present | pushes | rejected | rejection rate | time | worst retries on one write |
|---|---|---|---|---|---|---|---|
| 2 | 25 | 100/100 | 110 | 10 | 9% | 15 s | 10 |
| 6 | 25 | 298/300 | 446 | 148 | 33% | 48 s | 20 |
| 10 | 25 | 491/500 | 860 | 369 | 43% | 77 s | 22 |
| 6 | 40 | 300/300 | 407 | 107 | 26% | 46 s | 34 |
| 10 | 40 | 497/500 | 835 | 338 | 40% | 75 s | 39 |

Reading: throughput is flat at about 6.5 events/s whatever N is, because pushes serialise on the remote. At N=6 with cap 40 nothing was lost. At N=10 three events out of 500 still failed with `LedgerBusyError` (an error, never a silent loss). A sustained 50-events-each storm is far harsher than real use, where a writer emits an event per agent action. Default cap is now **40**. A fairer scheme (a queue or lock hint) is the fix if N=10 must be lossless.
The `report` command estimates the rejection rate from `data.attempt` on events; it came out lower than the exact count (e.g. 25% vs 33% at N=6, cap 25) because a transaction that exhausts its retries writes no event. Treat the report figure as a lower bound.

## L1 write path (v2): deadline-based retry
`CloneBackend` now retries until `deadline_s` (default 90 s) instead of a fixed count (`max_tries` is only a 500 safety cap). A writer fails with `LedgerBusyError` only after waiting 90 s, so starvation no longer drops events at normal load. Backoff stays jittered exponential (base 0.1 s, cap 2 s).
Tuning of base and cap (0.05/0.5 and 0.02/0.25 against 0.1/2.0 at N=10) was started and then abandoned: two other agent sessions were running test suites on the same machine (load average 36), which distorts push timing (one run took 183 s and 67% rejection against 75 s and 40% earlier). The numbers in the table above came from a quieter machine. Re-run `scripts/storm_bench.py` on an idle machine or in CI before trusting any tuning claim. `AL_BASE`, `AL_CAP`, `AL_DEADLINE` environment variables set the parameters.
Batching and a lock hint were not built: with pushes serialising at about 150 ms each, they only help if measured gains appear on an idle machine.

## L2 signed records (opt-in)
- Setting: `git config agent-ledger.sign true` (or `CloneBackend(sign=True, sign_key=path)`) makes every ledger commit SSH-signed (`gpg.format=ssh`).
- Members carry `ssh_pubkey` (set at `add_member(ssh_pubkey=...)` or `set_pubkey`, which writes a `key_set` event without the key).
- `signing.verify_ledger(worktree)` checks the rules in the module docstring and caches verified commits in `.git/agent-ledger-verified`.
- Known limits: it does not stop someone with push access from enrolling a new member record (invite flow guards that); keys of removed members are not retired; the signature proves identity, not that the author acted in good faith.
- Tests: `tests/lead/test_signing.py` (unsigned commit, non-member key, key swap, default unsigned mode unchanged, cache).

## L3 compaction
`Ledger.compact(older_than_days=30)` (one transaction) moves events, resolved threads and dead intents older than the cutoff into `archive/{events,threads,intents}-YYYYMM.jsonl`, deduplicated by id. Decisions and handoffs stay as files. `Ledger.events()` and `Ledger.thread()` read the archive, so `report` numbers are identical before and after (tested on both backends). Compacting twice is a no-op; two compactors racing with a claim both finish and the claim lands (tested). 1,000 synthetic events collapse to at most 3 event files plus a few archive files. Not done: `report.load_events_from_dir` (Track A) does not read `archive/` yet; `docs/EVENTS.md` says so.

## L4 overlap beyond declared globs (opt-in)
`overlap.changed_files(repo, base)` lists files actually changed (working tree, untracked, and commits vs `base`); `Ledger.check_files(files)` returns which of them fall inside a peer's active intent. Tested: disjoint declared globs, yet an edit of a peer's file is caught. Not built: symbol-level checking with tree-sitter. Track C's hook is the consumer.

## L5 presence tier: decision = cut (reasoned, not measured)
A presence tier needs a heartbeat. Agents run as short CLI calls or per-turn MCP calls, not as a long-lived process, so nothing exists to heartbeat reliably; a second "who is online" source would also disagree with claim state. Liveness already exists: a claim renewed by `claim` and an intent each carry an expiry, and `sweep` escalates a thread when a participant has neither. The cost of a heartbeat would have been small (6 members at one push a minute is about 1.5% of the measured 6.5 pushes/s capacity), so the reason to cut is design fit, not load. Revisit only if dogfooding shows people want to see who is online between claims.

## Ledger format versioning and migration
`ledger.json` has `version` (missing = 1). `migrate.FORMAT_VERSION` is what this tool understands (1 today).
- Ledger newer than the tool: every operation refuses with `ledger_too_new` ("Upgrade agent-ledger"). `doctor` fails the `ledger.json` check. We never guess at an unknown format.
- Ledger older than the tool: writes refuse with `ledger_outdated` until the lead runs `agent-ledger migrate`. Nothing is rewritten behind anyone's back.
- `agent-ledger migrate [--check]` (lead only) runs the registered steps `MIGRATIONS[N]` (upgrade N to N+1) and bumps the version in ONE transaction, with a `migrated` event. A second migrator racing it re-reads and does nothing.
- To change the format: bump `FORMAT_VERSION`, add the step, add a test, note it here. Never edit a released step.
- No real migration exists yet. The mechanism is tested with a fake v1 to v2 step on both backends (`tests/lead/test_migrate.py`, `tests/lead/test_migrate_cli.py`). It is not exposed as an MCP tool on purpose: a migration is an administrator action.
- Not covered: two clients on different tool versions writing at once. A too-new ledger refuses old clients, but an old client that read before the bump and writes after is stopped only by the next read of `ledger.json` (every write transaction re-reads it).
