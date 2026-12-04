"""Register the MCP server with an agent tool. Commands verified with `claude mcp add --help` and `agy mcp add --help`."""
from __future__ import annotations

import shlex
import shutil
import subprocess

from .errors import LedgerError

NAME = "agent-ledger"
TOOLS = ("claude-code", "antigravity")


def connect_command(tool: str, scope: str = "project") -> list[str]:
    if tool == "claude-code":
        return ["claude", "mcp", "add", "-s", scope, NAME, "--", "agent-ledger", "mcp"]
    if tool == "antigravity":
        return ["agy", "mcp", "add", NAME, "agent-ledger", "mcp"]
    raise LedgerError(f"tool must be one of {TOOLS}", "bad_args")


def run_connect(cmd: list[str], cwd=None) -> str:
    if not shutil.which(cmd[0]):
        raise LedgerError(f"'{cmd[0]}' not found on PATH. Run manually later: {shlex.join(cmd)}", "tool_missing")
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode != 0:
        raise LedgerError(f"{cmd[0]} failed: {(r.stderr or r.stdout).strip()}", "connect_failed")
    return (r.stdout or "").strip()


def is_registered(tool: str, cwd=None) -> bool:
    """True if the MCP server is already registered (claude only; agy `mcp add` is add-or-update, so always re-run)."""
    if tool == "claude-code" and shutil.which("claude"):
        return subprocess.run(["claude", "mcp", "get", NAME], capture_output=True, text=True, cwd=cwd).returncode == 0
    return False


def detect_tools() -> list[str]:
    return [t for t, exe in (("claude-code", "claude"), ("antigravity", "agy")) if shutil.which(exe)]
