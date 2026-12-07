#!/usr/bin/env python3
"""Rebuild the resolved vault's CLAUDE.md index file.

Thin re-export shim over the ``parsidion.cli.index`` package (ARC-005). The bulk of
the original 1,080-line God module — shared tuning constants, NamedTuple
record types, per-note parsing, two-pass index assembly, Markdown
rendering for TAGS.md and per-folder MANIFEST.md files, SQLite
``note_index`` upsert, and the post-index ``build_graph.py`` invocation —
has moved into focused submodules under ``parsidion.cli.index``; the public +
private surface the original exposed remains importable from
``update_index`` so every ``import update_index`` consumer, the test
suite's attribute access (``update_index.build_index``,
``update_index._extract_summary``, ``update_index._singleton_guard``,
``update_index.pid_file``, ``update_index.SUMMARY_MAX_CHARS``, …), and
the ``uv run update_index.py`` entry point keep working byte-for-byte.

What stays here and why:
    ``pid_file``, ``_write_pid``, ``_release_pid``, ``_singleton_guard``,
    and the ``_is_process_running`` alias stay defined in this entry shim.
    ``tests/test_index_enhancements.py`` patches
    ``update_index._is_process_running`` and ``update_index.os.getpid``
    (module-attribute patches), and ``_singleton_guard`` calls
    ``_is_process_running`` as a bare name that must resolve in the
    module the test patches — so the singleton cluster stays put, along
    with the ``os`` re-export the ``getpid`` patch rides on. ``main``
    stays too: it weaves the singleton guard, the inline
    ``__file__``-relative ``build_embeddings.py`` discovery, and the
    parsight/embeddings spawn into one entry point that is simpler to
    keep at the scripts root than to relocate with adjusted path math.

Walks the vault tree, parses frontmatter from all notes, and generates a
lean CLAUDE.md (stats, conventions, recent activity, folder pointers),
TAGS.md (full tag cloud for summarizer tag reuse), and per-folder
MANIFEST.md files (detailed note listings in table format).
Uses only Python stdlib.
"""

import argparse  # re-exported (update_index.argparse) for backwards compat
import atexit
import json  # re-exported (update_index.json) for backwards compat
import os
import re  # re-exported (update_index.re) for backwards compat
import sqlite3
import subprocess  # re-exported (update_index.subprocess) for backwards compat
import sys
import time
from collections import (
    Counter,
)  # re-exported (update_index.Counter) for backwards compat
from datetime import datetime, timedelta  # re-exported for backwards compat
from pathlib import Path
from typing import (
    NamedTuple,
)  # re-exported (update_index.NamedTuple) for backwards compat

from parsidion.core.vault_index import (
    all_vault_notes_walk,  # re-exported for backwards compat
    extract_title,  # re-exported (update_index.extract_title)
    get_body,  # re-exported for backwards compat
    parse_frontmatter,  # re-exported for backwards compat
)
from parsidion.core.vault_fs import (
    ensure_vault_dirs,  # re-exported for backwards compat
    git_commit_vault,
)
from parsidion.core.vault_config import get_config
from parsidion.core.note_index import (
    apply_incremental_update,
    parse_note_record,
    rebuild_note_index_rows,
    seed_index_state,
    snapshot_index_state,
)
from parsidion.core.vault_hooks import (
    is_process_running,
    write_hook_event,
)
from parsidion.core.vault_path import (
    VaultConfigError,
    get_embeddings_db_path,
    resolve_vault,
    resolve_vault_for_write,
)
from parsidion.core.vault_index import (
    drain_parse_warnings,
    record_parse_warning,
)  # re-exports
from parsidion.core.vault_fs import (
    atomic_write_text,
)  # re-exported (update_index.atomic_write_text)
from parsidion.core.note_docs import (
    load_note_index_rows,
    render_docs_from_rows,
)

from parsidion.core.otlp_metrics import emit_usage_metric

import parsidion.core.parsight_backend as parsight_backend  # re-exported (update_index.parsight_backend) for backwards compat

# ---------------------------------------------------------------------------
# Re-exports from parsidion.cli.index.* — every symbol the original update_index.py
# exposed remains importable from ``update_index``. Function objects are
# immutable so ``from parsidion.cli.index.X import f`` + ``update_index.f(...)`` is a
# stable binding for external callers and the test suite.
# ---------------------------------------------------------------------------
from parsidion.cli.index._common import (  # re-exports
    FOLDER_ORDER,
    RECENT_DAYS,
    RECENT_MAX,
    STALE_DAYS,
    SUMMARY_MAX_CHARS,
)
from parsidion.core.note_index import _write_note_index_to_db  # re-export
from parsidion.cli.index.graph import (  # re-exports
    _find_build_graph_script,
    _rebuild_graph,
)
from parsidion.cli.index.models import NoteEntry, NoteRecord  # re-exports
from parsidion.cli.index.parse import (  # re-exports
    _WIKILINK_RE,
    _extract_summary,
    _extract_title,
    _extract_wikilink_stems,
    _folder_name,
    _wikilink,
)
from parsidion.cli.index.build import (  # re-exports
    _build_note_db_rows,
    _compute_incoming_link_counts,
    _compute_incoming_link_stems,
    build_index,
)
from parsidion.cli.index.render import build_manifests, build_tags_md  # re-exports
from parsidion.cli.index.cli import _parse_args  # re-export


# ---------------------------------------------------------------------------
# Singleton PID guard — kept in the entry shim because the test suite patches
# ``update_index._is_process_running`` and ``update_index.os.getpid``, and
# ``_singleton_guard`` calls ``_is_process_running`` as a bare name that must
# resolve in the patched module's globals. See the module docstring.
# ---------------------------------------------------------------------------


def pid_file(vault: Path | None = None) -> Path:
    """Return the PID file path resolved against *vault* (or the default).

    ARC-003: *vault* is threaded explicitly from ``main()``. When omitted,
    falls back to :func:`resolve_vault` so legacy callers (e.g. tests that
    relied on the previous ``parsidion.vault_common.VAULT_ROOT`` mutation) still get a
    usable path.
    """
    if vault is None:
        # Last-resort fallback for any caller that didn't thread the path.
        return resolve_vault() / "index.pid"
    return vault / "index.pid"


# QA-007: _is_process_running removed — now imported from parsidion.core.vault_hooks.
# Local alias preserves all existing call sites unchanged and is the
# attribute ``tests/test_index_enhancements.py`` patches.
_is_process_running = is_process_running


def _write_pid(vault: Path) -> None:
    """Atomically claim the PID file for this process.

    Uses ``O_CREAT | O_EXCL`` so the claim itself is the exclusivity check --
    two concurrent processes racing to create the file can never both
    succeed. Raises ``FileExistsError`` if the file already exists.
    """
    fd = os.open(pid_file(vault), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(fd, str(os.getpid()).encode("utf-8"))
    finally:
        os.close(fd)


def _release_pid(vault: Path) -> None:
    """Remove the PID file at process exit."""
    try:
        _pf = pid_file(vault)
        if _pf.exists() and _pf.read_text(encoding="utf-8").strip() == str(os.getpid()):
            _pf.unlink()
    except Exception:  # noqa: BLE001
        pass  # best-effort cleanup


def _singleton_guard(vault: Path) -> None:
    """Exit early if another update_index is already running.

    The claim itself (``_write_pid``) is atomic, which closes the
    check-then-write race of the previous implementation: reading the PID
    file, deciding no one owns it, and only then writing our own PID left a
    window where two concurrent invocations could both pass the check. If
    the atomic claim finds the file already present, the owning PID is
    inspected; a dead owner means a stale lock, which is removed and the
    atomic claim retried exactly once before giving up.
    """
    try:
        _write_pid(vault)
    except FileExistsError:
        try:
            existing_pid: int | None = int(
                pid_file(vault).read_text(encoding="utf-8").strip()
            )
        except (OSError, ValueError):
            existing_pid = None

        if (
            existing_pid is not None
            and existing_pid != os.getpid()
            and _is_process_running(existing_pid)
        ):
            print(
                f"update_index is already running (PID {existing_pid}). Exiting.",
                file=sys.stderr,
            )
            sys.exit(0)

        # Stale lock (owner process dead, or file unreadable/corrupt) --
        # remove it and retry the atomic claim exactly once.
        try:
            pid_file(vault).unlink()
        except OSError:
            pass
        try:
            _write_pid(vault)
        except FileExistsError:
            # Lost a race against another process re-claiming the file in
            # the gap between our unlink and retry -- bail out defensively.
            print(
                "update_index: lost the singleton race to another process. Exiting.",
                file=sys.stderr,
            )
            sys.exit(0)

    # ARC-003: register the release handler with this run's vault bound in,
    # so the PID file we just created is the one removed at exit.
    atexit.register(_release_pid, vault)


def _parse_note_record(note_path: Path, vault: Path) -> NoteRecord | None:
    """Read and parse a single note, returning its first-pass fields.

    Stays in the entry shim (as a delegation to the core parser) because the
    test suite patches ``update_index.parse_frontmatter``: the shim resolves
    the parser through its own module globals and passes it in, so a patched
    attribute is honored. ``build_index`` reaches this shim via its late
    ``import update_index`` (see ``cli/index/build.py``).

    Returns ``None`` when the file cannot be read (matching the original
    first-pass skip-on-``OSError``/``UnicodeDecodeError`` behaviour).

    Non-string tags from a legacy parser are coerced to ``str(tag)`` with a
    stderr warning (mirroring ``build_embeddings.py``) so the note_index and
    note_embeddings tables never desync; the caller counts the returned tags.
    """
    return parse_note_record(note_path, vault, parse_fm=parse_frontmatter)


def _incremental_note_index(vault: Path, notes: list[Path] | None = None) -> None:
    """Update ``note_index`` from changed notes, or fall back to a full write.

    The full write on an unexpected error uses the core row engine
    (:func:`rebuild_note_index_rows`), so the incremental mode no longer
    needs parse-derived rows from a full parse.
    """
    db_path = get_embeddings_db_path(vault=vault)
    if not db_path.exists():
        return  # same no-op as the full write: the embeddings build creates the DB
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            result = apply_incremental_update(vault, conn, notes=notes)
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        print(f"update_index incremental error, full write: {exc}", file=sys.stderr)
        db_rows, _walked = rebuild_note_index_rows(vault)
        _write_note_index_to_db(db_rows, {row.stem for row in db_rows}, vault=vault)
        return
    if result.fallback_reason:
        print(f"note_index: full rebuild ({result.fallback_reason})")


def _reseed_index_state(vault: Path, snapshot: list[tuple[str, float, str]]) -> None:
    """Record index_state after a forced full rebuild; failures are non-fatal."""
    try:
        conn = sqlite3.connect(str(get_embeddings_db_path(vault=vault)))
        try:
            seed_index_state(conn, snapshot)
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        print(f"update_index index_state error: {exc}", file=sys.stderr)


_EMBED_WAIT_S = 300  # bound on waiting for the embeddings child before --rebuild-graph


def main() -> None:
    """Entry point: rebuild the index, write CLAUDE.md, and generate MANIFEST.md files."""
    _hook_start = time.monotonic()
    emit_usage_metric("parsidion_cli_invocations", 1.0, {"tool": "update-index"})
    args = _parse_args()

    # ARC-003: resolve once, thread explicitly. No more mutation of
    # ``parsidion.vault_common.VAULT_ROOT`` and no more ``resolve_vault.cache_clear()``
    # dance — ``args.vault`` is passed as the ``explicit`` argument to
    # ``resolve_vault()`` here and the resolved path flows through the rest
    # of ``main()`` as the ``vault`` parameter.
    try:
        vault_path = resolve_vault_for_write(explicit=args.vault, cwd=os.getcwd())
    except VaultConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)

    _singleton_guard(vault_path)
    # ENH-067: explicit --full/--incremental beats search.incremental_note_index.
    if args.full:
        incremental_index = False
    elif args.incremental:
        incremental_index = True
    else:
        incremental_index = bool(
            get_config("search", "incremental_note_index", True, vault=vault_path)
        )
    db_existed_at_start = get_embeddings_db_path(vault=vault_path).exists()
    full_state_snapshot = (
        snapshot_index_state(vault_path)
        if not incremental_index or not db_existed_at_start
        else None
    )

    # Docs + note_index rows. Incremental mode with an existing DB renders
    # the docs from the indexed rows (O(changed): no note parsing) and lets
    # the apply step update note_index; every other case runs the parse-based
    # generation (also the byte-equivalence seam's parse side).
    now_dt: datetime = datetime.now()
    now_str: str = now_dt.strftime("%Y-%m-%d %H:%M")
    rows_read: list[NoteEntry] | None = None
    notes: list[Path] = []
    if incremental_index and db_existed_at_start:
        notes = all_vault_notes_walk(vault=vault_path)
        _incremental_note_index(vault_path, notes=notes)
        rows_read = load_note_index_rows(vault_path)
    if rows_read is not None:
        claude_md, tags_md, folder_notes, tag_counter = render_docs_from_rows(
            rows_read,
            vault=vault_path,
            total_notes=len(notes),
            now=now_dt,
        )
        note_count = len(notes)
        tag_count = len(tag_counter)
        db_rows: list[NoteEntry] = []
        current_stems: set[str] = set()
    else:
        (
            claude_md,
            note_count,
            tag_count,
            folder_notes,
            db_rows,
            tag_counter,
        ) = build_index(vault=vault_path, now=now_dt)
        tags_md = build_tags_md(tag_counter, now_str)
        current_stems = {row.stem for row in db_rows}

    index_path: Path = vault_path / "CLAUDE.md"
    # QA-017: atomic write — CLAUDE.md is read by session_start_hook at every
    # session start, so a half-written file injects truncated context into a
    # live agent session. Same pattern vault_links/vault_doctor already use.
    atomic_write_text(index_path, claude_md)

    tags_path: Path = vault_path / "TAGS.md"
    atomic_write_text(tags_path, tags_md)

    manifest_paths: list[Path] = build_manifests(
        folder_notes, vault=vault_path, now_str=now_str
    )
    manifest_count: int = len(manifest_paths)

    # Commit CLAUDE.md + TAGS.md + all MANIFEST.md files together
    commit_paths: list[Path] = [index_path, tags_path] + manifest_paths
    git_commit_vault(
        "chore(vault): rebuild index, tags, and manifests",
        paths=commit_paths,
        vault=vault_path,
    )

    if not incremental_index:
        # Full mode: land the parse-built rows (the incremental branch already
        # updated note_index inside _incremental_note_index; when that ran
        # against a missing/broken DB the post-embeddings branch below or the
        # apply step's own fallback covers the write).
        written = _write_note_index_to_db(db_rows, current_stems, vault=vault_path)
        if written and full_state_snapshot is not None:
            _reseed_index_state(vault_path, full_state_snapshot)

    print(
        f"Updated CLAUDE.md: {note_count} notes indexed, {tag_count} tags; "
        f"TAGS.md written; {manifest_count} MANIFEST.md file(s) generated"
    )

    # Surface frontmatter parse warnings (stderr is swallowed by hook callers)
    # via the same hook_events.log read by `vault-stats --hooks N`.
    parse_warnings = drain_parse_warnings()
    event_extra: dict[str, object] = {
        "notes_indexed": note_count,
        "tags": tag_count,
    }
    if parse_warnings:
        event_extra["parse_warnings"] = len(parse_warnings)
        event_extra["parse_warning_samples"] = parse_warnings[:5]
    write_hook_event(
        hook="IndexRebuild",
        project=vault_path.name,
        duration_ms=(time.monotonic() - _hook_start) * 1000,
        vault=vault_path,
        **event_extra,
    )

    # Update embeddings.db in the background when enabled.
    # Incremental when the DB already exists; full rebuild when it does not.
    # ARC-011: stderr is redirected to a log file so silent failures are
    # visible.  Check ~/.claude/logs/parsidion-embed.log when embeddings
    # seem stale.
    #
    # QA-009: a user without the `search` extra sees a cheerful "launched"
    # banner while the child exits 1 with an ImportError in the log file and
    # embeddings silently never build. After spawning, poll() briefly — if the
    # child died within the grace window it almost certainly failed to import
    # (a real embed run takes seconds), so report that explicitly and surface
    # the log path instead of the false success banner.
    # QA-021: close the parent's copy of `_embed_log` after spawn. The fd is
    # intentionally inherited by the detached child, but the parent leaking
    # its own handle is unnecessary.
    exit_code = 0
    embed_spawned_this_run = False
    static_only = os.environ.get("PARSIDION_STATIC_ONLY") == "1"
    if static_only:
        print("PARSIDION_STATIC_ONLY=1: skipping embeddings and parsight indexing")
    if not static_only and get_config("embeddings", "enabled", True, vault=vault_path):
        db_path = get_embeddings_db_path(vault=vault_path)
        build_script = Path(__file__).parent / "build_embeddings.py"
        if build_script.exists():
            cmd = ["uv", "run", "--no-project", str(build_script)]
            # The child must target the resolved vault, not its own default.
            cmd.extend(["--vault", str(vault_path)])
            if db_path.exists():
                cmd.append("--incremental")
                label = "incremental"
            else:
                label = "full"
            _embed_log_dir = Path.home() / ".claude" / "logs"
            _embed_log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            _embed_log = open(  # noqa: SIM115
                _embed_log_dir / "parsidion-embed.log",
                "a",
                encoding="utf-8",
            )
            embed_spawned_this_run = True
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=_embed_log,
                start_new_session=True,
            )
            # Give the child a short grace window. A successful embedding run
            # takes seconds (loads a ~67 MB ONNX model); if it has already
            # exited within 1 s, it almost certainly failed to import.
            import time as _time

            _time.sleep(1.0)
            waited = False
            if proc.poll() is None and args.rebuild_graph:
                waited = True
                # The graph leg reads embeddings.db, so it must not race the
                # child: wait for it instead of leaving it in the background.
                try:
                    proc.wait(timeout=_EMBED_WAIT_S)
                except subprocess.TimeoutExpired:
                    pass
            if proc.poll() is None:
                print(f"Embeddings: {label} rebuild launched in background")
            elif proc.returncode == 0:
                print(f"Embeddings: {label} rebuild completed")
                if not db_existed_at_start:
                    # The note_index write above was a no-op (no db yet); the
                    # child has now created it, so populate note_index before
                    # the graph leg reads it.
                    written = _write_note_index_to_db(
                        db_rows, current_stems, vault=vault_path
                    )
                    if written and full_state_snapshot is not None:
                        _reseed_index_state(vault_path, full_state_snapshot)
            else:
                exit_code = 1
                verb = "failed" if waited else "FAILED to start"
                print(
                    f"Embeddings: {label} rebuild {verb} "
                    f"(child exited {proc.returncode}). "
                    f"See {_embed_log_dir / 'parsidion-embed.log'}. "
                    f"Hint: uv tool install --editable '.[search]'",
                    file=sys.stderr,
                )
            try:
                _embed_log.close()
            except OSError:
                pass

    # parsight freshness trigger: when the optional parsight backend resolves,
    # kick a detached incremental `parsight index` so the code-memory graph
    # tracks the vault without blocking this run (see docs/PARSIGHT.md).
    # Independent of embeddings.enabled — parsight is its own index. Skipped
    # when the daemon's watcher already covers the vault: the watcher
    # re-indexes on the very note writes this run produced, so a manual job
    # would only queue behind it and contend for the index writer.
    if not static_only and parsight_backend.resolve_parsight_backend(vault_path):
        if parsight_backend.daemon_watches_vault(vault_path):
            print(
                "parsight: daemon watcher covers the vault — skipping background index"
            )
        elif parsight_backend.spawn_background_index(vault_path):
            print("parsight: background index launched")

    if args.rebuild_graph:
        # ENH-010: graph rebuild is incremental by default. The CLI flag is a
        # tri-state (None = defer); an explicit --graph-incremental /
        # --no-graph-incremental wins, otherwise parsidion.summarizer.graph_incremental
        # decides (default True). build_graph.py falls back to a full rebuild
        # if the previous graph is missing/unreadable or was built under
        # different parameters, so defaulting to incremental is always safe.
        if args.graph_incremental is not None:
            incremental = args.graph_incremental
        else:
            incremental = bool(
                get_config("summarizer", "graph_incremental", True, vault=vault_path)
            )
        if not _rebuild_graph(
            include_daily=args.graph_include_daily,
            incremental=incremental,
            vault_path=vault_path,
        ):
            exit_code = 1
            if embed_spawned_this_run and not db_existed_at_start:
                print(
                    "Graph: embeddings.db did not exist at the start of this run "
                    "and was (re)built by it, so the failure above may reflect an "
                    "unfinished or failed rebuild, not an empty vault. Re-run "
                    "update_index.py --rebuild-graph once the embeddings "
                    "rebuild has completed.",
                    file=sys.stderr,
                )

    if exit_code:
        sys.exit(exit_code)


if __name__ == "__main__":  # pragma: no cover — entry shim
    main()
