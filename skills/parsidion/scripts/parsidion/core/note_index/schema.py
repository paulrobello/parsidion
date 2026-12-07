"""Schema DDL (``note_index``, ``note_variants``, ``index_state``) and the single ``note_index`` writer.

Part of the ``core.note_index`` package (QA-304); the package ``__init__``
re-exports the public surface.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from ..vault_path import get_embeddings_db_path
from .rows import NoteEntry


def ensure_note_index_schema(conn: sqlite3.Connection) -> None:
    """Create the note_index table and indexes if they don't exist.

    Also idempotently adds the ``date`` column to databases created before
    Phase 2 of the memory-enhancements plan (point-in-time search support).

    Args:
        conn: An open sqlite3.Connection (caller sets WAL mode).
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS note_index (
            stem           TEXT    NOT NULL PRIMARY KEY,
            path           TEXT    NOT NULL,
            folder         TEXT    NOT NULL DEFAULT '',
            title          TEXT    NOT NULL DEFAULT '',
            summary        TEXT    NOT NULL DEFAULT '',
            tags           TEXT    NOT NULL DEFAULT '',
            note_type      TEXT    NOT NULL DEFAULT '',
            project        TEXT    NOT NULL DEFAULT '',
            confidence     TEXT    NOT NULL DEFAULT '',
            mtime          REAL    NOT NULL DEFAULT 0.0,
            related        TEXT    NOT NULL DEFAULT '',
            is_stale       INTEGER NOT NULL DEFAULT 0,
            incoming_links INTEGER NOT NULL DEFAULT 0,
            date           TEXT    NOT NULL DEFAULT '',
            prompt_version TEXT    NOT NULL DEFAULT '',
            incoming_stems TEXT    NOT NULL DEFAULT '',
            status         TEXT    NOT NULL DEFAULT 'live'
        )
        """
    )
    # Migration: add date column to pre-existing databases (CREATE IF NOT EXISTS
    # does not add columns to an already-present table).
    cols = {row[1] for row in conn.execute("PRAGMA table_info(note_index)")}
    if "date" not in cols:
        conn.execute("ALTER TABLE note_index ADD COLUMN date TEXT NOT NULL DEFAULT ''")
    # Supersession (note retirement): status column; pre-existing rows are
    # 'live' by definition (an unmarked note was never retired).
    if "status" not in cols:
        conn.execute(
            "ALTER TABLE note_index ADD COLUMN status TEXT NOT NULL DEFAULT 'live'"
        )
    # ENH-008 Step 3: prompt_version column for slicing note quality by the
    # prompt that produced each AI-generated note.
    if "prompt_version" not in cols:
        conn.execute(
            "ALTER TABLE note_index ADD COLUMN prompt_version TEXT NOT NULL DEFAULT ''"
        )
    # ENH-021: incoming_stems column -- the reverse-link adjacency (JSON array
    # of source stems), inverted from every note's outgoing ``related`` links
    # at index time. Empty on pre-ENH-021 rows until the next full rebuild;
    # readers treat empty as "not populated" and fall back to deriving the
    # inversion from ``related`` (see SessionIndexSnapshot).
    if "incoming_stems" not in cols:
        conn.execute(
            "ALTER TABLE note_index ADD COLUMN incoming_stems TEXT NOT NULL DEFAULT ''"
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ni_folder    ON note_index(folder)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ni_note_type ON note_index(note_type)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ni_project   ON note_index(project)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ni_mtime     ON note_index(mtime DESC)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ni_tags      ON note_index(tags)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ni_date      ON note_index(date)")
    conn.commit()


def _write_note_index_to_db(
    db_rows: list[NoteEntry], current_stems: set[str], vault: Path
) -> bool:
    """Write per-note metadata rows to the note_index table in embeddings.db.

    No-op if the DB file does not exist. Errors are printed to stderr so DB
    failures are visible without crashing the indexer. This is the single
    writer used by both the full and incremental paths.

    Args:
        db_rows: List of NoteEntry records to upsert into note_index.
        current_stems: Set of stems currently in the vault (used to prune deleted notes).
        vault: Path to the vault directory.

    Returns:
        True when the write committed or the DB is absent (nothing to
        write), False when it failed (callers must not record the index as
        up to date).
    """
    db_path = get_embeddings_db_path(vault=vault)
    if not db_path.exists():
        return True

    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA journal_mode=WAL")
        ensure_note_index_schema(conn)
        ensure_note_variants_schema(conn)

        conn.executemany(
            """
            INSERT INTO note_index (
                stem, path, folder, title, summary, tags, note_type,
                project, confidence, mtime, related, is_stale, incoming_links, date, prompt_version,
                incoming_stems, status
            ) VALUES (
                :stem, :path, :folder, :title, :summary, :tags, :note_type,
                :project, :confidence, :mtime, :related, :is_stale, :incoming_links, :date, :prompt_version,
                :incoming_stems, :status
            )
            ON CONFLICT(stem) DO UPDATE SET
                path=excluded.path,
                folder=excluded.folder,
                title=excluded.title,
                summary=excluded.summary,
                tags=excluded.tags,
                note_type=excluded.note_type,
                project=excluded.project,
                confidence=excluded.confidence,
                mtime=excluded.mtime,
                related=excluded.related,
                is_stale=excluded.is_stale,
                incoming_links=excluded.incoming_links,
                date=excluded.date,
                prompt_version=excluded.prompt_version,
                incoming_stems=excluded.incoming_stems,
                status=excluded.status
            """,
            [row._asdict() for row in db_rows],
        )

        # Per-FILE doc rows: note_index keeps one winner per stem, so the
        # non-winner rows (same stem, other paths) land in note_variants --
        # the docs read the union and stay per-file complete. The winner is
        # the LAST row per stem in *rows order* (INSERT OR REPLACE above
        # resolves stem collisions the same way).
        last_by_stem: dict[str, int] = {}
        for idx, row in enumerate(db_rows):
            last_by_stem[row.stem] = idx
        conn.execute("DELETE FROM note_variants")
        conn.executemany(
            "INSERT OR REPLACE INTO note_variants (path, stem, folder, title,"
            " summary, tags, mtime, is_stale) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    row.path,
                    row.stem,
                    row.folder,
                    row.title,
                    row.summary,
                    row.tags,
                    row.mtime,
                    row.is_stale,
                )
                for idx, row in enumerate(db_rows)
                if idx != last_by_stem[row.stem]
            ],
        )

        # Prune rows for notes that no longer exist in the vault
        db_stems = conn.execute("SELECT stem FROM note_index").fetchall()
        stale = [(row[0],) for row in db_stems if row[0] not in current_stems]
        if stale:
            conn.executemany("DELETE FROM note_index WHERE stem = ?", stale)

        conn.commit()
    except sqlite3.Error as exc:
        print(f"update_index DB error: {exc}", file=sys.stderr)
        if conn is not None:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        return False
    finally:
        if conn is not None:
            conn.close()
    return True


def ensure_note_variants_schema(conn: sqlite3.Connection) -> None:
    """Create the ``note_variants`` table if it doesn't exist.

    ``note_index`` is stem-keyed: when two note files share a stem the table
    keeps only the walk-order winner's row. The generated docs, however, are
    per-FILE (every file gets a manifest entry, tags in the cloud, a recent
    slot), so the non-winner files are carried here, keyed by path. Written
    by the full write and the incremental apply; read by
    ``core.note_docs.load_note_index_rows``. A table added by this change
    pair (docs-from-rows); readers treat absence as "no variants recorded".
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS note_variants (
            path     TEXT    NOT NULL PRIMARY KEY,
            stem     TEXT    NOT NULL,
            folder   TEXT    NOT NULL DEFAULT '',
            title    TEXT    NOT NULL DEFAULT '',
            summary  TEXT    NOT NULL DEFAULT '',
            tags     TEXT    NOT NULL DEFAULT '',
            mtime    REAL    NOT NULL DEFAULT 0.0,
            is_stale INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_nv_stem ON note_variants(stem)")
    conn.commit()


def ensure_index_state_table(conn: sqlite3.Connection) -> None:
    """Create the ``index_state`` change-detection table if it doesn't exist.

    One row per indexed note path: the mtime and sha256 recorded when the note
    was last indexed (ENH-067). Rows are written by the incremental apply
    step; this module only creates the table and reads it.

    Args:
        conn: An open sqlite3.Connection (caller sets WAL mode).
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS index_state (
            path       TEXT PRIMARY KEY,
            mtime      REAL,
            sha256     TEXT,
            indexed_at REAL
        )
        """
    )
    conn.commit()
