"""Inbox filing stage: remote ``inbox/`` notes are filed, committed and pushed."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from parsidion.core.vault_path import EXCLUDE_DIRS
from parsidion.summarizer import inbox

_NOTE = """---
date: 2026-12-16
created: 2026-12-16T05:09:41Z
type: debugging
tags: [sqlite, lock]
project: "demo"
status: inbox
source_host: duet
created_via: parsidion-kb-mcp
---
# SQLite busy timeout fix

Set busy_timeout and WAL mode to stop database-is-locked errors.
"""


@pytest.fixture(autouse=True)
def _fast_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """A global core.fsmonitor would start a daemon per throwaway repo."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.fsmonitor")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "false")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def _vault_with_origin(tmp_path: Path) -> tuple[Path, Path]:
    """A vault clone plus a second clone standing in for the remote KB writer."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    vault = tmp_path / "vault"
    subprocess.run(["git", "clone", "-q", str(bare), str(vault)], check=True)
    for repo in (vault,):
        _git(repo, "config", "user.email", "t@t")
        _git(repo, "config", "user.name", "t")
    (vault / "Debugging").mkdir()
    (vault / "Debugging" / "existing-note.md").write_text(
        "---\ndate: 2026-01-01\ntype: debugging\ntags: [sqlite]\n"
        'related: ["[[x]]"]\n---\n# Existing note\n\nBody.\n',
        encoding="utf-8",
    )
    _git(vault, "add", "-A")
    _git(vault, "commit", "-qm", "init")
    _git(vault, "push", "-q", "origin", "main")

    writer = tmp_path / "writer"
    subprocess.run(["git", "clone", "-q", str(bare), str(writer)], check=True)
    _git(writer, "config", "user.email", "kb@kb")
    _git(writer, "config", "user.name", "kb")
    (writer / "inbox").mkdir()
    (writer / "inbox" / "20261216T050941Z-duet-sqlite-fix-c50a.md").write_text(
        _NOTE, encoding="utf-8"
    )
    _git(writer, "add", "-A")
    _git(writer, "commit", "-qm", "inbox: add")
    _git(writer, "push", "-q", "origin", "main")
    return vault, bare


@pytest.fixture()
def no_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inbox, "_find_dedup_candidates", lambda *a, **k: [])
    monkeypatch.setattr(inbox, "rebuild_index", lambda vault: None)
    monkeypatch.setattr(inbox, "find_related_by_semantic", lambda *a, **k: [])
    monkeypatch.setattr(
        inbox, "_resolve_note_stem", lambda stem, vault: None, raising=True
    )


def test_inbox_is_excluded_from_vault_walks() -> None:
    assert "inbox" in EXCLUDE_DIRS


def test_strip_inbox_keys_removes_inbox_fields_and_fills_defaults() -> None:
    out = inbox.strip_inbox_keys(_NOTE)
    for key in inbox.INBOX_ONLY_KEYS:
        assert f"\n{key}:" not in out
    assert "confidence: medium" in out
    assert "sources: []" in out
    assert "provenance: imported" in out
    assert out.rstrip().endswith("database-is-locked errors.")


def test_stage_files_note_in_one_commit_and_pushes(
    tmp_path: Path, no_side_effects: None
) -> None:
    vault, bare = _vault_with_origin(tmp_path)

    result = inbox.run_inbox_stage(vault)

    assert result.failed == []
    assert result.push_error is None
    assert result.filed == [
        (
            "20261216T050941Z-duet-sqlite-fix-c50a.md",
            "Debugging/sqlite-busy-timeout-fix.md",
        )
    ]
    filed = (vault / "Debugging" / "sqlite-busy-timeout-fix.md").read_text()
    assert "source_host" not in filed and "status: inbox" not in filed
    assert "[[existing-note]]" in filed
    assert not (vault / "inbox" / "20261216T050941Z-duet-sqlite-fix-c50a.md").exists()

    changed = _git(
        vault, "show", "--no-renames", "--name-status", "--format=", "HEAD"
    ).split("\n")
    assert "D\tinbox/20261216T050941Z-duet-sqlite-fix-c50a.md" in changed
    assert "A\tDebugging/sqlite-busy-timeout-fix.md" in changed
    assert _git(bare, "rev-parse", "main") == _git(vault, "rev-parse", "HEAD")


def test_invalid_note_stays_in_inbox_untouched(
    tmp_path: Path, no_side_effects: None
) -> None:
    vault, _ = _vault_with_origin(tmp_path)
    note = (
        vault.parent / "writer" / "inbox" / "20261216T050941Z-duet-sqlite-fix-c50a.md"
    )
    note.write_text(_NOTE.replace("type: debugging", "type: rule"), encoding="utf-8")
    _git(note.parent.parent, "commit", "-qam", "bad")
    _git(note.parent.parent, "push", "-q", "origin", "main")

    result = inbox.run_inbox_stage(vault)

    assert result.filed == []
    assert len(result.failed) == 1
    kept = vault / "inbox" / "20261216T050941Z-duet-sqlite-fix-c50a.md"
    assert kept.read_text() == note.read_text()
    assert _git(vault, "status", "--porcelain") == ""


def test_dirty_vault_skips_without_pulling(
    tmp_path: Path, no_side_effects: None
) -> None:
    vault, _ = _vault_with_origin(tmp_path)
    (vault / "Debugging" / "existing-note.md").write_text("edited", encoding="utf-8")

    result = inbox.run_inbox_stage(vault)

    assert (
        result.skipped_reason == "working tree has uncommitted changes to tracked files"
    )
    assert not (vault / "inbox").exists()


def test_merge_decision_updates_candidate_and_removes_inbox_file(
    tmp_path: Path, no_side_effects: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault, _ = _vault_with_origin(tmp_path)
    target = vault / "Debugging" / "existing-note.md"
    monkeypatch.setattr(
        inbox,
        "_find_dedup_candidates",
        lambda *a, **k: [("existing-note", 0.93, "Existing note")],
    )
    monkeypatch.setattr(inbox, "_resolve_note_stem", lambda stem, vault: target)
    merged = (
        "---\ndate: 2026-01-01\ntype: debugging\ntags: [sqlite, lock]\n"
        'related: ["[[x]]"]\n---\n# Existing note\n\nBody. Plus busy_timeout.\n'
    )
    reply = '{"decision": "merge", "target": "[[existing-note]]", "new_content": %s}'
    import json

    monkeypatch.setattr(
        inbox.ai_backend, "run_ai_prompt", lambda *a, **k: reply % json.dumps(merged)
    )

    result = inbox.run_inbox_stage(vault)

    assert result.filed == [
        ("20261216T050941Z-duet-sqlite-fix-c50a.md", "Debugging/existing-note.md")
    ]
    assert "busy_timeout" in target.read_text()
    changed = _git(
        vault, "show", "--no-renames", "--name-status", "--format=", "HEAD"
    ).split("\n")
    assert "M\tDebugging/existing-note.md" in changed
    assert "D\tinbox/20261216T050941Z-duet-sqlite-fix-c50a.md" in changed


def test_no_origin_is_skipped(tmp_path: Path) -> None:
    vault = tmp_path / "v"
    vault.mkdir()
    subprocess.run(["git", "init", "-q", str(vault)], check=True)
    assert (
        inbox.run_inbox_stage(vault).skipped_reason == "vault has no git origin remote"
    )


def test_list_inbox_skips_generated_manifest(tmp_path: Path) -> None:
    (tmp_path / "inbox").mkdir()
    (tmp_path / "inbox" / "MANIFEST.md").write_text("# inbox", encoding="utf-8")
    (tmp_path / "inbox" / "20261216T000000Z-h-a-b.md").write_text("x", encoding="utf-8")
    assert [p.name for p in inbox.list_inbox(tmp_path)] == ["20261216T000000Z-h-a-b.md"]


def test_empty_inbox_still_pushes_local_commits(
    tmp_path: Path, no_side_effects: None
) -> None:
    vault, bare = _vault_with_origin(tmp_path)
    inbox.run_inbox_stage(vault)
    (vault / "Debugging" / "local-note.md").write_text("local", encoding="utf-8")
    _git(vault, "add", "-A")
    _git(vault, "commit", "-qm", "local session note")

    result = inbox.run_inbox_stage(vault)

    assert result.filed == [] and result.push_error is None
    assert _git(bare, "rev-parse", "main") == _git(vault, "rev-parse", "HEAD")
