"""Warn-only enforcement: conflict check core + installers for Claude Code and git pre-commit hooks.

Hooks NEVER block: every path swallows errors and exits 0 (DESIGN: enforcement=warn).
"""
from __future__ import annotations

import json
import os
import re
import signal
import stat
import subprocess
import sys
from pathlib import Path

from .backend import LedgerBackend, parse_iso
from .membership import Actor

CLAUDE_CMD = "agent-ledger hook claude-pretool"
GIT_BEGIN, GIT_END = "# agent-ledger-begin", "# agent-ledger-end"
HOOK_TIMEOUT_S = 6


def glob_to_regex(pat: str) -> re.Pattern:
    i, out = 0, ""
    while i < len(pat):
        c = pat[i]
        if pat[i:i + 3] == "**/":
            out += "(?:.*/)?"; i += 3; continue
        if pat[i:i + 2] == "**":
            out += ".*"; i += 2; continue
        out += "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
        i += 1
    return re.compile(out + "$")


def path_matches(pattern: str, path: str) -> bool:
    pattern = pattern.lstrip("./")
    if pattern.endswith("/"):
        pattern += "**"
    return bool(glob_to_regex(pattern).match(path.lstrip("./")))


def find_conflicts(be: LedgerBackend, actor: Actor, paths: list[str]) -> list[dict]:
    now = be.now()
    out = []
    for i in be.list("intents"):
        if i.get("owner") == actor.handle or i.get("status", "active") != "active":
            continue
        if i.get("expires") and parse_iso(i["expires"]) <= now:
            continue
        for pat in list(i.get("touch_paths", [])) + list(i.get("avoid_paths", [])):
            for p in paths:
                if path_matches(pat, p):
                    out.append({"path": p, "owner": i["owner"], "intent": i["id"], "pattern": pat,
                                "task": i.get("task")})
    return out


def format_warning(conflicts: list[dict]) -> str:
    lines = [f"agent-ledger: {c['path']} is covered by {c['owner']}'s active intent {c['intent']}"
             f" (pattern {c['pattern']}" + (f", task {c['task']}" if c.get("task") else "") + ")."
             for c in conflicts]
    return "\n".join(lines) + "\nWarning only. Coordinate via the ledger (propose/negotiate) before editing."


def _rel(top: Path, p: str) -> str:
    try:
        return str(Path(p).resolve().relative_to(top.resolve()))
    except ValueError:
        return p


class _Timeout(Exception):
    pass


def _with_timeout(fn):
    def h(*_):
        raise _Timeout()
    signal.signal(signal.SIGALRM, h)
    signal.alarm(HOOK_TIMEOUT_S)
    try:
        return fn()
    finally:
        signal.alarm(0)


def claude_pretool(stdin_text: str) -> dict | None:
    """Claude Code PreToolUse (Edit|Write|MultiEdit). Returns JSON to print, or None. Never raises."""
    from .session import open_ledger, toplevel
    try:
        ev = json.loads(stdin_text or "{}")
        fp = (ev.get("tool_input") or {}).get("file_path")
        if not fp:
            return None

        def work():
            top = toplevel(Path(ev.get("cwd") or os.getcwd()))
            be, _, actor = open_ledger(top)
            return find_conflicts(be, actor, [_rel(top, fp)])
        conflicts = _with_timeout(work)
        if not conflicts:
            return None
        msg = format_warning(conflicts)
        return {"systemMessage": msg,
                "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": msg}}
    except BaseException:  # noqa: BLE001  warn-only: never disturb the tool call
        return None


def git_precommit(repo: Path | None = None) -> str | None:
    """Return warning text for staged files overlapping others' intents; never raises."""
    from .session import open_ledger, toplevel
    try:
        top = toplevel(repo)
        from .session import configured_branch, git as _g
        # the ledger's own commits (in the ledger worktree) must never trigger, or sync resets the index mid-commit
        if _g(top, "rev-parse", "--abbrev-ref", "HEAD") == configured_branch(top):
            return None
        staged = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=top, capture_output=True,
                                text=True).stdout.split()
        if not staged:
            return None
        # git exports GIT_DIR/GIT_INDEX_FILE to hooks; they would redirect our ledger-worktree git calls
        for k in [k for k in os.environ if k.startswith("GIT_") and k not in ("GIT_SSH", "GIT_SSH_COMMAND")]:
            del os.environ[k]

        def work():
            be, _, actor = open_ledger(top)
            return find_conflicts(be, actor, staged)
        c = _with_timeout(work)
        return format_warning(c) if c else None
    except BaseException:  # noqa: BLE001
        return None


# ------------------------------------------------------------ installers

def install_claude(repo: Path) -> Path:
    """Merge a PreToolUse hook into <repo>/.claude/settings.json (idempotent)."""
    p = repo / ".claude" / "settings.json"
    cfg = json.loads(p.read_text()) if p.exists() else {}
    arr = cfg.setdefault("hooks", {}).setdefault("PreToolUse", [])
    if not any(h.get("command") == CLAUDE_CMD for e in arr for h in e.get("hooks", [])):
        arr.append({"matcher": "Edit|Write|MultiEdit",
                    "hooks": [{"type": "command", "command": CLAUDE_CMD}]})
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(cfg, indent=2) + "\n")
    return p


def uninstall_claude(repo: Path) -> bool:
    p = repo / ".claude" / "settings.json"
    if not p.exists():
        return False
    cfg = json.loads(p.read_text())
    arr = cfg.get("hooks", {}).get("PreToolUse", [])
    new, removed = [], 0
    for e in arr:
        removed += sum(1 for h in e.get("hooks", []) if h.get("command") == CLAUDE_CMD)
        e["hooks"] = [h for h in e.get("hooks", []) if h.get("command") != CLAUDE_CMD]
        if e["hooks"]:
            new.append(e)
    changed = removed > 0
    if arr:
        cfg["hooks"]["PreToolUse"] = new
        if not new:
            del cfg["hooks"]["PreToolUse"]
        if not cfg["hooks"]:
            del cfg["hooks"]
    p.write_text(json.dumps(cfg, indent=2) + "\n")
    return changed


def _git_hook_path(repo: Path) -> Path:
    r = subprocess.run(["git", "rev-parse", "--git-path", "hooks/pre-commit"], cwd=repo, capture_output=True,
                       text=True, check=True).stdout.strip()
    p = Path(r)
    return p if p.is_absolute() else repo / p


def install_git(repo: Path) -> Path:
    p = _git_hook_path(repo)
    block = f"{GIT_BEGIN}\nif command -v agent-ledger >/dev/null 2>&1; then agent-ledger hook pre-commit || true; fi\n{GIT_END}\n"
    text = p.read_text() if p.exists() else "#!/bin/sh\n"
    if GIT_BEGIN not in text:
        text = text.rstrip("\n") + "\n" + block
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return p


def uninstall_git(repo: Path) -> bool:
    p = _git_hook_path(repo)
    if not p.exists() or GIT_BEGIN not in p.read_text():
        return False
    text = re.sub(rf"{re.escape(GIT_BEGIN)}.*?{re.escape(GIT_END)}\n?", "", p.read_text(), flags=re.S)
    if text.strip() in ("", "#!/bin/sh"):
        p.unlink()
    else:
        p.write_text(text)
    return True
