# agent-ledger roadmap v2: from MVP to production

Status at start of v2: Phases 0-5 of the original brief are on `main` (88 tests, CI green on Ubuntu and macOS, Python 3.11 and 3.12). Measured push behaviour is in `docs/DESIGN.md` (N=6: 300/300 events at retry cap 40; N=10: 497/500).

Goal of v2: make the tool safe and pleasant for a real team, and find out with real use whether negotiation helps. Order of value: (1) agents notice conflicts early, (2) setup takes one command, (3) records can be trusted, (4) the ledger stays fast as it grows, (5) a week of real dogfooding.

## 1. Who does what

Three workers, each in its own git worktree, each owning a disjoint set of files so merges stay trivial.

| Track | Worker | Theme | Owns (only this worker edits these paths) |
|---|---|---|---|
| L | Lead (Claude Code, main worktree) | Core: write path, signing, compaction, overlap, schemas | `src/agent_ledger/{backend,core,overlap,signing,compact}.py`, `docs/DESIGN.md`, `docs/EVENTS.md`, `scripts/{storm_bench,check_events}.py`, `tests/lead/**` |
| C | Claude Code CLI (worktree `../agent-ledger-cli`) | Setup, hooks, notifications, packaging, live agent verification | `src/agent_ledger/{cli,ops,setup,hooks,connect,notify,mcp_server,membership,doctor,session,gh}.py`, `docs/snippets/*`, `pyproject.toml`, `docs/LIVE_VERIFY.md` |
| A | Antigravity CLI (worktree `../agent-ledger-qa`) | Tests, chaos, PR action, dogfood tooling, docs | `tests/**` (except `tests/lead/`, `tests/track_c/`), `.github/**`, `src/agent_ledger/{report,prcheck}.py`, `scripts/{chaos,dogfood}*`, `README.md`, `SECURITY.md`, `docs/{DOGFOOD,TROUBLESHOOTING,AGY_VERIFY}.md` |

Rules that keep this working:
- A worker never edits a file owned by another track. Needs a change there? Open a note in `docs/handoff/REQUESTS.md` (one line: who, file, what, why). The owner does it or declines.
- Public Python API between tracks is frozen in `docs/EVENTS.md` (event kinds and data fields) and the `Ledger` method signatures. Changing one needs a REQUESTS.md entry and a version bump line in `docs/EVENTS.md`.
- Every branch rebases on `main` before opening a PR. CI must be green. The lead merges (the lead is the only integrator).
- Small commits. Run the full suite before each PR. Never push to `main` directly except the lead.
- No secrets in code, fixtures, logs or invite codes. Pushes happen only to the repo's own remote or test bare remotes.

## 2. Milestones

| Milestone | Contents | Exit test |
|---|---|---|
| M0 (day 0) | L0 freeze of event and API contract | `docs/EVENTS.md` merged; C and A can start |
| M1 "usable" | C1 setup, C2 live warnings, C3 live verify, A1 chaos, A2 missing scenarios, L1 fair write path | A new person goes from nothing to a working agent in under 5 minutes, measured by hand; chaos suite green |
| M2 "trustworthy" | L2 signing, L3 compaction, C4 notifications, A3 PR action, C5 PyPI dry run | Forged record is rejected by `verify`; PR check comments decisions on a test PR |
| M3 "learn" | A4 dogfood tooling, A5 docs, one real week with six people | `docs/DOGFOOD.md` filled in with real numbers and a go/no-go |

## 3. Work packages

Each package lists: files, steps, done when, depends on.

### Lead (L)

**L0. Freeze contracts (do first, about 1 hour).**
- Write `docs/EVENTS.md`: every event kind, its `subject`, its `data` fields and types (taken from `core.py` and `membership.py`), plus the stable `Ledger` and `ops` function signatures.
- Done when: a script `scripts/check_events.py` can validate an event file against the doc and the full suite uses it in one test.
- Depends on: nothing. Blocks: C4, A3, A4.

**L1. Fair, cheaper write path.**
- Steps: (a) batch pending events from one Ledger call into the same commit (already one transaction; add `Tx.emit_deferred` to merge notifications); (b) add an optional lock-hint file `locks/writer.json` with a short TTL so a writer that just lost backs off behind the current holder; (c) shallow `fetch --depth 1` for reads; (d) re-run `scripts/storm_bench.py` at N=2/6/10 and update the table in `DESIGN.md`.
- Done when: N=10, 50 events each, loses 0 events in 3 consecutive runs, and rejection rate at N=6 is below 20%. If the lock-hint does not beat the current backoff, revert it and document the result.
- Depends on: nothing.

**L2. Signed records and `verify`.**
- Steps: (a) sign each committed transaction with the member's SSH key via `git commit -S` with `gpg.format=ssh` when configured (opt-in setting `require_signatures`); (b) add `signing.py` with `verify_branch(backend)` that checks every commit on the ledger branch is signed by a key listed in `members/<handle>.json` (`ssh_pubkey` field added at join); (c) `ops.verify` returns a list of bad commits; (d) refuse to act on unverifiable state when `require_signatures` is on.
- Done when: test where a member hand-edits a record without a valid signature is reported by `verify`; unsigned mode behaves exactly as today.
- Depends on: C owns the `verify` CLI command wrapper (C7); L2 provides `ops.verify`.

**L3. Compaction and archive.**
- Steps: (a) `compact.py`: move resolved threads and events older than N days into `archive/<yyyymm>.jsonl`; (b) keep decisions and handoffs as plain files (humans read them); (c) a `compact` transaction that is safe to race (idempotent, push rejection retries); (d) readers (`Ledger.events`) transparently read archive files.
- Done when: a ledger with 5,000 synthetic events compacts to under 20 files in `events/`, `report` gives identical numbers before and after, and a concurrent compact plus claim race passes.
- Depends on: L0.

**L4. Smarter overlap (opt-in).**
- Steps: `overlap.py` with a pluggable checker: default is the current glob and interface logic; add `git diff --name-only` based checking (files actually changed on the member's branch vs base) and an optional symbol-level checker using `tree-sitter` if installed. `Ledger.post_intent` calls the checker through one function.
- Done when: a test where two members declare disjoint globs but modify the same file is flagged by the diff checker; checker is off by default.
- Depends on: L0. C2 consumes it for hooks.

**L5. Presence decision.**
- Steps: prototype a presence file with TTL on a separate branch; measure push traffic; decide keep or cut. Write the result in `DESIGN.md`.
- Done when: decision recorded with numbers. Default expectation: cut it and rely on claim and intent TTL.
- Depends on: L1.

**L6. Integration and review (continuous).** Review every PR from C and A against the ownership table, run the full suite, merge, keep `main` green, update `DESIGN.md` Deviations.

### Claude Code CLI (C)

**C1. `agent-ledger setup` (the one-command path).**
- Steps: new `setup.py` plus a `setup` command. In a repo it does, idempotently and showing each action first: `init` or `join <code>`; `doctor`; `connect` for every detected agent tool (Claude Code, Antigravity), with `--yes` to skip prompts; install hooks (`hook install`); append the protocol snippet to `CLAUDE.md` and `AGENTS.md` between marker comments so re-running replaces, never duplicates; print what is left for the human.
- Done when: on a clean clone, `agent-ledger setup <code>` ends with doctor all green; running it twice changes nothing (test asserts file hashes equal); works when only one agent tool is installed.
- Depends on: nothing (uses existing commands).

**C2. Real-time conflict warnings.**
- Steps: (a) Claude Code `PreToolUse` hook for Edit/Write/MultiEdit calls a fast local check (`hooks.py`) that reads a cache file refreshed by `sync` plus a background refresh if older than 30 s; (b) warning text names the holder, task and thread id; (c) git pre-commit hook does the same with a block mode option (`enforcement: block`); (d) hook must never exceed the 6 s timeout and never fail a command by error.
- Done when: hook added latency is under 150 ms with a warm cache (measured and recorded); a scripted fake-agent test edits a claimed path and gets the warning text; broken network produces no failure.
- Depends on: L0.

**C3. Live verification with real agents.**
- Steps: with real Claude Code, run `agent-ledger connect`, add the MCP server, confirm every tool is listed and callable; run the `PreToolUse` hook for real; do the same with Antigravity (`agy mcp add`); write what works and what does not, with exact versions, in `docs/LIVE_VERIFY.md`.
- Done when: both tools have a pass/fail table; every failure is either fixed or listed in `docs/TROUBLESHOOTING.md` request to A.
- Depends on: C1.

**C4. Escalation notifications (opt-in).**
- Steps: `notify.py` with providers `stdout` (default), `webhook` (generic JSON POST to a URL in config, which can point at a Slack incoming webhook), and `gh-issue-comment`. Triggered by `escalated` and `resolved` events during `sync`. Message contains thread id, participants, rationale, never the full code or secrets. Webhook URL stored in local git config, never in the ledger.
- Done when: tests with a local HTTP server show one POST per escalation, none on repeat sync; no URL appears in any ledger file (scan test).
- Depends on: L0.

**C5. PyPI-ready packaging (publish needs user approval).**
- Steps: complete `pyproject.toml` metadata (readme, license, classifiers, URLs); `uv build`; install the wheel in a clean venv and run the quickstart; check the name `agent-ledger` is free on PyPI and pick a fallback name if not; add a `release.yml` workflow draft (A owns `.github`, so send it as a REQUESTS.md entry).
- Done when: a clean-venv wheel install passes the smoke test; a TestPyPI upload is prepared but NOT run until the user says go.
- Depends on: nothing.

**C6. Status and watch.**
- Steps: `status` shows one screen (members, who holds what, open threads with age, escalations, unblocked tasks, pending invites); `agent-ledger watch` polls every 15 s and prints only changes, so a human can leave it in a terminal.
- Done when: snapshot tests for both outputs; JSON mode stable.
- Depends on: nothing.

**C7. `verify` and `compact` commands.** Thin CLI and MCP wrappers over `ops.verify` and `ops.compact` once L2 and L3 expose them. No logic here.

### Antigravity CLI (A)

**A1. Chaos and robustness tests.**
- Steps: `tests/chaos/` with: kill `git push` mid-run (SIGKILL a subprocess) and check the ledger is consistent after retry; clock skew of +/- 10 minutes on one member (tie-break, expiry, doctor warning); remote unreachable then back (clear error, no corruption); two members create the same task id at once; corrupted JSON file in the ledger (readers skip it with a clear error, do not crash).
- Done when: all pass in CI; any bug found is filed as a REQUESTS.md entry to the owner with a failing test attached.
- Depends on: nothing.

**A2. Missing brief scenarios through the CLI.**
- Steps: fatima goes offline mid-negotiation then rejoins and catches up; backend-swap (same negotiation tests on Memory and Git backends, one parametrised file); seventh member joins mid-project and sees full history; three-party overlap and chain dependencies end to end via CLI; stale-state race via CLI.
- Done when: each scenario is a named test; the checklist in section 10 of the original brief is ticked in `tests/CHECKLIST.md`.
- Depends on: nothing.

**A3. GitHub Action: PR coordination check.**
- Steps: `src/agent_ledger/prcheck.py` (read-only): given a PR's changed files and author, report paths claimed by others and the decisions that cover them; `.github/actions/ledger-check/action.yml` runs it and posts one updating comment; mode `warn` (default) or `fail`. Needs a read token for the ledger branch (same repo, so `GITHUB_TOKEN` is enough).
- Done when: a test PR in a scratch repo gets the comment; a PR touching a peer-claimed path is marked in warn mode and fails in fail mode.
- Depends on: L0.

**A4. Dogfood tooling.**
- Steps: `scripts/dogfood_survey.py` creates a one-page weekly log template (collisions, wasted work, surprises); `scripts/dogfood_compare.py` joins the hand log with `report` JSON and prints agreement and gaps; add a trend line to CI benchmark output.
- Done when: running both on the synthetic acceptance scenario produces a readable comparison.
- Depends on: L0.

**A5. Docs and security.**
- Steps: refresh `README.md` quickstart for the `setup` command; `docs/TROUBLESHOOTING.md` from real errors seen; `SECURITY.md` (threat model: trust-based identity, what signing fixes, what public repo exposure means); `docs/AGY_VERIFY.md` from C3's findings.
- Done when: a person who has not seen the project follows the README and reaches a green `doctor` (A asks the user to try it or watches one try).
- Depends on: C1, C3.

**A6. CI hardening.**
- Steps: cache pip, upload test timing, add a nightly job running the N=10 storm and chaos suite, add `concurrency` and path filters, pin action versions by SHA. Branch protection is a repo setting: write the exact steps in `docs/TROUBLESHOOTING.md` for the user to do; do not change settings.
- Done when: nightly run is green three nights in a row.
- Depends on: A1.

## 4. Dependency graph (short)

L0 -> (C2, C4, A3, A4, L3, L4). C1 -> (C3, A5). A1 -> A6. L1 -> L5. L2 -> C7. L3 -> C7. Everything else is independent and can start at once after L0.

## 5. Rough order of work per person

- Lead: L0, L1, L2, L3, L4, L5, with L6 review throughout.
- Claude Code CLI: C1, C3, C2, C6, C4, C5, C7.
- Antigravity CLI: A1, A2, A3, A4, A5, A6.

## 6. Risks to watch

1. Hand-offs drift: if the event contract changes without a REQUESTS entry, A's report and A3 break. Mitigation: the L0 validator test.
2. Signing needs SSH key setup on every machine: make it opt-in and make `doctor` explain every failure.
3. A real week of use may show agents ignore the protocol. If so, the fix is stronger hooks, not more features.
4. Public repo: no real secrets anywhere; the history is already scanned once, repeat the scan before every release.

## 7. Definition of done for v2

All M1 to M3 exit tests pass, CI is green on both operating systems, the one-week dogfood is run and `docs/DOGFOOD.md` contains real numbers, and the lead has written the go/no-go.
