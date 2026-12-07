"""The ``note_index`` database access layer (ARC-203).

Owns every read of the ``note_index`` table in ``embeddings.db``:

- the schema (``ensure_note_index_schema``) and its migration columns;
- the shared metadata-filter WHERE builder (``_build_note_index_where``,
  QA-009) used here and by ``cli.search.metadata``;
- :func:`query_note_index` / :func:`load_note_index_metadata` — the
  DB-first query surface with the ``None``-means-fallback sentinel;
- the per-run snapshot (``SessionIndexRow`` / ``SessionIndexSnapshot`` /
  ``load_session_index_snapshot``, PRF-104) plus its derived-view helpers
  (``_incoming_stems_from_column``, ``parse_related_stems``,
  ``load_graph_metadata``, ``_load_note_index_map``);
- ``_paths_from_rows`` — the SEC-005 / SEC-130 containment guard applied
  to every DB-derived path string.

Split out of the former monolithic ``core/vault_index.py`` (ARC-203). This
module has NO top-level filesystem-walk dependency: the DB-first *policy*
(deciding between a DB read and a walk) and the walk implementations stay in
``core.vault_index``, which imports this module — one dependency direction,
no cycle. Walk/parse helpers are reached via in-function lazy imports (the
pattern ``diff_changed_notes`` established). All public symbols are
re-exported from ``core.vault_index`` (and its ``vault_index`` /
``vault_common`` shims) for backward compatibility.

QA-304: this module grew past 1,800 lines, so it is now a package. Each
submodule owns one concern (``rows``, ``schema``, ``state``, ``incremental``,
``query``, ``snapshot``) and this ``__init__`` re-exports every name the former
module exposed, so ``from parsidion.core.note_index import X`` keeps working.
Tests that monkeypatch internals target the defining submodule, for example
``parsidion.core.note_index.state.EXCLUDE_DIRS``.
"""

from __future__ import annotations

from .rows import (  # noqa: F401
    NoteEntry,
    NoteRecord,
    STALE_DAYS,
    _build_note_db_rows,
    _compute_incoming_link_counts,
    _compute_incoming_link_stems,
    _normalize_tag_tokens,
    parse_note_record,
    rebuild_note_index_rows,
)
from .schema import (  # noqa: F401
    _write_note_index_to_db,
    ensure_index_state_table,
    ensure_note_index_schema,
    ensure_note_variants_schema,
)
from .state import (  # noqa: F401
    ChangedSet,
    INDEX_STATE_SCHEMA_MARKER,
    VARIANTS_MARKER,
    _current_markers,
    _ensure_state_meta,
    _fallback_reason,
    _safe_state_key,
    _sha256_file,
    _state_key,
    diff_changed_notes,
    seed_index_state,
    snapshot_index_state,
)
from .incremental import (  # noqa: F401
    IncrementalResult,
    _full_rebuild_fallback,
    apply_incremental_update,
)
from .query import (  # noqa: F401
    _build_note_index_where,
    _open_note_index_ro,
    _paths_from_rows,
    _query_note_index_results,
    load_note_index_metadata,
    query_note_index,
)
from .snapshot import (  # noqa: F401
    SessionIndexRow,
    SessionIndexSnapshot,
    _incoming_stems_from_column,
    _load_note_index_map,
    load_graph_metadata,
    load_session_index_snapshot,
    parse_related_stems,
)

__all__: list[str] = [
    # DB schema
    "ensure_note_index_schema",
    # Row engine (hoisted from cli.index.build / cli.index.db)
    "STALE_DAYS",
    "NoteEntry",
    "NoteRecord",
    "_compute_incoming_link_counts",
    "_compute_incoming_link_stems",
    "_build_note_db_rows",
    "parse_note_record",
    "_write_note_index_to_db",
    "rebuild_note_index_rows",
    # ENH-067 incremental change detection
    "ChangedSet",
    "ensure_index_state_table",
    "_state_key",
    "diff_changed_notes",
    "IncrementalResult",
    "apply_incremental_update",
    "snapshot_index_state",
    "seed_index_state",
    # DB-first queries
    "query_note_index",
    "load_note_index_metadata",
    # Per-run note_index snapshot (PRF-104)
    "SessionIndexRow",
    "SessionIndexSnapshot",
    "load_session_index_snapshot",
    # Graph parsing / metadata
    "parse_related_stems",
    "load_graph_metadata",
    # Containment guard + WHERE builder + QA-002 plumbing re-exported for internal consumers
    "_paths_from_rows",
    "_open_note_index_ro",
    "_query_note_index_results",
    "_build_note_index_where",
    "_incoming_stems_from_column",
    "_load_note_index_map",
]
