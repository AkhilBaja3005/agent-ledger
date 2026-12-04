# Antigravity CLI (`agy`) Verification

Verified against local `agy` version `1.5.24` (`which agy`, `agy --help`, `agy mcp --help`, `agy mcp add --help`) and [docs/DESIGN.md](DESIGN.md) Deviation #8.

> **Note**: Track C's `docs/LIVE_VERIFY.md` (C3) was not yet merged on `v2-cli` at the time this file was written. Live end-to-end tool-call results from C3 should be linked here once merged.

## Capability Matrix

| Capability | Status | Verified Details |
|---|---|---|
| **MCP server registration** | Supported | `agy mcp add <name> <commandOrUrl> [args...]` (flags `--type stdio|http`, `--env`, `--header` must precede `<name>`). Also supports `mcpServers` JSON in `~/.gemini/config/mcp_config.json`. |
| **MCP management** | Supported | `agy mcp list`, `agy mcp enable`, `agy mcp disable`, `agy mcp remove` all present in `agy mcp --help`. |
| **`AGENTS.md` discovery** | Supported | Documented in `DESIGN.md` Deviation #8 and `cli.py` `connect`: Antigravity discovers `AGENTS.md` from the launch directory up to the repository root. |
| **PreToolUse / agent hooks** | Not supported | `agy --help` (1.5.24) lists no hook subsystem. Use git `pre-commit` (`agent-ledger hook install`) + MCP tools or CLI `--json` instead. |
| **CLI `--json` fallback** | Supported | All `agent-ledger` commands support `--json` for deterministic machine-readable output when MCP is not attached. |

## Recommended Setup for Antigravity Users

1. Run `agent-ledger setup --yes --json` (or `agent-ledger connect antigravity --run --yes`).
2. Verify registration:
   ```bash
   agy mcp list
   ```
3. Ensure `AGENTS.md` at the repo root contains the `<!-- agent-ledger:begin ... -->` protocol block (inserted automatically by `agent-ledger setup`).
4. Install git `pre-commit` warn-only hook as a local safety net (`agent-ledger hook install`).
