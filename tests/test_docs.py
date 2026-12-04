"""Documentation and protocol-snippet sanity checks."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_protocol_snippets_exist_and_under_40_lines() -> None:
    for name in ("CLAUDE.md", "AGENTS.md"):
        snippet = ROOT / "docs" / "snippets" / name
        assert snippet.is_file(), f"Missing snippet: {snippet}"
        lines = snippet.read_text(encoding="utf-8").splitlines()
        assert 5 <= len(lines) < 40, f"{name} has {len(lines)} lines (must be < 40)"


def test_readme_and_dogfood_exist() -> None:
    readme = ROOT / "README.md"
    dogfood = ROOT / "docs" / "DOGFOOD.md"
    assert readme.is_file()
    assert dogfood.is_file()
    readme_text = readme.read_text(encoding="utf-8")
    assert "alice" in readme_text and "fatima" in readme_text
    assert "invite" in readme_text.lower()
