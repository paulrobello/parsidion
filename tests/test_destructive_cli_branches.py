"""QA-306: tests for destructive CLI branches that had little or no coverage.

- ``vault_supersede`` main(): --execute, --revert, a missing replacement, an
  already-superseded note, and the refusal branches.
- ``summarizer.dedup._find_dedup_candidates``: the semantic-merge path with a
  stubbed search backend, plus the lexical fallback.
- ``doctor.daily.run_migrate_daily_notes``: the target-exists collision branch.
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

import parsidion.doctor.daily as daily  # noqa: E402
import parsidion.summarizer.dedup as dedup  # noqa: E402
import parsidion.vault_supersede as vault_supersede  # noqa: E402


def _note(vault: Path, stem: str, *, extra: str = "", body: str = "Body.") -> Path:
    path = vault / "Patterns" / f"{stem}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\ndate: 2026-09-07\ntype: pattern\ntags: [vault]\n"
        f'related: ["[[other]]"]\n{extra}---\n\n{body}\n',
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# vault_supersede
# ---------------------------------------------------------------------------


@pytest.fixture()
def supersede_env(tmp_vault: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Neutralise the side effects (git commit, index rebuild subprocess)."""
    monkeypatch.setattr(
        vault_supersede.vault_fs, "git_commit_vault", lambda *a, **k: True
    )
    monkeypatch.setattr(vault_supersede, "_rebuild_index", lambda *a, **k: None)
    return tmp_vault


def _run_supersede(monkeypatch: pytest.MonkeyPatch, *argv: str) -> None:
    monkeypatch.setattr(sys, "argv", ["vault-supersede", *argv])
    vault_supersede.main()


class TestVaultSupersedeMain:
    def test_execute_retires_note_and_commits(
        self,
        supersede_env: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        old = _note(supersede_env, "old-note")
        _note(supersede_env, "new-note")
        committed: list[str] = []
        monkeypatch.setattr(
            vault_supersede.vault_fs,
            "git_commit_vault",
            lambda message, **k: committed.append(message) or True,
        )
        _run_supersede(
            monkeypatch, "old-note", "new-note", "--reason", "replaced", "--execute"
        )
        text = old.read_text(encoding="utf-8")
        assert "status: superseded" in text
        assert '"[[new-note]]"' in text or "[[new-note]]" in text
        assert "> Superseded by [[new-note]]" in text
        assert committed == ["docs(vault): supersede old-note by new-note"]
        assert "done." in capsys.readouterr().out

    def test_dry_run_leaves_the_note_untouched(
        self, supersede_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        old = _note(supersede_env, "old-note")
        _note(supersede_env, "new-note")
        before = old.read_bytes()
        _run_supersede(monkeypatch, "old-note", "new-note")
        assert old.read_bytes() == before

    def test_revert_removes_fields_and_body_line(
        self, supersede_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        old = _note(supersede_env, "old-note")
        _note(supersede_env, "new-note")
        _run_supersede(monkeypatch, "old-note", "new-note", "--execute")
        assert "status: superseded" in old.read_text(encoding="utf-8")
        _run_supersede(monkeypatch, "old-note", "--revert", "--execute")
        restored = old.read_text(encoding="utf-8")
        assert "status:" not in restored
        assert "superseded_by" not in restored
        assert "Superseded by" not in restored

    def test_revert_rejects_a_replacement_argument(
        self,
        supersede_env: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _note(supersede_env, "old-note")
        _note(supersede_env, "new-note")
        with pytest.raises(SystemExit) as exc:
            _run_supersede(monkeypatch, "old-note", "new-note", "--revert", "--execute")
        assert exc.value.code == 2
        assert "--revert does not take a replacement" in capsys.readouterr().err

    def test_missing_replacement_argument_is_refused(
        self,
        supersede_env: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _note(supersede_env, "old-note")
        with pytest.raises(SystemExit) as exc:
            _run_supersede(monkeypatch, "old-note", "--execute")
        assert exc.value.code == 2
        assert "REPLACEMENT note is required" in capsys.readouterr().err

    def test_unresolvable_replacement_is_refused_and_nothing_is_written(
        self,
        supersede_env: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        old = _note(supersede_env, "old-note")
        before = old.read_bytes()
        with pytest.raises(SystemExit) as exc:
            _run_supersede(monkeypatch, "old-note", "ghost-note", "--execute")
        assert exc.value.code == 2
        assert "cannot resolve 'ghost-note'" in capsys.readouterr().err
        assert old.read_bytes() == before

    def test_already_superseded_note_is_retargeted_without_stacking_lines(
        self, supersede_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        old = _note(
            supersede_env,
            "old-note",
            extra='status: superseded\nsuperseded_by: ["[[first]]"]\n',
            body="Body.\n\n> Superseded by [[first]] on 2026-01-01: stale",
        )
        _note(supersede_env, "first")
        _note(supersede_env, "second")
        _run_supersede(
            monkeypatch, "old-note", "second", "--reason", "again", "--execute"
        )
        text = old.read_text(encoding="utf-8")
        assert text.count("> Superseded by [[") == 1
        assert "> Superseded by [[second]]" in text
        assert "[[first]]" not in text

    def test_rejected_vault_override_exits_2(
        self,
        tmp_vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        with pytest.raises(SystemExit) as exc:
            _run_supersede(monkeypatch, "--vault", str(tmp_vault / "nowhere"), "a", "b")
        assert exc.value.code == 2
        assert "error:" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# summarizer.dedup — merge/candidate path with a stub backend
# ---------------------------------------------------------------------------


class _StubSearchModule:
    """Stands in for ``parsidion.vault_search`` (the semantic backend)."""

    def __init__(self, items: list[dict[str, object]] | Exception) -> None:
        self._items = items
        self.calls: list[dict[str, object]] = []

    def search(self, **kwargs: object) -> list[dict[str, object]]:
        self.calls.append(kwargs)
        if isinstance(self._items, Exception):
            raise self._items
        return self._items


def _install_search_stub(
    monkeypatch: pytest.MonkeyPatch, stub: _StubSearchModule
) -> None:
    """``import parsidion.vault_search as x`` resolves the package attribute
    when the real module is already imported, so patch both lookups."""
    import parsidion

    monkeypatch.setitem(sys.modules, "parsidion.vault_search", stub)  # type: ignore[arg-type]
    monkeypatch.setattr(parsidion, "vault_search", stub, raising=False)


@pytest.fixture()
def embeddings_vault(tmp_vault: Path) -> Path:
    (tmp_vault / "embeddings.db").write_bytes(b"")  # existence is what is checked
    return tmp_vault


class TestFindDedupCandidates:
    def test_semantic_hits_above_threshold_are_returned_best_first(
        self, embeddings_vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        near = _note(embeddings_vault, "near-dup", body="Near duplicate summary text.")
        far = _note(embeddings_vault, "far-dup", body="Another note.")
        stub = _StubSearchModule(
            [
                {"stem": "far-dup", "score": 0.83, "path": str(far)},
                {"stem": "near-dup", "score": 0.95, "path": str(near)},
                {"stem": "too-low", "score": 0.2, "path": ""},
                {"stem": "", "score": 0.99, "path": ""},
                {"stem": "bad-score", "score": "x", "path": ""},
            ]
        )
        _install_search_stub(monkeypatch, stub)
        result = dedup._find_dedup_candidates(
            "near duplicate topic", embeddings_vault, threshold=0.8, top_k=5
        )
        assert [stem for stem, _, _ in result] == ["near-dup", "far-dup"]
        assert result[0][1] == pytest.approx(0.95)
        assert stub.calls and stub.calls[0]["vault"] == embeddings_vault

    def test_backend_failure_falls_back_to_in_flight_lexical_candidates(
        self, embeddings_vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_search_stub(monkeypatch, _StubSearchModule(RuntimeError("boom")))
        result = dedup._find_dedup_candidates(
            "sqlite wal checkpoint tuning notes",
            embeddings_vault,
            in_flight=[
                (
                    "sibling-note",
                    "SQLite WAL checkpoint tuning",
                    "notes about sqlite wal checkpoint tuning",
                )
            ],
        )
        assert [stem for stem, _, _ in result] == ["sibling-note"]
        assert result[0][1] >= 0.55

    def test_no_embeddings_db_and_short_query_yields_nothing(
        self, tmp_vault: Path
    ) -> None:
        assert dedup._find_dedup_candidates("tiny", tmp_vault) == []


class TestDedupLookups:
    """Project/tag/stem lookups feeding the dedup + merge prompt."""

    @staticmethod
    def _index_db(
        vault: Path, rows: list[tuple[str, str, str, str, str, float]]
    ) -> None:
        import sqlite3

        from parsidion.core.vault_index import ensure_note_index_schema

        conn = sqlite3.connect(str(vault / "embeddings.db"))
        ensure_note_index_schema(conn)
        conn.executemany(
            "INSERT INTO note_index (stem, path, project, title, summary, mtime)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        conn.close()

    def test_read_project_names_prefers_the_index(self, tmp_vault: Path) -> None:
        self._index_db(
            tmp_vault,
            [
                ("a", "", "proj-a", "A", "", 1.0),
                ("b", "", "proj-b", "B", "", 2.0),
                ("c", "", "", "C", "", 3.0),
            ],
        )
        assert dedup.read_project_names(vault=tmp_vault) == {"proj-a", "proj-b"}

    def test_read_project_names_walks_when_no_index(self, tmp_vault: Path) -> None:
        _note(tmp_vault, "walk-note", extra="project: walked-proj\n")
        assert "walked-proj" in dedup.read_project_names(vault=tmp_vault)

    def test_read_existing_tags_parses_tags_then_claude_md(
        self, tmp_vault: Path
    ) -> None:
        assert dedup.read_existing_tags(tmp_vault) == []
        (tmp_vault / "CLAUDE.md").write_text(
            "# x\n## Existing Tags\nalpha, beta ,gamma\n", encoding="utf-8"
        )
        assert dedup.read_existing_tags(tmp_vault) == ["alpha", "beta", "gamma"]
        (tmp_vault / "TAGS.md").write_text(
            "## Existing Tags\ndelta\n", encoding="utf-8"
        )
        assert dedup.read_existing_tags(tmp_vault) == ["delta"]

    def test_resolve_note_stem_uses_index_then_walk(self, tmp_vault: Path) -> None:
        walked = _note(tmp_vault, "walked-note")
        # No embeddings.db yet: the vault walk resolves the stem.
        assert dedup._resolve_note_stem("walked-note", tmp_vault) == walked
        assert dedup._resolve_note_stem("ghost", tmp_vault) is None
        # With an index row the DB path answers directly.
        indexed = _note(tmp_vault, "indexed-note")
        self._index_db(tmp_vault, [("indexed-note", str(indexed), "", "", "", 1.0)])
        assert dedup._resolve_note_stem("indexed-note", tmp_vault) == indexed

    def test_lexical_candidates_scope_to_project_and_score_by_overlap(
        self, tmp_vault: Path
    ) -> None:
        self._index_db(
            tmp_vault,
            [
                (
                    "wal-tuning",
                    "",
                    "proj-a",
                    "SQLite WAL checkpoint tuning",
                    "sqlite wal checkpoint tuning guide",
                    2.0,
                ),
                (
                    "other-proj",
                    "",
                    "proj-b",
                    "SQLite WAL checkpoint tuning",
                    "sqlite wal checkpoint tuning guide",
                    1.0,
                ),
            ],
        )
        scoped = dedup._find_lexical_dedup_candidates(
            "sqlite wal checkpoint tuning", tmp_vault, project="proj-a"
        )
        assert [stem for stem, _, _ in scoped] == ["wal-tuning"]
        unscoped = dedup._find_lexical_dedup_candidates(
            "sqlite wal checkpoint tuning", tmp_vault
        )
        assert {stem for stem, _, _ in unscoped} == {"wal-tuning", "other-proj"}


# ---------------------------------------------------------------------------
# doctor.daily — collision branches
# ---------------------------------------------------------------------------


@pytest.fixture()
def daily_vault(tmp_vault: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(daily.vault_fs, "git_commit_vault", lambda *a, **k: True)
    monkeypatch.setattr(daily.subprocess, "run", lambda *a, **k: None)
    month = tmp_vault / "Daily" / "2026-09"
    month.mkdir(parents=True)
    return tmp_vault


class TestMigrateDailyNotesCollisions:
    def test_dry_run_flags_existing_target_and_renames_nothing(
        self, daily_vault: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        month = daily_vault / "Daily" / "2026-09"
        (month / "07.md").write_text("legacy\n", encoding="utf-8")
        (month / "07-alice.md").write_text("existing\n", encoding="utf-8")
        daily.run_migrate_daily_notes(daily_vault, dry_run=True, username="alice")
        out = capsys.readouterr().out
        assert "[SKIP — target already exists]" in out
        assert "[dry-run]" in out
        assert (month / "07.md").exists()

    def test_execute_skips_collision_and_still_renames_the_rest(
        self, daily_vault: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        month = daily_vault / "Daily" / "2026-09"
        (month / "07.md").write_text("legacy 07\n", encoding="utf-8")
        (month / "07-alice.md").write_text("existing 07\n", encoding="utf-8")
        (month / "08.md").write_text("legacy 08\n", encoding="utf-8")
        daily.run_migrate_daily_notes(daily_vault, dry_run=False, username="alice")
        out = capsys.readouterr().out
        assert "Skipped (target exists)" in out
        assert "1 file(s) skipped because target already existed." in out
        # Collision: both files untouched, no data lost.
        assert (month / "07.md").read_text(encoding="utf-8") == "legacy 07\n"
        assert (month / "07-alice.md").read_text(encoding="utf-8") == "existing 07\n"
        # Non-colliding note migrated.
        assert not (month / "08.md").exists()
        assert (month / "08-alice.md").read_text(encoding="utf-8") == "legacy 08\n"

    def test_all_colliding_reports_no_files_renamed(
        self, daily_vault: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        month = daily_vault / "Daily" / "2026-09"
        (month / "07.md").write_text("legacy\n", encoding="utf-8")
        (month / "07-bob.md").write_text("existing\n", encoding="utf-8")
        daily.run_migrate_daily_notes(daily_vault, dry_run=False, username="bob")
        assert "No files renamed." in capsys.readouterr().out
        assert (month / "07.md").exists()

    def test_rollup_wikilinks_follow_the_rename(self, daily_vault: Path) -> None:
        month = daily_vault / "Daily" / "2026-09"
        (month / "09.md").write_text("legacy\n", encoding="utf-8")
        (month / "week-36.md").write_text("see [[09]] today\n", encoding="utf-8")
        daily.run_migrate_daily_notes(daily_vault, dry_run=False, username="carol")
        assert "[[09-carol]]" in (month / "week-36.md").read_text(encoding="utf-8")

    def test_missing_daily_directory_is_a_no_op(
        self, tmp_vault: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        daily.run_migrate_daily_notes(tmp_vault, dry_run=False, username="dave")
        assert "No Daily/ directory found" in capsys.readouterr().out
