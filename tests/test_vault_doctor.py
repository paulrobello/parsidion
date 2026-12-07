"""ARC-006: Unit tests for vault_doctor.py non-Claude code paths.

Tests validators, link parsers, state management, tag deduplication logic,
prefix cluster detection, and migration logic using tmp_path fixtures.
"""

from datetime import date
from pathlib import Path
import threading

import pytest

import parsidion.core.vault_index as vault_index
import parsidion.doctor._state as doctor_state
import vault_doctor


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


# ARC-009: use the shared tmp_vault fixture (sets CLAUDE_VAULT env var) instead
# of monkeypatching parsidion.vault_path.VAULT_ROOT directly.
@pytest.fixture(autouse=True)
def _patch_vault(tmp_vault: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Wire resolve_vault() to a fresh tmp dir and point vault_doctor there."""
    monkeypatch.setattr(doctor_state, "_vault_path", tmp_vault)


@pytest.fixture()
def vault(tmp_vault: Path) -> Path:
    """Return the tmp vault path and create standard dirs."""
    for d in vault_index.VAULT_DIRS:
        (tmp_vault / d).mkdir(exist_ok=True)
    return tmp_vault


def _write_note(vault: Path, rel_path: str, content: str) -> Path:
    """Helper: write a note file and return its Path."""
    full = vault / rel_path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")
    return full


def test_repair_note_uses_small_tier_backend(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, object]] = []
    note = _write_note(vault, "Patterns/broken.md", "# Broken\n")
    issue = vault_doctor.Issue(
        path=note,
        severity="error",
        code="MISSING_FRONTMATTER",
        message="Missing frontmatter",
    )

    def fake_run_ai_prompt(prompt: str, **kwargs: object) -> str:
        calls.append({"prompt": prompt, **kwargs})
        return "---\ntitle: Fixed\ntags: [test]\n---\n# Fixed\n"

    monkeypatch.setattr(vault_doctor.ai_backend, "run_ai_prompt", fake_run_ai_prompt)

    result, status = vault_doctor.repair_note(
        note, [issue], model=None, timeout=10, vault_path=vault
    )

    assert result == "---\ntitle: Fixed\ntags: [test]\n---\n# Fixed"
    assert status == "fixed"
    assert calls[0]["model"] is None
    assert calls[0]["model_tier"] == "small"
    assert calls[0]["timeout"] == 10
    assert calls[0]["purpose"] == "vault-doctor"
    assert calls[0]["vault"] == vault
    assert calls[0]["raise_on_timeout"] is True


def test_repair_note_preserves_ai_timeout_status(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, object]] = []
    note = _write_note(vault, "Patterns/timeout.md", "# Timeout\n")
    issue = vault_doctor.Issue(
        path=note,
        severity="error",
        code="MISSING_FRONTMATTER",
        message="Missing frontmatter",
    )

    def fake_run_ai_prompt(prompt: str, **kwargs: object) -> str:
        calls.append({"prompt": prompt, **kwargs})
        raise vault_doctor.ai_backend.AiBackendTimeout("timed out")

    monkeypatch.setattr(vault_doctor.ai_backend, "run_ai_prompt", fake_run_ai_prompt)

    result, status = vault_doctor.repair_note(
        note, [issue], model=None, timeout=10, vault_path=vault
    )

    assert result is None
    assert status == "timeout"
    assert calls[0]["raise_on_timeout"] is True


def test_repair_one_promotes_second_ai_timeout_to_needs_review(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = _write_note(vault, "Patterns/timeout.md", "# Timeout\n")
    issue = vault_doctor.Issue(
        path=note,
        severity="error",
        code="MISSING_FRONTMATTER",
        message="Missing frontmatter",
    )
    state = {
        "notes": {
            "Patterns/timeout.md": {
                "status": "timeout",
                "last_checked": "2026-01-01",
                "issues": ["MISSING_FRONTMATTER"],
            }
        }
    }

    def fake_run_ai_prompt(prompt: str, **kwargs: object) -> str:
        raise vault_doctor.ai_backend.AiBackendTimeout("timed out")

    monkeypatch.setattr(vault_doctor.ai_backend, "run_ai_prompt", fake_run_ai_prompt)

    repaired = vault_doctor._repair_one(
        note,
        [issue],
        None,
        state,
        "2026-04-27",
        threading.Lock(),
        timeout=10,
        vault_path=vault,
    )

    assert repaired is False
    assert state["notes"]["Patterns/timeout.md"]["status"] == "needs_review"


# ---------------------------------------------------------------------------
# Issue dataclass
# ---------------------------------------------------------------------------


class TestIssueDataclass:
    def test_issue_fields(self, vault: Path) -> None:
        issue = vault_doctor.Issue(
            path=vault / "test.md",
            severity="error",
            code="MISSING_FIELD",
            message="Required field 'date' is absent",
        )
        assert issue.severity == "error"
        assert issue.code == "MISSING_FIELD"


# ---------------------------------------------------------------------------
# State management
# ---------------------------------------------------------------------------


class TestStateManagement:
    def test_load_state_missing_file(self, vault: Path) -> None:
        state = vault_doctor.load_state(vault)
        assert state == {"last_run": None, "notes": {}}

    def test_save_and_load_state(self, vault: Path) -> None:
        state = {"last_run": None, "notes": {"test.md": {"status": "ok"}}}
        vault_doctor.save_state(state, vault)
        loaded = vault_doctor.load_state(vault)
        assert loaded["notes"]["test.md"]["status"] == "ok"
        assert loaded["last_run"] is not None

    def test_should_skip_ok_recent(self, vault: Path) -> None:
        today = date.today().isoformat()
        state = {
            "notes": {
                "test.md": {
                    "status": "ok",
                    "last_checked": today,
                    "issues": [],
                }
            }
        }
        assert vault_doctor.should_skip("test.md", state) is True

    def test_should_skip_needs_review(self, vault: Path) -> None:
        state = {"notes": {"test.md": {"status": "needs_review"}}}
        assert vault_doctor.should_skip("test.md", state) is True

    def test_should_not_skip_fixed(self, vault: Path) -> None:
        state = {"notes": {"test.md": {"status": "fixed"}}}
        assert vault_doctor.should_skip("test.md", state) is False

    def test_should_not_skip_unknown(self, vault: Path) -> None:
        state = {"notes": {}}
        assert vault_doctor.should_skip("new.md", state) is False


# ---------------------------------------------------------------------------
# check_note — frontmatter validation
# ---------------------------------------------------------------------------


class TestCheckNote:
    def test_missing_frontmatter(self, vault: Path) -> None:
        note = _write_note(vault, "Patterns/no-fm.md", "Just plain text\n")
        note_map = vault_doctor.build_note_map([note])
        issues = vault_doctor.check_note(note, note_map, vault)
        codes = [i.code for i in issues]
        assert "MISSING_FRONTMATTER" in codes

    def test_valid_note_no_issues(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-03-25\n"
            "type: pattern\n"
            "tags: [python]\n"
            "confidence: high\n"
            'related: ["[[other-note]]"]\n'
            "---\n\n"
            "# Valid Note\n\nSome content.\n"
        )
        other = _write_note(
            vault,
            "Patterns/other-note.md",
            "---\ndate: 2026-01-01\ntype: pattern\n---\n",
        )
        note = _write_note(vault, "Patterns/valid.md", content)
        note_map = vault_doctor.build_note_map([note, other])
        issues = vault_doctor.check_note(note, note_map, vault)
        assert len(issues) == 0

    def test_missing_required_fields(self, vault: Path) -> None:
        content = "---\ndate: 2026-03-25\n---\n\n# Test\n"
        note = _write_note(vault, "Patterns/missing.md", content)
        note_map = vault_doctor.build_note_map([note])
        issues = vault_doctor.check_note(note, note_map, vault)
        codes = [i.code for i in issues]
        assert "MISSING_FIELD" in codes

    def test_invalid_type(self, vault: Path) -> None:
        content = '---\ndate: 2026-03-25\ntype: foobar\nconfidence: high\nrelated: ["[[x]]"]\n---\n\n# Test\n'
        x = _write_note(
            vault, "Patterns/x.md", "---\ndate: 2026-01-01\ntype: pattern\n---\n"
        )
        note = _write_note(vault, "Patterns/bad-type.md", content)
        note_map = vault_doctor.build_note_map([note, x])
        issues = vault_doctor.check_note(note, note_map, vault)
        codes = [i.code for i in issues]
        assert "INVALID_TYPE" in codes

    def test_invalid_date(self, vault: Path) -> None:
        content = '---\ndate: not-a-date\ntype: pattern\nconfidence: high\nrelated: ["[[x]]"]\n---\n\n# Test\n'
        x = _write_note(
            vault, "Patterns/x.md", "---\ndate: 2026-01-01\ntype: pattern\n---\n"
        )
        note = _write_note(vault, "Patterns/bad-date.md", content)
        note_map = vault_doctor.build_note_map([note, x])
        issues = vault_doctor.check_note(note, note_map, vault)
        codes = [i.code for i in issues]
        assert "INVALID_DATE" in codes

    def test_orphan_note(self, vault: Path) -> None:
        content = "---\ndate: 2026-03-25\ntype: pattern\nconfidence: high\nrelated: []\n---\n\n# Test\n"
        note = _write_note(vault, "Patterns/orphan.md", content)
        note_map = vault_doctor.build_note_map([note])
        issues = vault_doctor.check_note(note, note_map, vault)
        codes = [i.code for i in issues]
        assert "ORPHAN_NOTE" in codes

    def test_broken_wikilink(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-03-25\n"
            "type: pattern\n"
            "confidence: high\n"
            'related: ["[[nonexistent]]"]\n'
            "---\n\n"
            "# Test\n\nSee [[nonexistent]] for details.\n"
        )
        note = _write_note(vault, "Patterns/broken.md", content)
        note_map = vault_doctor.build_note_map([note])
        issues = vault_doctor.check_note(note, note_map, vault)
        codes = [i.code for i in issues]
        assert "BROKEN_WIKILINK" in codes

    def test_broken_wikilink_ignores_code_blocks(self, vault: Path) -> None:
        # Regression: [[bin]] / [[licenses.exceptions]] inside a fenced code
        # block is TOML array-of-tables syntax, not a wikilink. The scanner
        # must skip fenced and inline code so config syntax isn't flagged.
        real = _write_note(
            vault,
            "Patterns/real-note.md",
            "---\ndate: 2026-01-01\ntype: pattern\n---\n",
        )
        content = (
            "---\n"
            "date: 2026-03-25\n"
            "type: tool\n"
            "confidence: high\n"
            'related: ["[[real-note]]"]\n'
            "---\n\n"
            "# Cargo config\n\n"
            "```toml\n"
            "[[bin]]\n"
            'name = "mybin"\n'
            "```\n\n"
            "Inline: use `[[licenses.exceptions]]` sparingly.\n"
        )
        note = _write_note(vault, "Tools/cargo.md", content)
        note_map = vault_doctor.build_note_map([note, real])
        issues = vault_doctor.check_note(note, note_map, vault)
        codes = [i.code for i in issues]
        assert "BROKEN_WIKILINK" not in codes

    def test_heading_mismatch(self, vault: Path) -> None:
        content = '---\ndate: 2026-03-25\ntype: pattern\nconfidence: high\nrelated: ["[[x]]"]\n---\n\n## Only H2 Heading\n'
        x = _write_note(
            vault, "Patterns/x.md", "---\ndate: 2026-01-01\ntype: pattern\n---\n"
        )
        note = _write_note(vault, "Patterns/h2-only.md", content)
        note_map = vault_doctor.build_note_map([note, x])
        issues = vault_doctor.check_note(note, note_map, vault)
        codes = [i.code for i in issues]
        assert "HEADING_MISMATCH" in codes

    def test_missing_tags_field(self, vault: Path) -> None:
        """Knowledge notes missing tags must be reported as MISSING_FIELD."""
        content = (
            "---\n"
            "date: 2026-03-25\n"
            "type: pattern\n"
            "confidence: high\n"
            'related: ["[[x]]"]\n'
            "---\n\n# Test\n"
        )
        x = _write_note(
            vault,
            "Patterns/x.md",
            "---\ndate: 2026-01-01\ntype: pattern\ntags: [t]\n---\n",
        )
        note = _write_note(vault, "Patterns/no-tags.md", content)
        note_map = vault_doctor.build_note_map([note, x])
        issues = vault_doctor.check_note(note, note_map, vault)
        missing_issues = [i for i in issues if i.code == "MISSING_FIELD"]
        assert any("tags" in i.message for i in missing_issues)

    def test_empty_tags_list(self, vault: Path) -> None:
        """Knowledge notes with empty tags list must be reported as MISSING_FIELD."""
        content = (
            "---\n"
            "date: 2026-03-25\n"
            "type: pattern\n"
            "tags: []\n"
            "confidence: high\n"
            'related: ["[[x]]"]\n'
            "---\n\n# Test\n"
        )
        x = _write_note(
            vault,
            "Patterns/x.md",
            "---\ndate: 2026-01-01\ntype: pattern\ntags: [t]\n---\n",
        )
        note = _write_note(vault, "Patterns/empty-tags.md", content)
        note_map = vault_doctor.build_note_map([note, x])
        issues = vault_doctor.check_note(note, note_map, vault)
        missing_issues = [i for i in issues if i.code == "MISSING_FIELD"]
        assert any("tags" in i.message for i in missing_issues)

    def test_daily_note_fewer_requirements(self, vault: Path) -> None:
        """Daily notes only require date and type, not confidence/related/tags."""
        content = "---\ndate: 2026-03-25\ntype: daily\n---\n\n## Sessions\n"
        note = _write_note(vault, "Daily/2026-03/25-testuser.md", content)
        note_map = vault_doctor.build_note_map([note])
        issues = vault_doctor.check_note(note, note_map, vault)
        # Should not have MISSING_FIELD for confidence/related/tags
        codes = [i.code for i in issues]
        assert "MISSING_FIELD" not in codes


# ---------------------------------------------------------------------------
# resolve_wikilink
# ---------------------------------------------------------------------------


class TestResolveWikilink:
    def test_exact_match(self, vault: Path) -> None:
        note = _write_note(vault, "Patterns/my-note.md", "# Test\n")
        note_map = vault_doctor.build_note_map([note])
        assert vault_doctor.resolve_wikilink("my-note", note_map) is True

    def test_case_insensitive(self, vault: Path) -> None:
        note = _write_note(vault, "Patterns/My-Note.md", "# Test\n")
        note_map = vault_doctor.build_note_map([note])
        assert vault_doctor.resolve_wikilink("my-note", note_map) is True

    def test_nonexistent(self, vault: Path) -> None:
        note_map: dict[str, list[Path]] = {}
        assert vault_doctor.resolve_wikilink("nope", note_map) is False

    def test_display_alias(self, vault: Path) -> None:
        note = _write_note(vault, "Patterns/target.md", "# Test\n")
        note_map = vault_doctor.build_note_map([note])
        assert vault_doctor.resolve_wikilink("target|display text", note_map) is True

    def test_section_anchor(self, vault: Path) -> None:
        note = _write_note(vault, "Patterns/target.md", "# Test\n")
        note_map = vault_doctor.build_note_map([note])
        assert vault_doctor.resolve_wikilink("target#section", note_map) is True

    def test_empty_link(self, vault: Path) -> None:
        note_map: dict[str, list[Path]] = {}
        assert vault_doctor.resolve_wikilink("", note_map) is True


# ---------------------------------------------------------------------------
# build_note_map
# ---------------------------------------------------------------------------


class TestBuildNoteMap:
    def test_groups_by_lowercase_stem(self, vault: Path) -> None:
        n1 = _write_note(vault, "Patterns/Foo.md", "# Foo\n")
        n2 = _write_note(vault, "Research/foo.md", "# foo\n")
        note_map = vault_doctor.build_note_map([n1, n2])
        assert len(note_map["foo"]) == 2

    def test_empty_list(self, vault: Path) -> None:
        note_map = vault_doctor.build_note_map([])
        assert note_map == {}


# ---------------------------------------------------------------------------
# Tag deduplication logic
# ---------------------------------------------------------------------------


class TestFindTagDuplicates:
    def test_plural_singular(self) -> None:
        counts = {"hook": 5, "hooks": 3}
        pairs = vault_doctor._find_tag_duplicates(counts)
        assert len(pairs) == 1
        keep, away, reason = pairs[0]
        assert keep == "hook"
        assert away == "hooks"
        assert reason == "plural/singular"

    def test_plural_singular_dominant_plural_skipped(self) -> None:
        # io vs ios: the "-s" match is a semantic guess; a plural that
        # dominates by 10x is a distinct tag, not drift onto a rare form.
        counts = {"io": 1, "ios": 170}
        pairs = vault_doctor._find_tag_duplicates(counts)
        assert len(pairs) == 0

    def test_plural_singular_moderately_common_plural_still_merges(self) -> None:
        counts = {"pattern": 10, "patterns": 50}
        pairs = vault_doctor._find_tag_duplicates(counts)
        assert len(pairs) == 1
        keep, away, _reason = pairs[0]
        assert keep == "pattern"
        assert away == "patterns"

    def test_hyphen_underscore(self) -> None:
        counts = {"par-ai-core": 3, "par_ai_core": 2}
        pairs = vault_doctor._find_tag_duplicates(counts)
        assert len(pairs) == 1
        keep, away, reason = pairs[0]
        assert keep == "par-ai-core"
        assert away == "par_ai_core"
        assert reason == "hyphen/underscore"

    def test_case_duplicate(self) -> None:
        counts = {"Python": 1, "python": 5}
        pairs = vault_doctor._find_tag_duplicates(counts)
        assert len(pairs) == 1

    def test_no_duplicates(self) -> None:
        counts = {"python": 5, "rust": 3, "typescript": 2}
        pairs = vault_doctor._find_tag_duplicates(counts)
        assert len(pairs) == 0


class TestReplaceTagInNote:
    def test_inline_list_replacement(self, vault: Path) -> None:
        content = "---\ntags: [hooks, python]\n---\n\n# Test\n"
        note = _write_note(vault, "Patterns/test.md", content)
        result = vault_doctor._replace_tag_in_note(note, "hooks", "hook")
        assert result is True
        updated = note.read_text(encoding="utf-8")
        assert "hook" in updated
        assert "hooks" not in updated

    def test_quoted_inline_list(self, vault: Path) -> None:
        content = '---\ntags: ["hooks", "python"]\n---\n\n# Test\n'
        note = _write_note(vault, "Patterns/test2.md", content)
        result = vault_doctor._replace_tag_in_note(note, "hooks", "hook")
        assert result is True
        updated = note.read_text(encoding="utf-8")
        assert '"hook"' in updated

    def test_no_match_returns_false(self, vault: Path) -> None:
        content = "---\ntags: [python, rust]\n---\n\n# Test\n"
        note = _write_note(vault, "Patterns/test3.md", content)
        result = vault_doctor._replace_tag_in_note(note, "hooks", "hook")
        assert result is False


# ---------------------------------------------------------------------------
# Prefix cluster detection
# ---------------------------------------------------------------------------


class TestFindPrefixClusters:
    def test_finds_first_word_cluster(self, vault: Path) -> None:
        _write_note(vault, "Patterns/redis-caching.md", "# Redis Caching\n")
        _write_note(vault, "Patterns/redis-pubsub.md", "# Redis PubSub\n")
        _write_note(vault, "Patterns/redis-streams.md", "# Redis Streams\n")
        all_notes = list(vault_index.all_vault_notes(vault))
        clusters = vault_doctor.find_prefix_clusters(all_notes, vault)
        # Should find the redis cluster
        prefixes = [prefix for _, prefix, _, _ in clusters]
        assert "redis" in prefixes

    def test_ignores_small_groups(self, vault: Path) -> None:
        _write_note(vault, "Patterns/redis-caching.md", "# Redis Caching\n")
        _write_note(vault, "Patterns/redis-pubsub.md", "# Redis PubSub\n")
        # Only 2 notes -- below PREFIX_CLUSTER_MIN (3)
        all_notes = list(vault_index.all_vault_notes(vault))
        clusters = vault_doctor.find_prefix_clusters(all_notes, vault)
        assert len(clusters) == 0

    def test_finds_exact_stem_cluster(self, vault: Path) -> None:
        _write_note(vault, "Patterns/my-project.md", "# My Project\n")
        _write_note(vault, "Patterns/my-project-setup.md", "# Setup\n")
        _write_note(vault, "Patterns/my-project-deploy.md", "# Deploy\n")
        all_notes = list(vault_index.all_vault_notes(vault))
        clusters = vault_doctor.find_prefix_clusters(all_notes, vault)
        # Should find exact-stem cluster where base_note is not None
        exact = [(p, b) for _, p, _, b in clusters if b is not None]
        assert any(p == "my-project" for p, _ in exact)


class TestPrefixClusterTargetCollisions:
    """SEC-019: a variant whose stripped stem collides must not overwrite."""

    def test_variant_not_renamed_over_base(self, vault: Path) -> None:
        from parsidion.doctor.subfolder import fix_prefix_cluster

        _write_note(vault, "Patterns/foo.md", "# BASE\n")
        _write_note(vault, "Patterns/foo-foo.md", "# VARIANT\n")
        base = vault / "Patterns" / "foo.md"
        variant = vault / "Patterns" / "foo-foo.md"

        moves = fix_prefix_cluster(
            vault / "Patterns",
            "foo",
            [base, variant],
            [base, variant],
            base_note=base,
        )

        # The base note moved into the subfolder under its original name...
        assert (vault / "Patterns" / "foo" / "foo.md").read_text(
            encoding="utf-8"
        ) == "# BASE\n"
        # ...and the variant (which would strip to foo.md — the base's new
        # filename) was kept in place rather than renamed over it.
        assert variant.exists()
        assert variant.read_text(encoding="utf-8") == "# VARIANT\n"
        assert all(old != variant for old, _ in moves)

    def test_existing_target_on_disk_is_not_replaced(self, vault: Path) -> None:
        from parsidion.doctor.subfolder import fix_prefix_cluster

        # A pre-existing subfolder file at the variant's target filename.
        _write_note(vault, "Patterns/foo.md", "# BASE\n")
        _write_note(vault, "Patterns/foo-foo.md", "# VARIANT\n")
        _write_note(vault, "Patterns/foo/foo.md", "# ALREADY THERE\n")
        base = vault / "Patterns" / "foo.md"
        variant = vault / "Patterns" / "foo-foo.md"

        fix_prefix_cluster(
            vault / "Patterns",
            "foo",
            [base, variant],
            [base, variant],
            base_note=base,
        )

        # POSIX rename would have silently replaced the existing file; both
        # the base (target taken) and the variant must be left in place.
        assert (vault / "Patterns" / "foo" / "foo.md").read_text(
            encoding="utf-8"
        ) == "# ALREADY THERE\n"
        assert base.exists()
        assert variant.exists()


class TestMigrateSubfoldersPlainPathRewrite:
    """Migrate-subfolders must also rewrite plain filesystem-path body
    references to a renamed note's old location, not just ``[[wikilinks]]``.

    Regression: a 2026-08 migration moved
    ``Debugging/herdr-808-comment-draft.md`` into ``Debugging/herdr/`` but a
    citing note's body still pointed at the pre-rename absolute path.
    """

    def _make_herdr_cluster(self, vault: Path) -> list[Path]:
        return [
            _write_note(vault, f"Debugging/herdr-{s}.md", f"# Herdr {s}\n")
            for s in ("808-comment-draft", "pane-titles", "workspace-ops")
        ]

    def test_plain_path_references_rewritten_with_move(self, vault: Path) -> None:
        from parsidion.doctor.subfolder import fix_prefix_cluster

        cluster = self._make_herdr_cluster(vault)
        old_abs = str(vault / "Debugging" / "herdr-808-comment-draft.md")
        citing = _write_note(
            vault,
            "Patterns/ops-notes.md",
            "# Ops Notes\n\n"
            f"Draft lives at {old_abs} (absolute) and at "
            "Debugging/herdr-808-comment-draft.md (relative).\n"
            "See also [[herdr-808-comment-draft]].\n",
        )

        moves = fix_prefix_cluster(
            vault / "Debugging",
            "herdr",
            cluster,
            [*cluster, citing],
            base_note=None,
        )
        assert moves

        new_abs = str(vault / "Debugging" / "herdr" / "808-comment-draft.md")
        updated = citing.read_text(encoding="utf-8")
        # Absolute and vault-relative citations now point at the new location
        assert new_abs in updated
        assert "Debugging/herdr/808-comment-draft.md" in updated
        assert old_abs not in updated
        assert "Debugging/herdr-808-comment-draft.md" not in updated
        # The wikilink pass keeps working alongside the plain-path pass
        assert "[[808-comment-draft]]" in updated

    def test_plain_path_rewrite_guards(self, vault: Path) -> None:
        from parsidion.doctor.subfolder import fix_prefix_cluster

        cluster = self._make_herdr_cluster(vault)
        old_abs = str(vault / "Debugging" / "herdr-808-comment-draft.md")
        foreign = "/other/vault/Debugging/herdr-808-comment-draft.md"
        unrelated = "/opt/tools/reference.md"
        citing = _write_note(
            vault,
            "Patterns/ops-guards.md",
            "# Guards\n\n"
            f"Foreign vault copy: {foreign} stays as-is.\n"
            f"Unrelated file: {unrelated} stays as-is.\n"
            "Prose mention of herdr-808-comment-draft without .md stays.\n"
            "Fenced example:\n"
            "```bash\n"
            f"cat {old_abs}\n"
            "```\n",
        )

        fix_prefix_cluster(
            vault / "Debugging",
            "herdr",
            cluster,
            [*cluster, citing],
            base_note=None,
        )

        updated = citing.read_text(encoding="utf-8")
        # A different root ending in the same relative path is NOT our note
        assert foreign in updated
        # Paths outside the rename set are untouched
        assert unrelated in updated
        # Extension-less prose mentions are never rewritten
        assert "herdr-808-comment-draft without .md" in updated
        # References inside fenced code blocks are protected (matches the
        # wikilink rewrite behavior)
        assert f"cat {old_abs}" in updated


class TestCommonWordPrefix:
    """Cluster subfolders are named after the longest common word prefix, not
    the bare first word — otherwise compound slugs split mid-concept
    (``fog-of-war-renderer`` → ``fog/of-war-renderer``).
    """

    def test_common_word_prefix_full_subject(self) -> None:
        stems = [
            "fog-of-war-design-pattern-for-tower",
            "fog-of-war-renderer-implementation",
            "fog-of-war-visibility-core-implementation",
        ]
        assert vault_doctor._common_word_prefix(stems) == "fog-of-war"

    def test_common_word_prefix_single_word(self) -> None:
        stems = ["bridge-flow-state", "bridge-layer-precedence", "bridge-y-offset"]
        assert vault_doctor._common_word_prefix(stems) == "bridge"

    def test_common_word_prefix_empty(self) -> None:
        assert vault_doctor._common_word_prefix([]) == ""

    def test_find_prefix_clusters_uses_full_compound_prefix(self, vault: Path) -> None:
        for s in (
            "design-pattern-for-tower",
            "renderer-implementation",
            "visibility-core-implementation",
        ):
            _write_note(vault, f"Patterns/fog-of-war-{s}.md", f"# {s}\n")
        all_notes = list(vault_index.all_vault_notes(vault))
        clusters = vault_doctor.find_prefix_clusters(all_notes, vault)
        first_word = [p for _, p, _, _ in clusters if p == "fog"]
        compound = [p for _, p, _, _ in clusters if p == "fog-of-war"]
        assert not first_word
        assert compound

    def test_find_subfolder_candidates_uses_full_compound_prefix(
        self, vault: Path
    ) -> None:
        for s in (
            "design-pattern-for-tower",
            "renderer-implementation",
            "visibility-core-implementation",
        ):
            _write_note(vault, f"Patterns/fog-of-war-{s}.md", f"# {s}\n")
        candidates = vault_doctor.find_subfolder_candidates(vault)
        prefixes = [p for groups in candidates.values() for p, _ in groups]
        assert "fog" not in prefixes
        assert "fog-of-war" in prefixes


class TestGenericPrefixDenylist:
    """First-word clusters on generic modifier prefixes are never formed or
    migrated -- stripping them would split a compound slug
    (``client-side-x`` -> ``client/side-x``). See ``_GENERIC_PREFIX_DENYLIST``.
    """

    def test_is_generic_prefix_classifies_known_words(self) -> None:
        for w in (
            "client",
            "code",
            "env",
            "id",
            "admin",
            "asset",
            "flaky",
            "doc",
            "per",
            "security",
        ):
            assert vault_doctor._is_generic_prefix(w) is True
        for w in ("redis", "serde", "extractor", "token", "obsidian"):
            assert vault_doctor._is_generic_prefix(w) is False

    def test_find_prefix_clusters_skips_denyalist_prefix(self, vault: Path) -> None:
        for s in ("quality-baseline", "quality-review", "quality-remediation"):
            _write_note(vault, f"Patterns/code-{s}.md", f"# {s}\n")
        all_notes = list(vault_index.all_vault_notes(vault))
        clusters = vault_doctor.find_prefix_clusters(all_notes, vault)
        assert "code" not in [p for _, p, _, _ in clusters]

    def test_find_prefix_clusters_keeps_real_subject(self, vault: Path) -> None:
        for s in ("caching", "pubsub", "streams"):
            _write_note(vault, f"Patterns/redis-{s}.md", f"# {s}\n")
        all_notes = list(vault_index.all_vault_notes(vault))
        clusters = vault_doctor.find_prefix_clusters(all_notes, vault)
        assert "redis" in [p for _, p, _, _ in clusters]

    def test_find_subfolder_candidates_skips_denyalist_prefix(
        self, vault: Path
    ) -> None:
        for s in ("side-render", "side-state", "side-input"):
            _write_note(vault, f"Patterns/client-{s}.md", f"# {s}\n")
        candidates = vault_doctor.find_subfolder_candidates(vault)
        for _folder, groups in candidates.items():
            assert "client" not in [p for p, _ in groups]

    def test_migrate_does_not_move_denyalist_cluster(
        self, vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        notes = [
            _write_note(vault, f"Patterns/env-{s}.md", f"# {s}\n")
            for s in ("var-a", "var-b", "flag-c")
        ]
        # AI filter "keeps all" -- the denylist must still block env at detection.
        monkeypatch.setattr(
            vault_doctor,
            "_filter_clusters_with_claude",
            lambda clusters, **kw: clusters,
        )
        monkeypatch.setattr(vault_doctor.subprocess, "run", lambda *a, **kw: None)
        vault_doctor.run_migrate_subfolders(vault, dry_run=False)
        for note in notes:
            assert note.exists(), (
                "denylisted prefix must not migrate even if the AI filter keeps it"
            )
        assert not (vault / "Patterns" / "env").exists()


# ---------------------------------------------------------------------------
# Heading auto-fix
# ---------------------------------------------------------------------------


class TestAutoFixHeadings:
    def test_promotes_h2_to_h1(self, vault: Path) -> None:
        content = (
            "---\ndate: 2026-03-25\ntype: pattern\n---\n\n## My Heading\n\nBody text.\n"
        )
        note = _write_note(vault, "Patterns/promo.md", content)
        result = vault_doctor._auto_fix_headings(note)
        assert result is True
        updated = note.read_text(encoding="utf-8")
        assert "# My Heading" in updated
        assert "## My Heading" not in updated

    def test_no_change_if_h1_exists(self, vault: Path) -> None:
        content = (
            "---\ndate: 2026-03-25\ntype: pattern\n---\n\n# Existing H1\n\n## Sub\n"
        )
        note = _write_note(vault, "Patterns/has-h1.md", content)
        result = vault_doctor._auto_fix_headings(note)
        assert result is False


class TestAutoFixMetadataWrapper:
    """Deterministic flattener for the `metadata:` wrapper (NESTED_FM_KEY)."""

    def test_flattens_metadata_wrapper(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-08-11\n"
            "metadata:\n"
            "  type: pattern\n"
            "  project: par-rt-db\n"
            "  confidence: high\n"
            "  tags:\n"
            "  - rust\n"
            "  - serde\n"
            "---\n"
            "# Body\n"
        )
        note = _write_note(vault, "Patterns/wrapped.md", content)
        assert vault_doctor._auto_fix_metadata_wrapper(note) is True
        updated = note.read_text(encoding="utf-8")
        assert "metadata:" not in updated
        assert "\ntype: pattern\n" in updated
        assert "\nproject: par-rt-db\n" in updated
        # Multi-line list items are dedented to column 0 and preserved.
        assert "\ntags:\n- rust\n- serde\n" in updated

    def test_drops_child_duplicate_of_top_level_key(self, vault: Path) -> None:
        # A nested `related` scalar duplicates a top-level `related` list — the
        # nested copy is dropped; the authoritative top-level list survives.
        content = (
            "---\n"
            "date: 2026-08-11\n"
            "metadata:\n"
            "  type: pattern\n"
            '  related: "rust-client"\n'
            'related: ["[[real-note]]"]\n'
            "---\n"
            "# Body\n"
        )
        note = _write_note(vault, "Patterns/dup.md", content)
        assert vault_doctor._auto_fix_metadata_wrapper(note) is True
        updated = note.read_text(encoding="utf-8")
        assert updated.count("related:") == 1
        assert 'related: ["[[real-note]]"]' in updated
        assert "rust-client" not in updated
        assert "\ntype: pattern\n" in updated

    def test_noop_for_indented_key_not_under_metadata(self, vault: Path) -> None:
        # An indented key with no `metadata:` wrapper is left alone — the generic
        # NESTED_FM_KEY warning still fires for it.
        content = (
            "---\n"
            "date: 2026-08-11\n"
            "type: pattern\n"
            "  weird-indented: value\n"
            "---\n"
            "# Body\n"
        )
        note = _write_note(vault, "Patterns/odd.md", content)
        before = note.read_text(encoding="utf-8")
        assert vault_doctor._auto_fix_metadata_wrapper(note) is False
        assert note.read_text(encoding="utf-8") == before

    def test_noop_when_already_flat(self, vault: Path) -> None:
        content = (
            "---\ndate: 2026-08-11\ntype: pattern\ntags: [rust, serde]\n---\n# Body\n"
        )
        note = _write_note(vault, "Patterns/flat.md", content)
        assert vault_doctor._auto_fix_metadata_wrapper(note) is False

    def test_idempotent(self, vault: Path) -> None:
        content = "---\nmetadata:\n  type: pattern\n  date: 2026-08-11\n---\n# Body\n"
        note = _write_note(vault, "Patterns/idem.md", content)
        assert vault_doctor._auto_fix_metadata_wrapper(note) is True
        # Second run: no `metadata:` wrapper left → no-op.
        assert vault_doctor._auto_fix_metadata_wrapper(note) is False


class TestAutoFixScalarListField:
    """Deterministic scalar→list repair for tags/sources/related (SCALAR_LIST_FIELD)."""

    def test_fixes_scalar_tags(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-08-11\n"
            "type: pattern\n"
            "tags: rust serde cli\n"
            'related: ["[[other]]"]\n'
            "---\n"
            "# Body\n"
        )
        note = _write_note(vault, "Patterns/scalar.md", content)
        assert vault_doctor._auto_fix_scalar_list_field(note) is True
        assert "tags: [rust, serde, cli]" in note.read_text(encoding="utf-8")

    def test_fixes_scalar_sources(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-08-11\n"
            "type: pattern\n"
            "sources: path/a.rs path/b.rs\n"
            'related: ["[[other]]"]\n'
            "---\n"
            "# Body\n"
        )
        note = _write_note(vault, "Patterns/src.md", content)
        assert vault_doctor._auto_fix_scalar_list_field(note) is True
        assert "sources: [path/a.rs, path/b.rs]" in note.read_text(encoding="utf-8")

    def test_fixes_related_scalar_containing_wikilinks(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-08-11\n"
            "type: pattern\n"
            'related: "[[alpha]] and [[beta]]"\n'
            "---\n"
            "# Body\n"
        )
        note = _write_note(vault, "Patterns/rel.md", content)
        assert vault_doctor._auto_fix_scalar_list_field(note) is True
        assert 'related: ["[[alpha]]", "[[beta]]"]' in note.read_text(encoding="utf-8")

    def test_noop_for_bare_word_related(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-08-11\n"
            "type: pattern\n"
            "related: some-bare-word\n"
            "---\n"
            "# Body\n"
        )
        note = _write_note(vault, "Patterns/bare.md", content)
        before = note.read_text(encoding="utf-8")
        assert vault_doctor._auto_fix_scalar_list_field(note) is False
        assert note.read_text(encoding="utf-8") == before

    def test_noop_when_already_list(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-08-11\n"
            "type: pattern\n"
            "tags: [rust, serde]\n"
            'related: ["[[other]]"]\n'
            "---\n"
            "# Body\n"
        )
        note = _write_note(vault, "Patterns/ok.md", content)
        assert vault_doctor._auto_fix_scalar_list_field(note) is False


# ---------------------------------------------------------------------------
# Redundant prefix detection
# ---------------------------------------------------------------------------


class TestFindRedundantPrefixes:
    def test_finds_redundant(self, vault: Path) -> None:
        subfolder = vault / "Projects" / "myapp"
        subfolder.mkdir(parents=True)
        note = _write_note(vault, "Projects/myapp/myapp-overview.md", "# Overview\n")
        all_notes = [note]
        pairs = vault_doctor._find_redundant_prefixes(all_notes, vault)
        assert len(pairs) == 1
        old, new = pairs[0]
        assert old.name == "myapp-overview.md"
        assert new.name == "overview.md"

    def test_ignores_non_redundant(self, vault: Path) -> None:
        subfolder = vault / "Projects" / "myapp"
        subfolder.mkdir(parents=True)
        note = _write_note(vault, "Projects/myapp/overview.md", "# Overview\n")
        all_notes = [note]
        pairs = vault_doctor._find_redundant_prefixes(all_notes, vault)
        assert len(pairs) == 0


# ---------------------------------------------------------------------------
# Dedup related links
# ---------------------------------------------------------------------------


class TestDedupRelatedLinks:
    def test_removes_duplicates(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-03-25\n"
            "type: pattern\n"
            'related: ["[[note-a]]", "[[note-b]]", "[[note-a]]"]\n'
            "---\n\n# Test\n"
        )
        _write_note(vault, "Patterns/dup.md", content)
        fixed = vault_doctor.dedup_related_links(dry_run=False, vault_path=vault)
        assert fixed == 1
        updated = (vault / "Patterns" / "dup.md").read_text(encoding="utf-8")
        # Should have exactly 2 entries, not 3
        assert updated.count("[[note-a]]") == 1

    def test_no_change_when_clean(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-03-25\n"
            "type: pattern\n"
            'related: ["[[note-a]]", "[[note-b]]"]\n'
            "---\n\n# Test\n"
        )
        _write_note(vault, "Patterns/clean.md", content)
        fixed = vault_doctor.dedup_related_links(dry_run=False, vault_path=vault)
        assert fixed == 0


# ---------------------------------------------------------------------------
# _normalize_repaired_note — defence against malformed AI output
# ---------------------------------------------------------------------------


class TestNormalizeRepairedNote:
    """Guard against the small model emitting malformed frontmatter."""

    def test_normalizes_double_nested_related(self, vault: Path) -> None:
        target = _write_note(vault, "Patterns/real.md", "# Real\n")
        nm = vault_doctor.build_note_map([target])
        content = (
            "---\n"
            "date: 2026-06-12\n"
            "type: debugging\n"
            'related: [["[[real]]"], "[[fake]]"]\n'  # nested + fabricated
            "---\n\n# Title\n"
        )
        out = vault_doctor._normalize_repaired_note(content, nm, is_daily=False)
        assert out is not None
        assert 'related: ["[[real]]"]' in out
        assert "[[fake]]" not in out
        assert "# Title" in out

    def test_repairs_missing_closing_delimiter(self, vault: Path) -> None:
        target = _write_note(vault, "Patterns/real.md", "# Real\n")
        nm = vault_doctor.build_note_map([target])
        content = (
            "---\n"
            "date: 2026-06-09\n"
            "type: debugging\n"
            'related: ["[[real]]"]\n'
            "\n## Sessions\n"  # no closing ---
        )
        out = vault_doctor._normalize_repaired_note(content, nm, is_daily=False)
        assert out is not None
        assert out.split("\n").count("---") == 2
        assert "## Sessions" in out

    def test_strips_leaked_markers(self, vault: Path) -> None:
        target = _write_note(vault, "Patterns/real.md", "# Real\n")
        nm = vault_doctor.build_note_map([target])
        content = (
            "---yaml\n"  # leaked marker
            "---\n"
            "date: 2026-06-10\n"
            "type: debugging\n"
            'related: ["[[real]]"]\n'
            "---\n\n# Title\n"
        )
        out = vault_doctor._normalize_repaired_note(content, nm, is_daily=False)
        assert out is not None
        assert "---yaml" not in out
        assert out.startswith("---\n")
        assert 'related: ["[[real]]"]' in out

    def test_rejects_non_daily_with_no_resolving_link(self, vault: Path) -> None:
        nm = vault_doctor.build_note_map([])  # nothing resolves
        content = (
            "---\n"
            "date: 2026-06-12\n"
            "type: debugging\n"
            'related: ["[[fabricated]]"]\n'
            "---\n\n# Title\n"
        )
        out = vault_doctor._normalize_repaired_note(content, nm, is_daily=False)
        assert out is None

    def test_daily_allows_empty_related(self, vault: Path) -> None:
        nm = vault_doctor.build_note_map([])
        content = (
            "---\n"
            "date: 2026-06-15\n"
            "type: daily\n"
            'related: [["[[note-one]]"]]\n'  # placeholder leak
            "---\n\n## Sessions\n"
        )
        out = vault_doctor._normalize_repaired_note(content, nm, is_daily=True)
        assert out is not None
        assert "related: []" in out
        assert "[[note-one]]" not in out

    def test_rejects_duplicate_frontmatter_block(self, vault: Path) -> None:
        target = _write_note(vault, "Patterns/real.md", "# Real\n")
        nm = vault_doctor.build_note_map([target])
        content = (
            "---\n"
            "date: 2026-05-29\n"
            "type: daily\n"
            "related: []\n"
            "---END---\n"  # leaked
            "---BEGIN---\n"  # leaked
            "---\n"
            "date: 2026-05-29\n"
            "type: daily\n"
            "related: []\n"
            "\n## Sessions\n"
        )
        # After stripping END/BEGIN the body opens with 'date:' → ambiguous → reject
        out = vault_doctor._normalize_repaired_note(content, nm, is_daily=True)
        assert out is None

    def test_valid_note_passes_through(self, vault: Path) -> None:
        target = _write_note(vault, "Patterns/real.md", "# Real\n")
        nm = vault_doctor.build_note_map([target])
        content = (
            "---\n"
            "date: 2026-06-12\n"
            "type: debugging\n"
            "confidence: high\n"
            'related: ["[[real]]"]\n'
            "---\n\n# Title\n\nbody\n"
        )
        out = vault_doctor._normalize_repaired_note(content, nm, is_daily=False)
        assert out is not None
        assert 'related: ["[[real]]"]' in out
        assert "confidence: high" in out
        assert "body" in out


class TestRepairOneRejectsMalformedOutput:
    """_repair_one must not write malformed AI output to disk."""

    def test_malformed_output_is_not_written(
        self, vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Target note resolves; the AI returns a fabricated link that does not.
        target = _write_note(vault, "Patterns/real.md", "# Real\n")
        note = _write_note(
            vault,
            "Patterns/needs-related.md",
            "---\ndate: 2026-06-12\ntype: pattern\nconfidence: high\n---\n\n# Needs\n",
        )
        note_map = vault_doctor.build_note_map([note, target])
        issue = vault_doctor.Issue(
            path=note,
            severity="warning",
            code="ORPHAN_NOTE",
            message="No [[wikilinks]] in 'related' field (orphan note)",
        )

        def fake_run_ai_prompt(prompt: str, **kwargs: object) -> str:
            # Fabricated link that resolves to nothing
            return (
                "---\n"
                "date: 2026-06-12\n"
                "type: pattern\n"
                "confidence: high\n"
                'related: ["[[invented-target]]"]\n'
                "---\n\n# Needs\n"
            )

        monkeypatch.setattr(
            vault_doctor.ai_backend, "run_ai_prompt", fake_run_ai_prompt
        )

        state: dict = {"notes": {}}
        repaired = vault_doctor._repair_one(
            note,
            [issue],
            None,
            state,
            "2026-06-15",
            threading.Lock(),
            note_map=note_map,
            vault_path=vault,
        )

        # Repair rejected: nothing written, status failed
        assert repaired is False
        assert state["notes"]["Patterns/needs-related.md"]["status"] == "failed"
        # Original note body preserved (no fabricated link written)
        on_disk = note.read_text(encoding="utf-8")
        assert "[[invented-target]]" not in on_disk
