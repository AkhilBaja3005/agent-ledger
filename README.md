# agent-ledger

A git-backed, zero-server coordination layer for concurrent coding agents. State lives on an orphan `agent-ledger` branch mounted inside `.git/agent-ledger-wt`, using git push-rejection as the atomic primitive so your working tree and branches stay untouched.

See [docs/DESIGN.md](docs/DESIGN.md) for the full contract, [docs/DOGFOOD.md](docs/DOGFOOD.md) for dogfooding instructions, [SECURITY.md](SECURITY.md) for the threat model, and [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) for common fixes.

---

## 5-Minute Six-Person Quickstart (`setup` + Invites)

Assume a shared Git repository with six teammates: **alice** (lead), **bob**, **chen**, **dana**, **eli**, and **fatima**.

### 1. Install & verify identity (each teammate, 1 min)
```bash
uv tool install "agent-ledger[mcp]"
git config user.name "<your-handle>"
git config user.email "<your-handle>@example.com"
```

### 2. Lead initializes the ledger (alice, 1 min)
One-command setup (initializes the ledger if needed, runs `doctor`, connects detected agent tools, installs warn-only hooks, and inserts the protocol snippet into `CLAUDE.md` / `AGENTS.md`):
```bash
agent-ledger setup --yes --json
```
Or step by step:
```bash
agent-ledger init --handle alice --json
agent-ledger doctor --json
```
This creates an orphan `agent-ledger` branch on `origin` and mounts `.git/agent-ledger-wt`. Your `main` branch is untouched.

### 3. Lead creates single-use invites (alice, 1 min)
Invite codes are base64url JSON payloads containing **no secrets or tokens**:
```bash
for member in bob chen dana eli fatima; do
  agent-ledger invite --role member --email "${member}@example.com" --json
done
```
Send each teammate their single-use invite code (plus grant repo push access if needed via GitHub).

### 4. Teammates join (bob, chen, dana, eli, fatima, 1 min)
Each teammate runs in their own clone:
```bash
agent-ledger setup <invite-code> --yes --json
```
(Or `agent-ledger join <invite-code> --json && agent-ledger doctor --json`.)

### 5. Claim, declare intent, negotiate, and report (1 min)
```bash
# Sync at turn start
agent-ledger sync --json

# Create & claim a task
agent-ledger task create --id T-api --title "Build API router" --json
agent-ledger task claim T-api --json

# Declare paths/interfaces you plan to touch
agent-ledger intent post --task T-api --touch-paths "src/api/**" --json

# If a peer's intent overlaps, a thread opens automatically (propose / respond accept|counter|reject)
# Finish with a handoff to unblock dependent tasks:
agent-ledger handoff T-api --summary "Router ready" --contract "GET /health" --json

# After the session, summarize the append-only event log:
agent-ledger report --json
```

---

## Agent Protocol & Tool Integration

`agent-ledger setup` inserts the protocol block between marker comments in `CLAUDE.md` and `AGENTS.md` (safe to re-run; never duplicates). Manual snippets are also in:
- Claude Code: [`docs/snippets/CLAUDE.md`](docs/snippets/CLAUDE.md)
- Antigravity / generic `AGENTS.md` agents: [`docs/snippets/AGENTS.md`](docs/snippets/AGENTS.md)

See [docs/AGY_VERIFY.md](docs/AGY_VERIFY.md) for verified Antigravity CLI (`agy`) MCP and `AGENTS.md` support.

---

## Running the QA Suite

```bash
pytest
```
Includes core (`MemoryBackend` and `GitBackend`), CLI end-to-end scenarios, concurrency/push-storm tests, chaos tests (`tests/chaos/`), PR check, dogfooding scripts, and docs sanity checks.
