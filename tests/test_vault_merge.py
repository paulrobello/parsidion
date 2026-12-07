"""Tests for vault_merge.py — backlink rewriting and merge logic.

QA-006: vault_merge has zero test coverage; these tests focus on the
wikilink-rewriting logic (can silently corrupt vault-wide) and the
merge helper functions.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = (
    Path(__file__).resolve().parent.parent / "skills" / "parsidion" / "scripts"
)
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import parsidion.core.vault_index as vault_index  # noqa: E402
import parsidion.vault_merge as vault_merge  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


# ARC-009: use the shared tmp_vault fixture (sets CLAUDE_VAULT env var) instead
# of monkeypatching parsidion.vault_path.VAULT_ROOT directly.
@pytest.fixture(autouse=True)
def _patch_vault(tmp_vault: Path) -> None:  # noqa: ARG001
    """Wire resolve_vault() to a fresh tmp dir via the tmp_vault fixture."""


@pytest.fixture()
def vault(tmp_vault: Path) -> Path:
    """Create standard vault directories and return vault root."""
    for d in vault_index.VAULT_DIRS:
        (tmp_vault / d).mkdir(exist_ok=True)
    return tmp_vault


def _note(vault: Path, rel_path: str, content: str) -> Path:
    """Write a note and return its path."""
    p = vault / rel_path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# _update_wikilinks_in_vault
# ---------------------------------------------------------------------------


class TestUpdateWikilinks:
    """Tests for the wikilink-rewriting core logic."""

    def test_rewrites_simple_wikilink(self, vault: Path) -> None:
        note = _note(
            vault,
            "Patterns/other-note.md",
            "# Other\nSee [[old-note]] for details.\n",
        )
        updated = vault_merge._update_wikilinks_in_vault("old-note", "new-note", vault)
        assert updated == 1
        content = note.read_text(encoding="utf-8")
        assert "[[new-note]]" in content
        assert "[[old-note]]" not in content

    def test_rewrites_wikilink_with_alias(self, vault: Path) -> None:
        note = _note(
            vault,
            "Patterns/alias-note.md",
            "[[old-note|Display Text]] is useful.\n",
        )
        vault_merge._update_wikilinks_in_vault("old-note", "new-note", vault)
        content = note.read_text(encoding="utf-8")
        assert "[[new-note|Display Text]]" in content

    def test_rewrites_wikilink_with_fragment(self, vault: Path) -> None:
        note = _note(
            vault,
            "Patterns/frag-note.md",
            "[[old-note#section]] is referenced here.\n",
        )
        vault_merge._update_wikilinks_in_vault("old-note", "new-note", vault)
        content = note.read_text(encoding="utf-8")
        assert "[[new-note#section]]" in content

    def test_rewrites_multiple_occurrences(self, vault: Path) -> None:
        note = _note(
            vault,
            "Patterns/multi.md",
            "[[old-note]] and also [[old-note]] again.\n",
        )
        vault_merge._update_wikilinks_in_vault("old-note", "new-note", vault)
        content = note.read_text(encoding="utf-8")
        assert content.count("[[new-note]]") == 2
        assert "[[old-note]]" not in content

    def test_does_not_touch_files_without_old_link(self, vault: Path) -> None:
        note = _note(
            vault,
            "Patterns/unrelated.md",
            "# Unrelated\nNo links here at all.\n",
        )
        updated = vault_merge._update_wikilinks_in_vault("old-note", "new-note", vault)
        assert updated == 0
        content = note.read_text(encoding="utf-8")
        assert "[[new-note]]" not in content

    def test_returns_count_of_updated_files(self, vault: Path) -> None:
        _note(vault, "Patterns/a.md", "[[old-note]]\n")
        _note(vault, "Patterns/b.md", "[[old-note]]\n")
        _note(vault, "Patterns/c.md", "[[other-note]]\n")
        count = vault_merge._update_wikilinks_in_vault("old-note", "new-note", vault)
        assert count == 2

    def test_case_insensitive_match(self, vault: Path) -> None:
        note = _note(vault, "Patterns/case.md", "[[Old-Note]] is linked.\n")
        vault_merge._update_wikilinks_in_vault("old-note", "new-note", vault)
        content = note.read_text(encoding="utf-8")
        assert "[[new-note]]" in content


# ---------------------------------------------------------------------------
# _parse_related_list / _parse_tags_list
# ---------------------------------------------------------------------------


class TestParseFrontmatterHelpers:
    """Tests for _parse_related_list and _parse_tags_list."""

    def test_parse_related_list_from_list(self) -> None:
        fm = {"related": ["[[note-a]]", "[[note-b]]"]}
        result = vault_merge._parse_related_list(fm)
        assert result == ["[[note-a]]", "[[note-b]]"]

    def test_parse_related_list_empty(self) -> None:
        assert vault_merge._parse_related_list({}) == []

    def test_parse_related_list_inline_string(self) -> None:
        fm = {"related": '["[[note-a]]", "[[note-b]]"]'}
        result = vault_merge._parse_related_list(fm)
        assert "[[note-a]]" in result
        assert "[[note-b]]" in result

    def test_parse_tags_list_from_list(self) -> None:
        fm = {"tags": ["python", "vault"]}
        assert vault_merge._parse_tags_list(fm) == ["python", "vault"]

    def test_parse_tags_list_from_string(self) -> None:
        fm = {"tags": "python, vault"}
        result = vault_merge._parse_tags_list(fm)
        assert "python" in result
        assert "vault" in result

    def test_parse_tags_list_empty(self) -> None:
        assert vault_merge._parse_tags_list({}) == []


# ---------------------------------------------------------------------------
# _merge_notes (no-AI path)
# ---------------------------------------------------------------------------


class TestMergeNotesNoAI:
    """Tests for _merge_notes with no_ai=True."""

    def _make_note_content(
        self,
        title: str,
        tags: list[str],
        related: list[str],
        body: str,
        project: str = "",
    ) -> str:
        tags_str = ", ".join(f'"{t}"' for t in tags)
        related_str = ", ".join(f'"{r}"' for r in related)
        front = (
            f"---\ndate: 2026-01-01\ntype: pattern\ntags: [{tags_str}]\n"
            f"project: {project}\nconfidence: medium\nsources: []\n"
            f"related: [{related_str}]\n---\n"
        )
        return front + f"# {title}\n\n{body}\n"

    def test_merges_tags_union(self, vault: Path) -> None:
        path_a = vault / "Patterns" / "note-a.md"
        path_b = vault / "Patterns" / "note-b.md"
        content_a = self._make_note_content(
            "A", ["python", "vault"], ["[[note-b]]"], "Body A"
        )
        content_b = self._make_note_content(
            "B", ["python", "hook"], ["[[note-a]]"], "Body B"
        )
        path_a.write_text(content_a, encoding="utf-8")
        path_b.write_text(content_b, encoding="utf-8")

        merged = vault_merge._merge_notes(
            path_a, content_a, path_b, content_b, no_ai=True
        )
        fm = vault_index.parse_frontmatter(merged)
        tags = fm.get("tags", [])
        assert "python" in tags
        assert "vault" in tags
        assert "hook" in tags

    def test_merges_related_union_without_duplicates(self, vault: Path) -> None:
        path_a = vault / "Patterns" / "note-a.md"
        path_b = vault / "Patterns" / "note-b.md"
        content_a = self._make_note_content(
            "A", [], ["[[shared]]", "[[note-a]]"], "Body A"
        )
        content_b = self._make_note_content(
            "B", [], ["[[shared]]", "[[note-b]]"], "Body B"
        )
        path_a.write_text(content_a, encoding="utf-8")
        path_b.write_text(content_b, encoding="utf-8")

        merged = vault_merge._merge_notes(
            path_a, content_a, path_b, content_b, no_ai=True
        )
        # [[shared]] should appear only once in related
        assert merged.count("[[shared]]") == 1

    def test_fallback_body_includes_both_bodies(self, vault: Path) -> None:
        path_a = vault / "Patterns" / "note-a.md"
        path_b = vault / "Patterns" / "note-b.md"
        content_a = self._make_note_content("A", [], [], "Unique content from A.")
        content_b = self._make_note_content("B", [], [], "Unique content from B.")
        path_a.write_text(content_a, encoding="utf-8")
        path_b.write_text(content_b, encoding="utf-8")

        merged = vault_merge._merge_notes(
            path_a, content_a, path_b, content_b, no_ai=True
        )
        assert "Unique content from A." in merged
        assert "Unique content from B." in merged

    def test_project_falls_back_to_note_b(self, vault: Path) -> None:
        path_a = vault / "Patterns" / "note-a.md"
        path_b = vault / "Patterns" / "note-b.md"
        content_a = self._make_note_content("A", [], [], "Body A", project="")
        content_b = self._make_note_content("B", [], [], "Body B", project="my-project")
        path_a.write_text(content_a, encoding="utf-8")
        path_b.write_text(content_b, encoding="utf-8")

        merged = vault_merge._merge_notes(
            path_a, content_a, path_b, content_b, no_ai=True
        )
        fm = vault_index.parse_frontmatter(merged)
        assert fm.get("project") == "my-project"


# ---------------------------------------------------------------------------
# _find_note
# ---------------------------------------------------------------------------


class TestFindNote:
    def test_finds_by_absolute_path(self, vault: Path) -> None:
        note = _note(vault, "Patterns/target.md", "# Target\n")
        result = vault_merge._find_note(str(note), vault)
        assert result == note

    def test_finds_by_stem(self, vault: Path) -> None:
        note = _note(vault, "Patterns/my-note.md", "# My Note\n")
        result = vault_merge._find_note("my-note", vault)
        assert result == note

    def test_returns_none_when_not_found(self, vault: Path) -> None:
        result = vault_merge._find_note("nonexistent-stem", vault)
        assert result is None

    def test_finds_by_stem_case_insensitive(self, vault: Path) -> None:
        note = _note(vault, "Patterns/My-Note.md", "# My Note\n")
        result = vault_merge._find_note("my-note", vault)
        assert result == note

    # SEC-011: note paths must resolve inside the vault.
    def test_absolute_path_outside_vault_raises(
        self, vault: Path, tmp_path: Path
    ) -> None:
        outside = tmp_path.parent / "sec011-outside-note.md"
        outside.write_text("# outside\n", encoding="utf-8")
        try:
            with pytest.raises(LookupError, match="outside the vault"):
                vault_merge._find_note(str(outside), vault)
        finally:
            outside.unlink(missing_ok=True)

    def test_dotdot_relative_path_outside_vault_raises(
        self, vault: Path, tmp_path: Path
    ) -> None:
        # The LookupError only fires for an existing file — create one beside
        # the vault so `vault/../<name>` resolves to it.
        outside = tmp_path.parent / "sec011-dotdot.md"
        outside.write_text("# outside\n", encoding="utf-8")
        try:
            with pytest.raises(LookupError, match="outside the vault"):
                vault_merge._find_note("../sec011-dotdot.md", vault)
        finally:
            outside.unlink(missing_ok=True)

    def test_output_outside_vault_rejected_by_main(
        self,
        vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        tmp_path: Path,
    ) -> None:
        # SEC-011: --output must land inside the vault.
        import sys as _sys

        _note(vault, "Patterns/keep.md", "# Keep\n")
        _note(vault, "Patterns/dup.md", "# Dup\n")
        outside = tmp_path.parent / "sec011-output.md"
        monkeypatch.setattr(
            _sys,
            "argv",
            [
                "vault-merge",
                "keep",
                "dup",
                "--output",
                str(outside),
                "--no-ai",
                "--execute",
            ],
        )
        try:
            with pytest.raises(SystemExit) as excinfo:
                vault_merge.main()
            assert excinfo.value.code == 1
            assert "outside the vault" in capsys.readouterr().err
            assert not outside.exists()
        finally:
            outside.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Backlink bug fixes (self-references + mangled related on merge)
# ---------------------------------------------------------------------------


class TestBacklinkBugFixes:
    """Regression tests for the merge backlink-injection bug.

    Merging previously (a) added a [[B]] backlink that the vault-wide
    [[B]]→[[A]] rewrite turned into a self-reference inside the keeper, and
    (b) mangled ``related`` fields carrying a leaked template comment.
    """

    def test_parse_related_list_malformed_comment_no_mangle(self) -> None:
        # Leaked template comment — there are no real [[wikilinks]] here (the
        # "note-one"/"note-two" are quoted strings, not wikilinks), so the
        # result must be empty — never the raw comment echoed as a list element
        # (which was the mangling bug).
        fm = {
            "related": '[]  # inline quoted array: ["note-one", "note-two"]'
            " -- no orphan notes allowed"
        }
        assert vault_merge._parse_related_list(fm) == []

    def test_merge_drops_backlink_to_trashed_note(self, vault: Path) -> None:
        path_a = vault / "Patterns" / "note-a.md"
        path_b = vault / "Patterns" / "note-b.md"
        content_a = "---\ndate: 2026-06-16\ntype: pattern\ntags: [x]\nrelated: []\n---\n# A\n\nBody A.\n"
        content_b = "---\ndate: 2026-06-16\ntype: pattern\ntags: [x]\nrelated: []\n---\n# B\n\nBody B.\n"
        path_a.write_text(content_a, encoding="utf-8")
        path_b.write_text(content_b, encoding="utf-8")
        merged = vault_merge._merge_notes(
            path_a, content_a, path_b, content_b, no_ai=True
        )
        # The merged note must NOT reference the soon-to-be-trashed note B.
        assert "[[note-b]]" not in merged

    def test_merge_drops_self_reference_to_keeper(self, vault: Path) -> None:
        path_a = vault / "Patterns" / "note-a.md"
        path_b = vault / "Patterns" / "note-b.md"
        content_a = (
            "---\ndate: 2026-06-16\ntype: pattern\ntags: [x]\n"
            'related: ["[[note-a]]", "[[real-note]]"]\n---\n# A\n\nBody A.\n'
        )
        content_b = "---\ndate: 2026-06-16\ntype: pattern\ntags: [x]\nrelated: []\n---\n# B\n\nBody B.\n"
        path_a.write_text(content_a, encoding="utf-8")
        path_b.write_text(content_b, encoding="utf-8")
        merged = vault_merge._merge_notes(
            path_a, content_a, path_b, content_b, no_ai=True
        )
        assert "[[note-a]]" not in merged  # self-reference dropped
        assert "[[real-note]]" in merged  # real cross-ref preserved

    def test_update_wikilinks_does_not_create_self_reference_in_keeper(
        self, vault: Path
    ) -> None:
        # note-a (keeper) references [[note-b]]; after merging note-b into
        # note-a, the vault-wide [[note-b]]→[[note-a]] rewrite must NOT touch
        # note-a itself (that would create a [[note-a]] self-reference).
        _note(vault, "Patterns/note-a.md", "# A\n\nSee [[note-b]].\n")
        _note(vault, "Patterns/note-b.md", "# B\n")
        vault_merge._update_wikilinks_in_vault("note-b", "note-a", vault)
        a_content = (vault / "Patterns" / "note-a.md").read_text(encoding="utf-8")
        assert "[[note-a]]" not in a_content


class TestBacklinkRewriteAtomicity:
    """QA-010: the backlink rewrite is atomic and preserves file mode.

    Pre-fix, the rewrite loop called ``path.write_text`` non-atomically — an
    interrupt mid-write truncated a note that was merely a *link target* of
    the merge (collateral damage the user never asked for). The repo's atomic-
    write discipline is otherwise consistent; these tests pin that the
    backlink rewrite honours it.
    """

    def test_rewrite_leaves_no_tmp_residue(self, vault: Path) -> None:
        # note-c references [[note-b]]; merging note-b into note-a rewrites
        # the [[note-b]] reference inside note-c. (note-a is the keeper and
        # is skipped by the self-reference guard.)
        note_c = _note(vault, "Patterns/note-c.md", "# C\n\nSee [[note-b]].\n")
        _note(vault, "Patterns/note-a.md", "# A\n")
        _note(vault, "Patterns/note-b.md", "# B\n")
        vault_merge._update_wikilinks_in_vault("note-b", "note-a", vault)

        # No .tmp file should remain in the vault after the atomic write.
        leftovers = list(vault.rglob("*.tmp"))
        assert leftovers == []

        # And the rewrite must have actually happened (sanity check).
        assert "[[note-a]]" in note_c.read_text(encoding="utf-8")

    def test_rewrite_preserves_file_mode(self, vault: Path) -> None:
        import os
        import stat

        note_c = _note(vault, "Patterns/note-c.md", "# C\n\nSee [[note-b]].\n")
        _note(vault, "Patterns/note-a.md", "# A\n")
        _note(vault, "Patterns/note-b.md", "# B\n")
        # Pin a non-default mode (group/other read) and verify the rewrite
        # preserves it. atomic_write_text copies existing mode onto the tmp
        # before the rename — without that, the rewrite would silently chmod
        # the file back to the process umask default.
        os.chmod(note_c, 0o644)
        original_mode = stat.S_IMODE(os.stat(note_c).st_mode)
        vault_merge._update_wikilinks_in_vault("note-b", "note-a", vault)
        new_mode = stat.S_IMODE(os.stat(note_c).st_mode)
        assert new_mode == original_mode

    def test_rewrite_failure_leaves_original_intact(
        self, vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If atomic_write_text's Path.replace raises, the file is untouched."""

        def _boom_replace(_self: Path, _other: Path) -> None:
            raise OSError("simulated mid-rename failure")

        note_c = _note(vault, "Patterns/note-c.md", "# C\n\nSee [[note-b]].\n")
        _note(vault, "Patterns/note-a.md", "# A\n")
        _note(vault, "Patterns/note-b.md", "# B\n")
        original = note_c.read_text(encoding="utf-8")

        monkeypatch.setattr(Path, "replace", _boom_replace)
        with pytest.raises(OSError):
            vault_merge._update_wikilinks_in_vault("note-b", "note-a", vault)

        # The original content is byte-identical — no half-written file.
        assert note_c.read_text(encoding="utf-8") == original


class TestScanExcludesDailyNotes:
    """Daily notes are excluded from duplicate scanning.

    They share a templated session-list structure and the NN-probello slug
    pattern, so the cosine scan flags them as near-duplicates despite being
    semantically distinct days. Merging them destroys the per-day structure.
    """

    def test_daily_folder_excluded(self) -> None:
        assert vault_merge._is_excluded_from_scan("Daily/2026-05/15-user.md")

    def test_daily_path_excluded_regardless_of_folder(self) -> None:
        assert vault_merge._is_excluded_from_scan("Daily/2026-03/16-user.md")

    def test_absolute_path_with_month_folder_excluded(self) -> None:
        # The embeddings store absolute paths and folder as the month (YYYY-MM),
        # NOT "Daily" — the original exclusion missed this format entirely.
        # QA-020: avoid hardcoding one developer's home directory into the
        # assertion — the function is pure string logic and passes the same
        # way for any /tmp/vault root.
        assert vault_merge._is_excluded_from_scan("/tmp/vault/Daily/2026-06/15-user.md")

    def test_non_daily_not_excluded(self) -> None:
        assert not vault_merge._is_excluded_from_scan("Patterns/some-pattern.md")
        assert not vault_merge._is_excluded_from_scan("Debugging/some-bug.md")


class TestMergeHelpers:
    """QA-303: the extracted frontmatter-merge helpers."""

    def test_union_list_dedupes_in_order_and_coerces_strings(self) -> None:
        assert vault_merge._union_list(["a", "b"], "b") == ["a", "b"]
        assert vault_merge._union_list("  ", None) == []
        assert vault_merge._union_list(None, ["x", " x ", ""]) == ["x"]

    def test_union_list_casefold_keeps_first_spelling(self) -> None:
        assert vault_merge._union_list(["Foo"], ["foo", "Bar"], casefold=True) == [
            "Foo",
            "Bar",
        ]
        assert vault_merge._union_list(["Foo"], ["foo"]) == ["Foo", "foo"]

    def test_merge_scalar_fm_picks_later_date_and_higher_confidence(self) -> None:
        merged = vault_merge._merge_scalar_fm(
            {"date": "2026-01-01", "type": "", "project": "", "confidence": "low"},
            {
                "date": "2026-02-01",
                "type": "rule",
                "project": "p",
                "confidence": "high",
            },
        )
        assert merged == {
            "date": "2026-02-01",
            "type": "rule",
            "project": "p",
            "confidence": "high",
        }

    def test_merge_scalar_fm_defaults_confidence_to_medium(self) -> None:
        assert vault_merge._merge_scalar_fm({}, {})["confidence"] == "medium"
