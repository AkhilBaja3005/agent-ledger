"""Read-only PR coordination check against the agent-ledger branch.

Given a PR's changed files and author, reports:
1. Changed paths currently claimed by other members' active, unexpired intents.
2. Recorded decisions whose affected tasks cover those paths.

Never writes to the ledger. Mode is `warn` (exit 0) by default or `fail` (exit 1 on conflicts).
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .backend import parse_iso
from .core import paths_overlap

COMMENT_MARKER = "<!-- agent-ledger-prcheck -->"


def _load_json_dir(directory: Path) -> list[dict[str, Any]]:
    if not directory.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            items.append(data)
    return items


def _resolve_author(
    members: list[dict[str, Any]],
    author: str | None,
    author_email: str | None,
) -> str | None:
    if author:
        for m in members:
            if m.get("handle") == author:
                return author
        return author
    if author_email:
        low = author_email.strip().lower()
        for m in members:
            if str(m.get("email", "")).strip().lower() == low:
                return m.get("handle")
    return None


def check_pr(
    ledger_dir: Path,
    changed_files: list[str],
    author: str | None = None,
    author_email: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Inspect ledger_dir (read-only) for peer claims and decisions covering changed_files."""
    ts_now = now or datetime.now(timezone.utc)
    members = _load_json_dir(ledger_dir / "members")
    actor = _resolve_author(members, author, author_email)

    intents = _load_json_dir(ledger_dir / "intents")
    tasks = {t["id"]: t for t in _load_json_dir(ledger_dir / "tasks") if "id" in t}
    decisions = sorted(_load_json_dir(ledger_dir / "decisions"), key=lambda d: str(d.get("ts", "")))

    # Active, unexpired intents owned by peers
    peer_active_intents = []
    for intent in intents:
        if actor and intent.get("owner") == actor:
            continue
        if intent.get("status") != "active":
            continue
        exp = intent.get("expires")
        if exp and parse_iso(exp) <= ts_now:
            continue
        peer_active_intents.append(intent)

    conflicts: list[dict[str, Any]] = []
    seen_conflict_keys: set[tuple[str, str, str]] = set()
    for fpath in changed_files:
        for intent in peer_active_intents:
            for field in ("touch_paths", "avoid_paths"):
                for glob in intent.get(field) or []:
                    if paths_overlap(fpath, glob):
                        key = (fpath, str(intent.get("owner", "")), str(intent.get("task", "")))
                        if key in seen_conflict_keys:
                            continue
                        seen_conflict_keys.add(key)
                        task_id = str(intent.get("task", ""))
                        task_rec = tasks.get(task_id, {})
                        conflicts.append({
                            "file": fpath,
                            "owner": intent.get("owner"),
                            "task": task_id,
                            "task_title": task_rec.get("title", ""),
                            "intent_id": intent.get("id"),
                            "matched_glob": glob,
                            "field": field,
                        })

    # Map task_id -> all declared touch_paths from any intent (active or historical)
    task_globs: dict[str, list[str]] = {}
    for intent in intents:
        tid = intent.get("task")
        if not tid:
            continue
        task_globs.setdefault(tid, []).extend(intent.get("touch_paths") or [])

    covering_decisions: list[dict[str, Any]] = []
    for dec in decisions:
        affected = list(dec.get("affected_tasks") or [])
        matched_files: list[str] = []
        for fpath in changed_files:
            if any(paths_overlap(fpath, g) for tid in affected for g in task_globs.get(tid, [])):
                matched_files.append(fpath)
        if matched_files:
            covering_decisions.append({
                "id": dec.get("id"),
                "thread": dec.get("thread"),
                "outcome": dec.get("outcome"),
                "ts": dec.get("ts"),
                "affected_tasks": affected,
                "matched_files": matched_files,
                "rationale": dec.get("rationale", ""),
            })

    return {
        "author": actor,
        "changed_files": list(changed_files),
        "conflicts": conflicts,
        "decisions": covering_decisions,
        "has_conflicts": bool(conflicts),
    }


def format_pr_comment(result: dict[str, Any], mode: str = "warn") -> str:
    """Format a markdown PR comment with a stable marker for in-place updates."""
    lines = [COMMENT_MARKER, "## agent-ledger PR check", ""]
    conflicts = result.get("conflicts") or []
    decisions = result.get("decisions") or []

    if conflicts:
        badge = "FAIL" if mode == "fail" else "WARN"
        lines.append(f"**[{badge}]** {len(conflicts)} changed path(s) overlap active peer claims/intents:")
        lines.append("")
        for c in conflicts:
            lines.append(
                f"- `{c['file']}` — claimed by **{c['owner']}** on task `{c['task']}` "
                f"(matches `{c['matched_glob']}` in `{c['field']}`)"
            )
    else:
        lines.append("No changed paths overlap active peer claims/intents.")

    lines.append("")
    if decisions:
        lines.append(f"### Covering decisions ({len(decisions)})")
        lines.append("")
        for d in decisions:
            files = ", ".join(f"`{f}`" for f in d["matched_files"])
            tasks = ", ".join(f"`{t}`" for t in d["affected_tasks"])
            lines.append(
                f"- **{d['id']}** (`{d['outcome']}`, tasks {tasks}, files {files}): {d['rationale']}"
            )
    else:
        lines.append("No prior recorded decisions cover these changed paths.")

    lines.append("")
    lines.append(f"_Mode: `{mode}` | Read-only check against `agent-ledger`._")
    return "\n".join(lines) + "\n"


def _read_changed_files(files_csv: str | None, files_file: Path | None) -> list[str]:
    out: list[str] = []
    if files_csv:
        out.extend(x.strip() for x in files_csv.split(",") if x.strip())
    if files_file and files_file.is_file():
        out.extend(line.strip() for line in files_file.read_text(encoding="utf-8").splitlines() if line.strip())
    # Deduplicate preserving order
    return list(dict.fromkeys(out))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Read-only PR coordination check against agent-ledger.")
    p.add_argument("--ledger-dir", type=Path, default=Path(".git/agent-ledger-wt"))
    p.add_argument("--files", default=None, help="Comma-separated changed file paths.")
    p.add_argument("--files-file", type=Path, default=None, help="Newline-separated changed file paths.")
    p.add_argument("--author", default=None, help="PR author handle.")
    p.add_argument("--author-email", default=None, help="PR author email (resolved via members/).")
    p.add_argument("--mode", choices=("warn", "fail"), default="warn")
    p.add_argument("--json", action="store_true", dest="as_json")
    p.add_argument("--comment-out", type=Path, default=None, help="Write markdown comment to this file.")
    args = p.parse_args(argv)

    changed = _read_changed_files(args.files, args.files_file)
    res = check_pr(args.ledger_dir, changed, author=args.author, author_email=args.author_email)
    comment = format_pr_comment(res, mode=args.mode)

    if args.comment_out:
        args.comment_out.parent.mkdir(parents=True, exist_ok=True)
        args.comment_out.write_text(comment, encoding="utf-8")

    if args.as_json:
        print(json.dumps({**res, "mode": args.mode, "comment": comment}, indent=2))
    else:
        print(comment)

    if args.mode == "fail" and res["has_conflicts"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
