# Handoff: Claude Code CLI session (Track C)

Paste the prompt below into Claude Code CLI after running the setup commands.

## Setup (run once, from the main checkout)

```bash
cd /Users/akhilbaja/Documents/Akhil/agent-ledger
git switch main && git pull -q
cd ../agent-ledger-cli && git switch -c v2-cli main
python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev,mcp]"
```

## Prompt

```text
You are Track C on "agent-ledger" v2. Repo: this worktree, branch v2-cli (cut from main). Read docs/ROADMAP.md first, then docs/DESIGN.md and docs/EVENTS.md (the lead writes EVENTS.md first; if it is missing, start with C1 and C5, which do not need it).

Your files (edit only these): src/agent_ledger/{cli,ops,setup,hooks,connect,notify,mcp_server,membership,doctor,session,gh}.py, docs/snippets/*, pyproject.toml, docs/LIVE_VERIFY.md. Never edit tests/** or .github/** (Track A owns them); put tests for your code in tests/ only by sending a request line to docs/handoff/REQUESTS.md, OR add new files under tests/track_c/ which you own.
Never edit core.py, backend.py, overlap.py, signing.py, compact.py (the lead owns them). If you need a core change, add a line to docs/handoff/REQUESTS.md.

Do these in order, one small commit each, running the full test suite before every commit (PATH must include .venv/bin so the agent-ledger CLI resolves):
C1 `agent-ledger setup [code] [--yes]`: idempotent one-command path (init or join, doctor, connect for each detected agent tool, hooks, protocol snippet in CLAUDE.md and AGENTS.md between marker comments so reruns replace instead of duplicating). Show each action before doing it.
C3 Live verification: with the real Claude Code here, run connect, confirm every MCP tool is listed and callable, exercise the PreToolUse hook for real. Verify Antigravity (`agy mcp add --help` first). Write pass/fail tables with versions in docs/LIVE_VERIFY.md. Do not assume flags: check --help or docs.
C2 Real-time warnings: fast PreToolUse and pre-commit checks from a cache refreshed by sync (background refresh if older than 30 s); warn by default, block as a config option; never exceed the 6 s timeout; never fail a command on error. Measure added latency with a warm cache and record it.
C6 `status` one-screen view and `watch`.
C4 Opt-in notifications (stdout, generic webhook, gh issue comment) on escalated/resolved events; webhook URL only in local git config, never in the ledger.
C5 PyPI-ready packaging: metadata, `uv build`, clean-venv wheel install smoke test, check the name is free. Do NOT upload anywhere; stop and ask the user before any publish.
C7 verify/compact CLI and MCP wrappers once the lead exposes ops.verify and ops.compact.

Rules: macOS and Linux only; CLI and MCP stay thin wrappers (logic in ops.py/setup.py); every command supports --json; never push anywhere (the lead pushes); never write secrets into the ledger, logs or fixtures; ask the user only for blockers. Report after each item: what works, what is untested, what you changed from the docs.
```
