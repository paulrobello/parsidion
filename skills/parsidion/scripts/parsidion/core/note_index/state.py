"""ENH-067 change detection: ``index_state`` diffing, schema/exclude-dir markers and the state snapshot/seed helpers.

Part of the ``core.note_index`` package (QA-304); the package ``__init__``
re-exports the public surface.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from ..vault_path import EXCLUDE_DIRS, get_embeddings_db_path
from .schema import ensure_index_state_table


@dataclass
class ChangedSet:
    """Notes that differ from the recorded ``index_state`` (ENH-067)."""

    added: list[Path] = field(default_factory=list)
    modified: list[Path] = field(default_factory=list)
    deleted: list[Path] = field(default_factory=list)
    # mtime changed but sha256 did not: no reindex, only a stored-mtime refresh.
    touched: list[Path] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.added or self.modified or self.deleted)


def _state_key(vault: Path, note_path: Path) -> str:
    """Return the ``index_state.path`` key for a note: vault-relative, POSIX.

    The single key form for reading and writing ``index_state``, independent
    of how the vault root was spelled (relative, absolute, symlinked).

    Args:
        vault: Vault root.
        note_path: A note path, absolute or already vault-relative.
    """
    note_path = Path(note_path)
    if not note_path.is_absolute():
        return note_path.as_posix()
    for root in (Path(vault).absolute(), Path(vault).resolve()):
        try:
            return note_path.relative_to(root).as_posix()
        except ValueError:
            continue
    return note_path.resolve().relative_to(Path(vault).resolve()).as_posix()


def _sha256_file(path: Path) -> str | None:
    """Return the hex sha256 of *path*, or None when it cannot be read."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def diff_changed_notes(vault: Path, notes: list[Path] | None = None) -> ChangedSet:
    """Diff the vault's notes against the recorded ``index_state``.

    Walks the vault with the indexer's own traversal rules (EXCLUDE_DIRS,
    root CLAUDE.md/TAGS.md, MANIFEST.md, symlink guard). A note absent from
    ``index_state`` is *added*. A note whose mtime differs from the stored one
    is hashed and reported *modified* only when its sha256 also differs, so a
    ``touch`` is not a change. A stored path missing from the walk is
    *deleted*. Same-mtime content edits are invisible (mtime gating is
    inherent to this design). Keys are vault-relative via :func:`_state_key`;
    returned paths are absolute under *vault*. Read-only: never creates or writes the database. A missing
    database or table means nothing is recorded, so every note is *added*.

    Args:
        vault: Vault root.
        notes: Optional pre-walked note list (e.g. shared with a doc render
            that needs the same walk); None walks the vault.
    """
    # Lazy import: vault_index imports this module, and owns the walk rules.
    from ..vault_index import _walk_vault_notes

    stored: dict[str, tuple[float | None, str | None]] = {}
    db_path = get_embeddings_db_path(vault)
    if db_path.is_file():
        conn = sqlite3.connect(str(db_path))
        try:
            for path, mtime, sha in conn.execute(
                "SELECT path, mtime, sha256 FROM index_state"
            ):
                stored[path] = (mtime, sha)
        except sqlite3.OperationalError:
            pass  # table not created yet
        finally:
            conn.close()

    root = Path(vault).absolute()
    changes = ChangedSet()
    seen: set[str] = set()
    for note in (
        sorted(notes) if notes is not None else sorted(_walk_vault_notes(vault))
    ):
        key = _state_key(vault, note)
        note = root / key
        seen.add(key)
        row = stored.get(key)
        if row is None:
            changes.added.append(note)
            continue
        try:
            mtime = note.stat().st_mtime
        except OSError:
            continue
        if mtime == row[0]:
            continue
        if _sha256_file(note) != row[1]:
            changes.modified.append(note)
        else:
            changes.touched.append(note)
    changes.deleted = [root / p for p in sorted(stored) if p not in seen]
    return changes


def _safe_state_key(vault: Path, note_path: Path) -> str | None:
    """Return the vault-relative key for *note_path*, or None when unsafe.

    SEC-005: keys and paths that originate in (or round-trip through) the
    database must stay inside the vault; anything else is refused.
    """
    try:
        key = _state_key(vault, note_path)
    except ValueError:
        return None
    parts = Path(key).parts
    if not parts or Path(key).is_absolute() or ".." in parts:
        return None
    return key


# Bumped when the index_state / incremental-apply contract changes in a way
# old rows cannot be trusted across; a stored mismatch forces a full rebuild.
INDEX_STATE_SCHEMA_MARKER = "1"


# Set when the incremental contract gains a data source the docs read but a
# pre-change database cannot be trusted to hold (``note_variants``). Stored
# markers missing this key force one full rebuild so the table populates --
# the ENH-067 self-heal convention, without bumping the schema marker itself.
VARIANTS_MARKER = "1"


def _ensure_state_meta(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS index_state_meta (key TEXT PRIMARY KEY, value TEXT)"
    )
    conn.commit()


def _current_markers() -> dict[str, str]:
    return {
        "schema": INDEX_STATE_SCHEMA_MARKER,
        "exclude_dirs": json.dumps(sorted(EXCLUDE_DIRS)),
        "variants": VARIANTS_MARKER,
    }


def _fallback_reason(conn: sqlite3.Connection) -> str | None:
    """Return why the incremental path cannot be trusted, or None when it can.

    Triggers: unreadable or garbage ``index_state`` rows, a populated
    ``note_index`` with no recorded ``index_state`` (first run after upgrade),
    a schema-marker mismatch, or an ``EXCLUDE_DIRS`` change since the markers
    were stored (the stored diff baseline then covers a different note set).
    """
    try:
        (bad,) = conn.execute(
            "SELECT COUNT(*) FROM index_state WHERE typeof(path) != 'text'"
            " OR typeof(mtime) NOT IN ('real', 'integer')"
            " OR typeof(sha256) != 'text'"
        ).fetchone()
        (state_rows,) = conn.execute("SELECT COUNT(*) FROM index_state").fetchone()
        (index_rows,) = conn.execute("SELECT COUNT(*) FROM note_index").fetchone()
        markers = dict(conn.execute("SELECT key, value FROM index_state_meta"))
    except sqlite3.DatabaseError:
        return "index_state_corrupt"
    if bad:
        return "index_state_corrupt"
    if not state_rows and index_rows:
        return "index_state_missing"
    current = _current_markers()
    if markers.get("schema", current["schema"]) != current["schema"]:
        return "schema_marker_mismatch"
    # A populated note_index without the variants marker is a pre-variants
    # database: the per-FILE doc rows do not exist yet, so one full rebuild
    # populates them. A fresh (empty) database needs no migration -- the
    # apply step writes variants as it writes changed stems.
    if index_rows and markers.get("variants", "") != VARIANTS_MARKER:
        return "variants_missing"
    if markers.get("exclude_dirs", current["exclude_dirs"]) != current["exclude_dirs"]:
        return "exclude_dirs_changed"
    return None


def snapshot_index_state(vault: Path) -> list[tuple[str, float, str]]:
    """Record ``(key, mtime, sha256)`` for every note the indexer walks.

    Taken *before* a full rebuild reads the notes, so a note edited during
    the rebuild shows up as changed on the next incremental run instead of
    being recorded as already indexed.
    """
    from ..vault_index import _walk_vault_notes

    out: list[tuple[str, float, str]] = []
    for note in sorted(_walk_vault_notes(vault)):
        key = _safe_state_key(vault, note)
        sha = _sha256_file(note)
        if key is None or sha is None:
            continue
        try:
            out.append((key, note.stat().st_mtime, sha))
        except OSError:
            continue
    return out


def seed_index_state(
    conn: sqlite3.Connection, snapshot: list[tuple[str, float, str]]
) -> None:
    """Replace ``index_state`` and its markers with *snapshot* in one transaction."""
    import time

    ensure_index_state_table(conn)
    _ensure_state_meta(conn)
    now = time.time()
    conn.execute("BEGIN")
    try:
        conn.execute("DELETE FROM index_state")
        conn.executemany(
            "INSERT INTO index_state VALUES (?, ?, ?, ?)",
            [(k, m, h, now) for k, m, h in snapshot],
        )
        conn.execute("DELETE FROM index_state_meta")
        conn.executemany(
            "INSERT INTO index_state_meta VALUES (?, ?)", _current_markers().items()
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
