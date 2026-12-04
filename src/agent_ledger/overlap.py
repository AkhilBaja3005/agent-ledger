"""Overlap detection helpers. Default: declared path globs, interfaces and dependencies (core.py).

Opt-in extra: compare the files a member has ACTUALLY changed (git diff) with peers' declared paths.
Symbol-level checking (tree-sitter) is not built.
"""
from __future__ import annotations

import fnmatch
import subprocess


def _base(p: str) -> str:
    return p.rstrip("*").rstrip("/")


def paths_overlap(a: str, b: str) -> bool:
    """Glob/prefix overlap. No semantic analysis (by design)."""
    if fnmatch.fnmatch(a, b) or fnmatch.fnmatch(b, a):
        return True
    x, y = _base(a), _base(b)
    return x == y or x == "" or y == "" or x.startswith(y + "/") or y.startswith(x + "/")


def changed_files(repo: str, base: str | None = None) -> list[str]:
    """Files changed in the working tree plus commits not on `base` (default: upstream or HEAD~0).

    Returns repo-relative paths: tracked changes (staged or not), untracked files, and committed
    changes relative to `base` when given (e.g. "origin/main").
    """
    def run(*a):
        r = subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True)
        return r.stdout.split("\n") if r.returncode == 0 else []
    out = set(run("diff", "--name-only", "HEAD"))
    out |= set(run("ls-files", "--others", "--exclude-standard"))
    if base:
        out |= set(run("diff", "--name-only", f"{base}...HEAD"))
    return sorted(p for p in out if p)


def files_vs_intents(files: list[str], intents: list[dict]) -> list[dict]:
    """Which of `files` fall inside a peer intent's touch_paths."""
    hits = []
    for i in intents:
        for f in files:
            for pat in i.get("touch_paths", []):
                if paths_overlap(f, pat):
                    hits.append({"file": f, "pattern": pat, "owner": i["owner"], "task": i["task"],
                                 "intent": i["id"]})
                    break
    return hits
