"""Generate summary reports from the append-only agent-ledger event log."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable


def load_events_from_dir(ledger_dir: Path) -> list[dict[str, Any]]:
    """Read all JSON event files under `<ledger_dir>/events/<yyyymmdd>/*.json`."""
    events_root = ledger_dir / "events"
    if not events_root.is_dir():
        return []
    events: list[dict[str, Any]] = []
    for path in sorted(events_root.rglob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            events.append(data)
    events.sort(key=lambda e: (str(e.get("ts", "")), str(e.get("id", ""))))
    return events


def summarize_events(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate an append-only event stream into a structured report dict."""
    ordered = sorted(
        (dict(e) for e in events),
        key=lambda e: (str(e.get("ts", "")), str(e.get("id", ""))),
    )
    by_kind: Counter[str] = Counter()
    by_actor: Counter[str] = Counter()
    total_retries = 0

    for ev in ordered:
        kind = str(ev.get("kind") or "unknown")
        actor = str(ev.get("actor") or "unknown")
        by_kind[kind] += 1
        by_actor[actor] += 1
        data = ev.get("data")
        if isinstance(data, dict) and isinstance(data.get("retries"), int):
            total_retries += data["retries"]

    timestamps = [str(e["ts"]) for e in ordered if e.get("ts")]
    return {
        "total_events": len(ordered),
        "first_ts": timestamps[0] if timestamps else None,
        "last_ts": timestamps[-1] if timestamps else None,
        "by_kind": dict(sorted(by_kind.items())),
        "by_actor": dict(sorted(by_actor.items())),
        "threads_opened": by_kind.get("thread.opened", 0),
        "threads_resolved": by_kind.get("thread.resolved", 0),
        "threads_escalated": by_kind.get("thread.escalated", 0),
        "tasks_claimed": by_kind.get("task.claimed", 0),
        "tasks_done": by_kind.get("task.done", 0),
        "total_retries": total_retries,
    }


def format_report_markdown(summary: dict[str, Any]) -> str:
    """Render a human-readable Markdown report from a summary dict."""
    lines = [
        "# agent-ledger Event Report",
        "",
        f"- **Total events**: {summary['total_events']}",
        f"- **Window**: {summary['first_ts'] or 'n/a'} -> {summary['last_ts'] or 'n/a'}",
        f"- **Tasks**: {summary['tasks_claimed']} claimed, {summary['tasks_done']} done",
        (
            "- **Threads**: "
            f"{summary['threads_opened']} opened, "
            f"{summary['threads_resolved']} resolved, "
            f"{summary['threads_escalated']} escalated"
        ),
        f"- **Observed push retries**: {summary['total_retries']}",
        "",
        "## Events by Actor",
    ]
    if summary["by_actor"]:
        for actor, count in summary["by_actor"].items():
            lines.append(f"- `{actor}`: {count}")
    else:
        lines.append("- (none)")

    lines.append("")
    lines.append("## Events by Kind")
    if summary["by_kind"]:
        for kind, count in summary["by_kind"].items():
            lines.append(f"- `{kind}`: {count}")
    else:
        lines.append("- (none)")
    lines.append("")
    return "\n".join(lines)


def build_report(ledger_dir: Path) -> dict[str, Any]:
    """Load events from a ledger worktree directory and return the summary."""
    return summarize_events(load_events_from_dir(ledger_dir))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report on agent-ledger append-only event log")
    parser.add_argument(
        "--ledger-dir",
        type=Path,
        default=Path(".git/agent-ledger-wt"),
        help="Path to the agent-ledger worktree directory",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)
    summary = build_report(args.ledger_dir)
    if args.as_json:
        print(json.dumps(summary, indent=2))
    else:
        print(format_report_markdown(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
