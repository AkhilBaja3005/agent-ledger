"""Signed ledger commits (opt-in) and `verify`.

What this proves: every commit on the ledger branch was made by a key that belongs to a ledger member,
and the key's member email equals the commit's committer email. It does NOT stop a person with push
access from enrolling their own new member record; that is checked by the invite flow, not by git.

Rules checked, oldest commit first, against the key set as it was built up through history:
1. The commit must carry a valid SSH signature (`git verify-commit`, gpg.format=ssh).
2. The signing key must be listed as `ssh_pubkey` in a member record that exists in the parent state,
   or in a member record this very commit creates (a joiner signs their own join).
3. The signer's email must equal the commit's committer email.
4. A commit that changes an existing member's `ssh_pubkey` must be signed by that member's old key
   or by a member whose role is `lead`.
The root commit (empty tree, written by `init`) is skipped.
5. Optional cutoff: `ledger.json` may hold `signing_start` (set by the lead with `enable_signing`). Commits
   before the first commit that contains it are known-unsigned and are not checked. That commit itself must be
   signed by a key whose member has role `lead`. `signing_start` may not change or disappear afterwards.
Without a `signing_start`, every commit is checked.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

CACHE_FILE = "agent-ledger-verified"
GOOD = re.compile(r'Good "git" signature for (\S+) with \S+ key (\S+)')


def _git(cwd, *args, env=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env)


def _members_at(cwd, sha: str) -> dict[str, dict]:
    out = _git(cwd, "ls-tree", "-r", "--name-only", sha, "members/").stdout.split()
    members = {}
    for p in out:
        if p.endswith(".json"):
            r = _git(cwd, "show", f"{sha}:{p}")
            if r.returncode == 0:
                try:
                    m = json.loads(r.stdout)
                    members[m["handle"]] = m
                except (ValueError, KeyError):
                    pass
    return members


def _start_at(cwd, sha: str):
    r = _git(cwd, "show", f"{sha}:ledger.json")
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout).get("signing_start")
    except ValueError:
        return None


def _key_blob(pubkey: str) -> str:
    return " ".join(pubkey.split()[:2])


def verify_ledger(wt_path: str, use_cache: bool = True) -> dict:
    """Verify the ledger branch checked out at `wt_path`. Returns {ok, checked, bad:[{commit, reason}]}."""
    wt = str(wt_path)
    git_dir = Path(_git(wt, "rev-parse", "--git-dir").stdout.strip())
    if not git_dir.is_absolute():
        git_dir = Path(wt) / git_dir
    cache = git_dir / CACHE_FILE
    commits = _git(wt, "rev-list", "--reverse", "HEAD").stdout.split()
    bad: list[dict] = []
    checked = 0
    done = set(cache.read_text().split()) if (use_cache and cache.exists()) else set()
    parent_members: dict[str, dict] = {}
    start = None
    has_cutoff = _start_at(wt, commits[-1]) is not None if commits else False
    for sha in commits:
        members = _members_at(wt, sha)
        now_start = _start_at(wt, sha)
        is_cutoff = start is None and now_start is not None
        before_cutoff = start is None and now_start is None and has_cutoff
        start_changed = start is not None and now_start != start
        if is_cutoff:
            start = now_start
        if before_cutoff:
            parent_members = members
            continue
        if sha in done:
            parent_members = members
            continue
        tree_empty = _git(wt, "ls-tree", "-r", "--name-only", sha).stdout.strip() == ""
        if tree_empty:
            parent_members = members
            continue
        checked += 1
        trusted = {**parent_members}
        for h, m in members.items():
            if h not in parent_members:
                trusted[h] = m  # joiner signs own join
        if is_cutoff:
            trusted = {**members}  # the lead registers their key in the cutoff commit itself
        signers = [f'{m["email"]} {_key_blob(m["ssh_pubkey"])}' for m in trusted.values() if m.get("ssh_pubkey")]
        reason = None
        if not signers:
            reason = "no member has an ssh_pubkey yet"
        else:
            with tempfile.NamedTemporaryFile("w", delete=False, suffix=".signers") as f:
                f.write("\n".join(signers) + "\n")
            try:
                r = _git(wt, "-c", "gpg.format=ssh", "-c", f"gpg.ssh.allowedSignersFile={f.name}",
                         "verify-commit", sha)
            finally:
                os.unlink(f.name)
            m = GOOD.search(r.stderr + r.stdout)
            if r.returncode != 0 or not m:
                reason = "missing or invalid signature, or key not a member's"
            else:
                principal = m.group(1)
                committer = _git(wt, "log", "-1", "--format=%ce", sha).stdout.strip()
                if principal.lower() != committer.lower():
                    reason = f"signer {principal} differs from committer {committer}"
                else:
                    reason = _check_key_changes(parent_members, members, principal, _signer_key(trusted, principal))
                    if reason is None and is_cutoff:
                        signer = next((x for x in trusted.values()
                                       if x.get("email", "").lower() == principal.lower()), None)
                        if not (signer and signer.get("role") == "lead"):
                            reason = "signing_start must be set in a commit signed by a lead"
        if reason is None and start_changed:
            reason = "signing_start changed or removed after it was set"
        if reason:
            bad.append({"commit": sha, "reason": reason})
        parent_members = members
    if use_cache and not bad:
        cache.write_text("\n".join(commits) + "\n")
    return {"ok": not bad, "checked": checked, "bad": bad}


def _signer_key(trusted: dict, email: str) -> str | None:
    for m in trusted.values():
        if m.get("email", "").lower() == email.lower() and m.get("ssh_pubkey"):
            return _key_blob(m["ssh_pubkey"])
    return None


def _check_key_changes(old: dict, new: dict, signer_email: str, signer_key: str | None) -> str | None:
    signer = next((m for m in new.values() if m.get("email", "").lower() == signer_email.lower()), None)
    for h, m in new.items():
        if h in old and _key_blob(old[h].get("ssh_pubkey", "") or "") != _key_blob(m.get("ssh_pubkey", "") or ""):
            old_key = _key_blob(old[h].get("ssh_pubkey", "") or "")
            is_lead = bool(signer and signer.get("role") == "lead")
            if not (is_lead or (old_key and signer_key == old_key)):
                return f"key of {h} changed without the old key or a lead signing"
    return None
