# Handoff: Antigravity CLI session (Track A)

Paste the prompt below into Antigravity CLI after running the setup commands.

## Setup (run once, from the main checkout)

```bash
cd /Users/akhilbaja/Documents/Akhil/agent-ledger
git switch main && git pull -q
cd ../agent-ledger-qa && git switch -c v2-qa main
python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev,mcp]"
```

## Prompt

```text
You are Track A on "agent-ledger" v2. Repo: this worktree, branch v2-qa (cut from main). Read docs/ROADMAP.md first, then docs/DESIGN.md and docs/EVENTS.md (the lead writes EVENTS.md first; if missing, start with A1 and A2).

Your files (edit only these): tests/**, .github/**, src/agent_ledger/{report,prcheck}.py, scripts/chaos*, scripts/dogfood*, README.md, SECURITY.md, docs/{DOGFOOD,TROUBLESHOOTING,AGY_VERIFY}.md.
Never edit other src files (core.py, backend.py belong to the lead; cli.py, ops.py, hooks.py etc. belong to Track C). When a test finds a bug there, keep the failing test (mark it xfail with the reason), and add one line to docs/handoff/REQUESTS.md naming the owner, file and failing test.

Do these in order, one small commit each, with the full suite run before every commit (PATH must include .venv/bin):
A1 tests/chaos/: kill git push mid-run and check consistency after retry; +/- 10 minute clock skew on one member (tie-break, expiry, doctor warning); remote unreachable then back; same task id created by two members at once; a corrupted JSON file in the ledger (readers skip it with a clear error, no crash).
A2 Missing brief scenarios through the CLI, one named test each: fatima offline mid-negotiation then rejoin; backend swap (same negotiation tests on MemoryBackend and GitBackend, one parametrised file); seventh member joins mid-project and sees full history; three-party overlap; chain dependencies; stale-state race. Tick every item of section 10 of the original brief in tests/CHECKLIST.md.
A3 src/agent_ledger/prcheck.py (read-only) plus .github/actions/ledger-check/action.yml: comment on a PR which changed paths are claimed by others and which decisions cover them; warn mode default, fail mode optional. Test it in a scratch repo or with recorded fixtures; never touch real repo settings.
A4 scripts/dogfood_survey.py and scripts/dogfood_compare.py: weekly hand-log template, then compare the hand log with `agent-ledger report --json`.
A5 Refresh README quickstart around `agent-ledger setup` once Track C ships it; write docs/TROUBLESHOOTING.md from real errors; SECURITY.md (trust-based identity, what signing fixes, what a public repo exposes); docs/AGY_VERIFY.md from Track C's docs/LIVE_VERIFY.md and your own checks of Antigravity (verify MCP and AGENTS.md support from its docs, do not assume).
A6 CI hardening: pip cache, nightly N=10 storm plus chaos job, pin actions by SHA, concurrency groups. Branch protection is a repo setting: write the steps in docs/TROUBLESHOOTING.md for the user; do not change settings.

Rules: macOS and Linux only; tests use only local temp bare remotes; never push anywhere (the lead pushes); never put secrets in fixtures or logs; ask the user only for blockers. Report after each item: what passes, what is flaky or xfail, what you need from other tracks.
```
