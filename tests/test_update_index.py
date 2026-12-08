"""Skeleton tests for update_index.py.

ARC-017: These tests cover the core utility functions that can be tested
without a live vault.  Full integration tests (index build, MANIFEST generation,
DB writes) require a populated vault and are left as future work.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

import update_index
from parsidion.cli.index import parse as index_parse
from parsidion.cli.index._common import SUMMARY_MAX_CHARS


class TestExtractTitle:
    """Tests for update_index._extract_title (delegates to parsidion.core.vault_index.extract_title)."""

    def test_heading_extracted(self) -> None:
        content = "---\ndate: 2026-01-01\n---\n\n# My Note Title\nBody.\n"
        assert index_parse._extract_title(content, "my-note-title") == "My Note Title"

    def test_fallback_to_stem(self) -> None:
        content = "---\ndate: 2026-01-01\n---\nNo heading here.\n"
        assert index_parse._extract_title(content, "my-note-title") == "My Note Title"

    def test_double_hash_not_matched(self) -> None:
        """A ## heading should not be used as the note title."""
        content = "---\ndate: 2026-01-01\n---\n\n## Section Heading\nBody.\n"
        result = index_parse._extract_title(content, "my-note")
        assert result == "My Note"


class TestExtractSummary:
    """Tests for update_index._extract_summary."""

    def test_first_body_line(self) -> None:
        content = "---\ndate: 2026-01-01\n---\n\n# Title\nThis is the summary.\n"
        assert index_parse._extract_summary(content) == "This is the summary."

    def test_skips_headings(self) -> None:
        content = "---\ndate: 2026-01-01\n---\n\n# Title\n## Section\nActual content.\n"
        assert index_parse._extract_summary(content) == "Actual content."

    def test_skips_comments(self) -> None:
        content = "---\ndate: 2026-01-01\n---\n\n<!-- comment -->\nReal line.\n"
        assert index_parse._extract_summary(content) == "Real line."

    def test_truncation(self) -> None:
        content = "---\ndate: 2026-01-01\n---\n\n" + "x" * 200 + "\n"
        result = index_parse._extract_summary(content)
        assert len(result) <= SUMMARY_MAX_CHARS
        assert result.endswith("...")

    def test_empty_body(self) -> None:
        content = "---\ndate: 2026-01-01\n---\n\n"
        assert index_parse._extract_summary(content) == ""


class TestFolderName:
    """Tests for update_index._folder_name.

    ARC-003: ``_folder_name`` now takes the vault path as an explicit
    argument rather than reading the module-level ``VAULT_ROOT`` constant,
    so the previous patch-both-modules dance is no longer required.
    """

    def test_direct_vault_child(self, tmp_path: Path) -> None:
        note = tmp_path / "Patterns" / "my-note.md"
        result = index_parse._folder_name(note, tmp_path)
        assert result == "Patterns"

    def test_root_level_note(self, tmp_path: Path) -> None:
        note = tmp_path / "CLAUDE.md"
        result = index_parse._folder_name(note, tmp_path)
        assert result == ""


class TestExtractWikilinkStems:
    """Tests for update_index._extract_wikilink_stems."""

    def test_inline_wikilinks(self) -> None:
        related = ["[[note-a]]", "[[note-b]]"]
        stems = index_parse._extract_wikilink_stems(related)
        assert stems == ["note-a", "note-b"]

    def test_bare_strings(self) -> None:
        stems = index_parse._extract_wikilink_stems(["bare-string"])
        assert stems == ["bare-string"]

    def test_non_list(self) -> None:
        assert index_parse._extract_wikilink_stems("not-a-list") == []  # type: ignore[arg-type]

    def test_empty_list(self) -> None:
        assert index_parse._extract_wikilink_stems([]) == []

    def test_mixed(self) -> None:
        related = ["[[note-a]]", "bare", 42]  # type: ignore[list-item]
        stems = index_parse._extract_wikilink_stems(related)
        assert "note-a" in stems
        assert "bare" in stems


class TestGraphIncrementalFlag:
    """ENH-010: --graph-incremental is a tri-state so the default (defer to
    config, now on) can be overridden either way from the CLI."""

    def test_default_defers_to_config(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import sys

        monkeypatch.setattr(sys, "argv", ["update_index"])
        assert update_index._parse_args().graph_incremental is None

    def test_explicit_enable(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import sys

        monkeypatch.setattr(sys, "argv", ["update_index", "--graph-incremental"])
        assert update_index._parse_args().graph_incremental is True

    def test_explicit_disable(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        """--no-graph-incremental must force a full rebuild (the opt-out)."""
        import sys

        monkeypatch.setattr(sys, "argv", ["update_index", "--no-graph-incremental"])
        assert update_index._parse_args().graph_incremental is False


class TestStaticOnlySuppressesModelWork:
    """PARSIDION_STATIC_ONLY=1 must propagate through ``update_index.main()``.

    The v3 vault post-merge hook skips its own ``build_embeddings.py`` step
    under PARSIDION_STATIC_ONLY=1, but ``update_index.py`` independently
    spawns ``build_embeddings.py`` when ``embeddings.enabled`` is true, and a
    parsight background index when the parsight backend resolves. Static-only
    semantics require suppressing both, while the metadata rebuild
    (CLAUDE.md / TAGS.md / MANIFEST.md / note_index table) still runs.
    """

    def _prepare_vault(self, vault: Path) -> None:
        (vault / "Patterns").mkdir(parents=True, exist_ok=True)
        (vault / "Patterns" / "static-only-note.md").write_text(
            "---\ndate: 2026-10-25\ntype: pattern\ntags: [hook]\n"
            'related: ["[[other-note]]"]\n---\n\n# Static Only Note\nBody.\n',
            encoding="utf-8",
        )
        # embeddings explicitly ON: proves suppression comes from the env var,
        # not from the embeddings.enabled config gate. Pre-create embeddings.db
        # so the note_index metadata upsert runs (it no-ops on a missing DB).
        (vault / "config.yaml").write_text(
            "embeddings:\n  enabled: true\n", encoding="utf-8"
        )
        (vault / "embeddings.db").touch()

    def _stub_spawns(
        self,
        monkeypatch: pytest.MonkeyPatch,
        calls: dict[str, int],
        cmds: list[list[str]],
    ) -> None:
        class _Proc:
            returncode = 0

            @staticmethod
            def poll() -> None:
                return None  # pretend the child launched and is running

            @staticmethod
            def wait(timeout: float | None = None) -> int:
                raise TimeoutError  # still running when the grace window ends

        def fake_popen(*args: object, **kwargs: object) -> _Proc:
            calls["popen"] = calls.get("popen", 0) + 1
            cmd = args[0] if args else kwargs.get("args")
            assert isinstance(cmd, list)
            cmds.append([str(a) for a in cmd])
            return _Proc()

        monkeypatch.setattr(
            update_index,
            "subprocess",
            SimpleNamespace(Popen=fake_popen, DEVNULL=-3, TimeoutExpired=TimeoutError),
        )

        import parsidion.core.parsight_backend as parsight_backend

        monkeypatch.setattr(
            parsight_backend,
            "resolve_parsight_backend",
            lambda vault_path: (
                calls.__setitem__(
                    "parsight_resolve", calls.get("parsight_resolve", 0) + 1
                )
                or True
            ),
        )
        monkeypatch.setattr(
            parsight_backend, "daemon_watches_vault", lambda vault_path: False
        )

        def fake_spawn(vault_path: object) -> bool:
            calls["parsight_spawn"] = calls.get("parsight_spawn", 0) + 1
            return True

        monkeypatch.setattr(parsight_backend, "spawn_background_index", fake_spawn)

    def test_static_only_skips_model_spawns_with_embeddings_enabled(
        self,
        tmp_vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        import sqlite3
        import sys

        self._prepare_vault(tmp_vault)
        monkeypatch.setenv("HOME", str(tmp_vault / "home"))
        calls: dict[str, int] = {}
        cmds: list[list[str]] = []
        self._stub_spawns(monkeypatch, calls, cmds)
        monkeypatch.setattr(sys, "argv", ["update_index"])
        monkeypatch.setenv("PARSIDION_STATIC_ONLY", "1")

        update_index.main()

        assert calls.get("popen", 0) == 0, cmds
        assert calls.get("parsight_spawn", 0) == 0
        # The skip happens before the parsight availability probe.
        assert calls.get("parsight_resolve", 0) == 0
        assert "PARSIDION_STATIC_ONLY=1" in capsys.readouterr().out
        # Metadata rebuild preserved: generated index files and note_index rows.
        assert (tmp_vault / "CLAUDE.md").exists()
        assert (tmp_vault / "TAGS.md").exists()
        assert (tmp_vault / "Patterns" / "MANIFEST.md").exists()
        con = sqlite3.connect(tmp_vault / "embeddings.db")
        try:
            count = con.execute("SELECT COUNT(*) FROM note_index").fetchone()[0]
        finally:
            con.close()
        assert count == 1

    def test_default_still_spawns_with_embeddings_enabled(
        self,
        tmp_vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        import sys

        self._prepare_vault(tmp_vault)
        monkeypatch.setenv("HOME", str(tmp_vault / "home"))
        calls: dict[str, int] = {}
        cmds: list[list[str]] = []
        self._stub_spawns(monkeypatch, calls, cmds)
        monkeypatch.setattr(sys, "argv", ["update_index"])
        monkeypatch.delenv("PARSIDION_STATIC_ONLY", raising=False)

        update_index.main()

        assert calls.get("popen", 0) == 1, cmds
        assert any("build_embeddings.py" in part for part in cmds[0]), cmds
        assert "--no-project" in cmds[0]
        assert calls.get("parsight_spawn", 0) == 1
        assert "Embeddings: " in capsys.readouterr().out


class TestEmbedChildVaultAndExitCodes:
    """Card 01a1e686: embeddings child targets the named vault; failures exit non-zero."""

    def _run_main(
        self,
        tmp_vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        child_rc: int,
        graph_ok: bool,
        extra_args: list[str],
    ) -> list[list[str]]:
        import sys

        (tmp_vault / "Patterns").mkdir(parents=True, exist_ok=True)
        (tmp_vault / "Patterns" / "n.md").write_text(
            "---\ndate: 2026-10-25\ntype: pattern\ntags: [hook]\n"
            'related: ["[[other-note]]"]\n---\n\n# N\nBody.\n',
            encoding="utf-8",
        )
        (tmp_vault / "config.yaml").write_text(
            "embeddings:\n  enabled: true\n", encoding="utf-8"
        )
        monkeypatch.setenv("HOME", str(tmp_vault / "home"))
        monkeypatch.delenv("PARSIDION_STATIC_ONLY", raising=False)
        cmds: list[list[str]] = []

        class _Proc:
            returncode = child_rc

            @staticmethod
            def poll() -> int:
                return child_rc

            @staticmethod
            def wait(timeout: float | None = None) -> int:
                return child_rc

        def fake_popen(*args: object, **kwargs: object) -> _Proc:
            cmds.append([str(a) for a in args[0]])  # type: ignore[index]
            return _Proc()

        monkeypatch.setattr(
            update_index,
            "subprocess",
            SimpleNamespace(Popen=fake_popen, DEVNULL=-3, TimeoutExpired=TimeoutError),
        )
        import parsidion.core.parsight_backend as pb

        monkeypatch.setattr(pb, "resolve_parsight_backend", lambda v: False)
        monkeypatch.setattr(update_index, "_rebuild_graph", lambda **kw: graph_ok)
        monkeypatch.setattr(
            sys, "argv", ["update_index", "--vault", str(tmp_vault), *extra_args]
        )
        return cmds

    def test_embed_child_receives_resolved_vault(
        self, tmp_vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmds = self._run_main(
            tmp_vault, monkeypatch, child_rc=0, graph_ok=True, extra_args=[]
        )
        update_index.main()
        cmd = cmds[0]
        assert "--vault" in cmd
        assert Path(cmd[cmd.index("--vault") + 1]).resolve() == tmp_vault.resolve()

    def test_embed_child_failure_exits_nonzero(
        self, tmp_vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._run_main(tmp_vault, monkeypatch, child_rc=1, graph_ok=True, extra_args=[])
        with pytest.raises(SystemExit) as exc:
            update_index.main()
        assert exc.value.code != 0

    def test_graph_failure_exits_nonzero(
        self, tmp_vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._run_main(
            tmp_vault,
            monkeypatch,
            child_rc=0,
            graph_ok=False,
            extra_args=["--rebuild-graph"],
        )
        with pytest.raises(SystemExit) as exc:
            update_index.main()
        assert exc.value.code != 0

    def test_success_exits_zero(
        self, tmp_vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._run_main(
            tmp_vault,
            monkeypatch,
            child_rc=0,
            graph_ok=True,
            extra_args=["--rebuild-graph"],
        )
        update_index.main()  # returns normally


def test_late_embed_failure_says_failed_not_failed_to_start(
    tmp_vault: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    h = TestEmbedChildVaultAndExitCodes()
    h._run_main(
        tmp_vault,
        monkeypatch,
        child_rc=1,
        graph_ok=True,
        extra_args=["--rebuild-graph"],
    )
    polls = iter([None])

    class _Late:
        returncode = 1

        @staticmethod
        def poll() -> int | None:
            return next(polls, 1)

        @staticmethod
        def wait(timeout: float | None = None) -> int:
            return 1

    monkeypatch.setattr(
        update_index,
        "subprocess",
        SimpleNamespace(
            Popen=lambda *a, **k: _Late(),
            DEVNULL=-3,
            TimeoutExpired=TimeoutError,
        ),
    )
    with pytest.raises(SystemExit):
        update_index.main()
    err = capsys.readouterr().err
    assert "rebuild failed" in err and "FAILED to start" not in err


def test_fast_failing_embed_child_returns_promptly_and_reports_failed_to_start(
    tmp_vault: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """ENH-071: a real child that exits 1 at once must not cost the 1 s grace."""
    import subprocess
    import sys
    import time

    h = TestEmbedChildVaultAndExitCodes()
    h._run_main(tmp_vault, monkeypatch, child_rc=1, graph_ok=True, extra_args=[])
    real_popen = subprocess.Popen

    def fast_fail_popen(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        return real_popen(
            [sys.executable, "-c", "import sys; sys.exit(1)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    monkeypatch.setattr(
        update_index,
        "subprocess",
        SimpleNamespace(
            Popen=fast_fail_popen,
            DEVNULL=subprocess.DEVNULL,
            TimeoutExpired=subprocess.TimeoutExpired,
        ),
    )
    start = time.monotonic()
    with pytest.raises(SystemExit) as exc:
        update_index.main()
    elapsed = time.monotonic() - start
    assert exc.value.code != 0
    assert "FAILED to start" in capsys.readouterr().err
    # Bound-relative ceiling (cc-router timing-margins rule): absolute
    # milliseconds flake under load — measured 0.327s at 1-min load ~80 and
    # 0.500s at ~103 against the old 0.3s ceiling, while healthy runs land
    # ~0.1-0.3s. The regression this test guards is waiting the full grace
    # (>= 1.0s), so anything well under the grace still catches it.
    prompt_ceiling = update_index._EMBED_SPAWN_GRACE_S * 0.75
    assert elapsed < prompt_ceiling, (
        f"fast-failing child took {elapsed:.3f}s (ceiling {prompt_ceiling:.2f}s)"
    )


def test_embed_spawn_wait_uses_bounded_grace_and_reports_background(
    tmp_vault: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """ENH-071: a child still running after the grace window is 'launched in background'."""
    h = TestEmbedChildVaultAndExitCodes()
    h._run_main(tmp_vault, monkeypatch, child_rc=0, graph_ok=True, extra_args=[])
    timeouts: list[float | None] = []

    class _Running:
        returncode = None

        @staticmethod
        def poll() -> None:
            return None

        @staticmethod
        def wait(timeout: float | None = None) -> int:
            timeouts.append(timeout)
            raise TimeoutError

    monkeypatch.setattr(
        update_index,
        "subprocess",
        SimpleNamespace(
            Popen=lambda *a, **k: _Running(), DEVNULL=-3, TimeoutExpired=TimeoutError
        ),
    )
    update_index.main()
    assert timeouts == [update_index._EMBED_SPAWN_GRACE_S]
    assert "launched in background" in capsys.readouterr().out


class TestMissingDbGraphLeg:
    """Card 01a1e696: db missing at invocation -> graph leg must see note_index."""

    def _setup(
        self, tmp_vault: Path, monkeypatch: pytest.MonkeyPatch, *, graph_ok: bool
    ) -> list[str]:
        import sqlite3
        import sys

        h = TestEmbedChildVaultAndExitCodes()
        h._run_main(
            tmp_vault,
            monkeypatch,
            child_rc=0,
            graph_ok=graph_ok,
            extra_args=["--rebuild-graph"],
        )
        events: list[str] = []
        db = tmp_vault / "embeddings.db"
        assert not db.exists()

        class _Child:
            returncode = 0

            @staticmethod
            def poll() -> int | None:
                return None if not db.exists() else 0

            @staticmethod
            def wait(timeout: float | None = None) -> int:
                # The child creates the db with an empty note_index.
                conn = sqlite3.connect(str(db))
                from parsidion.core.vault_index import ensure_note_index_schema

                ensure_note_index_schema(conn)
                conn.commit()
                conn.close()
                events.append("child_done")
                return 0

        monkeypatch.setattr(
            update_index,
            "subprocess",
            SimpleNamespace(
                Popen=lambda *a, **k: _Child(), DEVNULL=-3, TimeoutExpired=TimeoutError
            ),
        )

        def fake_graph(**kw: object) -> bool:
            conn = sqlite3.connect(str(db))
            n = conn.execute("SELECT COUNT(*) FROM note_index").fetchone()[0]
            conn.close()
            events.append(f"graph_sees_{n}")
            return graph_ok

        monkeypatch.setattr(update_index, "_rebuild_graph", fake_graph)
        monkeypatch.setattr(sys, "argv", sys.argv)
        return events

    def test_graph_leg_waits_and_sees_note_index(
        self, tmp_vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events = self._setup(tmp_vault, monkeypatch, graph_ok=True)
        update_index.main()
        assert events[0] == "child_done"
        assert events[1] != "graph_sees_0", events
        import sqlite3

        conn = sqlite3.connect(str(tmp_vault / "embeddings.db"))
        n = conn.execute("SELECT COUNT(*) FROM index_state").fetchone()[0]
        conn.close()
        assert n > 0

    def test_failed_write_does_not_reseed(
        self, tmp_vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import sqlite3

        events = self._setup(tmp_vault, monkeypatch, graph_ok=True)
        monkeypatch.setattr(
            update_index, "_write_note_index_to_db", lambda *a, **k: False
        )
        update_index.main()
        assert events
        conn = sqlite3.connect(str(tmp_vault / "embeddings.db"))
        has = conn.execute(
            "SELECT name FROM sqlite_master WHERE name='index_state'"
        ).fetchone()
        n = conn.execute("SELECT COUNT(*) FROM index_state").fetchone()[0] if has else 0
        conn.close()
        assert n == 0

    def test_graph_failure_message_names_rebuild_case(
        self,
        tmp_vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        self._setup(tmp_vault, monkeypatch, graph_ok=False)
        with pytest.raises(SystemExit):
            update_index.main()
        err = capsys.readouterr().err
        assert "did not exist at the start" in err and "Re-run" in err

    def test_graph_failure_message_absent_when_db_preexisted(
        self,
        tmp_vault: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        h = TestEmbedChildVaultAndExitCodes()
        h._run_main(
            tmp_vault,
            monkeypatch,
            child_rc=0,
            graph_ok=False,
            extra_args=["--rebuild-graph"],
        )
        (tmp_vault / "embeddings.db").write_bytes(b"")
        with pytest.raises(SystemExit):
            update_index.main()
        assert "did not exist at the start" not in capsys.readouterr().err
