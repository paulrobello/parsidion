"""DB-first read surface: the shared WHERE builder, ``query_note_index`` and ``load_note_index_metadata``.

Part of the ``core.note_index`` package (QA-304); the package ``__init__``
re-exports the public surface.
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..vault_path import get_embeddings_db_path, is_path_inside_vault, resolve_vault


def _paths_from_rows(rows: list[Any], vault_root_resolved: Path) -> list[Path]:
    """Re-validate DB-derived path strings against the vault root.

    SEC-005 / SEC-130: a tampered ``embeddings.db`` can store any path string;
    never trust SQLite output. Each path must exist and resolve inside the
    vault. Follows the precedent established inline in ``query_note_index``
    (the original vault_index.py:373-420 containment guard).

    Args:
        rows: Rows from a ``SELECT path ...`` query. Each row is either a
            ``(path_str,)`` tuple/list or a bare string.
        vault_root_resolved: The resolved vault root to check containment against.

    Returns:
        List of existing, in-vault ``Path`` objects (unsorted -- caller's SQL
        determines order).
    """
    result: list[Path] = []
    for row in rows:
        path_str = row[0] if isinstance(row, (tuple, list)) else str(row)
        p = Path(path_str)
        if p.exists() and is_path_inside_vault(p, vault_root_resolved):
            result.append(p)
    return result


def _build_note_index_where(
    *,
    tag: str | None = None,
    folder: str | None = None,
    note_type: str | None = None,
    project: str | None = None,
    recent_days: int | None = None,
    changed_since: str | None = None,
    as_of: str | None = None,
    has_status: bool = True,
    include_superseded: bool = False,
) -> tuple[str, list[object]]:
    """Build the note_index metadata-filter WHERE clause (QA-009).

    The single home for the condition assembly previously duplicated
    between ``query_note_index`` here and ``cli.search.metadata.query``
    (parsight similarity 0.908). Callers keep their own SELECT lists,
    result mapping, and schema/containment guards.

    SECURITY: The SQL WHERE clause is assembled from literal condition
    fragments only -- no column names are ever derived from external input.
    All filter values are passed as bound parameters (?). Column names used
    form a static whitelist: tags, folder, note_type, project, mtime, date,
    status. Any future addition of a user-supplied column name must be added
    to this whitelist and reviewed for injection risk.

    Args:
        tag: Exact tag token to match in the comma-separated tags column.
        folder: Exact folder name to match.
        note_type: Exact note_type value to match.
        project: Exact project value to match.
        recent_days: Only return notes modified within this many days.
        changed_since: Only return notes modified on/after this ISO datetime.
        as_of: Only return notes whose frontmatter date is on/before this
            ISO date (empty dates excluded).
        include_superseded: When False (the default), retired notes
            (``status: superseded``) are excluded from every query. Pass
            True only for explicit history queries.

    Returns:
        ``(where, params)`` -- ``where`` is "" or "WHERE c1 AND c2 ...";
        ``params`` holds the bound values in placeholder order.
    """
    conditions: list[str] = []
    params: list[object] = []

    if not include_superseded and has_status:
        conditions.append("status != 'superseded'")

    if tag is not None:
        # 4-pattern exact-token match to avoid partial hits (e.g. "python"
        # must not match "python-decorator").  Tags are stored as
        # ", ".join(sorted(tags_list)) -- canonical format enforced at write
        # time in update_index.py and build_embeddings.py.  See ARC-004.
        conditions.append("(tags = ? OR tags LIKE ? OR tags LIKE ? OR tags LIKE ?)")
        params.extend([tag, f"{tag},%", f"%, {tag}", f"%, {tag},%"])

    if folder is not None:
        conditions.append("folder = ?")
        params.append(folder)

    if note_type is not None:
        conditions.append("note_type = ?")
        params.append(note_type)

    if project is not None:
        conditions.append("project = ?")
        params.append(project)

    if recent_days is not None:
        cutoff = (datetime.now() - timedelta(days=recent_days)).timestamp()
        conditions.append("mtime >= ?")
        params.append(cutoff)

    if changed_since is not None:
        cutoff = datetime.fromisoformat(changed_since).timestamp()
        conditions.append("mtime >= ?")
        params.append(cutoff)

    if as_of is not None:
        # ISO YYYY-MM-DD strings sort lexicographically; exclude empty dates.
        conditions.append("date != '' AND date <= ?")
        params.append(as_of)

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    return where, params


def _open_note_index_ro(db_path: Path) -> tuple[sqlite3.Connection, set[str]] | None:
    """Open embeddings.db read-only with the note_index table present (QA-002).

    Shared plumbing for the note_index SQL paths: existence check, read-only
    connect, table-presence check, and the PRAGMA column set. Returns None
    when the DB is absent, cannot be opened, or has no note_index table --
    callers map None to their own sentinel (None walk-fallback in
    :func:`query_note_index`, empty list in :func:`_query_note_index_results`).
    The connection is closed on every failure; the caller closes on success.
    Row factory is deliberately left unset (callers set their own).
    """
    if not db_path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.OperationalError:
        return None
    try:
        if (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='note_index'"
            ).fetchone()
            is None
        ):
            conn.close()
            return None
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(note_index)").fetchall()
        }
    except sqlite3.Error:
        conn.close()
        return None
    return conn, columns


def query_note_index(
    *,
    tag: str | None = None,
    folder: str | None = None,
    note_type: str | None = None,
    project: str | None = None,
    recent_days: int | None = None,
    limit: int = 200,
    vault: str | Path | None = None,
    include_superseded: bool = False,
) -> list[Path] | None:
    """Query the note_index table in embeddings.db for fast metadata filtering.

    Returns None (not []) if the DB is absent or the table is missing,
    signalling the caller to fall back to a file walk. An empty result set
    is returned as ``[]`` and is distinguishable from ``None`` -- this is what
    makes the DB-first ``find_notes_by_*`` fallback correct (a project with
    zero notes returns ``[]``, not the walk fallback).

    Args:
        tag: Exact tag token to match in the comma-separated tags column.
        folder: Exact folder name to match.
        note_type: Exact note_type value to match.
        project: Exact project value to match.
        recent_days: Only return notes modified within this many days.
        limit: Maximum number of results (default 200).
        vault: Optional vault path used to locate embeddings.db and to validate
            returned paths against. Defaults to resolve_vault().

    Returns:
        List of existing Paths sorted by mtime descending, or None on DB error.
    """
    if isinstance(vault, str):  # be liberal: accept str paths from callers
        vault = Path(vault)
    opened = _open_note_index_ro(get_embeddings_db_path(vault))
    if opened is None:
        return None
    conn, columns = opened

    try:
        # QA-009: shared WHERE builder (see _build_note_index_where for the
        # injection-safety contract). A pre-migration index lacks the status
        # column (ro connections cannot ALTER); the filter then drops out
        # instead of failing the whole query.
        where, params = _build_note_index_where(
            tag=tag,
            folder=folder,
            note_type=note_type,
            project=project,
            recent_days=recent_days,
            has_status="status" in columns,
            include_superseded=include_superseded,
        )
        sql = f"SELECT path FROM note_index {where} ORDER BY mtime DESC LIMIT ?"
        params.append(limit)

        rows = conn.execute(sql, params).fetchall()
        # SEC-005 / SEC-130: paths from SQLite are re-validated against the
        # vault root via _paths_from_rows -- a tampered embeddings.db cannot
        # inject reads outside the vault.
        vault_root_resolved = (vault or resolve_vault()).resolve()
        return _paths_from_rows(rows, vault_root_resolved)
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _query_note_index_results(
    *,
    tag: str | None = None,
    folder: str | None = None,
    note_type: str | None = None,
    project: str | None = None,
    recent_days: int | None = None,
    changed_since: str | None = None,
    as_of: str | None = None,
    limit: int = 50,
    vault: Path | None = None,
    include_superseded: bool = False,
) -> list[dict[str, object]]:
    """Run the note_index metadata query and return vault-search result dicts.

    QA-002: single home of the SQL previously duplicated in the search CLI's
    metadata query (now a thin delegate). Same guard semantics as
    :func:`query_note_index`
    (empty list when the DB or the note_index table is absent), plus the
    CLI-specific details that :func:`query_note_index` intentionally does
    not carry: the full result-dict projection, ``date``-column detection
    for pre-migration indexes (non-date queries omit the column; ``--as-of``
    on a stale schema warns to stderr and returns []), and supersession
    vacuous-status handling via the shared WHERE builder.
    """
    db_path = get_embeddings_db_path(vault)
    opened = _open_note_index_ro(db_path)
    if opened is None:
        return []
    conn, columns = opened
    conn.row_factory = sqlite3.Row

    try:
        # Defensive: a note_index predating the `date` migration (e.g. an
        # embeddings-disabled vault never rebuilt) lacks the column. SELECTing
        # `date` would raise OperationalError and silently return []. Detect it
        # instead: non-date queries omit the column (still work); --as-of (which
        # genuinely needs it) warns and returns [].
        has_date = "date" in columns
        if as_of is not None and not has_date:
            print(
                "note_index schema is stale (no 'date' column); "
                "run update_index.py to enable --as-of.",
                file=sys.stderr,
            )
            return []
        # Supersession: a note_index predating the status migration lacks the
        # column; the filter is then vacuously satisfied (nothing can be
        # retired yet) instead of breaking every metadata query.
        has_status = "status" in columns

        # QA-009: shared WHERE builder -- the condition assembly that was
        # duplicated with query_note_index lives once in
        # parsidion.core.vault_index._build_note_index_where (injection-safety
        # contract documented there).
        where, params = _build_note_index_where(
            tag=tag,
            folder=folder,
            note_type=note_type,
            project=project,
            recent_days=recent_days,
            changed_since=changed_since,
            as_of=as_of,
            has_status=has_status,
            include_superseded=include_superseded,
        )
        date_col = ", date" if has_date else ""
        sql = (
            f"SELECT stem, path, folder, title, summary, tags, note_type, "
            f"project, confidence, mtime, related, is_stale, incoming_links"
            f"{date_col} "
            f"FROM note_index {where} ORDER BY mtime DESC LIMIT ?"
        )
        params.append(limit)

        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    results: list[dict[str, object]] = []
    for row in rows:
        d = dict(row)
        tags_str: str = d.get("tags", "") or ""
        related_str: str = d.get("related", "") or ""
        results.append(
            {
                "score": None,
                "stem": d.get("stem", ""),
                "title": d.get("title", ""),
                "folder": d.get("folder", ""),
                "tags": [t.strip() for t in tags_str.split(",") if t.strip()],
                "path": d.get("path", ""),
                "summary": d.get("summary", ""),
                "note_type": d.get("note_type", ""),
                "project": d.get("project", ""),
                "confidence": d.get("confidence", ""),
                "mtime": d.get("mtime"),
                "related": [r.strip() for r in related_str.split(",") if r.strip()],
                "is_stale": bool(d.get("is_stale", 0)),
                "incoming_links": d.get("incoming_links", 0),
                "date": d.get("date", ""),
            }
        )
    return results


def load_note_index_metadata(
    vault: str | Path | None = None,
    limit: int = 5000,
) -> list[dict[str, Any]] | None:
    """Return note_index metadata rows for term-scoring consumers.

    Unlike :func:`query_note_index` (metadata FILTERS returning paths) this
    is a bounded full scan returning the raw per-note metadata the
    pre-tool-use hook scores in Python against file-derived tokens. Returns
    None (not []) when the DB or the table is absent, matching
    :func:`query_note_index`'s fall-back contract; [] means an empty index.

    SECURITY: rows carry DB-sourced ``path`` strings; a consumer that reads
    files from them must re-validate containment (``is_path_inside_vault``)
    first — same contract as SEC-005/SEC-130 on ``query_note_index``.

    Args:
        vault: Optional vault path used to locate embeddings.db. Defaults to
            resolve_vault().
        limit: Row cap so a corrupt/pathological index cannot balloon the
            hook's latency.

    Returns:
        List of row dicts (stem, path, folder, title, summary, tags,
        note_type, project, mtime) or None when the DB/table is missing.
    """
    if isinstance(vault, str):  # be liberal: accept str paths from callers
        vault = Path(vault)
    db_path = get_embeddings_db_path(vault)
    if not db_path.exists():
        return None

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.OperationalError:
        return None

    try:
        conn.row_factory = sqlite3.Row
        if (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='note_index'"
            ).fetchone()
            is None
        ):
            return None
        rows = conn.execute(
            "SELECT stem, path, folder, title, summary, tags, note_type, project, "
            "mtime FROM note_index ORDER BY mtime DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error:
        return None
    finally:
        conn.close()
