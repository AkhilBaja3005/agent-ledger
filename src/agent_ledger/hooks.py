"""Real-time conflict checks (cache-only fast path) + installers for Claude Code and git pre-commit hooks.

Default is warn. `git config agent-ledger.enforcement block` (or the ledger setting) makes a definite
conflict block; errors, timeouts and dead networks never block or fail a command.
"""
from __future__ import annotations

import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .backend import LedgerBackend, parse_iso
from .membership import Actor

CLAUDE_CMD = "agent-ledger hook claude-pretool"
GIT_BEGIN, GIT_END = "# agent-ledger-begin", "# agent-ledger-end"
HOOK_TIMEOUT_S = 6
BLOCK_EXIT = 3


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
    """Slow path (reads the ledger directly). Kept for tests and `conflicts`-style checks."""
    return match_cache(build_cache(be, actor.handle, synced=True), paths)


# ------------------------------------------------------------ cache (refreshed by sync / background refresh)

CACHE_NAME = "agent-ledger-cache.json"
LOCK_NAME = "agent-ledger-refresh.lock"
CACHE_TTL_S = 30
LOCK_TTL_S = 10


def build_cache(be: LedgerBackend, me: str, synced: bool) -> dict:
    now = be.now()
    intents = []
    for i in be.list("intents"):
        if i.get("status", "active") != "active" or (i.get("expires") and parse_iso(i["expires"]) <= now):
            continue
        intents.append({k: i.get(k) for k in ("id", "owner", "task", "touch_paths", "avoid_paths", "expires")})
    threads = [{"id": t["id"], "participants": t.get("participants", []), "tasks": t.get("tasks", []),
                "status": t.get("status")} for t in be.list("threads") if t.get("status") in ("open", "escalated")]
    ledger = be.read("ledger", "ledger") or {}
    return {"version": 1, "fetched_at": time.time(), "synced": synced, "me": me,
            "enforcement": (ledger.get("settings") or {}).get("enforcement", "warn"),
            "intents": intents, "threads": threads}


def match_cache(cache: dict, paths: list[str]) -> list[dict]:
    me = cache.get("me")
    out = []
    for i in cache.get("intents", []):
        if i.get("owner") == me:
            continue
        if i.get("expires"):
            try:
                if parse_iso(i["expires"]) <= datetime.now(timezone.utc):
                    continue
            except Exception:  # noqa: BLE001
                pass
        thread = next((t["id"] for t in cache.get("threads", [])
                       if i["owner"] in t.get("participants", []) and me in t.get("participants", [])), None)
        for pat in list(i.get("touch_paths") or []) + list(i.get("avoid_paths") or []):
            for p in paths:
                if path_matches(pat, p):
                    out.append({"path": p, "owner": i["owner"], "intent": i["id"], "pattern": pat,
                                "task": i.get("task"), "thread": thread})
    return out


def cache_path(top: Path, name: str = CACHE_NAME) -> Path:
    r = subprocess.run(["git", "rev-parse", "--git-path", name], cwd=top, capture_output=True, text=True)
    p = Path(r.stdout.strip())
    return p if p.is_absolute() else top / p


def write_cache(top: Path, cache: dict) -> None:
    p = cache_path(top)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(cache))
    os.replace(tmp, p)


def read_cache(top: Path) -> dict | None:
    try:
        return json.loads(cache_path(top).read_text())
    except Exception:  # noqa: BLE001
        return None


def refresh_cache(top: Path, fetch: bool = True) -> dict:
    """Rewrite the cache. With fetch, sync from origin first (best effort: a dead network still refreshes from
    local state). Without fetch, read only the local ledger worktree (no network at all)."""
    from .session import open_ledger
    be, _, actor = open_ledger(top)
    synced = False
    if fetch:
        try:
            be.sync()
            synced = True
        except Exception:  # noqa: BLE001
            pass
    c = build_cache(be, actor.handle, synced)
    if not fetch:
        c["fetched_at"] = 0  # local-only snapshot: counts as stale so a background refresh follows
    write_cache(top, c)
    return c


def refresh_main(repo: str | None = None) -> None:
    """Entry for the detached background refresh. Never raises."""
    try:
        from .session import toplevel
        refresh_cache(toplevel(Path(repo) if repo else None))
    except BaseException:  # noqa: BLE001
        pass


def spawn_refresh(top: Path) -> None:
    """Start a detached refresh unless one started in the last LOCK_TTL_S seconds."""
    try:
        lock = cache_path(top, LOCK_NAME)
        if lock.exists() and time.time() - lock.stat().st_mtime < LOCK_TTL_S:
            return
        lock.write_text(str(os.getpid()))
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in ("GIT_SSH", "GIT_SSH_COMMAND")}
        subprocess.Popen([sys.executable, "-c", "from agent_ledger.hooks import refresh_main; refresh_main()"],
                         cwd=top, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception:  # noqa: BLE001
        pass


def enforcement_mode(top: Path, cache: dict | None) -> str:
    """git config agent-ledger.enforcement wins, then the ledger setting, default warn. Only 'block' blocks."""
    r = subprocess.run(["git", "config", "agent-ledger.enforcement"], cwd=top, capture_output=True, text=True)
    mode = r.stdout.strip() or (cache or {}).get("enforcement") or "warn"
    return "block" if mode == "block" else "warn"


def local_changes(top: Path) -> list[str]:
    """Files really changed in this checkout (staged, unstaged, untracked), via local git only. Never raises."""
    try:
        from .overlap import changed_files
        return changed_files(str(top))
    except Exception:  # noqa: BLE001
        return []


def fast_check(top: Path, paths: list[str], changed: list[str] | None = None) -> dict | None:
    """Cache-only check: no network, no ledger read. Returns {conflicts, message, block} or None.

    `paths` are the files about to be edited/committed; `changed` are files already changed in the working tree
    (from git). Both are matched against peers' intents, so a file touched without ever being declared still warns.
    """
    cache = read_cache(top)
    if cache is None:
        # cold start: snapshot the local ledger worktree (no network) so the first edit is already checked
        try:
            cache = refresh_cache(top, fetch=False)
        except Exception:  # noqa: BLE001
            cache = None
    if cache is None or time.time() - cache.get("fetched_at", 0) > CACHE_TTL_S:
        spawn_refresh(top)
    if cache is None:
        return None
    conflicts = match_cache(cache, paths)
    seen = {(c["path"], c["intent"]) for c in conflicts}
    for c in match_cache(cache, [p for p in (changed or []) if p not in paths]):
        if (c["path"], c["intent"]) not in seen:
            conflicts.append({**c, "changed": True})
    if not conflicts:
        return None
    block = enforcement_mode(top, cache) == "block"
    return {"conflicts": conflicts, "message": format_warning(conflicts, block), "block": block}


def format_warning(conflicts: list[dict], block: bool = False) -> str:
    lines = [f"agent-ledger: {c['path']}{' (already changed in your checkout)' if c.get('changed') else ''}"
             f" is covered by {c['owner']}'s active intent {c['intent']}"
             f" (pattern {c['pattern']}" + (f", task {c['task']}" if c.get("task") else "")
             + (f", thread {c['thread']}" if c.get("thread") else "") + ")."
             for c in conflicts]
    tail = ("Blocked (agent-ledger enforcement=block). Coordinate via the ledger (propose/negotiate) first."
            if block else "Warning only. Coordinate via the ledger (propose/negotiate) before editing.")
    return "\n".join(lines) + "\n" + tail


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
    from .session import toplevel
    try:
        ev = json.loads(stdin_text or "{}")
        fp = (ev.get("tool_input") or {}).get("file_path")
        if not fp:
            return None

        def work():
            top = toplevel(Path(ev.get("cwd") or os.getcwd()))
            return fast_check(top, [_rel(top, fp)], local_changes(top))
        r = _with_timeout(work)
        if not r:
            return None
        if r["block"]:
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": r["message"]}}
        return {"systemMessage": r["message"],
                "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": r["message"]}}
    except BaseException:  # noqa: BLE001  never disturb the tool call because of an error
        return None


def git_precommit(repo: Path | None = None) -> tuple[str, bool] | None:
    """(warning text, block?) for staged files overlapping others' intents; None if clear. Never raises."""
    from .session import configured_branch, git as _g, toplevel
    try:
        top = toplevel(repo)
        # the ledger's own commits (in the ledger worktree) must never trigger
        if _g(top, "rev-parse", "--abbrev-ref", "HEAD") == configured_branch(top):
            return None
        staged = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=top, capture_output=True,
                                text=True).stdout.split()
        if not staged:
            return None
        # git exports GIT_DIR/GIT_INDEX_FILE to hooks; they would redirect our own git calls
        for k in [k for k in os.environ if k.startswith("GIT_") and k not in ("GIT_SSH", "GIT_SSH_COMMAND")]:
            del os.environ[k]
        r = _with_timeout(lambda: fast_check(top, staged, local_changes(top)))
        return (r["message"], r["block"]) if r else None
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
                    "hooks": [{"type": "command", "command": CLAUDE_CMD, "timeout": HOOK_TIMEOUT_S}]})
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
    block = (f"{GIT_BEGIN}\nif command -v agent-ledger >/dev/null 2>&1; then\n"
             f"  agent-ledger hook pre-commit; rc=$?\n"
             f"  # exit 3 = deliberate block (enforcement=block); any other failure never blocks a commit\n"
             f"  if [ \"$rc\" -eq {BLOCK_EXIT} ]; then exit 1; fi\nfi\n{GIT_END}\n")
    text = p.read_text() if p.exists() else "#!/bin/sh\n"
    if GIT_BEGIN in text:  # replace an older block so upgrades take effect
        text = re.sub(rf"{re.escape(GIT_BEGIN)}.*?{re.escape(GIT_END)}\n?", lambda _m: block, text, flags=re.S)
    else:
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
