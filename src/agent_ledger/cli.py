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
from . import ops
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
        typer.echo(_json.dumps({"ok": True, **ops.mark_untrusted(data)}, indent=2))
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
        r = ops.init_repo(repo, branch=branch, handle=handle, tool=tool, invite_policy=invite_policy)
        return r, (f"Ledger {r['ledger']['id']} created on origin/{branch}. You are '{r['handle']}' (lead).\n"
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
        r = ops.join_repo(repo, code, handle=handle, tool=tool)
        return r, f"Joined as '{r['handle']}' ({r['member']['role']}). Run `agent-ledger status`."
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
    """One screen: members, who holds what, open threads, escalations, unblocked tasks, pending invites."""
    def go():
        s = ops.status_screen(repo)
        return {"status": s}, ops.render_status(s)
    _run(json, go)


@app.command()
def watch(
    interval: int = typer.Option(15, "--interval", min=1, help="Seconds between polls."),
    count: Optional[int] = typer.Option(None, "--count", help="Stop after N polls (default: run until Ctrl-C)."),
    repo: Optional[Path] = RepoOpt, json: bool = JsonOpt,
):
    """Poll the ledger and print only what changed (leave it running in a terminal)."""
    import time
    prev = None
    n = 0
    try:
        while count is None or n < count:
            try:
                snap = ops.watch_snapshot(repo)
            except (LedgerError, LedgerBusyError, BackendError) as e:  # keep watching through hiccups
                typer.echo(_json.dumps({"ok": False, "error": str(e)}) if json else f"! {e}")
                snap = None
            if snap is not None:
                if prev is None:
                    line = f"watching {len(snap)} items every {interval}s (Ctrl-C to stop)"
                    typer.echo(_json.dumps({"event": "start", "items": len(snap)}) if json else line)
                else:
                    for c in ops.diff_snapshots(prev, snap):
                        typer.echo(_json.dumps(c) if json else ops.format_change(c))
                prev = snap
            n += 1
            if count is None or n < count:
                time.sleep(interval)
    except KeyboardInterrupt:
        pass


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
        warnings = [f"{c['name']}: {c['detail']}" for c in checks if c["status"] == "warn"]
        try:
            handle = ms.resolve_actor(GitBackend(top, branch=_branch(top)), _email(top)).handle
        except LedgerError:
            handle = None
        return {"checks": checks, "warnings": warnings, "handle": handle}, text
    _run(json, go)


# ------------------------------------------------------- MCP / hooks

@app.command("mcp")
def mcp_cmd():
    """Run the MCP server on stdio (repo: $AGENT_LEDGER_REPO or cwd)."""
    try:
        from .mcp_server import main as serve
    except ModuleNotFoundError as e:
        typer.echo(f"error: MCP SDK missing ({e}). Install: uv tool install 'agent-ledger-git[mcp]'", err=True)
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


@app.command("setup")
def setup_cmd(
    code: Optional[str] = typer.Argument(None, help="Invite code (omit to init a new ledger or reuse an existing one)."),
    yes: bool = typer.Option(False, "--yes", help="Do not ask before each action."),
    tool: str = typer.Option("unknown", help="Your agent tool label for the member record."),
    handle: Optional[str] = typer.Option(None, help="Your handle (default: from git email)."),
    sign: bool = typer.Option(False, "--sign", help="Also turn on signed ledger commits: use or create an SSH "
                              "signing key (asks first, never overwrites) and register its public key."),
    repo: Optional[Path] = RepoOpt, json: bool = JsonOpt,
):
    """One command: init/join, doctor, connect detected agent tools, hooks, protocol snippets. Idempotent."""
    from . import setup as setupmod

    def go():
        if json and not yes:
            raise LedgerError("Pass --yes with --json.", "bad_args")
        say = (lambda m: None) if json else (lambda m: typer.echo(m, err=True))
        ask = (lambda m: True) if yes else (lambda m: typer.confirm(m, default=True, err=True))
        r = setupmod.run_setup(repo, code, handle=handle, tool=tool, say=say, ask=ask, sign=sign)
        if not r["ok"]:
            if json:
                typer.echo(_json.dumps(r, indent=2))
            else:
                typer.echo(setupmod.render(r))
            raise typer.Exit(1)
        return r, setupmod.render(r)
    _run(json, go)


hook_app = typer.Typer(help="Conflict hooks: warn by default, block if enforcement=block.")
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
    r = hooks.git_precommit()
    if r:
        typer.echo(r[0], err=True)
        if r[1]:
            raise typer.Exit(hooks.BLOCK_EXIT)


@hook_app.command("refresh", hidden=True)
def hook_refresh(repo: Optional[Path] = RepoOpt):
    """Refresh the local conflict cache from the ledger (also done by `sync`)."""
    hooks.refresh_main(str(repo) if repo else None)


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


# ------------------------------------------------------------------ core commands (thin wrappers over ops.py)

task_app = typer.Typer(help="Tasks and claims.", no_args_is_help=True)
intent_app = typer.Typer(help="Intents.", no_args_is_help=True)
thread_app = typer.Typer(help="Negotiation threads.", no_args_is_help=True)
app.add_typer(task_app, name="task")
app.add_typer(intent_app, name="intent")
app.add_typer(thread_app, name="thread")


def _txt(d: dict) -> str:
    return _json.dumps(d, indent=2, sort_keys=True)


@task_app.command("create")
def task_create(id: str = typer.Option(..., "--id"), title: str = typer.Option(..., "--title"),
                deps: Optional[str] = typer.Option(None, help="Comma-separated task ids."),
                repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Create a task (idempotent)."""
    _run(json, lambda: (lambda r: (r, f"task {id} ready"))(ops.task_create(repo, id, title, deps)))


@task_app.command("claim")
def task_claim(id: str, ttl_s: Optional[int] = typer.Option(None, "--ttl-s"),
               repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Claim a task atomically. Exit 1 with code claim_lost if someone else holds it."""
    _run(json, lambda: (lambda r: (r, f"claimed {id}"))(ops.task_claim(repo, id, ttl_s)))


@task_app.command("release")
def task_release(id: str, repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Release your claim."""
    _run(json, lambda: (lambda r: (r, f"released {id}"))(ops.task_release(repo, id)))


@task_app.command("list")
def task_list(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """List tasks with derived state (blocked, ready, claimed)."""
    _run(json, lambda: (lambda r: (r, "\n".join(f"{t['id']:20} {t['state']:10} {(t.get('claim') or {}).get('owner', '')}"
                                               for t in r["tasks"])))(ops.task_list(repo)))


@intent_app.command("post")
def intent_post(task: str = typer.Option(..., "--task"),
                touch_paths: Optional[str] = typer.Option(None, "--touch-paths", help="Comma-separated globs."),
                touch_interfaces: Optional[str] = typer.Option(None, "--touch-interfaces"),
                avoid_paths: Optional[str] = typer.Option(None, "--avoid-paths"),
                ttl_s: Optional[int] = typer.Option(None, "--ttl-s"),
                allow_secret: bool = typer.Option(False, "--allow-secret", help="Write even if the text looks like a secret."),
                repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Post intent; opens a negotiation thread if it overlaps a peer's."""
    def go():
        r = ops.intent_post(repo, task, touch_paths, touch_interfaces, avoid_paths, ttl_s, allow_secret)
        return r, (f"conflict: thread {r['thread_id']}" if r["thread_id"] else "intent posted, no conflicts")
    _run(json, go)


@app.command("conflicts")
def conflicts(paths: Optional[str] = typer.Option(None, "--paths"),
              interfaces: Optional[str] = typer.Option(None, "--interfaces"),
              repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Read-only: do these paths overlap a peer's active intent?"""
    _run(json, lambda: (lambda r: (r, "clear" if r["clear"] else _txt(r["conflicts"])))(
        ops.check_conflicts(repo, paths, interfaces)))


@thread_app.command("show")
def thread_show(thread: str, repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Show one thread (messages, proposal rev)."""
    _run(json, lambda: (lambda r: (r, _txt(r["thread"])))(ops.thread_show(repo, thread)))


@thread_app.command("list")
def thread_list(status: Optional[str] = typer.Option(None), repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """List threads."""
    _run(json, lambda: (lambda r: (r, "\n".join(f"{t['id']} {t['status']} r{t['round']} {','.join(t['participants'])}"
                                               for t in r["threads"])))(ops.threads_list(repo, status)))


@app.command("propose")
def propose(thread: str, plan: str = typer.Option("{}", help='JSON: {"TASK": {"action": "defer", "until": "OTHER"}}'),
            rationale: str = typer.Option(..., "--rationale"),
            scope_change: bool = typer.Option(False, "--scope-change"),
            interface_change: bool = typer.Option(False, "--interface-change"),
            allow_secret: bool = typer.Option(False, "--allow-secret", help="Write even if the text looks like a secret."),
            repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Propose a plan on a thread. Scope/interface changes escalate to a human."""
    _run(json, lambda: (lambda r: (r, f"thread {r['status']}, rev {r['rev']}"))(
        ops.propose(repo, thread, plan, rationale, scope_change, interface_change, allow_secret)))


@app.command("respond")
def respond(thread: str, type: str = typer.Argument(..., help="accept | reject | counter"),
            rev: str = typer.Option(..., "--rev", help="Proposal rev you saw (stale => abort)."),
            rationale: str = typer.Option("", "--rationale"),
            plan: Optional[str] = typer.Option(None, help="JSON plan (counter only)."),
            scope_change: bool = typer.Option(False, "--scope-change"),
            interface_change: bool = typer.Option(False, "--interface-change"),
            allow_secret: bool = typer.Option(False, "--allow-secret", help="Write even if the text looks like a secret."),
            repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Accept, reject or counter the current proposal."""
    _run(json, lambda: (lambda r: (r, f"thread {r['status']}, rev {r['rev']}"))(
        ops.respond(repo, thread, type, rev, rationale, plan, scope_change, interface_change, allow_secret)))


@app.command("escalate")
def escalate(thread: str, reason: str = typer.Option(..., "--reason"),
             allow_secret: bool = typer.Option(False, "--allow-secret", help="Write even if the text looks like a secret."),
             repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Escalate a thread to the lead / humans."""
    _run(json, lambda: (lambda r: (r, "escalated"))(ops.escalate(repo, thread, reason, allow_secret)))


@app.command("resolve")
def resolve(thread: str, outcome: str = typer.Option(..., "--outcome"),
            rationale: str = typer.Option(..., "--rationale"),
            plan: Optional[str] = typer.Option(None, help="JSON plan to apply."),
            tiebreak: bool = typer.Option(False, "--tiebreak", help="Apply the deterministic tie-break instead."),
            force: bool = typer.Option(False, "--force", help="With --tiebreak: skip the escalation wait."),
            allow_secret: bool = typer.Option(False, "--allow-secret", help="Write even if the text looks like a secret."),
            repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Record a human decision on an escalated thread (lead/escalation target), or --tiebreak."""
    def go():
        r = ops.tiebreak(repo, thread, force) if tiebreak else ops.resolve(repo, thread, outcome, rationale, plan, allow_secret)
        return r, f"decision {r['decision']['id']}"
    _run(json, go)


@app.command("handoff")
def handoff(task: str, summary: str = typer.Option(..., "--summary"),
            contract: list[str] = typer.Option([], "--contract", help="Repeatable."),
            gotcha: list[str] = typer.Option([], "--gotcha"),
            followup: list[str] = typer.Option([], "--followup"),
            allow_secret: bool = typer.Option(False, "--allow-secret", help="Write even if the text looks like a secret."),
            repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Finish a task: record what changed, contracts, gotchas, follow-ups. Unblocks dependents."""
    _run(json, lambda: (lambda r: (r, f"done; unblocked: {', '.join(r['unblocked']) or 'none'}"))(
        ops.handoff(repo, task, summary, contract, gotcha, followup, allow_secret)))


@app.command("sync")
def sync(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Fetch the ledger and run housekeeping (expire claims, escalate stalled threads, tie-breaks)."""
    def text(r):
        n = r["notified"]
        return "\n".join(n["lines"] + [f"notify failed: {f}" for f in n["failed"]] + [_txt(r["sweep"])])
    _run(json, lambda: (lambda r: (r, text(r)))(ops.sync(repo)))


notify_app = typer.Typer(help="Opt-in notifications on escalated/resolved (config stays in local git config).",
                         no_args_is_help=True)
app.add_typer(notify_app, name="notify")


@notify_app.command("set")
def notify_set(provider: list[str] = typer.Option(..., "--provider", help="stdout | webhook | gh-issue-comment (repeatable)"),
               url: Optional[str] = typer.Option(None, "--url", help="Webhook URL (stored only in .git/config)."),
               issue: Optional[str] = typer.Option(None, "--issue", help="Issue number or URL for gh-issue-comment."),
               repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Enable providers. Existing escalations/resolutions are marked as seen, not announced."""
    _run(json, lambda: (lambda r: (r, "notifications: " + ", ".join(r["notify"]["providers"])))(
        ops.notify_set(repo, provider, url, issue)))


@notify_app.command("show")
def notify_show(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Show the config (webhook URL is hidden)."""
    _run(json, lambda: (lambda r: (r, _txt(r["notify"])))(ops.notify_show(repo)))


@notify_app.command("off")
def notify_off(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Turn notifications off."""
    _run(json, lambda: (lambda r: (r, "notifications off"))(ops.notify_off(repo)))


@app.command("verify")
def verify(no_cache: bool = typer.Option(False, "--no-cache", help="Re-check every commit."),
           repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Check every ledger commit is signed by a member's key (opt-in signing). Exit 1 if any commit is bad."""
    def go():
        r = ops.verify(repo, use_cache=not no_cache)
        v = r["verify"]
        text = f"{'OK' if v['ok'] else 'FAILED'}: {v['checked']} commit(s) checked, {len(v['bad'])} bad" + "".join(
            f"\n  {b['commit'][:10]}  {b['reason']}" for b in v["bad"])
        if not v["ok"]:
            typer.echo(_json.dumps({"ok": False, **r}, indent=2) if json else text)
            raise typer.Exit(1)
        return r, text
    _run(json, go)


@app.command("compact")
def compact(older_than_days: int = typer.Option(30, "--older-than-days", min=0),
            repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Archive old events, resolved threads and dead intents into archive/. Idempotent, safe to race."""
    _run(json, lambda: (lambda r: (r, "archived: " + ", ".join(f"{k}={v}" for k, v in r["compact"].items())))(
        ops.compact(repo, older_than_days)))


key_app = typer.Typer(help="Signing key for opt-in signed ledger commits.", no_args_is_help=True)
app.add_typer(key_app, name="key")


@key_app.command("set")
def key_set(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Record your public key (git config user.signingkey) on your member record."""
    _run(json, lambda: (lambda r: (r, f"key registered for {r['handle']}"))(ops.key_set(repo)))


@key_app.command("enable-signing")
def key_enable_signing(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Lead only: turn on signed history for an existing ledger. Older commits are treated as known-unsigned."""
    _run(json, lambda: (lambda r: (r, "signing starts here; `agent-ledger verify` checks from this commit on"))(
        ops.signing_enable(repo)))


lead_app = typer.Typer(help="Lead role.", no_args_is_help=True)
app.add_typer(lead_app, name="lead")


@lead_app.command("transfer")
def lead_transfer(handle: str = typer.Argument(..., help="Existing member who becomes the lead."),
                  repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Hand the lead role to another member (current lead only). Escalated threads follow the new lead."""
    _run(json, lambda: (lambda r: (r, f"lead is now {handle}; {len(r['lead']['retargeted'])} escalated thread(s) "
                                      "retargeted"))(ops.lead_transfer(repo, handle)))


@app.command("report")
def report(repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Local metrics from the append-only event log. Nothing is sent anywhere."""
    from .report import format_report_markdown
    _run(json, lambda: (lambda r: (r, format_report_markdown(r)))(ops.report(repo)))


@app.command("event", hidden=True)
def event(action: str = typer.Argument("emit"), kind: str = typer.Option(..., "--kind"),
          subject: str = typer.Option(..., "--subject"), data: Optional[str] = typer.Option(None),
          repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Append a custom event to the log (used by load tests)."""
    _run(json, lambda: (lambda r: (r, "ok"))(ops.event_emit(repo, kind, subject, data)))


@app.command("migrate")
def migrate(check: bool = typer.Option(False, "--check", help="Only report the ledger and tool format versions."),
            repo: Optional[Path] = RepoOpt, json: bool = JsonOpt):
    """Upgrade the ledger format to what this agent-ledger expects (lead only; atomic)."""
    def go():
        r = ops.migrate(repo, check)
        m = r["migration"]
        return r, (f"ledger v{m['ledger_version']}, tool v{m['tool_version']}: {m['state']}"
                   + (f"; migrated {m['from']} -> {m['to']}" if m.get("changed") else ""))
    _run(json, go)
