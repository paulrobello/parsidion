"""Regression tests for vault_doctor.py mutation-safety fixes.

Covers:
- Block-sequence underscore normalization must not corrupt later
  block-sequence fields (e.g. ``sources:`` URLs with underscores).
- ``run_migrate_subfolders`` must respect the generic-word cluster filter
  (``_filter_clusters_with_claude``) in both dry-run and execute modes, and
  must skip unvetted clusters when the AI backend is unavailable.
- ``run_strip_prefixes`` must continue past a failing rename and only patch
  wikilinks for stems that actually renamed.
"""

import json
import re
from pathlib import Path

import pytest

import parsidion.core.vault_index as vault_index
import parsidion.doctor._state as doctor_state
import vault_doctor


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


# ---------------------------------------------------------------------------
# Underscore normalization — block-sequence bounding
# ---------------------------------------------------------------------------


class TestNormalizeUnderscoresBlockBounding:
    def test_sources_block_urls_untouched_while_tags_fixed(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-03-25\n"
            "type: pattern\n"
            "tags:\n"
            "  - par_ai_core\n"
            "  - vault\n"
            "sources:\n"
            "  - https://example.com/some_page_with_underscores\n"
            "  - https://example.com/other_doc\n"
            'related: ["[[note-a]]"]\n'
            "---\n\n# Test\n"
        )
        note = _write_note(vault, "Patterns/block-tags.md", content)

        modified = vault_doctor._normalize_underscores_in_frontmatter(
            [note], dry_run=False, vault_path=vault
        )

        assert modified == 1
        updated = note.read_text(encoding="utf-8")
        assert "  - par-ai-core\n" in updated
        # Later block-sequence fields must be left byte-identical
        assert "  - https://example.com/some_page_with_underscores\n" in updated
        assert "  - https://example.com/other_doc\n" in updated
        assert "par_ai_core" not in updated

    def test_tags_block_ending_at_blank_line(self, vault: Path) -> None:
        content = (
            "---\n"
            "date: 2026-03-25\n"
            "type: pattern\n"
            "tags:\n"
            "  - my_tag\n"
            "\n"
            "sources:\n"
            "  - https://example.com/under_score\n"
            "---\n\n# Test\n"
        )
        note = _write_note(vault, "Patterns/blank-sep.md", content)

        modified = vault_doctor._normalize_underscores_in_frontmatter(
            [note], dry_run=False, vault_path=vault
        )

        assert modified == 1
        updated = note.read_text(encoding="utf-8")
        assert "  - my-tag\n" in updated
        assert "  - https://example.com/under_score\n" in updated


# ---------------------------------------------------------------------------
# Migrate-subfolders — generic-word cluster filtering
# ---------------------------------------------------------------------------


def _make_generic_cluster(vault: Path) -> list[Path]:
    """Create three Debugging notes sharing the generic prefix 'fixing'."""
    return [
        _write_note(vault, f"Debugging/fixing-{s}.md", f"# Fixing {s}\n")
        for s in ("alpha", "beta", "gamma")
    ]


class TestMigrateSubfoldersFilter:
    def test_execute_respects_filter_rejection(
        self, vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        notes = _make_generic_cluster(vault)

        monkeypatch.setattr(
            vault_doctor, "_filter_clusters_with_claude", lambda clusters, **kw: []
        )

        vault_doctor.run_migrate_subfolders(vault, dry_run=False)

        for note in notes:
            assert note.exists(), f"{note.name} must not move when filter rejects"
        assert not (vault / "Debugging" / "fixing").exists()

    def test_dry_run_applies_same_filter(
        self,
        vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _make_generic_cluster(vault)
        calls: list[list[tuple[Path, str, list[Path], Path | None]]] = []

        def fake_filter(
            clusters: list[tuple[Path, str, list[Path], Path | None]],
            **kw: object,
        ) -> list[tuple[Path, str, list[Path], Path | None]]:
            calls.append(clusters)
            return []

        monkeypatch.setattr(vault_doctor, "_filter_clusters_with_claude", fake_filter)

        vault_doctor.run_migrate_subfolders(vault, dry_run=True)

        assert len(calls) == 1, "dry-run must apply the filter so previews match"
        assert "No subfolder migration candidates found." in capsys.readouterr().out

    def test_execute_moves_when_filter_keeps(
        self, vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        notes = _make_generic_cluster(vault)

        monkeypatch.setattr(
            vault_doctor,
            "_filter_clusters_with_claude",
            lambda clusters, **kw: clusters,
        )
        # Avoid spawning the real update_index.py subprocess
        monkeypatch.setattr(vault_doctor.subprocess, "run", lambda *a, **kw: None)

        vault_doctor.run_migrate_subfolders(vault, dry_run=False)

        for note in notes:
            assert not note.exists()
        subfolder = vault / "Debugging" / "fixing"
        assert sorted(p.name for p in subfolder.glob("*.md")) == [
            "alpha.md",
            "beta.md",
            "gamma.md",
        ]

    def test_ai_unavailable_skips_clusters(
        self,
        vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        notes = _make_generic_cluster(vault)

        # AI vetting fails → run_ai_prompt_with_cause returns no output
        monkeypatch.setattr(
            vault_doctor.ai_backend,
            "run_ai_prompt_with_cause",
            lambda *a, **kw: (None, "empty"),
        )

        vault_doctor.run_migrate_subfolders(vault, dry_run=False)

        for note in notes:
            assert note.exists(), "unvetted clusters must not move without AI vetting"
        assert not (vault / "Debugging" / "fixing").exists()
        assert "no output from AI backend" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Migrate-subfolders — batched AI vetting of first-word clusters
# ---------------------------------------------------------------------------


def _fake_first_word_clusters(
    n: int,
) -> list[tuple[Path, str, list[Path], Path | None]]:
    """Build *n* distinct first-word clusters (base_note is None)."""
    folder = Path("/tmp/vault/Debugging")
    return [
        (
            folder,
            f"fw-{i:03d}",
            [folder / f"fw-{i:03d}-{s}.md" for s in ("aa", "bb", "cc")],
            None,
        )
        for i in range(n)
    ]


class TestFilterClustersBatching:
    """``_filter_clusters_with_claude`` vets first-word clusters in bounded batches.

    A single whole-vault prompt (207 clusters, ~45k chars) took ~128s through
    claude-cli — past the default 120s per-call AI timeout — so every default
    invocation timed out and dropped all clusters. Batching keeps each call
    inside the same per-call timeout budget.
    """

    def test_207_clusters_vetted_in_5_batches(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts: list[str] = []
        kwargs_seen: list[dict[str, object]] = []

        def fake_backend(prompt: str, **kw: object) -> tuple[str, None]:
            prompts.append(prompt)
            kwargs_seen.append(kw)
            # Keep every prefix in this call's batch
            return json.dumps(re.findall(r"prefix='([^']+)'", prompt)), None

        monkeypatch.setattr(
            vault_doctor.ai_backend, "run_ai_prompt_with_cause", fake_backend
        )

        kept = vault_doctor._filter_clusters_with_claude(
            _fake_first_word_clusters(207),
            model="test-model",
            timeout=5,
            on_failure="skip",
        )

        assert len(prompts) == 5, "ceil(207/50) calls"
        assert [len(re.findall(r"prefix='([^']+)'", p)) for p in prompts] == [
            50,
            50,
            50,
            50,
            7,
        ]
        assert [p for _, p, _, _ in kept] == [f"fw-{i:03d}" for i in range(207)]
        assert all(kw.get("timeout") == 5 for kw in kwargs_seen)
        assert all(kw.get("model") == "test-model" for kw in kwargs_seen)

    def test_failed_batch_skips_only_its_clusters(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        calls: list[str] = []

        def fake_backend(prompt: str, **kw: object) -> tuple[str | None, str | None]:
            calls.append(prompt)
            if len(calls) == 2:
                return None, "disabled"  # backend unavailable for batch 2 only
            return json.dumps(re.findall(r"prefix='([^']+)'", prompt)), None

        monkeypatch.setattr(
            vault_doctor.ai_backend, "run_ai_prompt_with_cause", fake_backend
        )

        kept = vault_doctor._filter_clusters_with_claude(
            _fake_first_word_clusters(207), model=None, timeout=5, on_failure="skip"
        )

        # Batches 1, 3, 4, 5 verdicts survive; only batch 2's 50 clusters drop.
        expected = [f"fw-{i:03d}" for i in range(207) if not 50 <= i < 100]
        assert [p for _, p, _, _ in kept] == expected
        assert len(kept) == 157
        err = capsys.readouterr().err
        assert "skipping 50 unvetted first-word cluster(s) in batch 2/5" in err
        # 01c3a49 cause reporting: the real cause is named, not a generic banner.
        assert "AI backend disabled" in err

    def test_failed_batch_kept_when_on_failure_keep(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        calls: list[str] = []

        def fake_backend(prompt: str, **kw: object) -> tuple[str, None]:
            calls.append(prompt)
            if len(calls) == 2:
                return "backend said something unparseable", None
            return json.dumps(re.findall(r"prefix='([^']+)'", prompt)), None

        monkeypatch.setattr(
            vault_doctor.ai_backend, "run_ai_prompt_with_cause", fake_backend
        )

        kept = vault_doctor._filter_clusters_with_claude(
            _fake_first_word_clusters(207), model=None, timeout=5, on_failure="keep"
        )

        assert [p for _, p, _, _ in kept] == [f"fw-{i:03d}" for i in range(207)]
        assert "AI backend unavailable" not in capsys.readouterr().err

    def test_exact_stem_clusters_bypass_backend(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts: list[str] = []

        def fake_backend(prompt: str, **kw: object) -> tuple[str, None]:
            prompts.append(prompt)
            return "[]", None  # reject everything sent

        monkeypatch.setattr(
            vault_doctor.ai_backend, "run_ai_prompt_with_cause", fake_backend
        )

        folder = Path("/tmp/vault/Tools")
        exact_stem = [
            (
                folder,
                base,
                [folder / f"{base}.md"]
                + [folder / f"{base}-{s}.md" for s in ("x", "y")],
                folder / f"{base}.md",
            )
            for base in ("cctmux", "redis", "obsidian")
        ]

        result = vault_doctor._filter_clusters_with_claude(
            exact_stem + _fake_first_word_clusters(10),
            model=None,
            timeout=5,
            on_failure="skip",
        )

        # Only the 10 first-word clusters reach the backend (1 batch), and no
        # exact-stem prefix ever appears in a prompt.
        assert len(prompts) == 1
        sent = prompts[0]
        for base in ("cctmux", "redis", "obsidian"):
            assert f"prefix='{base}'" not in sent
        # All exact-stem clusters survive even though the backend rejected all.
        assert all(cluster in result for cluster in exact_stem)


# ---------------------------------------------------------------------------
# Strip-prefixes — resilience to failing renames
# ---------------------------------------------------------------------------


class TestStripPrefixesRenameFailure:
    def test_continues_past_failing_rename(
        self,
        vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _write_note(vault, "Projects/myapp/myapp-overview.md", "# Overview\n")
        _write_note(vault, "Projects/myapp/myapp-details.md", "# Details\n")
        linker = _write_note(
            vault,
            "Patterns/linker.md",
            "# Linker\n\nSee [[myapp-overview]] and [[myapp-details]].\n",
        )

        real_rename = Path.rename

        def flaky_rename(self: Path, target: object) -> Path:
            if self.name == "myapp-details.md":
                raise OSError("disk full")
            return real_rename(self, target)  # type: ignore[arg-type]

        monkeypatch.setattr(Path, "rename", flaky_rename)

        vault_doctor.run_strip_prefixes(
            dry_run=False, vault_path=vault, auto_reindex=False
        )

        myapp = vault / "Projects" / "myapp"
        assert (myapp / "overview.md").exists()
        assert (myapp / "myapp-details.md").exists()  # failed rename left in place
        assert not (myapp / "details.md").exists()

        body = linker.read_text(encoding="utf-8")
        assert "[[overview]]" in body
        # Wikilinks for the failed rename must NOT be patched
        assert "[[myapp-details]]" in body
        assert "[[details]]" not in body.replace("[[myapp-details]]", "")

        assert "rename failed" in capsys.readouterr().err

    def test_all_renames_failing_reports_and_returns(
        self,
        vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _write_note(vault, "Projects/myapp/myapp-overview.md", "# Overview\n")
        _write_note(vault, "Projects/myapp/myapp-details.md", "# Details\n")

        def always_fail(self: Path, target: object) -> Path:
            raise OSError("read-only filesystem")

        monkeypatch.setattr(Path, "rename", always_fail)

        vault_doctor.run_strip_prefixes(
            dry_run=False, vault_path=vault, auto_reindex=False
        )

        captured = capsys.readouterr()
        assert "No files were renamed." in captured.out
        assert captured.err.count("rename failed") == 2


# ---------------------------------------------------------------------------
# SEC-109/110/112/114 — vault_doctor.run_fix_permissions migration
# ---------------------------------------------------------------------------


class TestRunFixPermissions:
    """Permission-repair migration in vault_doctor --fix-all (and standalone
    via --fix-permissions). Closes SEC-109/110/112/114 for pre-existing
    files that were created at the umask default before those fixes landed.
    """

    def test_chmods_secret_files_to_0600(self, vault: Path) -> None:
        import os
        import stat

        # Pre-fix state: pending_summaries.jsonl and config.yaml exist at
        # 0644 (the umask default).
        pending = vault / "pending_summaries.jsonl"
        pending.write_text("{}\n", encoding="utf-8")
        os.chmod(pending, 0o644)
        config = vault / "config.yaml"
        config.write_text("vault:\n  username: x\n", encoding="utf-8")
        os.chmod(config, 0o644)

        repaired = vault_doctor.run_fix_permissions(vault)
        assert repaired >= 1

        assert stat.S_IMODE(os.stat(pending).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(config).st_mode) == 0o600

    def test_chmods_dead_letter_and_bak_variants(self, vault: Path) -> None:
        import os
        import stat

        dead = vault / "dead_letters.jsonl"
        dead.write_text("[]\n", encoding="utf-8")
        os.chmod(dead, 0o644)
        bak = vault / "dead_letters.jsonl.bak1"
        bak.write_text("[]\n", encoding="utf-8")
        os.chmod(bak, 0o644)

        vault_doctor.run_fix_permissions(vault)

        assert stat.S_IMODE(os.stat(dead).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(bak).st_mode) == 0o600

    def test_chmods_vault_root_to_0700(self, vault: Path) -> None:
        import os
        import stat

        os.chmod(vault, 0o755)
        vault_doctor.run_fix_permissions(vault)
        assert stat.S_IMODE(os.stat(vault).st_mode) == 0o700

    def test_dry_run_does_not_chmod(self, vault: Path) -> None:
        import os
        import stat

        pending = vault / "pending_summaries.jsonl"
        pending.write_text("{}\n", encoding="utf-8")
        os.chmod(pending, 0o644)

        repaired = vault_doctor.run_fix_permissions(vault, dry_run=True)
        assert repaired == 0
        # Mode unchanged
        assert stat.S_IMODE(os.stat(pending).st_mode) == 0o644

    def test_missing_files_are_skipped_silently(self, vault: Path) -> None:
        # No pending_summaries.jsonl, no config.yaml — should not raise.
        result = vault_doctor.run_fix_permissions(vault)
        # Only the vault root exists for sure; result is at least 0.
        assert isinstance(result, int)
        assert result >= 0

    def test_chmod_failure_does_not_raise(
        self, vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failing chmod must not abort the whole run."""

        def boom(self: Path, mode: int) -> None:  # noqa: ARG001
            raise OSError("permission denied")

        pending = vault / "pending_summaries.jsonl"
        pending.write_text("{}\n", encoding="utf-8")
        monkeypatch.setattr(Path, "chmod", boom)
        # Nonfatal: every chmod raises, but the run still completes and
        # returns a sane count instead of aborting partway.
        result = vault_doctor.run_fix_permissions(vault)
        assert isinstance(result, int)
        assert result >= 0


# ---------------------------------------------------------------------------
# SEC-128 — `--` before note-derived positionals in vault-search subprocess
# ---------------------------------------------------------------------------


class TestVaultSearchSeparator:
    """SEC-128: insert `--` before note-derived positionals so a wikilink or
    H1 like ``[[--help]]`` cannot parse as a vault-search flag."""

    def test_find_link_recovery_passes_separator(self, vault: Path) -> None:
        """Verify the argv passed to subprocess.run carries a `--` separator
        before the user-derived positional."""
        captured_argv: list[list[str]] = []

        def fake_run(argv: list[str], **_kwargs: object) -> object:
            captured_argv.append(argv)

            # Simulate vault-search returning no results
            class _FakeCompleted:
                returncode = 0
                stdout = "[]"

            return _FakeCompleted()

        original_run = vault_doctor.subprocess.run
        vault_doctor.subprocess.run = fake_run  # type: ignore[assignment]

        try:
            vault_doctor._find_link_replacement(
                "[[--help]]",
                {},
                exclude_path=None,
                min_score=0.5,
            )
        finally:
            vault_doctor.subprocess.run = original_run  # type: ignore[assignment]

        assert captured_argv, "subprocess.run was not invoked"
        argv = captured_argv[0]
        # The `--` must be present and the user-derived positional must be
        # AFTER it (so it cannot be parsed as a flag).
        assert "--" in argv
        separator_idx = argv.index("--")
        assert argv[separator_idx + 1 :] == ["[[--help]]"]


class TestStripPrefixesPlainPathRewrite:
    """run_strip_prefixes must rewrite plain-path body references, not just
    wikilinks — the same gap migrate-subfolders had (kanban 01a0373655)."""

    def test_plain_path_references_rewritten_with_strip(self, vault: Path) -> None:
        target = _write_note(vault, "Projects/myapp/myapp-overview.md", "# Overview\n")
        old_abs = str(target)
        foreign = "/other/vault/Projects/myapp/myapp-overview.md"
        citing = _write_note(
            vault,
            "Patterns/ops-notes.md",
            "# Ops\n\n"
            f"Draft at {old_abs} (absolute) and at "
            "Projects/myapp/myapp-overview.md (relative).\n"
            f"Foreign copy: {foreign} stays as-is.\n"
            "See also [[myapp-overview]].\n",
        )

        vault_doctor.run_strip_prefixes(
            dry_run=False, vault_path=vault, auto_reindex=False
        )

        new_abs = str(vault / "Projects" / "myapp" / "overview.md")
        updated = citing.read_text(encoding="utf-8")
        # Absolute and vault-relative citations now point at the new location
        assert new_abs in updated
        assert "at Projects/myapp/overview.md (relative)" in updated
        assert old_abs not in updated
        assert "myapp-overview.md (relative)" not in updated
        # A different root ending in the same relative path is NOT our note
        assert foreign in updated
        # The wikilink pass keeps working alongside the plain-path pass
        assert "[[overview]]" in updated
