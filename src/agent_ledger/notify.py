"""Opt-in notifications on `escalated` and `resolved` events (stdout, generic webhook, gh issue comment).

Config lives ONLY in local git config (.git/config), never in the ledger:
  agent-ledger.notify              comma list of providers: stdout, webhook, gh-issue-comment (unset = off)
  agent-ledger.notify-webhook-url  URL for `webhook` (may embed a secret: never printed, logged or committed)
  agent-ledger.notify-gh-issue     issue number or URL for `gh-issue-comment`
Delivery state (which events were sent to which provider) is a local file in the git dir. Every sync only
sends events not yet delivered, so a repeat sync sends nothing. Failures are reported, never raised.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from .errors import LedgerError

PROVIDERS = ("stdout", "webhook", "gh-issue-comment")
KINDS = ("escalated", "resolved")
STATE_NAME = "agent-ledger-notified.json"
MAX_FIELD = 300
HTTP_TIMEOUT_S = 5


def _git(top: Path, *a: str) -> str:
    r = subprocess.run(["git", *a], cwd=top, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def _state_path(top: Path) -> Path:
    from .hooks import cache_path
    return cache_path(top, STATE_NAME)


def load_state(top: Path) -> dict:
    try:
        return json.loads(_state_path(top).read_text())
    except Exception:  # noqa: BLE001
        return {}


def save_state(top: Path, st: dict) -> None:
    p = _state_path(top)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, p)


# ------------------------------------------------------------------ config

def get_config(top: Path) -> dict:
    provs = [p.strip() for p in _git(top, "config", "agent-ledger.notify").split(",") if p.strip()]
    return {"providers": [p for p in provs if p in PROVIDERS],
            "webhook_url": _git(top, "config", "agent-ledger.notify-webhook-url") or None,
            "gh_issue": _git(top, "config", "agent-ledger.notify-gh-issue") or None}


def safe_view(cfg: dict) -> dict:
    """Config for display: a webhook URL is reduced to scheme://host (paths and tokens hidden)."""
    u = cfg.get("webhook_url")
    host = None
    if u:
        pu = urlparse(u)
        host = f"{pu.scheme}://{pu.hostname}/…" if pu.hostname else "(invalid)"
    return {"providers": cfg["providers"], "webhook": host, "gh_issue": cfg.get("gh_issue")}


def set_config(top: Path, providers: list[str], url: str | None = None, issue: str | None = None) -> dict:
    bad = [p for p in providers if p not in PROVIDERS]
    if bad:
        raise LedgerError(f"unknown provider(s) {bad}; use {PROVIDERS}", "bad_args")
    if "webhook" in providers:
        u = url or get_config(top)["webhook_url"]
        if not u or urlparse(u).scheme not in ("http", "https") or not urlparse(u).hostname:
            raise LedgerError("webhook needs --url with an http(s) URL", "bad_args")
        _set(top, "agent-ledger.notify-webhook-url", u)
    if "gh-issue-comment" in providers:
        i = issue or get_config(top)["gh_issue"]
        if not i:
            raise LedgerError("gh-issue-comment needs --issue <number|url>", "bad_args")
        _set(top, "agent-ledger.notify-gh-issue", str(i))
    _set(top, "agent-ledger.notify", ",".join(providers))
    return safe_view(get_config(top))


def _set(top: Path, key: str, val: str) -> None:
    subprocess.run(["git", "config", "--local", key, val], cwd=top, check=True)


def disable(top: Path) -> dict:
    subprocess.run(["git", "config", "--local", "--unset", "agent-ledger.notify"], cwd=top, capture_output=True)
    return safe_view(get_config(top))


# ------------------------------------------------------------------ messages

def _cut(s) -> str:
    s = str(s or "").replace("\r", " ").replace("\n", " ").strip()
    return s if len(s) <= MAX_FIELD else s[:MAX_FIELD - 1] + "…"


def build_message(ev: dict, thread: dict | None, decision: dict | None, ledger_id: str) -> dict:
    """Only ids, handles, task ids and short rationale text: no code, no remote URL, no config."""
    d = ev.get("data") or {}
    kind = ev["kind"]
    th = thread or {}
    parts = th.get("participants", [])
    tasks = d.get("tasks") or th.get("tasks") or []
    if kind == "escalated":
        why = _cut(d.get("reason"))
        text = f"[agent-ledger] thread {ev['subject']} ESCALATED (participants: {', '.join(parts) or '?'}; " \
               f"tasks: {', '.join(tasks) or '?'}). Reason: {why}. A human decision is needed."
    else:
        why = _cut((decision or {}).get("rationale") or d.get("outcome"))
        text = f"[agent-ledger] thread {ev['subject']} RESOLVED ({_cut(d.get('outcome'))}, " \
               f"{d.get('rounds', '?')} round(s), by {'a human' if d.get('human') else 'agents'}; " \
               f"participants: {', '.join(parts) or '?'}; tasks: {', '.join(tasks) or '?'}). Rationale: {why}"
    return {"event": kind, "event_id": ev["id"], "ts": ev["ts"], "thread": ev["subject"], "participants": parts,
            "tasks": tasks, "rationale": why, "decision": d.get("decision"), "ledger": ledger_id, "text": text}


# ------------------------------------------------------------------ providers

def _send_stdout(msg: dict, cfg: dict) -> None:
    # never print here: this also runs inside the MCP stdio server, where stdout is the protocol channel.
    # The CLI prints these lines; MCP returns them in the tool result.
    cfg["_lines"].append(msg["text"])


def _send_webhook(msg: dict, cfg: dict) -> None:
    url = cfg["webhook_url"]
    if not url:
        raise LedgerError("webhook URL not configured", "notify_config")
    req = urllib.request.Request(url, data=json.dumps(msg).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "agent-ledger"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:  # noqa: S310  http(s) enforced in set_config
            if r.status >= 300:
                raise LedgerError(f"webhook returned HTTP {r.status}", "notify_failed")
    except LedgerError:
        raise
    except Exception as e:  # noqa: BLE001  never echo the URL: it may hold a secret
        raise LedgerError(f"webhook delivery failed ({type(e).__name__})", "notify_failed")


def _send_gh(msg: dict, cfg: dict) -> None:
    if not shutil.which("gh"):
        raise LedgerError("gh not installed", "notify_failed")
    r = subprocess.run(["gh", "issue", "comment", str(cfg["gh_issue"]), "--body", msg["text"]],
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise LedgerError("gh issue comment failed", "notify_failed")


SENDERS = {"stdout": _send_stdout, "webhook": _send_webhook, "gh-issue-comment": _send_gh}


# ------------------------------------------------------------------ driver

def mark_baseline(top: Path, events: list[dict]) -> None:
    """Called when notifications are first enabled: existing events are history, not news."""
    st = load_state(top)
    for ev in events:
        if ev["kind"] in KINDS:
            for p in PROVIDERS:
                st[f"{ev['id']}:{p}"] = 0
    save_state(top, st)


def process(top: Path, be, events: list[dict]) -> dict:
    """Deliver new escalated/resolved events to each configured provider once. Never raises."""
    out = {"sent": 0, "failed": [], "providers": [], "lines": []}
    try:
        cfg = get_config(top)
        cfg["_lines"] = out["lines"]
        out["providers"] = cfg["providers"]
        if not cfg["providers"]:
            return out
        st = load_state(top)
        ledger_id = (be.read("ledger", "ledger") or {}).get("id", "")
        for ev in events:
            if ev["kind"] not in KINDS:
                continue
            todo = [p for p in cfg["providers"] if f"{ev['id']}:{p}" not in st]
            if not todo:
                continue
            thread = be.read("threads", ev["subject"])
            dec = be.read("decisions", (ev.get("data") or {}).get("decision")) if ev["kind"] == "resolved" else None
            msg = build_message(ev, thread, dec, ledger_id)
            for p in todo:
                try:
                    SENDERS[p](msg, cfg)
                    st[f"{ev['id']}:{p}"] = 1
                    save_state(top, st)  # persist per delivery: a crash can't cause a double send
                    out["sent"] += 1
                except Exception as e:  # noqa: BLE001
                    out["failed"].append({"event": ev["id"], "provider": p, "error": str(e)})
    except Exception as e:  # noqa: BLE001
        out["failed"].append({"error": f"notify error ({type(e).__name__})"})
    return out
