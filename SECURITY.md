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

## 4. Reporting Vulnerabilities

Do not open public issues with exploit details or leaked credentials. Contact the repository maintainers privately and rotate any exposed credentials immediately.
