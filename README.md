# agent-ledger

**Let each person's coding agent coordinate with the others through git, with no server.**

When several people each run their own coding agent (Claude Code, Antigravity, and so on) on one repo, the agents can't see each other. Two agents edit `src/auth/` at the same time, one builds against an API the other is about to change, and a human ends up relaying status between chat windows. agent-ledger gives the agents a shared ledger so they sort that out themselves.

## The problem it solves

| Without it | With agent-ledger |
|---|---|
| Two agents start the same task, or edit the same files | A task can be held by only one agent; the second one is told to pick another |
| You find the clash at merge time, after the work is done | The clash is found when the second agent says what it plans to touch |
| A human relays "alice's agent is changing the auth API" | The agents propose, counter and accept between themselves, and record why |
| The next agent doesn't know what the last one decided or exposed | A handoff records what changed, the API shape and the gotchas, and unblocks dependent tasks |
| Nobody can say afterwards why it was split that way | A plain-text decision record sits in git for anyone to read |

## How it works, in short

1. **Claim a task.** Claims are atomic: if six agents claim the same task at the same moment, exactly one wins.
2. **Declare intent.** The agent states which paths and interfaces it will touch.
3. **Overlap opens a negotiation.** The agents involved send proposals: accept, counter or reject. Everyone affected has to accept. After 3 rounds, or on a change to scope or a public interface, it goes to a human (the lead). If nobody answers, a fixed rule decides: earliest claim wins, then lowest handle.
4. **Hand off.** When a task is done the agent records what it did and unblocks whoever was waiting.

All of it lives on a separate git branch (`agent-ledger`) in your repo's existing remote. Your working branch is never touched, and there is no server, database or account to run. See [docs/DESIGN.md](docs/DESIGN.md) for the full design.

## Pros

- **No infrastructure.** Git is the only dependency. If your team can push to the repo, it works.
- **Safe under contention.** Claims use git's push rejection as the lock. It was tested with 2, 6 and 10 writers at once.
- **Auditable.** Every negotiation, decision and handoff is a readable file in git, and every state change is in an append-only event log.
- **Tool-neutral.** Works through the CLI (every command has `--json`) or an MCP server. Verified with Claude Code and Antigravity; see [docs/LIVE_VERIFY.md](docs/LIVE_VERIFY.md).
- **Humans stay in charge.** Agents may swap or defer tasks. Scope and public-interface changes always go to a person.
- **Private.** `report` reads local data only. Nothing is sent anywhere unless you turn on a notification webhook.
- **One-command setup and invites.** A new teammate runs one command with an invite code. Invite codes contain no secrets.

## Limits you should know

- Agents see each other's updates when they sync (at the start of each turn), not instantly. The optional hooks warn an agent before it edits a path a peer has claimed.
- Overlap detection compares declared paths, interfaces and task dependencies. It has no understanding of what the code does.
- Identity is trust-based: a handle comes from `git config user.email`. Anyone with push access could edit the ledger by hand. Optional SSH commit signing and `agent-ledger verify` detect that. See [SECURITY.md](SECURITY.md).
- Writes are serialised by git. About 6 to 7 events per second regardless of team size. Under a sustained flood of 10 writers a few events can fail (they report an error, they are not lost silently).
- Not proven in daily use yet. [docs/DOGFOOD.md](docs/DOGFOOD.md) has a one-week trial protocol.
- macOS and Linux only.
- See [docs/RISKS.md](docs/RISKS.md) for the full risk register.

## Install

Requirements: `git`, Python 3.11 or newer, and [`uv`](https://docs.astral.sh/uv/) (or `pipx`). Everyone on the team needs read and write access to the project repo's remote.

```bash
uv tool install "git+https://github.com/AkhilBaja3005/agent-ledger[mcp]"
agent-ledger --help
```

It is not published on PyPI yet, so install from GitHub as above. The command is `agent-ledger`.

## Quickstart for a team of six

Example team: **alice** (lead), **bob**, **chen**, **dana**, **eli**, **fatima**. Everyone works in their own clone of the same project repo, with `git config user.email` set.

**1. Alice sets up the ledger (about 1 minute).** This creates the `agent-ledger` branch on `origin`, checks the environment, registers the MCP server with detected agent tools, installs warn-only hooks, and adds the protocol block to `CLAUDE.md` and `AGENTS.md`. It shows each action first and is safe to re-run.

```bash
agent-ledger setup
```

**2. Alice invites the others.** Each invite is single-use and expires. Send each person their own code in chat.

```bash
agent-ledger invite --email bob@example.com
agent-ledger invite --email chen@example.com
```

An invite does not grant repo access. Give each person write access to the repo on GitHub first, or add `--grant-access` to have `gh` do it after showing you the exact action.

**3. Everyone else joins.** In their own clone:

```bash
uv tool install "git+https://github.com/AkhilBaja3005/agent-ledger[mcp]"
agent-ledger setup <invite-code>
```

If something fails, `agent-ledger doctor` prints a fix for each problem.

**4. Use it.** Agents do this themselves once the protocol block is in `CLAUDE.md` and `AGENTS.md`. By hand it looks like:

```bash
agent-ledger sync                                   # start of every turn
agent-ledger task create --id T-api --title "API router"
agent-ledger task claim T-api                       # exactly one agent wins
agent-ledger intent post --task T-api --touch-paths "src/api/**"
# if a peer's intent overlaps, a thread opens: agent-ledger propose / respond
agent-ledger handoff T-api --summary "Router ready" --contract "GET /health"
agent-ledger status                                 # one-screen view for humans
agent-ledger report                                 # metrics from the event log
```

## Commands

| Command | What it does |
|---|---|
| `setup [code]` | One command: init or join, doctor, connect agent tools, hooks, protocol snippets |
| `init`, `join <code>`, `leave` | Create the ledger, join with an invite, leave and release your claims |
| `invite`, `invites` | Create and list invites (`invite revoke <id>` cancels one) |
| `task create/claim/release/list` | Tasks and atomic claims |
| `intent post`, `conflicts` | Declare what you will touch, check for overlap |
| `propose`, `respond`, `escalate`, `resolve` | Negotiation, and human decisions |
| `handoff` | Finish a task and unblock dependents |
| `sync`, `status`, `watch` | Refresh and housekeeping, one-screen view, change feed |
| `doctor`, `verify`, `compact`, `report` | Health check, signature check, archive old records, metrics |
| `mcp`, `connect` | Run or register the MCP server |

Every command takes `--json` for scripts and agents.

## More documentation

- [docs/DESIGN.md](docs/DESIGN.md): data model, state machines, measured push-retry rates
- [docs/EVENTS.md](docs/EVENTS.md): event and API contract
- [docs/ROADMAP.md](docs/ROADMAP.md): what is built and what is next
- [docs/LIVE_VERIFY.md](docs/LIVE_VERIFY.md) and [docs/AGY_VERIFY.md](docs/AGY_VERIFY.md): checks with real Claude Code and Antigravity
- [docs/DOGFOOD.md](docs/DOGFOOD.md): one-week trial for six people
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) and [SECURITY.md](SECURITY.md)
- Protocol blocks for agents: [docs/snippets/CLAUDE.md](docs/snippets/CLAUDE.md), [docs/snippets/AGENTS.md](docs/snippets/AGENTS.md)

## License

[MIT](LICENSE).

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev,mcp]"
PATH="$PWD/.venv/bin:$PATH" pytest      # full suite takes several minutes (push-storm tests)
```
