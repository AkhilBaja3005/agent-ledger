# Security Model

`agent-ledger` is designed for **small, cooperating engineering teams** that already share push access to a Git repository.

## 1. Trust-Based Identity (Default Mode)

- In default (unsigned) mode, a member's handle is resolved from `git config user.email` matched against `members/<handle>.json`.
- `Ledger(backend, handle)` enforces actor scoping in Python (`AuthorityError` if an actor tries to act for another handle), **but any teammate with Git push access to the `agent-ledger` branch can edit raw files or forge `user.email` locally**.
- Invite codes are signed-free `base64url(JSON)` payloads containing metadata only (`ledger_id`, `remote`, `branch`, `invite_id`, `inviter`, `expires`, optional `email`/`role`). Forged, unknown, or mismatched codes return a single generic error (`Invalid or expired invite.`) so attackers cannot probe invite state.

## 2. What Commit Signing Fixes (Opt-in `require_signatures`)

When commit signing (`git commit -S` with `gpg.format=ssh` and `members/<handle>.json` `ssh_pubkey`) and `verify` are enabled:
- Every transaction commit on the `agent-ledger` branch is cryptographically signed by the author's SSH key.
- `verify` checks every commit on the ledger branch against registered member public keys and rejects forged or hand-edited unsigned records.
- **What signing does NOT fix**:
  - A compromised member machine (with access to that member's unlocked SSH signing key) can still author valid-looking records as that member.
  - Signing verifies *who* committed a ledger change, not *availability* (a malicious member with repo push access could still force-push unless branch protection is enabled).

## 3. Public Repository Exposure

Everything on the `agent-ledger` branch is stored as plain JSON and Markdown in Git history:
- **Never put secrets, API keys, tokens, credentials, or private webhook URLs** in task titles, intents, negotiation rationales, decisions, handoffs, invite codes, or test fixtures.
- On a **public repository**, anyone on the internet can read the `agent-ledger` branch, including:
  - Member handles and email addresses (`members/*.json`, `decisions/*.md`).
  - Task IDs, file globs (`touch_paths`), interface names (`touch_interfaces`), and engineering rationales.
  - Event timestamps and activity patterns (`events/`).
- Notification webhook URLs (e.g., Slack incoming webhooks) must be stored in local `git config` only, never committed to the ledger branch.

## 4. Threat Model

The table and notes below state plainly what is mitigated today and what is not. See also [docs/RISKS.md](docs/RISKS.md).

- **Prompt injection through ledger text:** Task titles, intents, proposals, handoffs, and decisions are free-text strings written by peers and read by your coding agent.
  - *Mitigated:* `core._msg` truncates negotiation rationales to 500 characters; untrusted-data framing in protocol snippets, CLI `--json`, and MCP output is planned (Track C).
  - *Not mitigated:* `core` stores and returns raw instruction-like text in `title`, `rationale`, `summary`, and `contract`. A peer can embed prompt-injection text, and an LLM that ignores protocol framing could act on it.
- **Secrets in history:**
  - *Mitigated:* Notification webhook URLs stay in local `git config` only. A secrets scanner (`secrets_scan.py`) on free-text CLI/MCP writes is planned (Track C).
  - *Not mitigated:* Nothing currently blocks a user or agent from committing an API key, token, or private key into a task title, rationale, or handoff. Because git history is append-only, any committed secret must be rotated immediately and purged from history.
- **Public repo means public ledger:**
  - *Mitigated:* Invite codes contain metadata only and no secrets.
  - *Not mitigated:* On a public repository, the `agent-ledger` branch is world-readable. Member emails, handles, file globs, interface names, engineering rationales, and activity timestamps are exposed to anyone.
- **Malicious member:** A member with valid push access (and, if signing is on, their own SSH key) can abuse the protocol.
  - *Mitigated:* `verify` detects unsigned/hand-edited commits and unauthorized `ssh_pubkey` changes; `round_cap` (3 rounds) limits negotiation loops; a proposer cannot self-accept their own proposal.
  - *Not mitigated:* Today there is no rate limit, no per-member concurrent claim limit, and no size cap on `task.title` (100 KB titles succeed). A malicious member can spam events, claim every open task, auto-accept peers' proposals, or force-push/delete the `agent-ledger` branch unless GitHub branch protection is enabled.
- **Supply chain (install from `main`, no pin):**
  - *Mitigated:* None in the install command today (`uv tool install "git+https://github.com/AkhilBaja3005/agent-ledger[mcp]"` tracks `main` without a tag or commit pin).
  - *Not mitigated:* Anyone installing from `main` receives unpinned commits automatically until tagged, reproducible PyPI releases are published. Pin a specific commit SHA in `uv tool install` if you need repeatability now.
- **Hook abuse:**
  - *Mitigated:* `setup` installs warn-only hooks (`PreToolUse`, `pre-commit`) that read the local cache without network calls.
  - *Not mitigated:* Hooks run in the developer's local environment with the user's permissions, and are warn-only so an agent or user can ignore or disable them. A compromised repo `.git/hooks/` or hook script is outside `agent-ledger`'s trust boundary.

## 5. Reporting Vulnerabilities

Do not open public issues with exploit details or leaked credentials. Contact the repository maintainers privately and rotate any exposed credentials immediately.
