# Track C report (Claude Code CLI, branch v2-cli)

All seven tasks (C1 to C7) are implemented and committed, one commit per task, in the suggested order. Nothing was pushed.

Full suite at the end: `241 passed in 618s`, no skips, no failures (`pytest -q -p no:cacheprovider -rs`). Baseline before this work was 160 tests, so Track C added tests alongside the existing ones. Each task also ran its targeted tests before commit.

## What changed

| Task | Commit | Summary |
|---|---|---|
| C1 | 5bdabad | Prompt-injection rule added to `PROTOCOL` in `setup.py` (what `setup` writes into CLAUDE.md / AGENTS.md) and to both `docs/snippets/` files. New `ops.mark_untrusted` adds an `untrusted` key (`notice` plus the list of free-text field paths) to `--json` output (`cli._run`) and to every MCP tool result. The MCP server instructions carry the rule too. Tests: `tests/track_c/test_untrusted.py`. |
| C2 | 40a316b | New `src/agent_ledger/secrets_scan.py`. Patterns: `ghp_`/`gho_`/..., `github_pat_`, `AKIA`/`ASIA`, `sk-`, PEM private key header, `password=`/`password:` with a non-trivial value, and a long base64/hex token right after a key/token/secret word. UUIDs are excluded. Guards propose, respond, handoff, intent post, resolve and escalate. Refusal code is `secret_detected` and never echoes the secret. Override: `--allow-secret` (CLI), `allow_secret` (MCP). Tests: `test_secrets_scan.py` (patterns, false positives, CLI, MCP). |
| C4 | ada29e7 | `doctor.email_problem`. `doctor` gets an `email` check (missing = fail, shared-looking = warn, duplicate across members = fail) with a one-line fix. `setup` checks first: missing email stops setup, shared-looking email is a `warn` action. Tests: `test_email_check.py`. |
| C3 | e9105c1 | `hooks.local_changes` (wraps `overlap.changed_files`, local git only). Both the Claude PreToolUse hook and the git pre-commit hook now match the target files and the files already changed in the checkout against peer intents from the cache. Warn-only by default; no network. Warning marks files "already changed in your checkout". Tests: `test_hooks_changed.py`, including a dead-origin test and a spy that checks only `git diff` / `git ls-files` run. |
| C7 | 711a52a | `ops.sync` sweeps only if the last sweep was at least 600 s ago (or never, or the clock went backwards, or the stamp is corrupt). Stamp is `agent-ledger-sweep.json` inside `.git`, not in the ledger. Result carries `sweep.swept`. Tests: `test_sync_sweep.py` with a fake clock. |
| C5 | f26784b | `agent-ledger setup --sign`. Shows a plan, then: use the configured `user.signingkey`, else an existing `~/.ssh/id_ed25519|ecdsa|rsa` key, else create `~/.ssh/agent-ledger_ed25519` (ed25519, empty passphrase). Never overwrites (`key_exists` error), never reads a private key (only checks existence and reads `.pub`). Sets `agent-ledger.sign=true`, sets `user.signingkey` only if unset, registers the public key (at init/join, or via `key set` for an existing member). `doctor` reports signing state (off / on / key mismatch / unregistered) and runs `verify`. Tests: `test_setup_sign.py` (temporary HOME). |
| C6 | 5540c8f | `Ledger.transfer_lead(new_handle)` in `core.py` (only edit outside Track C files, as allowed), `agent-ledger lead transfer <handle>`, `ops.lead_transfer`. Only the current lead may call it (`authority`), target must be an existing member (`not_found`), not the current lead (`invalid_state`). Updates `settings.lead` and both member roles, retargets escalated threads that pointed at the old lead, writes a `lead_transferred` event (row added to SPEC in `scripts/check_events.py` and to `docs/EVENTS.md`). Tests: `tests/lead/test_lead_transfer.py` on memory and git backends, plus CLI test; events contract test is green. |

## Files touched outside the Track C list

- `scripts/check_events.py` and `docs/EVENTS.md`: SPEC row and table row for `lead_transferred`, as C6 requires. `scripts/` is Track A's area, so expect a trivial merge touch there.
- `src/agent_ledger/core.py`: C6 only.

## Skipped or deviated

- Nothing skipped.
- C7: the task text says sync should start sweeping when it is stale, but `sync` already swept on every call (there is no separate `sweep` command), and each sweep writes an event commit. I implemented the throttle as specified; it reduces ledger writes, and stalled/offline threads still escalate through `sync` alone (tested).
- C5: creating a key under `--yes` counts as consent, since `--yes` is the user's explicit "do not ask" flag and the plan is printed first. Without `--yes` the user is asked before key creation.

## Open questions for the lead

1. **Signing an existing ledger.** Turning signing on for a ledger that already has unsigned commits makes `verify` report those commits, and the commit that registers a member's first key is signed by a key not yet in the parent state, so `verify` flags it. Signing works cleanly only when enabled before `init`/`join`. Fixing it needs a core rule (for example, accept a first-key enrolment signed by the new key) or an agreed "signing starts at commit X" marker. Not changed here.
2. **Untrusted field list.** `FREE_TEXT_KEYS` in `ops.py` is a fixed set (rationale, summary, title, plan, gotchas, ...). New free-text record fields in core must be added to it.
3. **Secrets scanner is heuristic.** It can miss secrets and can flag odd prose; `--allow-secret` is the escape hatch. No scan of task titles in `task create` (not in the task list).
4. **Duplicate email.** CLI `join` refuses a second handle for an already-registered email, so a duplicate can only appear through hand edits or another client; `doctor` flags it as `fail`.
5. **Shared-email list.** Flags `noreply`/`no-reply`, `@example.(com|org|net)`, `admin@`, `root@`. GitHub `users.noreply.github.com` addresses are flagged as shared-looking even though they are per-user; say if you want them allowed.
