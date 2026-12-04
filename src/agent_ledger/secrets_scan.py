"""Refuse to write likely secrets into the ledger (it lives in git history and is shared with every member).

Heuristic and deliberately conservative: it names the rule that matched, never echoes the matched text.
Override per call with `allow_secret` (MCP) / `--allow-secret` (CLI).
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from .errors import LedgerError

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_TOKEN = r"[A-Za-z0-9+/_\-]{32,}={0,2}"

RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GitHub token (ghp_/gho_/ghu_/ghs_/ghr_)", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("GitHub fine-grained token (github_pat_)", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("AWS access key id (AKIA)", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("API key (sk-)", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("private key block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("password assignment", re.compile(r"(?i)(?<![a-z])(?:password|passwd|pwd)\s*[=:]\s*[\"']?(?=[^\s\"']*[\d_@#$%^&*!])[^\s\"']{6,}")),
)
# long base64/hex-looking value right after the word key/token/secret (assignment-like, within a few chars)
_KEYWORD_TOKEN = re.compile(rf"(?i)\b(?:\w*key|\w*token|\w*secret)\b[\s\"':=]{{1,6}}({_TOKEN})")


def scan(*values: Any) -> list[str]:
    """Names of the rules that matched anywhere in the given strings / nested lists / dicts."""
    hits: list[str] = []
    for text in _strings(values):
        for name, pat in RULES:
            if pat.search(text) and name not in hits:
                hits.append(name)
        for m in _KEYWORD_TOKEN.finditer(text):
            tok = m.group(1)
            if not _UUID.match(tok) and "long token next to key/token/secret" not in hits:
                hits.append("long token next to key/token/secret")
    return hits


def guard(allow: bool, *values: Any, what: str = "text") -> None:
    """Raise LedgerError(code='secret_detected') if `values` look like they contain a secret."""
    if allow:
        return
    hits = scan(*values)
    if hits:
        raise LedgerError(
            f"Refusing to write {what}: looks like a secret ({'; '.join(hits)}). The ledger is shared git history. "
            "Remove it, or pass --allow-secret (MCP: allow_secret=true) if this is a false positive.",
            "secret_detected")


def _strings(v: Any) -> Iterable[str]:
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield from _strings(k)
            yield from _strings(x)
    elif isinstance(v, (list, tuple, set)):
        for x in v:
            yield from _strings(x)
