"""Thin typer wrapper. All logic is in membership.py / doctor.py / gh.py. Every command takes --json."""
from __future__ import annotations

import json as _json
import shlex
import sys
from datetime import timedelta
from pathlib import Path
from typing import Callable, Optional

import typer

from . import connect as connectmod
from . import gh as ghmod
from . import hooks
from . import membership as ms
from .backend import BackendError, GitBackend, LedgerBusyError
from .doctor import run_doctor
from .errors import AlreadyInitialized, InvalidInvite, LedgerError, NotInitialized

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Git-backed coordination ledger for coding agents.")

JsonOpt = typer.Option(False, "--json", help="Machine-readable output.")
RepoOpt = typer.Option(None, "-C", "--repo", help="Path inside the git repo (default: cwd).")


def _fail(json_out: bool, e: Exception, code: str, exit_code: int = 1):
    if json_out:
        typer.echo(_json.dumps({"ok": False, "error": {"code": code, "message": str(e)}}))
    else:
        typer.echo(f"error: {e}", err=True)
    raise typer.Exit(exit_code)


def _run(json_out: bool, fn: Callable[[], tuple[dict, str]]):
    try:
        data, text = fn()
    except typer.Exit:
        raise
    except LedgerError as e:
        _fail(json_out, e, e.code)
    except LedgerBusyError as e:
        _fail(json_out, e, "busy")
    except BackendError as e:
        _fail(json_out, e, "backend")
    if json_out:
        typer.echo(_json.dumps({"ok": True, **data}, indent=2))
    else:
        typer.echo(text)


from .session import (DEFAULT_BRANCH, configured_branch as _branch, open_ledger as _open,  # noqa: E402
                      remember_branch as _remember_branch, toplevel as _toplevel, user_email as _email)


def _norm(url: str) -> str:
    u = url.strip().rstrip("/")
    return u[:-4] if u.endswith(".git") else u


# ------------------------------------------------------------------ init

@app.command()
def init(
    branch: str = typer.Option(DEFAULT_BRANCH, help="Ledger branch name."),
    handle: Optional[str] = typer.Option(None, help="Your handle (default: from git email)."),
    tool: str = typer.Option("unknown", help="Agent tool: claude-code | antigravity | other."),
    invite_policy: str = typer.Option("members", help="Who may invite: members | lead."),
    repo: Optional[Path] = RepoOpt, json: bool = JsonOpt,
):
    """Create the ledger branch on origin and make you the lead."""
    def go():
        top = _toplevel(repo)
        email = _email(top)
        be = GitBackend(top, branch=branch)
        url = be.remote_url()
        if not url:
            raise LedgerError("No 'origin' remote. Add one first.", "no_remote")
        if be.remote_has_branch():
            raise AlreadyInitialized(f"Branch '{branch}' already exists on origin. Use `agent-ledger join <code>`.")
        be.create_branch()
        _remember_branch(top, branch)
        ledger = ms.init_ledger(be, email=email, handle=handle, tool=tool, remote=url, branch=branch,
                                invite_policy=invite_policy)
        h = ledger["settings"]["lead"]
        return ({"ledger": ledger, "handle": h},
                f"Ledger {ledger['id']} created on origin/{branch}. You are '{h}' (lead).\n"
                f"Next: agent-ledger invite")
    _run(json, go)


# ------------------------------------------------------------------ join

@app.command()
def join(
    code: str = typer.Argument(..., help="Invite code."),
    handle: Optional[str] = typer.Option(None, help="Your handle (default: from git email)."),
    tool: str = typer.Option("unknown", help="Agent tool: claude-code | antigravity | other."),
    repo: Optional[Path] = RepoOpt, json: bool = JsonOpt,
):
    """Join a ledger with an invite code."""
    def go():
        p = ms.decode_code(code)
        top = _toplevel(repo)
        email = _email(top)
        be = GitBackend(top, branch=p["branch"])
        url = be.remote_url()
        if not url or _norm(url) != _norm(p["remote"]):
            raise InvalidInvite()
        try:
            if not be.remote_has_branch():
                raise InvalidInvite()
        except BackendError as e:
            raise LedgerError(f"Cannot reach origin ({e}). Do you have access to the repo?", "no_access")
        be.attach()
        try:
            actor = ms.resolve_actor(be, email)
            raise LedgerError(f"Already a member as '{actor.handle}'.", "already_member")
        except ms.NotMember:
            pass
        _remember_branch(top, p["branch"])
        m = ms.join_ledger(be, code, email=email, handle=handle, tool=tool)
        return ({"member": m}, f"Joined as '{m['handle']}' ({m['role']}). Run `agent-ledger status`.")
    _run(json, go)


# ---------------------------------------------------------------- invite

invite_app = typer.Typer(help="Create and manage invites.", invoke_without_command=True)
app.add_typer(invite_app, name="invite")


@invite_app.callback()
def invite(
    ctx: typer.Context,
    role: str = typer.Option("member", help="member | lead."),
    email: Optional[str] = typer.Option(None, help="Restrict invite to this git email."),
    ttl_hours: int = typer.Option(168, help="Hours until the invite expires."),
    grant_access: bool = typer.Option(False, "--grant-access", help="Also add a GitHub collaborator via gh."),
    github_user: Optional[str] = typer.Option(None, help="GitHub username for --grant-access."),
    yes: bool = typer.Option(False, "--yes", help="Skip the --grant-access confirmation."),
    repo: Optional[Path] = RepoOpt, json: bool = JsonOpt,
):
    """Create an invite code (no credentials inside). Subcommand: revoke."""
    if ctx.invoked_subcommand:
        return

    def go():
        be, _, actor = _open(repo)
        cmd = None
        if grant_access:
            if not github_user:
                raise LedgerError("--grant-access needs --github-user.", "bad_args")
            cmd = ghmod.grant_command(be.remote_url() or "", github_user)
        code, rec = ms.create_invite(be, actor, role=role, email=email, ttl=timedelta(hours=ttl_hours))
        data: dict = {"code": code, "invite": rec}
        text = [f"Invite {rec['id']} (expires {rec['expires']}, role {role}):", code,
                "Send over any channel. The code holds no credentials; single use."]
        if cmd:
            shown = ghmod.render(cmd)
            data["grant"] = {"command": cmd, "ran": False}
            text.append(f"\nGrant repo access with:\n  {shown}")
            if json and not yes:
                text.append("(not run: pass --yes with --json)")
            elif yes or (not json and typer.confirm("Run this command now?", default=False, err=True)):
                out = ghmod.run_grant(cmd)
                data["grant"]["ran"] = True
                text.append(f"Access granted. {out[:120]}".rstrip())
        return data, "\n".join(text)
    _run(json, go)


@invite_app.command("revoke")
def invite_revoke(invite_id: str = typer.Argument(...), repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Revoke a pending invite."""
    def go():
        be, _, actor = _open(repo)
        rec = ms.revoke_invite(be, actor, invite_id)
        return {"invite": rec}, f"Revoked {invite_id}."
    _run(json, go)


@app.command("invites")
def invites_cmd(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """List invites and their status."""
    def go():
        be, _, _ = _open(repo)
        rows = ms.list_invites(be)
        lines = [f"{r['id']}  {r['status']:<8} {r['role']:<6} by {r['inviter']}  expires {r['expires']}"
                 + (f"  -> {r['accepted_by']}" if r.get("accepted_by") else "") for r in rows]
        return {"invites": rows}, "\n".join(lines) or "No invites."
    _run(json, go)


# ----------------------------------------------------------- leave/status

@app.command()
def leave(yes: bool = typer.Option(False, "--yes", help="Skip confirmation."),
          repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Leave the ledger: releases your claims, withdraws your intents."""
    def go():
        be, _, actor = _open(repo)
        if not yes and not (json or typer.confirm(f"Leave ledger as '{actor.handle}'?", default=False, err=True)):
            raise LedgerError("Aborted.", "aborted")
        if json and not yes:
            raise LedgerError("Pass --yes with --json.", "bad_args")
        r = ms.leave_ledger(be, actor)
        return r, (f"Left. Released {len(r['released_tasks'])} claim(s), "
                   f"withdrew {len(r['withdrawn_intents'])} intent(s).")
    _run(json, go)


@app.command()
def status(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Ledger overview: members, tasks, threads, invites."""
    def go():
        be, _, actor = _open(repo)
        s = ms.ledger_status(be, actor)
        t = s["tasks"]
        text = [f"Ledger {s['ledger_id']} ({s['branch']}) — you: {s['you']}",
                "Members: " + ", ".join(f"{m['handle']}[{m['role']}]" for m in s["members"]),
                f"Tasks: {t['total']} " + " ".join(f"{k}={v}" for k, v in sorted(t["by_status"].items()))
                + f" blocked={t['blocked']}",
                f"Your claims: {', '.join(s['my_claims']) or 'none'}",
                f"Intents: {s['active_intents']}  Threads open/escalated: {s['open_threads']}/{s['escalated_threads']}"
                f"  Pending invites: {s['pending_invites']}"]
        return {"status": s}, "\n".join(text)
    _run(json, go)


@app.command()
def doctor(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Check environment, remote, ledger branch, identity, clock."""
    def go():
        top = _toplevel(repo)
        checks = run_doctor(GitBackend(top, branch=_branch(top)))
        icon = {"ok": "ok  ", "warn": "WARN", "fail": "FAIL"}
        text = "\n".join(f"[{icon[c['status']]}] {c['name']}: {c['detail']}"
                         + (f"\n       fix: {c['fix']}" if c.get("fix") and c["status"] != "ok" else "")
                         for c in checks)
        ok = all(c["status"] != "fail" for c in checks)
        if not ok:
            if json:
                typer.echo(_json.dumps({"ok": False, "checks": checks}, indent=2))
            else:
                typer.echo(text)
            raise typer.Exit(1)
        return {"checks": checks}, text
    _run(json, go)


# ------------------------------------------------------- MCP / hooks

@app.command("mcp")
def mcp_cmd():
    """Run the MCP server on stdio (repo: $AGENT_LEDGER_REPO or cwd)."""
    try:
        from .mcp_server import main as serve
    except ModuleNotFoundError as e:
        typer.echo(f"error: MCP SDK missing ({e}). Install: uv tool install 'agent-ledger[mcp]'", err=True)
        raise typer.Exit(1)
    serve()


@app.command()
def connect(
    tool: str = typer.Argument(..., help="claude-code | antigravity"),
    scope: str = typer.Option("project", help="claude-code scope: local | project | user."),
    run: bool = typer.Option(False, "--run", help="Run the command (asks first unless --yes)."),
    yes: bool = typer.Option(False, "--yes"), json: bool = JsonOpt,
):
    """Show (or run) the command that registers the MCP server with your agent tool."""
    def go():
        cmd = connectmod.connect_command(tool, scope)
        shown = shlex.join(cmd)
        data: dict = {"command": cmd, "ran": False}
        text = [f"Register with {tool}:\n  {shown}"]
        if tool == "antigravity":
            text.append("Antigravity reads AGENTS.md from the launch dir up to the repo root; "
                        "it has no verified hook system, so it uses MCP + AGENTS.md only.")
        if run and (yes or (not json and typer.confirm("Run this command now?", default=False, err=True))):
            connectmod.run_connect(cmd)
            data["ran"] = True
            text.append("Registered.")
        elif run and json:
            text.append("(not run: pass --yes with --json)")
        return data, "\n".join(text)
    _run(json, go)


hook_app = typer.Typer(help="Warn-only hooks (never block).")
app.add_typer(hook_app, name="hook")


@hook_app.command("claude-pretool")
def hook_claude():
    """Claude Code PreToolUse hook entry (reads JSON on stdin)."""
    out = hooks.claude_pretool(sys.stdin.read())
    if out:
        typer.echo(_json.dumps(out))


@hook_app.command("pre-commit")
def hook_precommit():
    """git pre-commit entry: warns about staged files overlapping others' intents."""
    w = hooks.git_precommit()
    if w:
        typer.echo(w, err=True)


@hook_app.command("install")
def hook_install(
    claude: bool = typer.Option(True, help="Install Claude Code PreToolUse hook (.claude/settings.json)."),
    git: bool = typer.Option(True, help="Install git pre-commit hook."),
    repo: Optional[Path] = RepoOpt, json: bool = JsonOpt,
):
    """Install warn-only hooks into this repo (idempotent)."""
    def go():
        top = _toplevel(repo)
        done = {}
        if claude:
            done["claude"] = str(hooks.install_claude(top))
        if git:
            done["git"] = str(hooks.install_git(top))
        return {"installed": done}, "Installed (warn-only): " + ", ".join(f"{k}={v}" for k, v in done.items())
    _run(json, go)


@hook_app.command("uninstall")
def hook_uninstall(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Remove the hooks this tool installed."""
    def go():
        top = _toplevel(repo)
        r = {"claude": hooks.uninstall_claude(top), "git": hooks.uninstall_git(top)}
        return {"removed": r}, f"Removed: {r}"
    _run(json, go)


if __name__ == "__main__":
    app()
