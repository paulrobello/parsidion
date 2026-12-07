"""SEC-301: the AI summarizer must not be able to create ``type: rule`` notes."""

from __future__ import annotations

import sys
from pathlib import Path

_SCRIPTS_DIR = (
    Path(__file__).resolve().parent.parent / "skills" / "parsidion" / "scripts"
)
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from parsidion.summarizer import notes, prompt  # noqa: E402
from parsidion.summarizer._state_const import (  # noqa: E402
    _AI_WRITABLE_NOTE_TYPES,
    _VALID_NOTE_TYPES,
)


def _note(type_: str = "pattern", extra: str = "") -> str:
    return (
        "---\n"
        "date: 2026-12-06\n"
        f"type: {type_}\n"
        "tags: [vault]\n"
        f"{extra}"
        'related: ["[[x]]"]\n'
        "---\n# Title\n\nA real body with enough substance to pass the gate.\n"
    )


def test_ai_writable_types_exclude_only_rule() -> None:
    assert "rule" in _VALID_NOTE_TYPES
    assert _AI_WRITABLE_NOTE_TYPES == _VALID_NOTE_TYPES - {"rule"}


def test_validate_frontmatter_rejects_rule_type() -> None:
    err = notes._validate_frontmatter(_note("rule", "triggers: [always]\n"))
    assert err is not None and "rule" in err


def test_validate_frontmatter_rejects_triggers_key() -> None:
    err = notes._validate_frontmatter(_note("pattern", "triggers: [always]\n"))
    assert err is not None and "triggers" in err


def test_validate_frontmatter_still_accepts_normal_note() -> None:
    assert notes._validate_frontmatter(_note("pattern")) is None


def test_prompt_offers_no_rule_type() -> None:
    text = prompt.build_prompt(
        project="demo",
        categories=["general"],
        cleaned_transcript="hello",
        existing_tags=[],
        session_id="sid",
    )
    line = next(ln for ln in text.splitlines() if "one of:" in ln)
    assert "rule" not in line
    assert "pattern" in line
