#!/usr/bin/env python3
"""Compare a weekly dogfooding hand log with `agent-ledger report --json`."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


def load_survey(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    if path.suffix == ".json" or raw.lstrip().startswith("{"):
        return json.loads(raw)
    m = re.search(r"```json\s*(\{.*?\})\s*```", raw, flags=re.DOTALL)
    if not m:
        raise ValueError(f"No ```json ... ``` block found in {path}")
    return json.loads(m.group(1))


def compare_survey_and_report(survey: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    agreements: list[str] = []
    gaps: list[str] = []

    hand_collisions = int(survey.get("collisions_noticed", 0))
    rep_collisions = int(report.get("conflicts_detected", 0))
    if hand_collisions == rep_collisions:
        agreements.append(f"collisions: hand={hand_collisions} == report={rep_collisions}")
    elif hand_collisions > rep_collisions:
        gaps.append(
            f"collisions: hand={hand_collisions} > report={rep_collisions} "
            "(some collisions happened without `intent post`)"
        )
    else:
        gaps.append(
            f"collisions: report={rep_collisions} > hand={hand_collisions} "
            "(ledger caught overlaps humans did not notice)"
        )

    hand_negs = int(survey.get("negotiations_observed", 0))
    rep_negs = int(report.get("negotiations_opened", 0))
    if hand_negs == rep_negs:
        agreements.append(f"negotiations: hand={hand_negs} == report={rep_negs}")
    else:
        gaps.append(f"negotiations: hand={hand_negs} vs report={rep_negs}")

    hand_esc = int(survey.get("escalations_observed", 0))
    outcomes = report.get("outcomes") or {}
    rep_esc = int(outcomes.get("escalated_unresolved", 0)) + int(outcomes.get("human", 0))
    if hand_esc == rep_esc:
        agreements.append(f"escalations: hand={hand_esc} == report={rep_esc}")
    else:
        gaps.append(f"escalations: hand={hand_esc} vs report={rep_esc}")

    expected_actors = set(survey.get("participants") or [])
    observed_actors = {a for a in (report.get("by_actor") or {}) if a != "system"}
    missing_actors = sorted(expected_actors - observed_actors)
    extra_actors = sorted(observed_actors - expected_actors)
    if not missing_actors and not extra_actors:
        agreements.append(f"participants: all {len(expected_actors)} active in event log")
    else:
        if missing_actors:
            gaps.append(f"inactive participants (0 events): {', '.join(missing_actors)}")
        if extra_actors:
            gaps.append(f"unexpected actors in event log: {', '.join(extra_actors)}")

    wasted = int(survey.get("wasted_work_incidents", 0))
    if wasted > 0:
        gaps.append(f"wasted work reported: {wasted} incident(s)")
    bypasses = list(survey.get("protocol_bypasses") or [])
    if bypasses:
        gaps.append(f"protocol bypasses logged: {len(bypasses)}")

    return {
        "week_start": survey.get("week_start"),
        "go_no_go": survey.get("go_no_go", "undecided"),
        "agreements": agreements,
        "gaps": gaps,
        "metrics": {
            "hand": {
                "collisions": hand_collisions,
                "negotiations": hand_negs,
                "escalations": hand_esc,
                "wasted_work": wasted,
            },
            "report": {
                "total_events": report.get("total_events", 0),
                "conflicts_detected": rep_collisions,
                "negotiations_opened": rep_negs,
                "escalations": rep_esc,
                "estimated_rejection_rate": (report.get("retries") or {}).get("estimated_rejection_rate", 0.0),
            },
        },
        "surprises": list(survey.get("surprises") or []),
    }


def format_comparison(cmp: dict[str, Any]) -> str:
    lines = [
        f"# Dogfood Comparison ({cmp.get('week_start') or 'n/a'})",
        f"- Decision: **{cmp['go_no_go']}**",
        "",
        "## Agreement",
    ]
    lines += [f"- {a}" for a in cmp["agreements"]] or ["- none"]
    lines += ["", "## Gaps & Signals"]
    lines += [f"- {g}" for g in cmp["gaps"]] or ["- none"]
    if cmp["surprises"]:
        lines += ["", "## Surprises"] + [f"- {s}" for s in cmp["surprises"]]
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Compare dogfood hand log with agent-ledger report --json.")
    p.add_argument("--survey", type=Path, required=True, help="Path to filled dogfood survey (.md or .json).")
    p.add_argument("--report", type=Path, required=True, help="Path to `agent-ledger report --json` output.")
    p.add_argument("--json", action="store_true", dest="as_json")
    args = p.parse_args(argv)

    survey = load_survey(args.survey)
    report = json.loads(args.report.read_text(encoding="utf-8"))
    cmp = compare_survey_and_report(survey, report)
    print(json.dumps(cmp, indent=2) if args.as_json else format_comparison(cmp))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
