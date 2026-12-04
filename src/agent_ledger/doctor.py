"""`doctor`: environment and ledger health checks. Pure data out; CLI renders."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from .backend import BackendError, GitBackend
from .backend import parse_iso
from .errors import LedgerError

SKEW_WARN_S = 60


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str | None = None


def _git(repo, *a):
    return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True)


SHARED_EMAIL = re.compile(r"(noreply(?!\.github\.com)|no-reply|@example\.(com|org|net)$|^(admin|root)@)", re.I)
EMAIL_FIX = 'git config user.email "you@yourcompany.com"   # your own address, unique per person'


def email_problem(email: str) -> tuple[str, str, str] | None:
    """(kind, detail, fix) when `git config user.email` is missing or looks shared; None if fine."""
    email = (email or "").strip()
    if not email:
        return ("missing", "git user.email is not set (ledger identity is your email)", EMAIL_FIX)
    if SHARED_EMAIL.search(email):
        return ("shared", f"'{email}' looks like a shared or placeholder address; members would be indistinguishable",
                EMAIL_FIX)
    return None


def _signing_checks(be, members, me, add) -> None:
    """State of signing for this checkout: config, key, registration, and history verification."""
    from .session import signing_pubkey
    key = signing_pubkey(be.repo)
    if not key:
        add("signing", "warn", "agent-ledger.sign is on but no usable public key is configured (user.signingkey)",
            "agent-ledger setup --sign")
    elif not (me or {}).get("ssh_pubkey"):
        add("signing", "warn", "signing on, but your public key is not registered on your member record",
            "agent-ledger key set")
    elif " ".join(me["ssh_pubkey"].split()[:2]) != key:
        add("signing", "warn", "your registered public key differs from git user.signingkey", "agent-ledger key set")
    else:
        add("signing", "ok", f"on; key {key.split()[0]} registered")
    nokey = sorted(m["handle"] for m in members if not m.get("ssh_pubkey"))
    add("signing keys", "warn" if nokey else "ok",
        f"member(s) without ssh_pubkey: {', '.join(nokey)}" if nokey else "every member has an ssh_pubkey",
        "each member: agent-ledger setup --sign" if nokey else None)
    if key:
        try:
            from .signing import verify_ledger
            v = verify_ledger(str(be.wt))
            add("signature history", "ok" if v["ok"] else "warn",
                f"{v['checked']} new commit(s) verified" if v["ok"] else f"{len(v['bad'])} commit(s) fail verification",
                None if v["ok"] else "agent-ledger verify")
        except Exception as e:  # noqa: BLE001
            add("signature history", "warn", f"could not verify: {str(e)[:120]}")


def run_doctor(be: GitBackend) -> list[dict]:
    out: list[Check] = []
    add = lambda *a, **k: out.append(Check(*a, **k))  # noqa: E731

    v = re.search(r"(\d+)\.(\d+)", _git(be.repo, "--version").stdout)
    if v and (int(v[1]), int(v[2])) >= (2, 25):
        add("git", "ok", f"git {v[0]}")
    else:
        add("git", "fail", "git >= 2.25 required", "upgrade git")
    add("python", "ok" if sys.version_info >= (3, 11) else "fail", sys.version.split()[0])

    email = _git(be.repo, "config", "user.email").stdout.strip()
    name = _git(be.repo, "config", "user.name").stdout.strip()
    if email and name:
        add("git identity", "ok", email)
    else:
        add("git identity", "fail", "user.name/user.email not set (commits would fail)",
            'git config user.email you@example.com && git config user.name "You"')

    prob = email_problem(email)
    if prob:
        add("email", "fail" if prob[0] == "missing" else "warn", prob[1], prob[2])
    else:
        add("email", "ok", email)

    url = be.remote_url()
    if not url:
        add("remote", "fail", f"no remote named '{be.remote}'", f"git remote add {be.remote} <url>")
        return [asdict(c) for c in out]
    add("remote", "ok", url)
    try:
        has = be.remote_has_branch()
    except BackendError as e:
        add("remote reachable", "fail", str(e))
        return [asdict(c) for c in out]
    add("remote reachable", "ok", "ls-remote succeeded")
    if not has:
        add("ledger branch", "fail", f"'{be.branch}' not on remote", "agent-ledger init")
        return [asdict(c) for c in out]
    add("ledger branch", "ok", f"origin/{be.branch} present")

    if not be.attached():
        add("worktree", "warn", f"{be.wt} missing", "agent-ledger join <code>")
        return [asdict(c) for c in out]
    dirty = _git(be.wt, "status", "--porcelain").stdout.strip()
    add("worktree", "warn" if dirty else "ok", "uncommitted changes in ledger worktree" if dirty else str(be.wt),
        "git -C <worktree> reset --hard" if dirty else None)

    try:
        be.sync()
    except BackendError as e:
        add("sync", "fail", str(e))
        return [asdict(c) for c in out]
    ledger = be.read("ledger", "ledger")
    if not ledger:
        add("ledger.json", "fail", "branch exists but has no ledger.json")
        return [asdict(c) for c in out]
    from . import migrate as mg
    st = mg.status(ledger)
    if st["state"] == "too_new":
        add("ledger.json", "fail", f"{ledger['id']} is format v{st['ledger_version']}, newer than this tool (v{st['tool_version']})",
            "uv tool upgrade agent-ledger-git")
    elif st["state"] == "outdated":
        add("ledger.json", "warn", f"{ledger['id']} is format v{st['ledger_version']}, tool expects v{st['tool_version']}",
            "ask the lead to run: agent-ledger migrate")
    else:
        add("ledger.json", "ok", f"{ledger['id']} v{ledger['version']}")

    members = be.list("members")
    mine = [m for m in members if m.get("email", "").lower() == email.lower()]
    add("membership", "ok" if mine else "fail",
        f"you are '{mine[0]['handle']}'" if mine else f"'{email}' not in members/", None if mine else "agent-ledger join <code>")
    dup = [m["handle"] for m in members if email and m.get("email", "").lower() == email.lower()]
    if len(dup) > 1:
        add("email", "fail", f"your email '{email}' is used by {len(dup)} members ({', '.join(sorted(dup))}); "
            "identity is ambiguous", EMAIL_FIX + "; then re-join with the new address")
    if not any(m.get("role") == "lead" for m in members):
        add("lead", "warn", "no member has role 'lead'")

    ts = _git(be.wt, "log", "-1", "--format=%ct", "HEAD").stdout.strip()
    if ts.isdigit():
        skew = int(ts) - datetime.now(timezone.utc).timestamp()
        if skew > SKEW_WARN_S:
            add("clock", "warn", f"last ledger commit is {int(skew)}s in the future; local clock may be behind",
                "enable NTP time sync")
        else:
            add("clock", "ok", "no skew detected vs last commit (remote Date header not checked)")

    sign_local = _git(be.repo, "config", "agent-ledger.sign").stdout.strip().lower() in ("true", "1", "yes")
    required = bool((ledger.get("settings") or {}).get("require_signatures"))
    if sign_local or required:
        _signing_checks(be, members, mine[0] if mine else None, add)
    else:
        add("signing", "ok", "off (opt-in): ledger commits are not signed", "agent-ledger setup --sign")

    now = be.now()
    stale = [r["id"] for r in be.list("invites") if r["status"] == "pending" and parse_iso(r["expires"]) <= now]
    add("invites", "warn" if stale else "ok", f"{len(stale)} expired-but-pending" if stale else "no stale invites",
        "agent-ledger invite revoke <id>" if stale else None)
    exp = [t["id"] for t in be.list("tasks")
           if (t.get("claim") or {}).get("expires") and parse_iso(t["claim"]["expires"]) <= now
           and t.get("status") in ("claimed", "in_progress")]
    add("claims", "warn" if exp else "ok", f"{len(exp)} expired claims" if exp else "no expired claims")

    add("gh", "ok" if shutil.which("gh") else "warn",
        "gh found" if shutil.which("gh") else "gh not installed (only needed for --grant-access)")
    return [asdict(c) for c in out]
