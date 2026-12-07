"""Tests for ``vault-rules`` (ENH-070): list/match/show/approve/demote/retire.

Every test runs against a fixture vault in ``tmp_path`` (``tmp_vault``); the
index rebuild subprocess and git commit are stubbed where a mutating
subcommand is applied.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = (
    Path(__file__).resolve().parent.parent / "skills" / "parsidion" / "scripts"
)
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import parsidion.vault_rules as vault_rules  # noqa: E402
from parsidion.core.rule_triggers import (  # noqa: E402
    load_rule_notes,
    rule_is_human_approved,
)

AI_SESSION = "abcdef12-3456-7890-abcd-ef1234567890"


def _rule(
    vault: Path,
    stem: str,
    triggers: str,
    extra_fm: str = "",
    folder: str = "Rules",
) -> Path:
    d = vault / folder
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{stem}.md"
    p.write_text(
        "---\n"
        "date: 2026-12-01\n"
        "type: rule\n"
        "tags: [rule]\n"
        f"triggers: {triggers}\n"
        'related: ["[[anchor-note]]"]\n'
        f"{extra_fm}"
        "---\n\n"
        f"# {stem}\n\nDo the thing.\n",
        encoding="utf-8",
    )
    return p


@pytest.fixture()
def committed() -> list[str]:
    return []


@pytest.fixture()
def fixture_vault(
    tmp_vault: Path, monkeypatch: pytest.MonkeyPatch, committed: list[str]
) -> Path:
    """Vault with one human, one AI (unreviewed) and one always-on rule."""
    (tmp_vault / "Patterns").mkdir()
    (tmp_vault / "Patterns" / "anchor-note.md").write_text(
        "---\ndate: 2026-12-01\ntype: pattern\ntags: [x]\n"
        'related: ["[[anchor-note]]"]\n---\n\n# Anchor\n',
        encoding="utf-8",
    )
    _rule(tmp_vault, "human-make", "[make, checkall]")
    _rule(tmp_vault, "ai-sqlite", "[sqlite]", f"session_id: {AI_SESSION}\n")
    _rule(tmp_vault, "global-always", "[always]")
    monkeypatch.setattr(
        vault_rules.vault_fs,
        "git_commit_vault",
        lambda message, **k: committed.append(message) or True,
    )
    monkeypatch.setattr(vault_rules, "_rebuild_index", lambda *a, **k: None)
    return tmp_vault


def _run(
    capsys: pytest.CaptureFixture[str], vault: Path, *argv: str
) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as exc:
        vault_rules.main(["--vault", str(vault), *argv])
    out = capsys.readouterr()
    return int(exc.value.code or 0), out.out, out.err


def _hashes(vault: Path) -> dict[str, str]:
    return {
        str(p.relative_to(vault)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(vault.rglob("*.md"))
    }


def test_rule_is_human_approved_predicate() -> None:
    assert rule_is_human_approved({})
    assert rule_is_human_approved({"session_id": "  "})
    assert not rule_is_human_approved({"session_id": "s1"})
    assert rule_is_human_approved({"session_id": "s1", "provenance": "explicit"})


def test_list_json_reports_status_and_origin(fixture_vault, capsys):
    code, out, _ = _run(capsys, fixture_vault, "list", "--json")
    assert code == 0
    rows = {r["stem"]: r for r in json.loads(out)}
    assert rows["human-make"]["status"] == "active"
    assert rows["human-make"]["origin"] == "human"
    assert rows["ai-sqlite"]["status"] == "inert-unreviewed"
    assert rows["ai-sqlite"]["origin"] == "ai:abcdef12"
    assert rows["global-always"]["always"] is True
    assert rows["global-always"]["status"] == "active"


def test_list_is_default_and_json_flag_before_subcommand(fixture_vault, capsys):
    code, out, _ = _run(capsys, fixture_vault, "--json")
    assert code == 0
    assert len(json.loads(out)) == 3
    code, out, _ = _run(capsys, fixture_vault)
    assert code == 0
    assert "ai-sqlite" in out and "inert-unreviewed" in out and "[ALWAYS-ON]" in out


def test_list_marks_superseded_rule(fixture_vault, capsys):
    _rule(
        fixture_vault,
        "old-rule",
        "[foo]",
        'status: superseded\nsuperseded_by: ["[[human-make]]"]\n',
    )
    _, out, _ = _run(capsys, fixture_vault, "list", "--json")
    rows = {r["stem"]: r for r in json.loads(out)}
    assert rows["old-rule"]["status"] == "superseded"


def test_match_prompt(fixture_vault, capsys):
    _, out, _ = _run(capsys, fixture_vault, "match", "run make checkall", "--json")
    matched = {r["stem"]: r["matched"] for r in json.loads(out)}
    assert matched == {"human-make": ["make", "checkall"], "global-always": ["always"]}

    _, out, _ = _run(capsys, fixture_vault, "match", "hello", "--json")
    assert [r["stem"] for r in json.loads(out)] == ["global-always"]


def test_match_excludes_inert_ai_rule_and_path_mode(fixture_vault, capsys):
    _rule(fixture_vault, "py-files", "['*.py']")
    _, out, _ = _run(capsys, fixture_vault, "match", "use sqlite")
    assert "ai-sqlite" not in out
    _, out, _ = _run(capsys, fixture_vault, "match", "--path", "src/app.py", "--json")
    assert {r["stem"] for r in json.loads(out)} == {"py-files", "global-always"}


def test_match_requires_exactly_one_input(fixture_vault, capsys):
    code, _, err = _run(capsys, fixture_vault, "match")
    assert code == 2 and "exactly one" in err


def test_show_prints_frontmatter_and_body(fixture_vault, capsys):
    code, out, _ = _run(capsys, fixture_vault, "show", "ai-sqlite")
    assert code == 0
    assert f"session_id: {AI_SESSION}" in out and "Do the thing." in out


def test_show_rejects_non_rule(fixture_vault, capsys):
    code, _, err = _run(capsys, fixture_vault, "show", "anchor-note")
    assert code == 2 and "not a rule note" in err


def test_dry_runs_leave_files_untouched(fixture_vault, capsys, committed):
    before = _hashes(fixture_vault)
    for argv in (
        ("approve", "ai-sqlite"),
        ("demote", "human-make", "--to", "pattern"),
        ("retire", "human-make", "anchor-note", "--reason", "x"),
    ):
        code, _, _ = _run(capsys, fixture_vault, *argv)
        assert code == 0
    assert _hashes(fixture_vault) == before
    assert committed == []


def test_approve_execute_activates_ai_rule(fixture_vault, capsys, committed):
    assert "ai-sqlite" not in {r["stem"] for r in load_rule_notes(fixture_vault)}
    code, _, _ = _run(capsys, fixture_vault, "approve", "ai-sqlite", "--execute")
    assert code == 0
    text = (fixture_vault / "Rules" / "ai-sqlite.md").read_text(encoding="utf-8")
    assert "provenance: explicit" in text
    assert "> Rule approved by " in text
    assert "ai-sqlite" in {r["stem"] for r in load_rule_notes(fixture_vault)}
    assert committed == ["docs(vault): approve rule ai-sqlite"]


def test_approve_human_rule_is_noop(fixture_vault, capsys):
    before = _hashes(fixture_vault)
    code, out, _ = _run(capsys, fixture_vault, "approve", "human-make", "--execute")
    assert code == 0 and "needs no approval" in out
    assert _hashes(fixture_vault) == before


def test_demote_execute_moves_note_and_drops_triggers(fixture_vault, capsys):
    code, _, _ = _run(
        capsys, fixture_vault, "demote", "human-make", "--to", "pattern", "--execute"
    )
    assert code == 0
    assert not (fixture_vault / "Rules" / "human-make.md").exists()
    text = (fixture_vault / "Patterns" / "human-make.md").read_text(encoding="utf-8")
    assert "type: pattern" in text and "triggers" not in text
    assert "human-make" not in {r["stem"] for r in load_rule_notes(fixture_vault)}


def test_demote_rejects_rule_type_and_existing_target(fixture_vault, capsys):
    with pytest.raises(SystemExit) as exc:
        vault_rules.main(
            ["--vault", str(fixture_vault), "demote", "human-make", "--to", "rule"]
        )
    assert exc.value.code == 2
    capsys.readouterr()
    (fixture_vault / "Patterns" / "human-make.md").write_text("x", encoding="utf-8")
    code, _, err = _run(
        capsys, fixture_vault, "demote", "Rules/human-make.md", "--to", "pattern"
    )
    assert code == 2 and "already exists" in err


def test_retire_execute_supersedes_rule(fixture_vault, capsys):
    code, _, _ = _run(
        capsys,
        fixture_vault,
        "retire",
        "human-make",
        "anchor-note",
        "--reason",
        "obsolete",
        "--execute",
    )
    assert code == 0
    text = (fixture_vault / "Rules" / "human-make.md").read_text(encoding="utf-8")
    assert "status: superseded" in text
    assert "> Superseded by [[anchor-note]]" in text
    assert "human-make" not in {r["stem"] for r in load_rule_notes(fixture_vault)}


def test_git_status_clean_after_dry_runs_and_reads(fixture_vault, capsys):
    def git(*a: str) -> str:
        return subprocess.run(
            ["git", "-C", str(fixture_vault), *a],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    git("init", "-q")
    git("add", "-A")
    git(
        "-c",
        "user.email=t@example.com",
        "-c",
        "user.name=t",
        "commit",
        "-q",
        "-m",
        "init",
    )
    for argv in (
        ("list", "--json"),
        ("match", "make"),
        ("show", "ai-sqlite"),
        ("approve", "ai-sqlite"),
        ("demote", "human-make", "--to", "tool"),
        ("retire", "human-make", "anchor-note"),
    ):
        _run(capsys, fixture_vault, *argv)
    assert git("status", "--porcelain") == ""


def test_unknown_rule_exits_2(fixture_vault, capsys):
    code, _, err = _run(capsys, fixture_vault, "show", "nope")
    assert code == 2 and "cannot resolve" in err
