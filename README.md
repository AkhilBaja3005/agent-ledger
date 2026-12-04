# agent-ledger

A git-backed, zero-server coordination layer for concurrent coding agents. State lives on an orphan `agent-ledger` branch mounted inside `.git/agent-ledger-wt`, using git push-rejection as the atomic primitive so your working tree and branches stay untouched.

See [docs/DESIGN.md](docs/DESIGN.md) for the full contract and [docs/DOGFOOD.md](docs/DOGFOOD.md) for dogfooding instructions.

---

## 5-Minute Six-Person Quickstart (with Invites)

Assume a shared Git repository with six teammates: **alice** (lead), **bob**, **chen**, **dana**, **eli**, and **fatima**.

### 1. Install & verify identity (each teammate, 1 min)
```bash
uv tool install agent-ledger
git config user.name "<your-handle>"
git config user.email "<your-handle>@example.com"
```

### 2. Lead initializes the ledger (alice, 1 min)
```bash
agent-ledger init --lead alice --json
agent-ledger doctor --json
```
This creates an orphan `agent-ledger` branch on `origin` and mounts `.git/agent-ledger-wt`. Your `main` branch is untouched.

### 3. Lead creates single-use invites (alice, 1 min)
Invite codes are base64url JSON payloads containing **no secrets or tokens**:
```bash
for member in bob chen dana eli fatima; do
  agent-ledger invite create --role member --email "${member}@example.com" --json
done
```
Send each teammate their single-use invite code (plus grant repo push access if needed via GitHub).

### 4. Teammates join (bob, chen, dana, eli, fatima, 1 min)
Each teammate runs in their own clone:
```bash
agent-ledger join <invite-code> --json
agent-ledger doctor --json
```

### 5. Claim, declare intent, negotiate, and report (1 min)
```bash
# Create & claim a task
agent-ledger task create --id T-api --title "Build API router" --json
agent-ledger task claim T-api --json

# Declare paths/interfaces you plan to touch
agent-ledger intent post --task T-api --touch-paths "src/api/**" --json

# If a peer's intent overlaps, a thread opens automatically (propose / accept / counter)
# After the session, summarize the append-only event log:
agent-ledger report --json
```

---

## Agent Protocol Snippets

Copy the snippet for your coding agent into your project (both are under 40 lines):
- Claude Code: [`docs/snippets/CLAUDE.md`](docs/snippets/CLAUDE.md)
- Antigravity / generic `AGENTS.md` agents: [`docs/snippets/AGENTS.md`](docs/snippets/AGENTS.md)

> **Note on Antigravity support**: Antigravity automatically discovers `AGENTS.md` (and `GEMINI.md`) from the working directory up to the repository root, and supports MCP servers configured in `~/.gemini/config/mcp_config.json` (or plugin `mcp_config.json`), with CLI `--json` as the universal fallback.

---

## Running the QA Suite

```bash
pytest
```
Until core and CLI/MCP merge into `main`, core/CLI-dependent tests skip cleanly with an explicit reason while the simulation harness, deterministic fake agent, report module, and docs checks run and pass.
