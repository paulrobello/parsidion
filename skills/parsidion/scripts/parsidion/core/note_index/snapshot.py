"""Per-run ``note_index`` snapshot (PRF-104) plus the graph-metadata and ``related`` parsing helpers.

Part of the ``core.note_index`` package (QA-304); the package ``__init__``
re-exports the public surface.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from ..vault_path import get_embeddings_db_path, resolve_vault
from .query import _paths_from_rows

from parsidion.note_schema import STATUS_SUPERSEDED


class SessionIndexRow(NamedTuple):
    """One ``note_index`` row, in the shape the SessionStart path consumes."""

    stem: str
    path: str
    title: str
    tags: str
    folder: str
    project: str
    related: str
    incoming_links: int
    mtime: float
    incoming_stems: str = ""
    status: str = "live"


def _incoming_stems_from_column(
    rows: list[SessionIndexRow],
) -> dict[str, set[str]] | None:
    """Parse the persisted ``incoming_stems`` column into an adjacency map.

    ENH-021: ``update_index`` inverts every note's outgoing ``related`` links
    in one pass and stores the per-note source stems as a JSON array. This
    returns that adjacency, or ``None`` when any row's value is empty
    (pre-ENH-021 index, not yet rebuilt) or unparseable -- the caller then
    falls back to deriving the inversion from ``related``.
    """
    parsed: dict[str, set[str]] = {}
    for row in rows:
        if not row.incoming_stems:
            return None
        try:
            raw_list = json.loads(row.incoming_stems)
        except json.JSONDecodeError:
            return None
        if not isinstance(raw_list, list):
            return None
        parsed[row.stem] = {s for s in raw_list if isinstance(s, str)}
    return parsed


class SessionIndexSnapshot:
    """One read of ``note_index``, shared across a single hook invocation.

    PRF-104: a standard SessionStart used to perform roughly three full
    ``note_index`` reads (the project and recent queries, the graph-metadata
    load, and another full load inside ``build_compact_index``), each opening
    its own connection, plus an O(N x seeds) incoming-link scan rebuilt per
    call. None of that is algorithmically wrong -- it is the SHAPE of the work
    that grows with the vault -- so the fix is one snapshot per run rather than
    micro-optimising each site.

    The derived views (compact-index map, graph metadata, and the reverse-link
    adjacency the Tier-1 neighbour expansion needs) are computed once here in a
    single pass. Path validation is NOT skipped: callers that resolve rows to
    filesystem paths still apply the SEC-005 / SEC-130 containment guard -- the
    saving is doing it once per run instead of once per query.

    Construct via :func:`load_session_index_snapshot`, which returns ``None``
    when the DB or table is absent, mirroring ``query_note_index``'s sentinel
    contract so every caller keeps its existing fallback.
    """

    __slots__ = ("vault", "rows", "by_stem", "_graph_meta", "_incoming", "_compact")

    def __init__(self, vault: Path, rows: list[SessionIndexRow]) -> None:
        self.vault = vault
        # Supersession: self.rows keeps every row (paths_where's
        # include_superseded escape hatch needs them); the retrieval-only
        # derived views below are built from the LIVE subset.
        self.rows = rows
        live_rows = [r for r in rows if r.status != STATUS_SUPERSEDED]
        self.by_stem: dict[str, SessionIndexRow] = {r.stem: r for r in rows}
        self._graph_meta: dict[str, dict[str, object]] = {
            r.stem: {
                "path": r.path,
                "related": r.related,
                "incoming_links": r.incoming_links,
                "tags": r.tags,
            }
            for r in live_rows
        }
        self._compact: dict[str, tuple[str, str, str]] = {
            r.stem: (r.title, r.tags, r.folder) for r in live_rows
        }
        # Reverse adjacency. ENH-021: read the inversion persisted at index
        # time in the ``incoming_stems`` column; only when the column is not
        # populated (pre-ENH-021 index) rebuild it here in one
        # O(N x avg_links) pass -- the PRF-104 behaviour.
        incoming = _incoming_stems_from_column(rows)
        if incoming is None:
            incoming = {}
            for row in rows:
                for target in parse_related_stems(row.related):
                    incoming.setdefault(target, set()).add(row.stem)
        self._incoming = incoming

    def graph_metadata(self) -> dict[str, dict[str, object]]:
        """The mapping ``load_graph_metadata`` returns, computed once."""
        return self._graph_meta

    def compact_index_map(self) -> dict[str, tuple[str, str, str]]:
        """The stem -> (title, tags, folder) map ``build_compact_index`` uses."""
        return self._compact

    def incoming_stems(self, stem: str) -> set[str]:
        """Stems whose ``related`` field points at *stem* (precomputed)."""
        return self._incoming.get(stem, set())

    def paths_where(
        self,
        *,
        project: str | None = None,
        recent_days: int | None = None,
        limit: int = 200,
        include_superseded: bool = False,
    ) -> list[Path]:
        """Rows matching the filters, newest first, as validated Paths.

        Mirrors ``query_note_index``'s filtering, ordering, containment guard
        and limit semantics -- against the snapshot instead of a fresh query.
        Superseded rows are excluded unless *include_superseded* is set.
        """
        cutoff = (
            (datetime.now() - timedelta(days=recent_days)).timestamp()
            if recent_days is not None
            else None
        )
        matched = [
            row
            for row in self.rows
            if (include_superseded or row.status != STATUS_SUPERSEDED)
            and (project is None or row.project == project)
            and (cutoff is None or row.mtime >= cutoff)
        ]
        matched.sort(key=lambda r: r.mtime, reverse=True)
        return _paths_from_rows(
            [(r.path,) for r in matched[:limit]], self.vault.resolve()
        )


def load_session_index_snapshot(
    vault: Path | None = None,
) -> SessionIndexSnapshot | None:
    """Read ``note_index`` once for a hook invocation (PRF-104).

    Args:
        vault: Optional vault path used to locate embeddings.db (ARC-101).
            Defaults to resolve_vault().

    Returns:
        A :class:`SessionIndexSnapshot`, or ``None`` when ``embeddings.db`` or
        the ``note_index`` table is absent -- the same sentinel every other
        DB-first reader here uses to signal "take the fallback path".
    """
    resolved = vault or resolve_vault()
    db_path = get_embeddings_db_path(resolved)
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
            return None
        # ENH-021: incoming_stems is absent on tables created before the
        # column existed and not yet re-ensured; select a literal '' for
        # those so the snapshot (and its legacy-inversion fallback) keeps
        # working instead of failing the whole read.
        cols = {row[1] for row in conn.execute("PRAGMA table_info(note_index)")}
        incoming_sel = (
            "incoming_stems" if "incoming_stems" in cols else "'' AS incoming_stems"
        )
        status_sel = "status" if "status" in cols else "'live' AS status"
        raw = conn.execute(
            f"SELECT stem, path, title, tags, folder, project, related, "
            f"incoming_links, mtime, {incoming_sel}, {status_sel} FROM note_index"
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    rows = [
        SessionIndexRow(
            stem=r[0],
            path=r[1],
            title=r[2] or "",
            tags=r[3] or "",
            folder=r[4] or "",
            project=r[5] or "",
            related=r[6] or "",
            incoming_links=int(r[7] or 0),
            mtime=float(r[8] or 0.0),
            incoming_stems=str(r[9] or ""),
            status=str(r[10] or "live"),
        )
        for r in raw
    ]
    return SessionIndexSnapshot(Path(resolved), rows)


def _load_note_index_map(
    vault: Path | None = None,
) -> dict[str, tuple[str, str, str]] | None:
    """Load a stem -> (title, tags, folder) map from the note_index DB.

    QA-005: Used by build_compact_index and build_context_block to avoid
    N+1 file reads when the DB is available.

    PRF-104: a thin wrapper over :func:`load_session_index_snapshot` so
    external callers (parsidion-mcp reaches this through
    ``build_compact_index``) keep a one-off-snapshot entry point, while the
    SessionStart path passes its shared snapshot in directly.

    Args:
        vault: Optional vault path used to locate embeddings.db (ARC-101).
            Defaults to resolve_vault().

    Returns:
        Dict mapping stem to (title, tags_str, folder), or None if DB unavailable.
    """
    snapshot = load_session_index_snapshot(vault)
    return snapshot.compact_index_map() if snapshot is not None else None


def parse_related_stems(related_str: str) -> list[str]:
    """Extract note stems from a ``note_index`` ``related`` column value.

    The indexer stores ``related`` as bare comma-separated stems
    (``", ".join(stems)``); legacy/raw notes may use ``[[wikilink]]`` form.
    Both are accepted for robustness.  Mirrors ``build_graph.parse_related_stems``
    so the vault reads the graph the same way it writes it.

    Args:
        related_str: Raw value of the ``related`` column (or frontmatter field).

    Returns:
        Ordered list of bare note stems (no brackets, stripped).
    """
    if not related_str:
        return []
    if "[[" in related_str:
        return re.findall(r"\[\[([^\]]+)\]\]", related_str)
    return [s.strip() for s in related_str.split(",") if s.strip()]


def load_graph_metadata(
    vault: Path | None = None,
) -> dict[str, dict[str, object]] | None:
    """Load per-note graph metadata from the ``note_index`` table.

    Used by ``session_start_hook`` for 1-hop neighbor expansion (Tier 1) and
    graph-aware reranking (Tier 2).  Returns ``None`` when ``embeddings.db``
    or the ``note_index`` table is absent, signalling the caller to skip graph
    features gracefully -- mirrors ``query_note_index``'s None-sentinel
    contract so callers fall back to the existing retrieval path.

    Paths are returned verbatim (unvalidated); callers that resolve stems to
    filesystem paths must apply the SEC-005 vault-containment guard themselves.

    Args:
        vault: Optional vault path used to locate embeddings.db (ARC-101).
            Defaults to resolve_vault().

    PRF-104: a thin wrapper over :func:`load_session_index_snapshot`. The
    SessionStart path takes the mapping off its shared snapshot instead of
    calling this and paying a second full table read.

    Returns:
        Mapping of ``stem -> {"path": str, "related": str,
        "incoming_links": int, "tags": str}``, or ``None`` on DB error.
    """
    snapshot = load_session_index_snapshot(vault)
    return snapshot.graph_metadata() if snapshot is not None else None
