#!/usr/bin/env python3
"""Generate a one-page weekly dogfooding hand-log template for agent-ledger."""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any


def build_template(week_start: str | None = None) -> dict[str, Any]:
    return {
        "week_start": week_start or date.today().isoformat(),
        "team_size": 6,
        "participants": ["alice", "bob", "chen", "dana", "eli", "fatima"],
        "collisions_noticed": 0,
        "negotiations_observed": 0,
        "escalations_observed": 0,
        "wasted_work_incidents": 0,
        "wasted_work_notes": [],
        "surprises": [],
        "protocol_bypasses": [],
        "go_no_go": "undecided",
        "notes": "",
    }


def render_markdown(tpl: dict[str, Any]) -> str:
    return "\n".join([
        f"# agent-ledger Weekly Dogfood Log ({tpl['week_start']})",
        "",
        "Fill in the JSON block below at the end of the week, then compare with:",
        "`agent-ledger report --json > report.json && python scripts/dogfood_compare.py --survey dogfood-week.md --report report.json`",
        "",
        "```json",
        json.dumps(tpl, indent=2),
        "```",
        "",
        "## Quick prompts",
        "- **Collisions**: How many overlapping edits or task races did humans notice?",
        "- **Wasted work**: Did any agent duplicate work or overwrite a peer's change?",
        "- **Surprises**: Unexpected hook warnings, CLI errors, or stale-state retries?",
        "- **Protocol bypasses**: Cases where an agent edited without `claim` or `intent post`.",
        "",
    ])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Create a weekly dogfooding hand-log template.")
    p.add_argument("--week-start", default=None, help="ISO date (YYYY-MM-DD), default today.")
    p.add_argument("--format", choices=("md", "json"), default="md")
    p.add_argument("--out", type=Path, default=None, help="Output file path (default: stdout).")
    args = p.parse_args(argv)

    tpl = build_template(args.week_start)
    text = json.dumps(tpl, indent=2) + "\n" if args.format == "json" else render_markdown(tpl)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
