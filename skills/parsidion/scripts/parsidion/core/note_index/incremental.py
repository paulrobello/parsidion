"""ENH-067 incremental apply: re-index only the changed notes, with a full-rebuild fallback.

Part of the ``core.note_index`` package (QA-304); the package ``__init__``
re-exports the public surface.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .rows import (
    NoteRecord,
    STALE_DAYS,
    _build_note_db_rows,
    _normalize_tag_tokens,
    parse_note_record,
    rebuild_note_index_rows,
)
from .schema import (
    _write_note_index_to_db,
    ensure_index_state_table,
    ensure_note_index_schema,
    ensure_note_variants_schema,
)
from .state import (
    _current_markers,
    _ensure_state_meta,
    _fallback_reason,
    _safe_state_key,
    _sha256_file,
    diff_changed_notes,
    seed_index_state,
    snapshot_index_state,
)
from .snapshot import parse_related_stems


@dataclass
class IncrementalResult:
    """Outcome of :func:`apply_incremental_update` (ENH-067)."""

    changed: int
    fallback_reason: str | None = None


def _full_rebuild_fallback(
    vault: Path, conn: sqlite3.Connection, reason: str
) -> IncrementalResult:
    """Run the full note_index rebuild, reseed ``index_state``, log *reason*.

    Uses the core row engine (:func:`rebuild_note_index_rows` +
    :func:`_write_note_index_to_db`) instead of the CLI package's
    ``build_index``, so core never imports the layer above it.
    """
    import time

    from ..vault_fs import write_hook_event  # noqa: PLC0415

    started = time.monotonic()
    snapshot = snapshot_index_state(vault)
    db_rows, _walked = rebuild_note_index_rows(vault)
    written = _write_note_index_to_db(
        db_rows, {row.stem for row in db_rows}, vault=vault
    )
    conn.commit()
    if not written:
        # Rows may be stale: leave index_state unseeded so the next run
        # detects the problem and retries instead of sealing it in.
        print(f"note_index: full rebuild write failed ({reason})", file=sys.stderr)
        return IncrementalResult(changed=0, fallback_reason=f"{reason}; write failed")
    seed_index_state(conn, snapshot)
    write_hook_event(
        hook="IndexFallback",
        project=Path(vault).name,
        duration_ms=(time.monotonic() - started) * 1000,
        vault=vault,
        reason=reason,
        notes_indexed=len(db_rows),
    )
    return IncrementalResult(changed=len(db_rows), fallback_reason=reason)


def apply_incremental_update(
    vault: Path, conn: sqlite3.Connection, notes: list[Path] | None = None
) -> IncrementalResult:
    """Apply the vault's change diff to ``note_index`` in one transaction.

    Recomputes rows for added/modified notes with the core row engine
    (:func:`parse_note_record` and :func:`_build_note_db_rows`), drops rows
    for deleted notes, then repairs ``incoming_stems`` / ``incoming_links`` /
    ``is_stale`` for every note whose link set could have changed: the
    changed notes themselves plus every note they linked to before or link
    to now (this also resolves previously dangling links to a newly added
    note). Touched files (mtime changed, content identical) only get their
    stored mtime refreshed. Row changes and ``index_state`` writes commit
    together, so a crash leaves the previous consistent state.

    Safety net: a corrupt or missing ``index_state``, a changed
    ``EXCLUDE_DIRS`` set, or a schema-marker mismatch abandons the
    incremental path, runs the full rebuild, reseeds ``index_state`` and
    returns the reason in ``fallback_reason`` (also logged to
    ``hook_events.log`` as an ``IndexFallback`` event).

    Caveat: ``is_stale`` is only repaired for notes whose link set changed.
    Untouched notes keep their stored value, which under-reports staleness as
    time passes until a full rebuild or a neighbor edit. Equivalence with the
    full rebuild covers content, links and incoming sets, not live staleness.

    Args:
        vault: Vault root.
        conn: Open connection to the vault's ``embeddings.db``.
        notes: Optional pre-walked note list shared with the caller's other
            per-run walks (doc rendering, CLAUDE.md's note count); None
            walks the vault. Only the diff and the winner re-parse consume
            it, so a no-change run never re-walks.

    Returns:
        :class:`IncrementalResult` with the number of added, modified and
        deleted notes applied.
    """
    import time

    ensure_note_index_schema(conn)
    ensure_index_state_table(conn)
    ensure_note_variants_schema(conn)
    _ensure_state_meta(conn)
    reason = _fallback_reason(conn)
    if reason is not None:
        return _full_rebuild_fallback(vault, conn, reason)
    conn.executemany(
        "INSERT OR IGNORE INTO index_state_meta VALUES (?, ?)",
        _current_markers().items(),
    )
    conn.commit()
    diff = diff_changed_notes(vault, notes)
    now = time.time()
    stale_cutoff_ts = (datetime.now() - timedelta(days=STALE_DAYS)).timestamp()

    affected: set[str] = set()

    def old_targets(stem: str) -> None:
        row = conn.execute(
            "SELECT related FROM note_index WHERE stem = ?", (stem,)
        ).fetchone()
        if row:
            affected.update(parse_related_stems(row[0] or ""))

    # Winner re-parse: note_index is keyed by stem and the full rebuild lets
    # the LAST parseable file in walk order own a colliding stem. Replicate
    # that for every changed stem instead of assuming one file per stem.
    from ..vault_index import _walk_vault_notes

    walked_notes = notes if notes is not None else _walk_vault_notes(vault)

    changed = 0
    changed_stems: set[str] = set()
    conn.execute("BEGIN")
    try:
        for note in diff.deleted:
            key = _safe_state_key(vault, note)
            if key is None:
                continue
            conn.execute("DELETE FROM index_state WHERE path = ?", (key,))
            changed_stems.add(Path(key).stem)
            changed += 1

        for note in [*diff.added, *diff.modified]:
            key = _safe_state_key(vault, note)
            if key is None:
                continue
            changed_stems.add(note.stem)
            try:
                mtime = note.stat().st_mtime
            except OSError:
                continue
            sha = _sha256_file(note)
            if sha is None:
                conn.execute("DELETE FROM index_state WHERE path = ?", (key,))
                continue
            conn.execute(
                "INSERT OR REPLACE INTO index_state VALUES (?, ?, ?, ?)",
                (key, mtime, sha, now),
            )
            changed += 1

        candidates: dict[str, list[Path]] = {}
        if changed_stems:
            for walked in walked_notes:
                if walked.stem in changed_stems:
                    candidates.setdefault(walked.stem, []).append(walked)

        for stem in changed_stems:
            old_targets(stem)
            affected.add(stem)
            cands = sorted(candidates.get(stem, []))
            parsed: list[tuple[Path, NoteRecord]] = []
            for walked in cands:
                record = parse_note_record(walked, vault)
                if record is not None:
                    parsed.append((walked, record))
            conn.execute("DELETE FROM note_variants WHERE stem = ?", (stem,))
            if not parsed:
                conn.execute("DELETE FROM note_index WHERE stem = ?", (stem,))
                continue
            # Winner = the LAST parseable file in path order (the full
            # rebuild's INSERT OR REPLACE resolves collisions the same way:
            # db_rows arrive in sorted-walk order and the last row per stem
            # wins). The earlier parseable files land in note_variants so
            # docs stay per-file complete.
            winner_path, record = parsed[-1]
            for walked, losing in parsed[:-1]:
                conn.execute(
                    "INSERT OR REPLACE INTO note_variants (path, stem, folder,"
                    " title, summary, tags, mtime, is_stale) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(walked),
                        stem,
                        losing.folder,
                        losing.title,
                        losing.summary,
                        ", ".join(sorted(_normalize_tag_tokens(losing.tags))),
                        losing.mtime,
                        1 if losing.mtime < stale_cutoff_ts else 0,
                    ),
                )
            rows, _folders, _stale = _build_note_db_rows(
                {
                    winner_path: (
                        record.content,
                        record.frontmatter,
                        record.title,
                        record.summary,
                        record.folder,
                        record.mtime,
                        record.tags,
                    )
                },
                {stem: (record.mtime, record.related_stems)},
                {stem: 0},
                {stem: []},
                stale_cutoff_ts,
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO note_index (
                    stem, path, folder, title, summary, tags, note_type,
                    project, confidence, mtime, related, is_stale,
                    incoming_links, date, prompt_version, incoming_stems, status
                ) VALUES (
                    :stem, :path, :folder, :title, :summary, :tags, :note_type,
                    :project, :confidence, :mtime, :related, :is_stale,
                    :incoming_links, :date, :prompt_version, :incoming_stems,
                    :status
                )
                """,
                rows[0]._asdict(),
            )
            affected.update(record.related_stems)

        for note in diff.touched:
            key = _safe_state_key(vault, note)
            if key is None:
                continue
            try:
                mtime = note.stat().st_mtime
            except OSError:
                continue
            conn.execute(
                "UPDATE index_state SET mtime = ?, indexed_at = ? WHERE path = ?",
                (mtime, now, key),
            )

        if affected:
            # Mirrors the full rebuild: the stem set is deduplicated while the
            # link count keeps one per occurrence (repeated related entries).
            incoming: dict[str, set[str]] = {}
            link_counts: dict[str, int] = {}
            for stem, related in conn.execute("SELECT stem, related FROM note_index"):
                for target in parse_related_stems(related or ""):
                    if target in affected:
                        incoming.setdefault(target, set()).add(stem)
                        link_counts[target] = link_counts.get(target, 0) + 1
            for stem in affected:
                row = conn.execute(
                    "SELECT mtime FROM note_index WHERE stem = ?", (stem,)
                ).fetchone()
                if row is None:
                    continue
                sources = sorted(incoming.get(stem, ()))
                count = link_counts.get(stem, 0)
                stale_val = (
                    1 if (not count and (row[0] or 0.0) < stale_cutoff_ts) else 0
                )
                conn.execute(
                    "UPDATE note_index SET incoming_stems = ?, incoming_links = ?,"
                    " is_stale = ? WHERE stem = ?",
                    (json.dumps(sources), count, stale_val, stem),
                )
                # Variants share the stem's incoming-link count but carry
                # their own mtime, mirroring the parse path's per-file
                # staleness (stem-shared count, per-file cutoff comparison).
                conn.execute(
                    "UPDATE note_variants SET is_stale = CASE WHEN ? = 1"
                    " AND mtime < ? THEN 1 ELSE 0 END WHERE stem = ?",
                    (1 if not count else 0, stale_cutoff_ts, stem),
                )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return IncrementalResult(changed=changed, fallback_reason=None)
