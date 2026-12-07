#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = [
#   "fastembed>=0.6.0,<1.0",
#   "sqlite-vec>=0.1.6,<1.0",
# ]
# ///
"""Build (or update) the semantic search index for Parsidion vault.

Creates <resolved vault>/embeddings.db with cosine-similarity vectors for every
vault note. Uses BAAI/bge-small-en-v1.5 (384-dim, ~67 MB ONNX, CPU-only).

Since ENH-022 every vector is dual-written into a ``note_vec`` vec0 virtual
table (cosine-distance KNN mirror of ``note_embeddings``, which is kept as-is
for one release so old readers keep working).

Usage:
    uv run build_embeddings.py              # full rebuild
    uv run build_embeddings.py --incremental  # update only changed / new notes
    uv run build_embeddings.py --dry-run    # preview without writing
    uv run build_embeddings.py --model <id> # use a different fastembed model
"""

import argparse
import sqlite3
import struct
import sys
import time
from pathlib import Path

# QA-009: guard the optional-dependency imports so a user without the
# `search` extra sees an actionable error rather than a raw traceback.
# Matches the pattern in vault_search.py:64-71.
try:
    from fastembed import TextEmbedding  # type: ignore[import-untyped]
except ImportError:
    print(
        "build_embeddings: required extra 'search' is not installed.\n"
        "  Fix: uv tool install --editable '.[search]'\n"
        "  (or: uv run --with fastembed --with sqlite-vec build_embeddings.py)",
        file=sys.stderr,
    )
    sys.exit(1)

import parsidion.core.vault_config as vault_config
import parsidion.core.vault_fs as vault_fs
import parsidion.core.vault_index as vault_index
import parsidion.core.vault_path as vault_path
from parsidion.core.vault_path import (
    get_embeddings_db_path,
    resolve_vault,
    active_vault_scope,
)
import parsidion.core.vault_metrics as vault_metrics

_DEFAULT_MODEL: str = "BAAI/bge-small-en-v1.5"
_EMBED_DIM: int = 384
_MAX_TEXT_CHARS: int = 1500  # ~400 tokens for bge-small

# ENH-022: embeddings DB layout version, stamped into PRAGMA user_version
# (the same role GRAPH_SCHEMA_VERSION in build_graph.py plays for graph.json).
# 0 = pre-ENH-022 DB: plain note_embeddings rows, no ANN mirror. 2 = the
# note_vec vec0 KNN mirror is dual-written alongside note_embeddings. The
# query path gates on note_vec actually being present and row-count-synced,
# so this marker is a migration/debug signal, not a load-bearing gate.
EMBEDDINGS_SCHEMA_VERSION: int = 2


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------


def open_embeddings_db(db_path: Path) -> sqlite3.Connection:
    """Open (or create) the embeddings database for writing, with schema bootstrapped.

    QA-109: schema-bootstrap wrapper, deliberately *not* named ``open_db`` —
    that name belongs to the semantically different read-only connector in
    ``parsidion.core.vault_metrics``. The sqlite-vec loading itself is the canonical
    QA-017 connector; only WAL mode and the note_embeddings / note_index DDL
    live here.

    Args:
        db_path: Path to the SQLite database file.

    Returns:
        An open sqlite3.Connection with WAL mode and the note_embeddings table
        already created.
    """
    conn = vault_metrics.connect_with_vec(db_path)

    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS note_embeddings (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            stem      TEXT    NOT NULL UNIQUE,
            path      TEXT    NOT NULL,
            folder    TEXT    NOT NULL DEFAULT '',
            title     TEXT    NOT NULL DEFAULT '',
            tags      TEXT    NOT NULL DEFAULT '',
            mtime     REAL    NOT NULL DEFAULT 0.0,
            embedding BLOB    NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stem ON note_embeddings(stem)")
    conn.commit()
    vault_index.ensure_note_index_schema(conn)
    ensure_note_vec_schema(conn)
    return conn


# ---------------------------------------------------------------------------
# ENH-022: note_vec vec0 KNN mirror
# ---------------------------------------------------------------------------

# Set when the loaded sqlite-vec runtime cannot provide the vec0 module
# (broken or ancient extension). The mirror is an acceleration, not a
# correctness requirement: once disabled, every mirror write in this process
# is skipped and search serves from the exact scan.
_note_vec_unavailable = False


def _note_vec_exists(conn: sqlite3.Connection) -> bool:
    """Return True when the note_vec virtual table exists."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'note_vec'"
    ).fetchone()
    return row is not None


def _note_vec_dim(conn: sqlite3.Connection) -> int | None:
    """Return the float dimension stored in note_vec rows, or None if empty."""
    row = conn.execute("SELECT embedding FROM note_vec LIMIT 1").fetchone()
    if row is None or not row[0]:
        return None
    return len(row[0]) // 4


def _create_note_vec(conn: sqlite3.Connection, dim: int) -> None:
    """Create the vec0 KNN mirror at *dim* (cosine distance, to match the
    exact scan's ``vec_distance_cosine`` scoring).

    A sqlite3.Error here disables the mirror for the rest of the process
    rather than failing the build.
    """
    global _note_vec_unavailable
    try:
        conn.execute(
            f"CREATE VIRTUAL TABLE note_vec USING "
            f"vec0(embedding float[{dim}] distance_metric=cosine)"
        )
    except sqlite3.Error as exc:
        _note_vec_unavailable = True
        print(
            f"build_embeddings: vec0 unavailable ({exc}) — KNN mirror "
            "skipped; search will use the exact scan.",
            file=sys.stderr,
        )


def ensure_note_vec_schema(conn: sqlite3.Connection) -> None:
    """Create/backfill the note_vec vec0 KNN mirror (ENH-022).

    Idempotent upgrade step, run whenever the DB is opened for writing:

    - no stored embeddings yet (fresh DB) → no-op; ``embed_and_write``
      creates the table at first write, where the model's vector dimension
      is known.
    - stored embeddings but no note_vec (pre-ENH-022 DB) → create the vec0
      table at the stored dimension and backfill every row, so one build
      run upgrades an old DB without re-embedding anything.
    - note_vec whose dimension disagrees with the stored rows (model
      switched without a rebuild) → drop and recreate at the stored
      dimension, then backfill.

    Mirrored rows keep note_embeddings' ``id`` as their rowid so the KNN
    query can join straight back to the metadata columns. Stamps
    EMBEDDINGS_SCHEMA_VERSION into PRAGMA user_version once the mirror is
    in place.
    """
    if _note_vec_unavailable:
        return
    probe = conn.execute("SELECT embedding FROM note_embeddings LIMIT 1").fetchone()
    if probe is None or not probe[0]:
        return
    dim = len(probe[0]) // 4

    exists = _note_vec_exists(conn)
    # An empty note_vec carries no discoverable dimension, so it is recreated
    # too — dropping an empty table loses nothing and guarantees the
    # backfill below inserts into a dim-matched table.
    recreate = exists and _note_vec_dim(conn) != dim

    with conn:
        if recreate:
            conn.execute("DROP TABLE note_vec")
        if recreate or not exists:
            _create_note_vec(conn, dim)
        if not _note_vec_exists(conn):
            return  # creation failed (vec0 unavailable) — mirror skipped
        missing = conn.execute(
            "SELECT ne.id, ne.embedding FROM note_embeddings ne "
            "WHERE ne.id NOT IN (SELECT rowid FROM note_vec)"
        ).fetchall()
        if missing:
            conn.executemany(
                "INSERT INTO note_vec(rowid, embedding) VALUES (?, ?)", missing
            )
    conn.execute(f"PRAGMA user_version = {EMBEDDINGS_SCHEMA_VERSION}")


def build_embed_text(title: str, tags_str: str, body: str) -> str:
    """Concatenate title, tags, and body for embedding, truncated to _MAX_TEXT_CHARS.

    Args:
        title: Note title (from first # heading or filename stem).
        tags_str: Comma-separated tag string.
        body: Note body (after frontmatter).

    Returns:
        Text ready for embedding, truncated to _MAX_TEXT_CHARS characters.
    """
    text = f"{title}\n{tags_str}\n{body}"
    return text[:_MAX_TEXT_CHARS]


def get_stored_mtimes(conn: sqlite3.Connection) -> dict[str, float]:
    """Return a dict mapping note stem → stored mtime from the database.

    Args:
        conn: Open database connection.

    Returns:
        Dict of {stem: mtime} for all rows in note_embeddings.
    """
    cursor = conn.execute("SELECT stem, mtime FROM note_embeddings")
    return {row[0]: row[1] for row in cursor.fetchall()}


# ---------------------------------------------------------------------------
# Embedding helpers
# ---------------------------------------------------------------------------


def _pack_vector(vec: list[float]) -> bytes:
    """Pack a float32 vector as a BLOB for sqlite-vec storage.

    Args:
        vec: List of float values.

    Returns:
        Packed binary representation.
    """
    return struct.pack(f"{len(vec)}f", *vec)


def _note_title(note_path: Path, content: str) -> str:
    """Extract note title from first # heading, falling back to filename stem.

    Delegates to ``parsidion.core.vault_index.extract_title`` — the canonical implementation.
    See ARC-009.

    Args:
        note_path: Path to the note file.
        content: Full note content.

    Returns:
        Title string.
    """
    return vault_index.extract_title(content, note_path.stem)


def embed_and_write(
    notes_to_embed: list[tuple[Path, str, str]],
    model_name: str,
    conn: sqlite3.Connection,
    dry_run: bool,
    vault_root: Path,
    clear_existing: bool = False,
) -> int:
    """Embed a batch of notes and write them to the database.

    Args:
        notes_to_embed: List of (note_path, stem, embed_text) tuples.
        model_name: fastembed model ID to use.
        conn: Open database connection.
        dry_run: If True, print actions without writing.
        vault_root: Vault the notes belong to (folder column derivation).
        clear_existing: If True, delete all existing rows in the same
            transaction as the inserts (used by full rebuild).

    Returns:
        Number of records written (0 in dry_run mode).
    """
    if not notes_to_embed:
        if clear_existing and not dry_run:
            with conn:
                conn.execute("DELETE FROM note_embeddings")
                if _note_vec_exists(conn):
                    conn.execute("DELETE FROM note_vec")
        return 0

    if dry_run:
        print(f"[dry-run] Would embed {len(notes_to_embed)} notes with {model_name}")
        return 0

    # Load the model and embed BEFORE any destructive write: the first model
    # load is a network fetch that can fail, and a failure here must not
    # leave the index emptied by a preceding DELETE.
    texts = [t for _, _, t in notes_to_embed]
    model = TextEmbedding(model_name=model_name)
    vectors = list(model.embed(texts))
    vec_dim = len(next(iter(vectors)))

    with conn:
        _ensure_note_vec_for_write(conn, vec_dim)
        if clear_existing:
            conn.execute("DELETE FROM note_embeddings")
            if _note_vec_exists(conn):
                conn.execute("DELETE FROM note_vec")
        written_stems: list[str] = []
        for (note_path, stem, _), vec in zip(notes_to_embed, vectors, strict=False):
            try:
                content = note_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue

            fm = vault_index.parse_frontmatter(content)
            tags = fm.get("tags", [])
            if isinstance(tags, str):
                tags = [tags]
            # ARC-004: canonical tag format is ", ".join(sorted(tags)) — sorted
            # alphabetically with a single space after each comma.  Matches the
            # format written by update_index.py for consistent LIKE matching.
            tags_str = ", ".join(sorted(str(t) for t in tags)) if tags else ""
            title = _note_title(note_path, content)
            folder = note_path.parent.name if note_path.parent != vault_root else ""
            try:
                mtime = note_path.stat().st_mtime
            except OSError:
                mtime = 0.0

            blob = _pack_vector(list(vec))

            conn.execute(
                """
                INSERT INTO note_embeddings (stem, path, folder, title, tags, mtime, embedding)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(stem) DO UPDATE SET
                    path=excluded.path,
                    folder=excluded.folder,
                    title=excluded.title,
                    tags=excluded.tags,
                    mtime=excluded.mtime,
                    embedding=excluded.embedding
                """,
                (stem, str(note_path), folder, title, tags_str, mtime, blob),
            )
            written_stems.append(stem)

        _sync_note_vec_stems(conn, written_stems)

    if not _note_vec_unavailable:
        conn.execute(f"PRAGMA user_version = {EMBEDDINGS_SCHEMA_VERSION}")
    return len(notes_to_embed)


def _ensure_note_vec_for_write(conn: sqlite3.Connection, dim: int) -> None:
    """Make note_vec exist at *dim* before a write pass (ENH-022).

    Creates the table when absent. When present with any other dimension —
    including the undiscoverable dimension of an empty table — drops and
    recreates at *dim*: the stored note_embeddings rows are stale for the
    new model either way, and the query path falls back to the exact scan
    until the rows are rebuilt.
    """
    if _note_vec_unavailable:
        return
    if not _note_vec_exists(conn):
        _create_note_vec(conn, dim)
        return
    if _note_vec_dim(conn) != dim:
        conn.execute("DROP TABLE note_vec")
        _create_note_vec(conn, dim)


def _sync_note_vec_stems(conn: sqlite3.Connection, stems: list[str]) -> None:
    """Mirror the note_embeddings rows for *stems* into note_vec (ENH-022).

    Point-deletes then re-inserts by rowid, so both an upsert that kept a
    stale id and a fresh AUTOINCREMENT id land on the current vector.
    Chunked to stay under SQLite's 999 host-parameter limit on very large
    incremental batches.
    """
    if _note_vec_unavailable or not _note_vec_exists(conn):
        return
    chunk_size = 400
    for start in range(0, len(stems), chunk_size):
        chunk = stems[start : start + chunk_size]
        marks = ",".join("?" * len(chunk))
        conn.execute(
            f"DELETE FROM note_vec WHERE rowid IN "
            f"(SELECT id FROM note_embeddings WHERE stem IN ({marks}))",
            chunk,
        )
        pairs = conn.execute(
            f"SELECT id, embedding FROM note_embeddings WHERE stem IN ({marks})",
            chunk,
        ).fetchall()
        conn.executemany("INSERT INTO note_vec(rowid, embedding) VALUES (?, ?)", pairs)


# ---------------------------------------------------------------------------
# Build modes
# ---------------------------------------------------------------------------


def _collect_notes() -> list[tuple[Path, str, str]]:
    """Collect all vault notes and build their embed texts.

    Returns:
        List of (note_path, stem, embed_text) tuples.
    """
    results: list[tuple[Path, str, str]] = []
    for note_path in vault_index.all_vault_notes_walk():
        try:
            content = note_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        fm = vault_index.parse_frontmatter(content)
        tags = fm.get("tags", [])
        if isinstance(tags, str):
            tags = [tags]
        # ARC-004: canonical tag format is ", ".join(sorted(tags))
        tags_str = ", ".join(sorted(str(t) for t in tags)) if tags else ""
        title = _note_title(note_path, content)
        body = vault_index.get_body(content)
        embed_text = build_embed_text(title, tags_str, body)
        results.append((note_path, note_path.stem, embed_text))

    return results


def full_rebuild(vault_root: Path, model_name: str, dry_run: bool) -> None:
    """Delete all existing embeddings and re-embed every note from scratch.

    Args:
        vault_root: Path to the vault root directory.
        model_name: fastembed model ID to use.
        dry_run: If True, print actions without writing.
    """
    db_path = vault_path.get_embeddings_db_path(vault=vault_root)
    notes = _collect_notes()

    if dry_run:
        print(f"[dry-run] Would DELETE all rows and re-embed {len(notes)} notes")
        print(f"[dry-run] DB path: {db_path}")
        return

    conn = open_embeddings_db(db_path)
    # The DELETE happens inside embed_and_write's transaction, after the
    # embedding model has loaded, so a model-load/network failure cannot
    # leave the semantic index permanently empty.
    written = embed_and_write(
        notes,
        model_name,
        conn,
        dry_run=False,
        vault_root=vault_root,
        clear_existing=True,
    )
    conn.close()
    print(f"Full rebuild: embedded {written} notes")


def incremental_update(vault_root: Path, model_name: str, dry_run: bool) -> None:
    """Embed only new or changed notes; delete embeddings for removed notes.

    Args:
        vault_root: Path to the vault root directory.
        model_name: fastembed model ID to use.
        dry_run: If True, print actions without writing.
    """
    db_path = vault_path.get_embeddings_db_path(vault=vault_root)

    if not db_path.exists():
        print("No embeddings.db found — running full rebuild instead.")
        full_rebuild(vault_root, model_name, dry_run)
        return

    conn = open_embeddings_db(db_path)
    stored = get_stored_mtimes(conn)

    current_notes = vault_index.all_vault_notes_walk()
    current_stems = {n.stem for n in current_notes}

    # Deleted notes
    deleted_stems = [s for s in stored if s not in current_stems]
    if deleted_stems and not dry_run:
        with conn:
            # ENH-022: drop the mirrored vec0 rows before their metadata
            # goes, so the two representations stay row-count-synced.
            if _note_vec_exists(conn):
                conn.executemany(
                    "DELETE FROM note_vec WHERE rowid IN "
                    "(SELECT id FROM note_embeddings WHERE stem = ?)",
                    [(s,) for s in deleted_stems],
                )
            conn.executemany(
                "DELETE FROM note_embeddings WHERE stem = ?",
                [(s,) for s in deleted_stems],
            )
    elif deleted_stems and dry_run:
        print(f"[dry-run] Would delete {len(deleted_stems)} removed notes")

    # New or changed notes
    to_embed: list[tuple[Path, str, str]] = []
    for note_path in current_notes:
        try:
            mtime = note_path.stat().st_mtime
        except OSError:
            continue

        stem = note_path.stem
        if stem not in stored or stored[stem] != mtime:
            try:
                content = note_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue

            fm = vault_index.parse_frontmatter(content)
            tags = fm.get("tags", [])
            if isinstance(tags, str):
                tags = [tags]
            # ARC-004: canonical tag format is ", ".join(sorted(tags))
            tags_str = ", ".join(sorted(str(t) for t in tags)) if tags else ""
            title = _note_title(note_path, content)
            body = vault_index.get_body(content)
            embed_text = build_embed_text(title, tags_str, body)
            to_embed.append((note_path, stem, embed_text))

    new_count = sum(1 for p, s, _ in to_embed if s not in stored)
    changed_count = sum(1 for p, s, _ in to_embed if s in stored)

    print(f"{changed_count} changed, {new_count} new, {len(deleted_stems)} deleted")

    written = embed_and_write(
        to_embed, model_name, conn, dry_run, vault_root=vault_root
    )
    conn.close()

    if not dry_run and written:
        print(f"Updated {written} notes")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Parse CLI args and run full rebuild or incremental update."""
    parser = argparse.ArgumentParser(
        description="Build or update the Parsidion vault semantic search index.",
    )
    parser.add_argument(
        "--vault",
        "-V",
        type=str,
        help="Vault name or path (default: current project-local or default vault)",
    )
    parser.add_argument(
        "--incremental",
        action="store_true",
        default=False,
        help="Update only new/changed notes instead of a full rebuild.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Preview actions without writing to disk.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Build even when embeddings.enabled is false in the vault config.",
    )
    config_model: str = vault_config.get_config("embeddings", "model", _DEFAULT_MODEL)
    parser.add_argument(
        "--model",
        default=config_model,
        metavar="MODEL",
        help=f"fastembed model ID to use (default from config: {config_model}).",
    )
    args = parser.parse_args()

    if "bge-small" in args.model.lower():
        print(
            f"Note: {args.model} downloads ~67 MB on first use "
            "(cached in ~/.cache/fastembed after that)."
        )

    # Resolve vault path first (needed for model dimension check)
    vault_path = resolve_vault(explicit=args.vault)

    # Singleton guard: an embeddings build loads a ~67 MB ONNX runtime, and
    # build_embeddings is spawned detached in the background by update_index
    # on every index rebuild. A second trigger (another hook/session, or a
    # manual run) landing while the first build still holds the runtime
    # loads a second one, and so on — concurrent builds deplete memory. Hold
    # a per-vault non-blocking lock for the life of this process so a
    # concurrent build no-ops cleanly. (embeddings.db.lock is covered by the
    # vault .gitignore "embeddings.db*" glob; flock auto-releases on exit.)
    _embed_build_lock = vault_fs.try_singleton_lock(vault_path / "embeddings.db.lock")
    if _embed_build_lock is None:
        print(
            "build_embeddings: another build is already running for this "
            "vault; skipping to avoid loading a second ONNX runtime.",
            file=sys.stderr,
        )
        return

    # If the model changed since the last build, incremental is unsafe —
    # existing vectors have a different dimension. Force full rebuild.
    db_path = get_embeddings_db_path(vault=vault_path)
    if args.incremental and db_path.exists():
        conn_check = open_embeddings_db(db_path)
        row = conn_check.execute(
            "SELECT embedding FROM note_embeddings LIMIT 1"
        ).fetchone()
        conn_check.close()
        if row is not None:
            import struct as _struct

            stored_dim = len(_struct.unpack(f"{len(row[0]) // 4}f", row[0]))
            # Load model briefly to check its output dimension
            from fastembed import TextEmbedding as _TE  # type: ignore[import-untyped]

            probe = list(_TE(model_name=args.model).embed(["probe"]))[0]
            if len(probe) != stored_dim:
                print(
                    f"Model dimension mismatch (stored={stored_dim}, "
                    f"new={len(probe)}) — forcing full rebuild."
                )
                args.incremental = False

    # ARC-001: enter the explicit-vault scope — argument-less resolve_vault()
    # calls in helper code land on the resolved vault without patching the
    # module global (branch 4 of resolve_vault reads that patch only to
    # warn). The scope flushes the config cache on both boundaries.
    with active_vault_scope(vault_path):
        # The vault post-merge hook and manual runs call this script directly,
        # bypassing update_index.py's own enabled check — enforce the config
        # here so a vault with embeddings disabled never rebuilds vectors.
        if not args.force and not vault_config.get_config(
            "embeddings", "enabled", True, vault=vault_path
        ):
            print(
                "build_embeddings: embeddings.enabled is false in this vault's "
                "config — skipping vector build (update_index.py still "
                "maintains note_index; pass --force to override)."
            )
            return
        start = time.time()
        if args.incremental:
            incremental_update(vault_path, args.model, args.dry_run)
        else:
            full_rebuild(vault_path, args.model, args.dry_run)

        elapsed = time.time() - start
        if not args.dry_run:
            print(f"Done in {elapsed:.1f}s using {args.model}")


if __name__ == "__main__":
    main()
