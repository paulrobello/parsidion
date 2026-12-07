"""Sentinels, enums, regexes, and default config constants for the summarizer.

Extracted from ``summarize_sessions.py`` (ARC-009).  Pure constants only — no
``core.*`` vault dependency, no side effects at import time.  Both the entry
shim and the leaf submodules import from here so every binder shares one
definition.
"""

from __future__ import annotations

import enum
import re

# ENH-008 Step 2: the note-type set, type→folder map, required frontmatter
# fields, provenance values, and tag rules live once in ``note_schema``.
# They are re-exported here under the private ``_``-prefixed names every
# summarizer submodule already imports, so the single source replaces the old
# duplicate definition without touching any call site.
import parsidion.note_schema as _note_schema

# ---------------------------------------------------------------------------
# Result sentinels — returned as ``written_path`` by ``summarize_one``.
# ---------------------------------------------------------------------------

# Transcript file no longer exists; entry is purged from the pending queue.
_STALE = "__STALE__"

# Write-gate decided the session is transient; entry is purged so it is not
# reprocessed forever.
_SKIPPED = "__SKIPPED__"

# A session already recorded in dead_letters.jsonl (prior failure or write-gate
# skip) that a stop hook re-queued.  Re-processing would re-bill an AI call for
# a session already judged not worth a note, so it is purged on sight via the
# same path as _STALE.
_DEAD = "__DEAD__"

# A session whose transcript is still being written (an active session).
# Summarizing a mutating transcript is racy, so it is left in the queue for a
# later run once it is genuinely idle.
_DEFERRED = "__DEFERRED__"

# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------

# A transcript whose mtime is within this window is treated as an active session
# and deferred.  Long enough to absorb a just-ended session flushing its final
# lines, short enough that a genuinely idle queued session is attempted on the
# next run — and bounded by _DEFER_FORCE_AFTER_HOURS so it cannot defer forever.
_ACTIVE_SESSION_GRACE_SECS = 120

# Active-session deferrals must not hold a queue row forever: a long-lived
# agent session keeps its transcript mtime fresh on every summarizer run, so
# the grace guard above would defer the row indefinitely (observed 2026-11-21:
# a codex session deferred for 17h across every run while the consumer made
# zero attempts and wrote no dead letter — the row was invisible to queue
# triage). When the row has been pending this many hours, the guard stops
# deferring and processes the transcript as-is; the session's later growth is
# captured by a fresh stop-hook requeue, matching the existing behavior for
# sessions that end while queued.
_DEFER_FORCE_AFTER_HOURS = 6.0

# Dead-letter cap: a queue entry that fails this many times is purged from
# pending_summaries.jsonl instead of retrying (and re-billing an AI call) on
# every run forever.  Tracked via the optional "attempts" field (absent = 0).
_MAX_ATTEMPTS = 3

# Write-gate skip retry budget. The write-gate decision is STOCHASTIC on
# borderline sessions — the same transcript can flip skip→save across runs
# (verified 2026-08-02: a session dead-lettered "write-gate skip (transient)"
# produced a high-quality note when re-evaluated). So a single skip must NOT
# permanently shelve a session. A skipped entry is re-queued (with its "skips"
# counter bumped) this many times before it is sticky dead-lettered; after this
# many consecutive skips the session is judged genuinely transient. Tracked via
# the optional "skips" field (absent = 0). See
# summarize_sessions._dequeue_and_finalize + queue.remove_processed.
_MAX_SKIPS = 2

# Dead-letter last_failure label recorded when a write-gate skip exhausts the
# _MAX_SKIPS budget. Single-sourced here because two consumers match on the
# exact string: the append site (queue.remove_processed) and the verdict
# liveness checks that re-evaluate a skip only when the transcript changed
# (summarize_sessions._requeue_dead_letters / _resurrect_stale_write_gate_skips).
_WRITE_GATE_SKIP_LABEL = "write-gate skip (transient)"

# Dead-letter retention (days): entries in dead_letters.jsonl older than this
# are pruned on each run.  Write-gate skips are made sticky (a re-queue is
# caught by the _DEAD guard), so without retention the file grows without
# bound.  <= 0 disables pruning.  Configurable via
# parsidion.summarizer.dead_letter_retention_days.
_DEAD_LETTER_RETENTION_DAYS = 7

#: Default AI call timeout (seconds) for summarization prompts when
#: ``parsidion.summarizer.ai_timeout`` is unset. Provides an adequate window (180s)
#: for large transcripts rather than falling back to the 30s hook timeout.
_DEFAULT_SUMMARIZER_AI_TIMEOUT = 180

# ---------------------------------------------------------------------------
# Failure classification (ARC-030)
# ---------------------------------------------------------------------------

_FAILURE_REASON_KEY = "_failure_reason"


class FailureReason(enum.Enum):
    """Classified failure kind for a summarization attempt.

    ARC-030: replaces the free-text ``reason`` string so ``remove_processed``
    can decide retry-vs-dead-letter from the failure class rather than burning
    ``_MAX_ATTEMPTS`` AI calls on a deterministic failure.  Each member carries
    ``retryable``: when False, the entry is dead-lettered on the FIRST failed
    attempt instead of being re-queued.

    Classifications:
    - Transient (retryable=True): the next run might succeed — network blip,
      transient FS error, model-side hiccup, or unhandled exception that may
      not reproduce.
    - Deterministic (retryable=False): the same model output / config / target
      will fail the same way on every retry.  Re-billing an AI call to re-derive
      the same failure wastes money and (for merge decisions) re-touches a
      trusted note.  Validation/containment failures also indicate either a code
      defect or a crafted transcript — both warrant human attention, not silent
      retries.
    """

    TRANSCRIPT_READ = ("transcript_read", True)
    AI_BACKEND_ERROR = ("ai_backend_error", True)
    # NO_RESULT is split into its three underlying causes so logs/queues name
    # *why* the backend yielded nothing instead of one opaque bucket. All share
    # the ``no_result`` prefix: ``--reason no_result`` (prefix match) recovers
    # legacy ``no_result`` entries and every granular kind alike.
    NO_RESULT_TIMEOUT = ("no_result_timeout", True)
    NO_RESULT_EMPTY = ("no_result_empty", True)
    NO_RESULT_BACKEND = ("no_result_backend", True)
    BACKUP_FAILED = ("backup_failed", True)
    UNHANDLED = ("unhandled", True)
    MERGE_MALFORMED = ("merge_malformed", False)
    MERGE_UNRESOLVABLE = ("merge_unresolvable", False)
    MERGE_VALIDATION = ("merge_validation", False)
    MERGE_CONTAINMENT = ("merge_containment", False)
    NOTE_VALIDATION = ("note_validation", False)

    def __init__(self, kind: str, retryable: bool) -> None:
        self.kind = kind
        self.retryable = retryable


# ---------------------------------------------------------------------------
# Default config values (overridable via config.yaml)
# ---------------------------------------------------------------------------

_DEFAULT_MAX_PARALLEL = 5
_DEFAULT_TRANSCRIPT_TAIL_LINES = 400
# Byte ceiling on the raw transcript tail, applied in addition to
# transcript_tail_lines.  Bounds transcripts whose few lines are individually
# huge (e.g. codex subagent rollouts) so cleaning/chunking cannot explode.
_DEFAULT_TRANSCRIPT_TAIL_BYTES = 262_144
_DEFAULT_MAX_CLEANED_CHARS = 12_000
# Adaptive tail-window fallback: a byte-bounded window can land entirely
# inside a telemetry-dense stretch (codex event_msg/token_count, claude
# attachment/worktree-state records) and yield zero dialogue pairs even
# though dialogue exists earlier in the file. When the first read comes up
# dialogue-free, the window grows geometrically up to this hard cap before
# the transcript is reported as dialogue-free. Oversized single lines stay
# field-truncated by max_line_bytes at every window size.
_ADAPTIVE_TAIL_WINDOW_GROWTH = 4
_ADAPTIVE_TAIL_WINDOW_MAX_BYTES = 8 * 1024 * 1024

# ---------------------------------------------------------------------------
# Note type → folder mapping (single source: note_schema, ENH-008 Step 2)
# ---------------------------------------------------------------------------

# Map note type values to vault folders. Aliased here so the existing
# ``_TYPE_FOLDERS`` / ``_DEFAULT_FOLDER`` imports keep working.
_TYPE_FOLDERS: dict[str, str] = _note_schema.TYPE_FOLDERS

# Fallback folder when type is unrecognized
_DEFAULT_FOLDER: str = _note_schema.DEFAULT_FOLDER

# ---------------------------------------------------------------------------
# Frontmatter validation sets (single source: note_schema)
# ---------------------------------------------------------------------------

_REQUIRED_FRONTMATTER_FIELDS: frozenset[str] = _note_schema.REQUIRED_FRONTMATTER_FIELDS

# Valid values for the 'type' frontmatter field
_VALID_NOTE_TYPES: frozenset[str] = _note_schema.VALID_NOTE_TYPES

# Types the AI summarizer may emit. ``rule`` notes are human-authored behavioral
# directives injected into sessions when a trigger fires (SEC-301), so the
# AI write path must never produce them.
_AI_WRITABLE_NOTE_TYPES: frozenset[str] = _VALID_NOTE_TYPES - {"rule"}

# Valid values for the optional 'provenance' frontmatter field
_VALID_PROVENANCE_VALUES: frozenset[str] = _note_schema.VALID_PROVENANCE_VALUES

# ---------------------------------------------------------------------------
# Regexes used by frontmatter / related-field helpers
# ---------------------------------------------------------------------------

# Matches a YAML frontmatter key line such as 'date:' or 'tags: [...]'.
_FRONTMATTER_KEY_LINE_RE = re.compile(r"^[A-Za-z_][\w.-]*\s*:")

_RELATED_LINE_RE = re.compile(r"^related:\s*(.*)$", re.MULTILINE)
# A stem wrapped in any combination of brackets/quotes: catches [[stem]],
# [stem], [["stem"]], "[[stem]]", etc.  A stem starts with a word char and may
# contain word chars, dots (version slugs), slashes (folder-qualified links),
# and hyphens; it stops at | (alias), # (anchor), or whitespace.
_RELATED_STEM_RE = re.compile(r"[\[\"']+([\w][\w./-]*)[\]\"']+")

# ---------------------------------------------------------------------------
# Cross-process lock filename
# ---------------------------------------------------------------------------

_SUMMARIZER_STATE_FILENAME = "summarizer_state.json"
