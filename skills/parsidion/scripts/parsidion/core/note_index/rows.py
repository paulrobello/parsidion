"""Row engine: ``NoteEntry`` / ``NoteRecord``, the per-note parse and the full-rebuild row builder.

Part of the ``core.note_index`` package (QA-304); the package ``__init__``
re-exports the public surface.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from ..frontmatter import (
    _extract_summary,
    _extract_wikilink_stems,
    _folder_name,
    _wikilink,
    extract_title,
    parse_frontmatter,
    record_parse_warning,
)


# Notes with no incoming links older than this are is_stale=1 in note_index.
STALE_DAYS: int = 30


class NoteEntry(NamedTuple):
    """Per-note metadata row for the ``note_index`` SQLite table.

    Field-for-field mirror of the ``note_index`` schema (see
    :func:`ensure_note_index_schema`). Hoisted from ``cli.index.models`` so
    core owns the row shape; the CLI package re-exports it.

    Attributes:
        stem: Filename without extension (primary key in note_index).
        path: Absolute path string to the note file.
        folder: Immediate parent folder name relative to VAULT_ROOT.
        title: First ``#`` heading text, or filename stem as fallback.
        summary: First non-heading body line, truncated to 80 chars.
        tags: Comma-separated tag string (canonical: sorted, ", " delimiter).
        note_type: ``type`` frontmatter value.
        project: ``project`` frontmatter value.
        confidence: ``confidence`` frontmatter value.
        mtime: File modification timestamp (float seconds since epoch).
        related: Comma-separated wikilink stems from ``related`` frontmatter.
        is_stale: 1 if the note has no incoming links and is >30 days old, else 0.
        incoming_links: Number of other notes that link to this one.
        date: ``date`` frontmatter value (``YYYY-MM-DD`` string) for point-in-time search.
        prompt_version: ``prompt_version`` frontmatter value (``<id>@<semver>``, e.g.
            ``summarize-session@1.0.0``) for AI-generated notes. Empty for notes
            written by hand or by older summarizer versions. Lets evaluation slice
            note quality by the prompt that produced it (ENH-008 Step 3).
        incoming_stems: ENH-021 -- JSON array of the sorted stems whose
            ``related`` field links to this note (the reverse-link adjacency,
            inverted at index time). ``"[]"`` when no note files link here.
        status: Supersession — ``"superseded"`` for retired notes, ``"live"``
            otherwise (frontmatter ``status`` value, default ``live``).
    """

    stem: str
    path: str
    folder: str
    title: str
    summary: str
    tags: str
    note_type: str
    project: str
    confidence: str
    mtime: float
    related: str
    is_stale: int
    incoming_links: int
    date: str = ""
    prompt_version: str = ""
    incoming_stems: str = ""
    status: str = "live"


class NoteRecord(NamedTuple):
    """First-pass parsed fields for a single note.

    Produced by :func:`parse_note_record` and consumed by the index build
    passes to update their accumulators (tag counters, per-note link data,
    recent-activity lists, folder manifests). Hoisted from
    ``cli.index.models`` alongside :class:`NoteEntry`.
    """

    content: str
    frontmatter: dict[str, object]
    title: str
    summary: str
    folder: str
    tags: list[str]
    mtime: float
    related_stems: list[str]


def _normalize_tag_tokens(tags_list: list[str]) -> list[str]:
    """Reduce tag tokens to what the stored tags column can round-trip.

    The column stores ``", ".join(sorted(tokens))`` and every reader splits
    it on commas, so a token carrying its own comma (``tags: [a,]`` storing
    ``a,``) reads back as two tokens. Splitting here makes the parse path
    count exactly what the row round-trip yields, keeping the two doc
    generations identical on arbitrary vaults.
    """
    return [piece.strip() for t in tags_list for piece in t.split(",") if piece.strip()]


def _compute_incoming_link_counts(
    per_note_data: dict[str, tuple[float, list[str]]],
) -> dict[str, int]:
    """Build the reverse link count: stem -> number of incoming wikilinks."""
    link_count: dict[str, int] = {stem: 0 for stem in per_note_data}
    for _stem, (_, related_stems) in per_note_data.items():
        for target_stem in related_stems:
            if target_stem in link_count:
                link_count[target_stem] += 1
    return link_count


def _compute_incoming_link_stems(
    per_note_data: dict[str, tuple[float, list[str]]],
) -> dict[str, list[str]]:
    """Build the reverse link adjacency: stem -> sorted source stems.

    ENH-021: the inversion of every note's outgoing ``related`` links,
    persisted in ``note_index.incoming_stems`` so retrieval reads an
    O(1)-per-note adjacency instead of re-deriving incoming links per
    query. Dangling targets are dropped (a target that is not itself an
    indexed note has no row to store the adjacency on), mirroring
    :func:`_compute_incoming_link_counts`.
    """
    incoming: dict[str, set[str]] = {stem: set() for stem in per_note_data}
    for stem, (_, related_stems) in per_note_data.items():
        for target_stem in related_stems:
            if target_stem in incoming:
                incoming[target_stem].add(stem)
    return {stem: sorted(sources) for stem, sources in incoming.items()}


def _build_note_db_rows(
    note_contents: dict[
        Path, tuple[str, dict[str, object], str, str, str, float, list[str]]
    ],
    per_note_data: dict[str, tuple[float, list[str]]],
    link_count: dict[str, int],
    incoming_stems: dict[str, list[str]],
    stale_cutoff_ts: float,
) -> tuple[
    list[NoteEntry],
    dict[str, list[tuple[str, str, str, list[str], bool]]],
    int,
]:
    """Second pass: compute staleness, build NoteEntry row + folder entries.

    Tag tokens are normalized (stripped, empties dropped) before joining and
    grouping: a stray trailing comma in a note's inline list otherwise makes
    the parse path count ``code-review,`` where the row round-trip yields
    ``code-review`` -- the two doc generations must agree on arbitrary
    vaults, not just well-formed fixtures.

    Returns ``(db_rows, folder_notes, stale_count)``.
    """
    stale_count: int = 0
    db_rows: list[NoteEntry] = []
    # Extended folder_notes: folder -> [(wikilink, title, summary, tags, is_stale)]
    folder_notes: dict[str, list[tuple[str, str, str, list[str], bool]]] = {}
    for note_path, (
        _content,
        fm,
        title,
        summary,
        folder,
        mtime,
        tags_list,
    ) in note_contents.items():
        stem: str = note_path.stem
        incoming: int = link_count.get(stem, 0)
        is_stale: bool = incoming == 0 and mtime < stale_cutoff_ts
        if is_stale:
            stale_count += 1

        tags_list = _normalize_tag_tokens(tags_list)
        db_rows.append(
            NoteEntry(
                stem=stem,
                path=str(note_path),
                folder=folder,
                title=title,
                summary=summary,
                # ARC-004: canonical tag format is ", ".join(sorted(tags)) — sorted
                # alphabetically with a single space after each comma.  This ensures
                # consistent LIKE matching in query_note_index and vault_search.py.
                tags=", ".join(sorted(tags_list)),
                note_type=str(fm.get("type", "") or ""),
                project=str(fm.get("project", "") or ""),
                confidence=str(fm.get("confidence", "") or ""),
                mtime=mtime,
                related=", ".join(per_note_data.get(stem, (0.0, []))[1]),
                is_stale=1 if is_stale else 0,
                incoming_links=incoming,
                date=str(fm.get("date", "") or ""),
                prompt_version=str(fm.get("prompt_version", "") or ""),
                status=str(fm.get("status", "") or "live"),
                # ENH-021: persisted reverse-link adjacency (sorted source
                # stems as a JSON array) -- see _compute_incoming_link_stems.
                incoming_stems=json.dumps(incoming_stems.get(stem, [])),
            )
        )

        if folder:
            folder_notes.setdefault(folder, []).append(
                (_wikilink(note_path), title, summary, sorted(tags_list), is_stale)
            )

    return db_rows, folder_notes, stale_count


def parse_note_record(
    note_path: Path,
    vault: Path,
    *,
    parse_fm: Callable[[str], dict[str, object]] | None = None,
) -> NoteRecord | None:
    """Read and parse a single note, returning its first-pass fields.

    Core home of the per-note parse that was previously only reachable via
    ``update_index._parse_note_record``. The entry shim keeps a delegating
    wrapper that resolves ``parse_frontmatter`` through its own module
    globals so the test suite's ``update_index.parse_frontmatter`` patches
    keep working; core callers go through this function directly.

    Returns ``None`` when the file cannot be read (matching the indexer's
    skip-on-``OSError``/``UnicodeDecodeError`` behaviour).

    Non-string tags from a legacy parser are coerced to ``str(tag)`` with a
    stderr warning (mirroring ``build_embeddings.py``) so the note_index and
    note_embeddings tables never desync.

    Args:
        note_path: Path of the note to parse.
        vault: Vault root (drives the folder attribution).
        parse_fm: Optional frontmatter parser override. Callers that must
            honor a runtime patch of ``parse_frontmatter`` (the
            ``update_index`` test surface) pass their module-global binding
            here; None uses :func:`core.frontmatter.parse_frontmatter`.
    """
    fm_fn = parse_fm if parse_fm is not None else parse_frontmatter
    try:
        content: str = note_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

    fm: dict[str, object] = fm_fn(content)
    title: str = extract_title(content, note_path.stem)
    summary: str = _extract_summary(content)
    folder: str = _folder_name(note_path, vault)

    # Collect tags
    tags_raw: object = fm.get("tags")
    tags_list: list[str] = []
    if isinstance(tags_raw, list):
        for tag in tags_raw:
            if not isinstance(tag, str) and tag is not None:
                # Defensive: numeric-looking tags (e.g. `tags: [2026]`)
                # coerced by older parsers must not be silently dropped --
                # build_embeddings.py writes str(t), so dropping here would
                # desync the note_index and note_embeddings tables.
                _tag_warning = (
                    f"update_index: coercing non-string tag {tag!r} "
                    f"to string in {note_path}"
                )
                print(_tag_warning, file=sys.stderr)
                record_parse_warning(_tag_warning)
                tag = str(tag)
            if isinstance(tag, str) and tag:
                tags_list.append(tag)

    # Mtime
    try:
        mtime: float = note_path.stat().st_mtime
    except OSError:
        mtime = 0.0

    # Collect wikilink stems from related field
    related_stems: list[str] = _extract_wikilink_stems(fm.get("related"))

    return NoteRecord(
        content=content,
        frontmatter=fm,
        title=title,
        summary=summary,
        folder=folder,
        tags=tags_list,
        mtime=mtime,
        related_stems=related_stems,
    )


def rebuild_note_index_rows(
    vault: Path,
    *,
    notes: list[Path] | None = None,
) -> tuple[list[NoteEntry], int]:
    """Parse the vault and build every ``note_index`` row (the full engine).

    Core home of the full-rebuild pipeline previously owned by
    ``cli.index.build.build_index``: walk (sorted for determinism), parse
    every note, invert the link graph, and assemble the rows. The CLI's
    ``build_index`` keeps its own loop because it also accumulates the
    legacy doc structures (tag counter, recent list, per-folder manifest
    entries) and must reach ``update_index._parse_note_record`` for the
    test-suite patch surface.

    Args:
        vault: Vault root.
        notes: Optional pre-walked note list (sorted by the caller or here);
            None walks the vault. Sharing one walk between the change diff
            and a rebuild avoids walking the tree twice per run.

    Returns:
        ``(rows, walked)`` -- the NoteEntry rows (walk order) and the number
        of walked note files, so callers can keep CLAUDE.md's walk-derived
        "Total notes" semantics without a second walk.
    """
    from ..vault_index import _walk_vault_notes  # lazy: vault_index imports us

    notes = sorted(notes) if notes is not None else sorted(_walk_vault_notes(vault))
    now = datetime.now()
    stale_cutoff_ts = (now - timedelta(days=STALE_DAYS)).timestamp()

    per_note_data: dict[str, tuple[float, list[str]]] = {}
    note_contents: dict[
        Path, tuple[str, dict[str, object], str, str, str, float, list[str]]
    ] = {}
    for note_path in notes:
        record = parse_note_record(note_path, vault)
        if record is None:
            continue
        per_note_data[note_path.stem] = (record.mtime, record.related_stems)
        note_contents[note_path] = (
            record.content,
            record.frontmatter,
            record.title,
            record.summary,
            record.folder,
            record.mtime,
            record.tags,
        )

    rows, _folder_notes, _stale = _build_note_db_rows(
        note_contents,
        per_note_data,
        _compute_incoming_link_counts(per_note_data),
        _compute_incoming_link_stems(per_note_data),
        stale_cutoff_ts,
    )
    return rows, len(notes)
