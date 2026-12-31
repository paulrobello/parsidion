"""Filesystem I/O, file locking, pending queue, git, and daily note management.

Provides cross-platform file locking, atomic writes, pending summary queue
management, git commit helpers, and daily note lifecycle functions.

This module is part of the vault_common split (ARC-005).  All public symbols
are re-exported from ``vault_common`` for backward compatibility.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import IO, Any

from .otlp_metrics import emit_usage_metric
from .vault_config import get_config, resolve_taxonomy, taxonomy_is_set
from .vault_constants import TRANSCRIPT_CATEGORY_LABELS
from .vault_path import (
    EXCLUDE_DIRS,
    is_path_inside_vault,
    resolve_vault,
    resolve_templates_dir,
    secure_log_dir,
    VAULT_DIRS,
    VaultConfigError,
)

__all__: list[str] = [
    # File locking
    "flock_exclusive",
    "flock_shared",
    "funlock",
    "try_singleton_lock",
    "release_singleton_lock",
    # File I/O
    "read_last_n_lines",
    "atomic_write_text",
    "write_hook_event",
    "backup_note",
    # Pending queue
    "append_to_pending",
    "migrate_pending_paths",
    # Git
    "git_commit_vault",
    # Daily notes
    "get_vault_username",
    "is_valid_vault_username",
    "today_daily_path",
    "existing_daily_path",
    "create_daily_note_if_missing",
    "append_session_to_daily",
    # Pre-compact snapshots
    "extract_latest_snapshot",
    # Vault directory management
    "ensure_vault_dirs",
    # Re-exported from vault_constants for callers that import via vault_fs
    # (test_vault_imports asserts parsidion.core.vault_fs.TRANSCRIPT_CATEGORY_LABELS works).
    "TRANSCRIPT_CATEGORY_LABELS",
    # Security gates
    "is_trusted_executable",
]

# ---------------------------------------------------------------------------
# Cross-platform file locking
# ---------------------------------------------------------------------------

try:
    import fcntl as _fcntl

    def flock_exclusive(f: IO[Any]) -> None:
        """Acquire an exclusive (write) lock on an open file descriptor."""
        _fcntl.flock(f, _fcntl.LOCK_EX)

    def flock_shared(f: IO[Any]) -> None:
        """Acquire a shared (read) lock on an open file descriptor."""
        _fcntl.flock(f, _fcntl.LOCK_SH)

    def funlock(f: IO[Any]) -> None:
        """Release a lock on an open file descriptor."""
        _fcntl.flock(f, _fcntl.LOCK_UN)

    def try_singleton_lock(lock_path: Path) -> int | None:
        """Non-blocking exclusive singleton lock; returns the fd to hold.

        Returns the open fd on success, or ``None`` if another process
        already holds the lock. The caller keeps the fd open for the
        lifetime of the locked work; the lock auto-releases when the fd is
        closed (including at process exit/kill), so there is no stale-lock
        recovery to manage. Used to keep a heavy, repeatable resource
        single-instance across concurrent invocations (e.g. an embeddings
        build that loads a multi-hundred-MB ONNX runtime).
        """
        fd = os.open(str(lock_path), os.O_CREAT | os.O_WRONLY, 0o600)
        try:
            _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return None
        return fd

    def release_singleton_lock(fd: int) -> None:
        """Release a lock acquired by :func:`try_singleton_lock`."""
        try:
            os.close(fd)
        except OSError:
            pass

except ImportError:
    # SEC-013: Windows fallback — fcntl is not available.
    # Use msvcrt.locking() which is stdlib on Windows (CPython only).
    # msvcrt.locking() locks byte ranges; we lock the first byte of the file
    # as a mutex token.  Both the exclusive and shared locks use LK_LOCK
    # (blocking exclusive) because msvcrt has no shared-lock mode.
    # This is intentionally conservative: it may serialise readers but it
    # prevents interleaved writes from parallel Claude instances.
    try:
        import msvcrt as _msvcrt

        # msvcrt.locking / LK_LOCK / LK_UNLCK exist on Windows CPython but
        # pyright's cross-platform stubs do not declare them.
        # Use getattr to silence the pyright attribute errors while keeping
        # runtime correctness on Windows.
        _msvcrt_locking = getattr(_msvcrt, "locking")  # type: ignore[attr-defined]  # noqa: B009
        _LK_LOCK = getattr(_msvcrt, "LK_LOCK")  # type: ignore[attr-defined]  # noqa: B009
        _LK_UNLCK = getattr(_msvcrt, "LK_UNLCK")  # type: ignore[attr-defined]  # noqa: B009
        _LK_NBLCK = getattr(_msvcrt, "LK_NBLCK")  # type: ignore[attr-defined]  # noqa: B009

        _LOCK_BYTES = 1  # Lock one sentinel byte at offset 0

        def flock_exclusive(f: IO[Any]) -> None:
            """Acquire an exclusive lock on the file (Windows: msvcrt.locking)."""
            f.flush()
            f.seek(0)
            _msvcrt_locking(f.fileno(), _LK_LOCK, _LOCK_BYTES)

        def flock_shared(f: IO[Any]) -> None:
            """Acquire a shared lock on the file (Windows: msvcrt exclusive, no shared mode)."""
            f.flush()
            f.seek(0)
            _msvcrt_locking(f.fileno(), _LK_LOCK, _LOCK_BYTES)

        def funlock(f: IO[Any]) -> None:
            """Release a lock on the file (Windows: msvcrt.LK_UNLCK)."""
            try:
                f.seek(0)
                _msvcrt_locking(f.fileno(), _LK_UNLCK, _LOCK_BYTES)
            except OSError:
                pass  # Already unlocked or file closed

        def try_singleton_lock(lock_path: Path) -> int | None:
            """Non-blocking singleton lock (Windows: msvcrt.LK_NBLCK)."""
            fd = os.open(str(lock_path), os.O_CREAT | os.O_WRONLY, 0o600)
            try:
                _msvcrt_locking(fd, _LK_NBLCK, _LOCK_BYTES)
            except OSError:
                os.close(fd)
                return None
            return fd

        def release_singleton_lock(fd: int) -> None:
            """Release a lock acquired by :func:`try_singleton_lock`."""
            try:
                os.close(fd)
            except OSError:
                pass

    except ImportError:
        # Neither fcntl nor msvcrt available (non-CPython on Windows?).
        # File operations proceed without locking — acceptably rare scenario.
        def flock_exclusive(f: IO[Any]) -> None:
            """Acquire an exclusive lock (no-op: no locking primitives available)."""
            pass

        def flock_shared(f: IO[Any]) -> None:
            """Acquire a shared lock (no-op: no locking primitives available)."""
            pass

        def funlock(f: IO[Any]) -> None:
            """Release a lock (no-op: no locking primitives available)."""
            pass

        def try_singleton_lock(lock_path: Path) -> int | None:
            """No locking primitive available — proceed without a guard.

            Returns an open fd (so callers can treat success uniformly) but
            holds no real lock; concurrent invocations are not serialized.
            """
            return os.open(str(lock_path), os.O_CREAT | os.O_WRONLY, 0o600)

        def release_singleton_lock(fd: int) -> None:
            """Release a lock acquired by :func:`try_singleton_lock`."""
            try:
                os.close(fd)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# File I/O helpers
# ---------------------------------------------------------------------------


def read_last_n_lines(
    filepath: Path, n: int, max_bytes: int | None = None
) -> list[str]:
    """Read the last *n* lines of a file, optionally bounded by total bytes.

    Uses ``collections.deque(maxlen=n)`` to avoid loading the entire file
    into memory -- only the last *n* lines are retained.  See ARC-014.

    When *max_bytes* is given, oldest lines are dropped until the retained
    tail totals at most *max_bytes* (the most recent line is always kept).
    This bounds transcripts whose few lines are individually huge -- e.g.
    codex subagent rollouts whose 300-ish lines can total megabytes because
    each line carries large tool outputs -- so downstream cleaning/chunking
    does not explode.  See the ``transcript_tail_bytes`` summarizer config.

    SEC-111: when *max_bytes* is set and the file is larger than it, the
    reader reads the trailing *max_bytes* window via a bounded binary
    ``read()`` (not a full-file ``deque``). A single newline-free multi-MB
    line otherwise drags the whole file into memory before the byte cap is
    enforced; reading only the last ``max_bytes`` bytes bounds both the
    iteration window and the return size. The partial first line of the
    window (likely cut mid-character) is dropped; if the window contains
    no newline, the whole window is one logical "line" and is kept as the
    most-recent line.

    Args:
        filepath: Path to the file.
        n: Number of trailing lines to return.
        max_bytes: Optional ceiling on total bytes of returned lines.

    Returns:
        A list of the last n lines (or fewer if the file is shorter, or if
        truncated to fit *max_bytes*).
    """
    from collections import deque

    # SEC-111: bounded binary read of the trailing max_bytes when the file
    # is larger than the budget. Avoids loading a single newline-free
    # multi-MB line into the deque.
    if max_bytes and max_bytes > 0:
        try:
            file_size = filepath.stat().st_size
        except OSError:
            return []
        if file_size > max_bytes:
            try:
                with open(filepath, "rb") as bf:
                    bf.seek(file_size - max_bytes)
                    window = bf.read(max_bytes)
            except OSError:
                return []
            text = window.decode("utf-8", errors="replace")
            # Drop the partial first line (the seek landed mid-line). If the
            # window has no newline, keep the whole window as one line so
            # the most-recent line is preserved. If dropping the partial
            # first line leaves nothing (the window landed such that the
            # only newline is at the very end), fall back to the partial
            # first line as a truncated most-recent line — never return
            # empty when the file has content.
            nl = text.find("\n")
            if nl >= 0:
                rest = text[nl + 1 :]
                if rest:
                    text = rest
                # else: keep the partial first line as the truncated tail.
            tail_lines = text.splitlines(keepends=True)
            # Apply the line-count cap.
            if len(tail_lines) > n:
                tail_lines = tail_lines[-n:]
            # Drop oldest until we fit the byte budget; keep most-recent.
            sizes = [len(ln.encode("utf-8", "replace")) for ln in tail_lines]
            total = sum(sizes)
            start = 0
            while len(tail_lines) - start > 1 and total > max_bytes:
                total -= sizes[start]
                start += 1
            return tail_lines[start:]

    try:
        with open(filepath, encoding="utf-8", errors="replace") as f:
            tail = deque(f, maxlen=n)
    except (OSError, UnicodeDecodeError):
        return []

    lines = list(tail)
    return lines


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write *content* to *path* atomically via a sibling tmp file + ``Path.replace``.

    The tmp file lives in *path*'s own directory so the final ``Path.replace``
    is a same-filesystem rename -- atomic on POSIX and safe against readers
    observing a half-written file.  When *path* already exists, its
    permission bits are copied onto the tmp file before the replace so an
    existing ``chmod`` is not silently reset.  The tmp file is removed if
    either the write or the replace fails.  The tmp sibling is created
    exclusively (``O_CREAT | O_EXCL``, plus ``O_NOFOLLOW`` where available)
    so a planted ``.tmp`` symlink is never written through (SEC-005).

    Args:
        path: Destination file path.
        content: Text content to write.
        encoding: Text encoding (default: utf-8).
    """
    existing_mode: int | None = None
    try:
        existing_mode = stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        pass

    tmp = path.parent / (path.name + ".tmp")
    try:
        # SEC-005: create the tmp sibling exclusively and never through a
        # symlink. A planted `X.md.tmp -> ~/.claude/settings.json` used to be
        # followed by write_text, so the rename clobbered the target. O_EXCL
        # refuses any existing entry (symlink included); O_NOFOLLOW is kept as
        # defence in depth (same pattern as session_start/context.py).
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(tmp, flags, 0o666)
        except FileExistsError:
            # Stale tmp from a crashed write, or a planted symlink: unlink
            # the entry itself (unlink never follows a symlink, so the
            # target is untouched) and retry exactly once. A second failure
            # means something is actively racing us — surface it.
            tmp.unlink()
            fd = os.open(tmp, flags, 0o666)
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(content)
        if existing_mode is not None:
            os.chmod(tmp, existing_mode)
        tmp.replace(path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def backup_note(note_path: Path, vault: Path) -> None:
    """Copy *note_path* to today's pre-mutation backup directory.

    Canonical helper introduced by QA-001 to replace the two duplicated,
    reversed-parameter-order ``_backup_note`` implementations in
    ``doctor/_state.py`` and ``summarizer/notes.py``.

    Parameter order (canonical): ``(note_path, vault)`` — the file being
    backed up comes first, the vault it lives under second. The legacy
    wrappers in ``doctor/_state.py`` (``_backup_note(vault, note_path)``)
    and ``summarizer/notes.py`` (``_backup_note(note_path, vault)``) both
    delegate here with the args in this order; a regression test in
    ``tests/test_backup_note_canonical.py`` pins it.

    Behaviour:

    * No-ops when *note_path* is outside *vault* (``relative_to`` fails).
    * "First version of the day wins" — if a backup for today already
      exists at the destination, it is left untouched (so a note that is
      mutated multiple times in one day can be recovered to its
      pre-mutation state from the first call's snapshot).
    * Raises ``OSError`` on copy/mkdir failure. Callers choose their own
      policy: doctor wraps the call in try/except (never raises, warns on
      stderr); the summarizer lets it propagate so its merge caller can
      abort and dead-letter the attempt.

    The per-run dedup set (``_backed_up_this_run``) is intentionally
    caller-side, not here: doctor tracks it to avoid re-stat'ing the same
    note across many fixes in one run, while the summarizer only backs up
    a single note per merge and has no use for it.

    Args:
        note_path: Absolute path to the note file to back up.
        vault: Vault root the note lives under (determines the
            ``.trash/backup/<date>/<rel>`` destination).
    """
    try:
        rel = note_path.relative_to(vault)
    except ValueError:
        return  # outside the vault — nothing to back up
    dest = vault / ".trash" / "backup" / date.today().isoformat() / rel
    if dest.exists():
        return  # first version of the day already saved
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(note_path, dest)


# ---------------------------------------------------------------------------
# Hook event log (ARC-023: moved here from vault_hooks so vault_fs no longer
# imports vault_hooks, breaking the vault_fs <-> vault_hooks cycle. This is
# pure log I/O — append a JSON line to hook_events.log with rotation — so it
# belongs in the filesystem layer. vault_hooks re-exports it for backward
# compatibility, so all existing callers (vault_common, from-imports) are
# unchanged.)
# ---------------------------------------------------------------------------

_HOOK_EVENTS_FILENAME = "hook_events.log"
_HOOK_EVENTS_MAX_LINES_DEFAULT = 10000
# SEC-006: one-time-warning latch for a refused event_log.path override.
_event_log_path_warned = False


def write_hook_event(
    hook: str,
    project: str,
    duration_ms: float,
    vault: Path | None = None,
    **extra: object,
) -> None:
    """Append a structured JSON event line to ``vault/hook_events.log``.

    Best-effort -- never raises. Controlled by ``event_log.enabled`` config
    (default: ``true``). Rotates (keeps last *max_lines*) when the file
    exceeds ``event_log.max_lines`` (default: 10 000).

    Args:
        hook: Hook name, e.g. ``"SessionEnd"``.
        project: Project name.
        duration_ms: Hook wall-clock time in milliseconds.
        vault: Optional vault path. Defaults to resolve_vault().
        **extra: Additional key-value pairs to include in the event object.
    """
    # OTLP usage telemetry is independent of event_log: one gauge datapoint
    # per hook event, best-effort, no-op unless vault config enables it.
    vault = vault or resolve_vault()
    try:
        emit_usage_metric(
            "parsidion_hook_events",
            1.0,
            {"hook": hook, "project": project},
            vault=vault,
        )
    except Exception:  # noqa: BLE001 — telemetry must never break a hook
        pass
    if not get_config("event_log", "enabled", True, vault=vault):
        return

    event: dict[str, object] = {
        "hook": hook,
        "ts": datetime.now().isoformat(timespec="seconds"),
        "project": project,
        "duration_ms": round(duration_ms, 1),
    }
    event.update(extra)

    log_path = vault / _HOOK_EVENTS_FILENAME
    # ARC-011: honour ``event_log.path`` from config (absolute path override).
    # When set to a non-empty string, use it instead of the vault-relative
    # default. None / empty falls through to ``<vault>/hook_events.log``.
    # SEC-006: the override must resolve inside the vault or inside
    # ``~/.claude/logs`` — anything else (e.g. ``~/.bashrc``) is refused with
    # a one-time warning and the vault-relative default is used, so a synced
    # config.yaml cannot redirect hook-log appends and rotation at an
    # arbitrary file.
    configured_path = get_config("event_log", "path", None, vault=vault)
    if isinstance(configured_path, str) and configured_path.strip():
        global _event_log_path_warned
        candidate = Path(configured_path).expanduser().resolve()
        allowed = is_path_inside_vault(candidate, vault) or is_path_inside_vault(
            candidate, secure_log_dir()
        )
        if allowed:
            log_path = candidate
        elif not _event_log_path_warned:
            _event_log_path_warned = True
            print(
                "[parsidion] event_log.path is outside the vault and ~/.claude/logs; "
                f"ignoring '{configured_path}'",
                file=sys.stderr,
            )
    max_lines: int = int(
        get_config(
            "event_log", "max_lines", _HOOK_EVENTS_MAX_LINES_DEFAULT, vault=vault
        )
    )

    try:
        vault.mkdir(parents=True, exist_ok=True)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(event) + "\n"

        # SEC-008: Create the log file with mode 0o600 (owner read/write only)
        # so hook events are not world-readable. os.open with O_CREAT | O_RDWR
        # sets the mode atomically on first creation; subsequent opens inherit
        # the existing file mode unchanged (chmod is not called on existing files
        # to avoid a TOCTOU race and to respect deliberate admin changes).
        # SEC-006: O_NOFOLLOW refuses to open through a symlink planted at the
        # log path (the rotation replace below then targets the real file).
        fd = os.open(
            str(log_path),
            os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        # Atomic append with optional rotation
        with open(fd, "r+", encoding="utf-8") as f:
            flock_exclusive(f)
            try:
                # PRF-102: cheap fstat size gate before the O(file) read.
                # 64 bytes/line is a conservative floor for these JSON
                # events (real lines run 150-400 bytes), so the rotation
                # check engages no later than the exact line count would
                # while the common append path stays a plain locked write.
                if os.fstat(f.fileno()).st_size < max_lines * 64:
                    f.seek(0, 2)
                    f.write(line)
                    return
                f.seek(0)
                existing_lines = f.readlines()
                if len(existing_lines) >= max_lines:
                    # Keep the second half of the file to avoid thrashing.
                    # Rotate via tmp + atomic replace (still holding the lock
                    # on the original handle) so a crash mid-rotation cannot
                    # truncate the log to a partial state.
                    keep = existing_lines[max_lines // 2 :]
                    tmp = log_path.parent / (log_path.name + ".tmp")
                    tmp_fd = os.open(
                        str(tmp), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600
                    )
                    with open(tmp_fd, "w", encoding="utf-8") as out:
                        out.writelines(keep)
                        out.write(line)
                    tmp.replace(log_path)
                else:
                    f.seek(0, 2)
                    f.write(line)
            finally:
                funlock(f)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Pending summary queue
# ---------------------------------------------------------------------------


def append_to_pending(
    transcript_path: Path,
    project: str,
    categories: dict[str, list[str]],
    force: bool = False,
    source: str = "session",
    agent_type: str | None = None,
    session_id: str | None = None,
    vault: Path | None = None,
) -> None:
    """Append a session entry to the pending summaries queue.

    Only appends when at least one significant category is detected,
    unless *force* is True (used when the AI gate has already decided).
    Guards against duplicates by session ID (transcript filename stem).

    Args:
        transcript_path: Path to the transcript JSONL file (must be readable).
        project: The project name.
        categories: Detected categories mapping keys to excerpt lists.
        force: Skip the significance filter; queue unconditionally.
        source: Origin of the transcript -- ``"session"`` or ``"subagent"``.
        agent_type: Subagent type (e.g. ``"Explore"``); only meaningful when
            *source* is ``"subagent"``.
        session_id: Explicit deduplication key.  Defaults to
            ``transcript_path.stem`` when omitted.  Pass the ``agent_id``
            here when the transcript path is the real agent transcript so
            that the stored path remains readable while dedup uses the ID.
        vault: Optional vault path. Defaults to resolve_vault().
    """
    vault = vault or resolve_vault()
    all_keys = set(categories.keys())
    if not force:
        significant = {"error_fix", "research", "pattern"}
        if not (significant & all_keys):
            return

    pending_path = vault / "pending_summaries.jsonl"
    session_id = session_id if session_id is not None else transcript_path.stem

    entry: dict[str, object] = {
        "session_id": session_id,
        "transcript_path": str(transcript_path),
        "project": project,
        "categories": sorted(all_keys),
        "timestamp": datetime.now().isoformat(),
        "source": source,
    }
    if agent_type is not None:
        entry["agent_type"] = agent_type

    # SEC-008: Create pending_summaries.jsonl with mode 0o600 (owner read/write
    # only) so session metadata is not world-readable.  os.open sets the mode
    # atomically on first creation; existing files retain their current mode.
    # SEC-013 / SEC-010 (Windows): fcntl is unavailable on Windows so
    # flock_exclusive() is a no-op; concurrent writes may race.  The dedup
    # check below provides best-effort guard.  msvcrt.locking() is not
    # used here because it locks byte ranges (not the whole file) and would
    # require careful size tracking — too complex for stdlib-only code.
    dropped_after_retries = True  # set False on a successful write/dedup hit
    try:
        # migrate_pending_paths() rewrites the queue via tmp + atomic replace
        # while holding the same flock. If that replace happens while we are
        # blocked on the lock, our handle points at the unlinked old inode and
        # the write would be silently lost — re-open until the locked handle
        # matches the path on disk.
        for _attempt in range(5):
            fd = os.open(str(pending_path), os.O_CREAT | os.O_RDWR, 0o600)
            with open(fd, "r+", encoding="utf-8") as f:
                flock_exclusive(f)
                try:
                    try:
                        if os.fstat(f.fileno()).st_ino != os.stat(pending_path).st_ino:
                            continue  # File was replaced; retry on the new inode
                    except OSError:
                        continue
                    f.seek(0)
                    # ARC-012: Build a set of existing session IDs for O(1) dedup
                    # instead of comparing each line individually during iteration.
                    existing_ids: set[str] = set()
                    for raw_line in f:
                        line = raw_line.strip()
                        if not line:
                            continue
                        try:
                            existing = json.loads(line)
                            eid = (
                                existing.get("session_id")
                                or Path(existing.get("transcript_path", "")).stem
                            )
                            existing_ids.add(eid)
                        except (json.JSONDecodeError, ValueError):
                            continue
                    if session_id in existing_ids:
                        dropped_after_retries = False
                        return  # Already queued
                    f.seek(0, 2)
                    f.write(json.dumps(entry) + "\n")
                    dropped_after_retries = False
                    return
                finally:
                    funlock(f)
    except OSError:
        pass
    # ARC-048(b): the entry is silently lost when 5 inode-retry attempts all
    # see a replaced queue (or the OSError path swallowed the write). Surface
    # it via write_hook_event so vault-stats --hooks N can show the drop and
    # the user can tell a missing session from a transient bug — without this
    # the queue can shed entries with zero observable signal anywhere.
    if dropped_after_retries:
        try:
            write_hook_event(
                hook="PendingQueueDrop",
                project=str(project),
                duration_ms=0.0,
                vault=vault,
                action="append_to_pending_dropped",
                detail=(
                    f"session {session_id} dropped after 5 inode-retry attempts "
                    f"(concurrent rewrite race); queue entry lost"
                ),
            )
        except Exception as exc:  # noqa: BLE001 — never raise on a best-effort log
            print(f"pending-queue drop hook event failed: {exc}", file=sys.stderr)
            pass


def migrate_pending_paths(dry_run: bool = False, vault: Path | None = None) -> int:
    """Fix broken transcript paths in pending_summaries.jsonl.

    Older versions of subagent_stop_hook stored paths without the ``agent-``
    prefix used by Claude Code (e.g. ``<id>.jsonl`` instead of
    ``agent-<id>.jsonl``).  This scans every entry, resolves the real path,
    and rewrites the file with corrected paths.

    Args:
        dry_run: If True, report what would change without writing.
        vault: Optional vault path. Defaults to resolve_vault().

    Returns:
        Number of entries whose paths were fixed.
    """
    vault = vault or resolve_vault()
    pending_path = vault / "pending_summaries.jsonl"
    if not pending_path.exists():
        return 0

    # Hold the same exclusive lock append_to_pending() takes — on the REAL
    # pending file — for the entire read → transform → replace sequence, so a
    # concurrently-queued session cannot be dropped by the rewrite.
    try:
        fd = os.open(str(pending_path), os.O_RDWR)
    except OSError:
        return 0
    fixed = 0
    with open(fd, "r+", encoding="utf-8") as fh:
        flock_exclusive(fh)
        try:
            entries: list[dict] = []
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
            for entry in entries:
                stored = entry.get("transcript_path", "")
                if not stored:
                    continue
                stored_path = Path(stored)
                if stored_path.exists():
                    continue

                candidates: list[Path] = []

                # Claude Code fallback: old entries lacked the "agent-" prefix.
                candidates.append(
                    stored_path.parent / f"agent-{stored_path.stem}.jsonl"
                )

                # pi fallback: support both historical location spellings.
                stored_str = str(stored_path)
                if "/.pi/agent/sessions/" in stored_str:
                    candidates.append(
                        Path(
                            stored_str.replace(
                                "/.pi/agent/sessions/", "/.pi/agent-sessions/"
                            )
                        )
                    )
                if "/.pi/agent-sessions/" in stored_str:
                    candidates.append(
                        Path(
                            stored_str.replace(
                                "/.pi/agent-sessions/", "/.pi/agent/sessions/"
                            )
                        )
                    )

                repaired = next(
                    (candidate for candidate in candidates if candidate.exists()), None
                )
                if repaired is not None:
                    if not dry_run:
                        entry["transcript_path"] = str(repaired)
                    fixed += 1
            if fixed and not dry_run:
                # Write via tmp + atomic replace (mode 0o600 like the queue
                # itself) while still holding the lock on the original file.
                tmp = pending_path.with_suffix(".jsonl.tmp")
                tmp_fd = os.open(str(tmp), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
                with open(tmp_fd, "w", encoding="utf-8") as out:
                    for entry in entries:
                        out.write(json.dumps(entry) + "\n")
                tmp.replace(pending_path)
        finally:
            funlock(fh)
    return fixed


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------


def _git_path_ignored(path: str, vault: Path) -> bool:
    """Return True if *path* (vault-relative) is gitignored in the vault repo."""
    try:
        result = subprocess.run(
            ["git", "check-ignore", "--quiet", path],
            cwd=str(vault),
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def is_trusted_executable(path: Path | str) -> bool:
    """SEC-007: gate config-sourced binaries by ownership and write bits.

    True only when *path* resolves to a file owned by the current uid
    (POSIX only — skipped on Windows, which has no uid) with no group or
    other write bits, mirroring the writable-file refusal agent_adapter
    applies to external adapter files. Any ``OSError`` (missing file,
    permission, dangling symlink) returns False so callers can fall back.
    """
    try:
        resolved = Path(path).resolve()
        st = resolved.stat()
        if os.name != "nt" and st.st_uid != os.getuid():
            return False
        if stat.S_IMODE(st.st_mode) & 0o022:
            return False
        return True
    except OSError:
        return False


# A git operation killed mid-commit leaves .git/index.lock behind; every
# subsequent git add/commit then fails with "Unable to create index.lock",
# which git_commit_vault swallows silently (the 2026-07-29 stall). Vault git
# ops finish in seconds, so a lock older than this is stale.
_STALE_INDEX_LOCK_AGE_SECS = 300
# SEC-017: one-time-warning latch for "lsof unavailable" during index.lock
# staleness checks.
_warned_no_lsof = False


def _git_lock_holder(lock: Path) -> bool:
    """Return True if a live process holds *lock* open (best-effort ``lsof``).

    SEC-017: when ``lsof`` is absent or errors, the mtime-age test alone
    decides whether ``.git/index.lock`` is removed — say so on stderr so a
    live-but-slow git process being disturbed is diagnosable after the fact.
    The warning is emitted once per process.
    """
    global _warned_no_lsof
    if shutil.which("lsof") is None:
        if not _warned_no_lsof:
            _warned_no_lsof = True
            print(
                "[parsidion] lsof unavailable; relying on mtime age alone for "
                ".git/index.lock staleness",
                file=sys.stderr,
            )
        return False
    try:
        result = subprocess.run(
            ["lsof", "-t", str(lock)],
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        # lsof errored -> assume no holder (fall back to age test).
        return False
    return bool(result.stdout.strip())


def _clear_stale_index_lock(vault: Path) -> bool:
    """Remove a stale ``.git/index.lock`` blocking the vault repo.

    Only removes a lock that is older than ``_STALE_INDEX_LOCK_AGE_SECS`` AND
    not held by any live process, so a genuinely running git operation is never
    disturbed. Returns True if a stale lock was removed.
    """
    lock = vault / ".git" / "index.lock"
    if not lock.exists():
        return False
    try:
        age = time.time() - lock.stat().st_mtime
    except OSError:
        return False
    if age < _STALE_INDEX_LOCK_AGE_SECS or _git_lock_holder(lock):
        return False
    try:
        lock.unlink()
        print(
            f"Warning: removed stale .git/index.lock (age {int(age)}s) in {vault}",
            file=sys.stderr,
        )
        return True
    except OSError:
        return False


# ARC-110: git exits non-zero on the entirely normal "there was nothing to
# commit" outcome. Emitting a failure event for that would write a line on
# nearly every hook run and rotate the real failures out of hook_events.log,
# so these signatures are recognised and stay silent.
_GIT_TIMEOUT_SECS = 10

_GIT_NOTHING_TO_COMMIT = (
    "nothing to commit",
    "no changes added to commit",
    "nothing added to commit",
)


def _report_git_commit_failure(
    vault: Path, outcome: str, step: str, detail: str
) -> None:
    """Record a ``git_commit_vault`` failure in ``hook_events.log``.

    ARC-110: vault auto-commits run detached and fire-and-forget, so a wedged
    or failing git left uncommitted state accruing with no observable signal
    anywhere. An event is the only channel that survives the caller exiting;
    ``vault-stats --hooks N`` then surfaces the accumulation.

    Safe against recursion: ``write_hook_event`` only appends to (and rotates)
    a log file -- it never invokes git, so it cannot re-enter this function.

    Args:
        vault: The vault whose commit failed.
        outcome: ``"timeout"`` or ``"error"``.
        step: ``"add"`` or ``"commit"`` -- which git invocation failed.
        detail: Short diagnostic text (truncated).
    """
    try:
        write_hook_event(
            hook="GitCommitVault",
            project=vault.name,
            duration_ms=0.0,
            vault=vault,
            outcome=outcome,
            step=step,
            detail=detail[:400],
        )
    except Exception as exc:  # noqa: BLE001 — never raise on a best-effort log
        print(f"git commit hook event failed: {exc}", file=sys.stderr)


def git_commit_vault(
    message: str, vault: Path | None = None, paths: list[Path] | None = None
) -> bool:
    """Stage and commit changes to the vault git repository.

    Does nothing and returns False if the vault is not a git repository,
    if git is not available, or if ``git.auto_commit`` is ``false`` in config.
    Never raises exceptions.

    Args:
        message: Commit message.
        vault: Optional vault path. Defaults to resolve_vault().
        paths: Specific paths to stage and commit. If None, stages and commits all
            changes (``git add -A``).

    Returns:
        True if the commit succeeded, False otherwise.
    """
    vault = vault or resolve_vault()
    if not get_config("git", "auto_commit", True, vault=vault):
        return False

    git_marker = vault / ".git"
    if not (git_marker.is_dir() or git_marker.is_file()):
        return False

    # A stale .git/index.lock (left by a killed git process) would make the
    # add/commit below fail silently; clear it first if it is provably stale.
    _clear_stale_index_lock(vault)

    step = "add"  # ARC-110: which git invocation an exception below came from
    try:
        # Stage files
        if paths:
            # SEC-033(e): '--' ends option parsing — a path that happens to
            # look like a flag (e.g. a note literally named '-x.md') must be
            # treated as a path, not an option.
            add_args = ["git", "add", "--"] + [str(p) for p in paths]
        else:
            # The vault-root config.yaml may contain secrets (e.g.
            # ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN under anthropic_env),
            # so auto-commits must never stage it — it would end up on
            # remotes via the documented multi-machine git sync.
            #
            # config.yaml is normally gitignored (the installer adds it), in
            # which case `git add -A` already skips it AND an explicit
            # :(exclude)config.yaml pathspec makes `git add` exit 1 ("paths are
            # ignored") — silently breaking every auto-commit (the root cause of
            # the 2026-07-29 commit stall). Only emit the exclude when
            # config.yaml is NOT already gitignored.
            #
            # SEC-023: config.local.yaml (the documented overlay for secrets
            # and machine-specific overrides) gets the same treatment — the
            # installer's .gitignore is the usual guard, but a vault synced
            # before that entry existed (or a hand-rolled repo) must not leak
            # it through an auto-commit.
            add_args = ["git", "add", "-A", "--", "."]
            for _config_name in ("config.yaml", "config.local.yaml"):
                if (vault / _config_name).exists() and not _git_path_ignored(
                    _config_name, vault
                ):
                    add_args.append(f":(exclude){_config_name}")

        result = subprocess.run(
            add_args,
            cwd=str(vault),
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_SECS,
        )
        if result.returncode != 0:
            _report_git_commit_failure(
                vault, "error", step, (result.stderr or result.stdout or "").strip()
            )
            return False

        step = "commit"
        # Commit -- exit code 1 with "nothing to commit" is not an error
        # SEC-002: message is caller-controlled but project names embedded in it
        # are sanitized by callers using safe_project (see git_commit_vault usages).
        if paths:
            # Scope the commit as well as the preceding add. A vault can already
            # contain staged work from another session, which must remain staged.
            commit_args = [
                "git",
                "commit",
                "--only",
                "-m",
                message,
                "--",
                *[str(p) for p in paths],
            ]
        else:
            commit_args = ["git", "commit", "-m", message]

        result = subprocess.run(
            commit_args,
            cwd=str(vault),
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_SECS,
        )
        if result.returncode == 0:
            return True
        output = (result.stdout or "") + (result.stderr or "")
        if not any(sig in output for sig in _GIT_NOTHING_TO_COMMIT):
            _report_git_commit_failure(vault, "error", step, output.strip())
        return False
    except subprocess.TimeoutExpired:
        _report_git_commit_failure(
            vault,
            "timeout",
            step,
            f"git {step} exceeded the {_GIT_TIMEOUT_SECS}s limit",
        )
        return False
    except OSError as exc:
        _report_git_commit_failure(vault, "error", step, str(exc))
        return False


# ---------------------------------------------------------------------------
# Daily note management
# ---------------------------------------------------------------------------


def get_vault_username(vault: Path | None = None) -> str:
    """Return the configured vault username for daily note naming.

    Reads ``vault.username`` from config.yaml first, then falls back to the
    ``USER`` / ``USERNAME`` environment variable.  Returns ``"unknown"`` if
    neither source yields a non-empty value.

    SEC-010: the username becomes part of a daily-note filename
    (``Daily/YYYY-MM/DD-{username}.md``), so it is validated against
    ``^[A-Za-z0-9._-]{1,64}$``; a value containing a separator (or any other
    unexpected character) would move the note outside ``Daily/YYYY-MM/``.
    An invalid value falls back to ``"user"`` with a one-time warning.

    Used to produce per-user daily note filenames (``DD-{username}.md``) so
    multiple team members can share a vault via git without daily-note conflicts.

    Args:
        vault: Optional vault path whose config supplies ``vault.username``.
            Defaults to resolve_vault().
    """
    username = get_config("vault", "username", "", vault=vault)
    if not username:
        username = os.environ.get("USER", os.environ.get("USERNAME", ""))
    username = username.strip()
    if not username:
        return "unknown"
    if not _VALID_USERNAME_RE.match(username):
        print(
            f"[parsidion] invalid vault username {username!r}; using 'user' "
            "(allowed: letters, digits, '.', '_', '-', max 64 chars)",
            file=sys.stderr,
        )
        return "user"
    return username


# SEC-010: daily-note username charset — filename-safe, no separators.
_VALID_USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def is_valid_vault_username(name: str) -> bool:
    """SEC-010: True when *name* is safe to embed in ``DD-{name}.md``."""
    return bool(_VALID_USERNAME_RE.match(name))


def today_daily_path(vault: Path | None = None) -> Path:
    """Return the path to today's daily note: ``Daily/YYYY-MM/DD-{username}.md``.

    The username suffix prevents merge conflicts when a team shares a vault via
    git -- each member writes to their own file on the same day.  The username is
    resolved by :func:`get_vault_username`.

    Args:
        vault: Optional vault path. Defaults to resolve_vault().
    """
    vault = vault or resolve_vault()
    today = date.today()
    month_dir = f"{today.year:04d}-{today.month:02d}"
    day_file = f"{today.day:02d}-{get_vault_username(vault)}.md"
    return vault / "Daily" / month_dir / day_file


def existing_daily_path(vault: Path | None = None) -> Path | None:
    """Return today's daily note path if it exists, else ``None``.

    Prefers the namespaced ``Daily/YYYY-MM/DD-{username}.md`` path and falls
    back to the legacy un-namespaced ``Daily/YYYY-MM/DD.md`` used by
    pre-migration vaults — the same fallback the compact hooks apply inline.
    Unlike :func:`today_daily_path` the returned path is guaranteed to exist
    (or be ``None``), so callers can read it without a separate existence
    check.

    Args:
        vault: Optional vault path. Defaults to resolve_vault().
    """
    vault = vault or resolve_vault()
    daily_path = today_daily_path(vault=vault)
    if daily_path.is_file():
        return daily_path

    today = date.today()
    month_dir = f"{today.year:04d}-{today.month:02d}"
    legacy = vault / "Daily" / month_dir / f"{today.day:02d}.md"
    if legacy.is_file():
        return legacy
    return None


_SNAPSHOT_HEADING = "## Pre-Compact Snapshot"


def extract_latest_snapshot(daily_content: str) -> str | None:
    """Extract the most recent Pre-Compact Snapshot section from a daily note.

    Scans backwards through the note to find the last occurrence of
    ``## Pre-Compact Snapshot``, then collects all lines belonging to that
    section (until the next ``##``-level heading or end-of-file).

    Args:
        daily_content: Full text of a daily vault note.

    Returns:
        The snapshot section text (including heading), or ``None`` if not found.
    """
    lines = daily_content.splitlines()

    # Find the last occurrence of the snapshot heading
    last_idx: int | None = None
    for i, line in enumerate(lines):
        if line.startswith(_SNAPSHOT_HEADING):
            last_idx = i

    if last_idx is None:
        return None

    # Collect lines from that heading until the next same-level heading or EOF
    section_lines: list[str] = [lines[last_idx]]
    for line in lines[last_idx + 1 :]:
        if line.startswith("## ") and not line.startswith(_SNAPSHOT_HEADING):
            break
        section_lines.append(line)

    return "\n".join(section_lines).strip()


def create_daily_note_if_missing(vault: Path | None = None) -> Path:
    """Create today's daily note from the template if it doesn't exist.

    Replaces ``{{date}}`` in the template with today's date. Returns the
    path to the daily note (whether newly created or already existing).

    Args:
        vault: Optional vault path. Defaults to resolve_vault().
    """
    daily_path = today_daily_path(vault=vault)

    if daily_path.exists():
        return daily_path

    # Ensure the Daily directory exists
    daily_path.parent.mkdir(parents=True, exist_ok=True)

    template_path = resolve_templates_dir() / "daily.md"
    today_str = date.today().isoformat()

    if template_path.is_file():
        template_content = template_path.read_text(encoding="utf-8")
        content = template_content.replace("{{date}}", today_str)
    else:
        # Minimal fallback if template is missing
        content = (
            f"---\ndate: {today_str}\ntype: daily\ntags: [daily]\n---\n\n"
            f"## Sessions\n\n## Key Decisions\n\n## Problems Solved\n\n## Open Questions\n"
        )

    # SEC-127: atomic write so a half-written daily note is never observable
    # by session_start_hook at the next session start.
    atomic_write_text(daily_path, content)
    return daily_path


def _insert_session_section(existing: str, section: str) -> str:
    """Return *existing* with *section* spliced under ``## Sessions``.

    Shared by the locked and fallback paths in :func:`append_session_to_daily`
    so the splice rule cannot drift between them.
    """
    if "## Sessions" in existing:
        sessions_idx = existing.index("## Sessions")
        rest = existing[sessions_idx + len("## Sessions") :]

        # Find the next ## heading after Sessions
        next_heading_match = re.search(r"\n## ", rest)
        if next_heading_match:
            insert_pos = sessions_idx + len("## Sessions") + next_heading_match.start()
            return existing[:insert_pos] + section + existing[insert_pos:]
        return existing + section
    return existing + "\n## Sessions\n" + section


def append_session_to_daily(
    project: str,
    categories: dict[str, list[str]],
    first_summary: str,
    vault_path: Path,
) -> None:
    """Append a session summary section to today's daily note.

    QA-010: Moved from ``session_stop_hook.py`` to ``vault_common.py`` so
    other scripts that need to write daily entries can access it.

    Args:
        project: The project name.
        categories: Detected category keys mapped to excerpts.
        first_summary: The first significant assistant message summary.
        vault_path: The vault root path.
    """
    # Ensure the daily note exists with proper frontmatter from the template.
    # Previously used daily_path.touch(), which created an empty file and left
    # the note without frontmatter if this hook was the first writer of the day.
    daily_path = create_daily_note_if_missing(vault=vault_path)

    now_time = datetime.now().strftime("%H:%M")

    topic_labels = [TRANSCRIPT_CATEGORY_LABELS.get(cat, cat) for cat in categories]
    topics_str = ", ".join(topic_labels) if topic_labels else "General"

    # Truncate the summary for the daily note
    summary_text = first_summary[:300].replace("\n", " ").strip()
    if not summary_text:
        summary_text = "Session completed"

    section = (
        f"\n### Session: {project} ({now_time})\n"
        f"- **Topics**: {topics_str}\n"
        f"- **Summary**: {summary_text}\n"
    )

    # SEC-126b: the wrapper's detached ``nohup`` makes concurrent writers
    # routine (parallel Claude sessions ending at the same time both call
    # session_stop_hook, which both call this); the read-modify-write must
    # be serialized.
    #
    # SEC-015: the lock is a SIBLING ``<daily>.lock`` file, not the note.
    # atomic_write_text (SEC-127) publishes via os.replace, giving the note
    # a new inode — a flock held on the note itself only excludes writers
    # that opened the same pre-replace inode, so a writer arriving after
    # any replace locks the fresh inode immediately and both appends land.
    # The sibling lock path is stable across replaces, so every writer
    # serializes on the same lock for the full read + write window.
    lock_path = daily_path.with_name(daily_path.name + ".lock")
    try:
        lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(lock_fd, "a", encoding="utf-8") as lock_fh:
            flock_exclusive(lock_fh)
            try:
                existing = daily_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                existing = ""
            atomic_write_text(daily_path, _insert_session_section(existing, section))
    except OSError:
        # If we cannot even open the lock file, fall back to the prior
        # best-effort path — creating a missing daily note must not be fatal.
        try:
            existing = daily_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            existing = ""
        atomic_write_text(daily_path, _insert_session_section(existing, section))


# ---------------------------------------------------------------------------
# Vault directory management
# ---------------------------------------------------------------------------


# Folders outside taxonomy control: always created, never pruned.
_SYSTEM_DIRS: frozenset[str] = frozenset({"Daily", "Templates", "History"})


def ensure_vault_dirs(vault: Path | None = None) -> None:
    """Create any missing vault directories.

    SEC-114: the vault root holds ``embeddings.db`` (37 MB+ of indexed note
    text) plus ``pending_summaries.jsonl``, ``dead_letters.jsonl``,
    ``hook_events.log``, and ``config.yaml`` — all 0644 by default and
    world-readable under a default ``umask 022``. ``mkdir(mode=...)`` is
    ignored when the dir exists, so a one-time ``mkdir -m 700`` on the root
    is far cheaper than chmod-ing thousands of notes, and closes the same
    confidentiality class as SEC-007/SEC-110 by restricting the whole root.

    Args:
        vault: Optional vault path. Defaults to resolve_vault().
    """
    vault = vault or resolve_vault()
    try:
        vault.mkdir(parents=True, exist_ok=True, mode=0o700)
    except FileExistsError:
        # pathlib swallows EEXIST only when is_dir() already agreed at its own
        # re-check, so this escapes when the root is present but not a usable
        # directory: a regular file, a broken symlink, or a rename window
        # mid-restore. Re-check here so a window that has since restored the
        # directory proceeds, and a stable non-directory fails with a clear
        # error instead of a bare FileExistsError.
        if not vault.is_dir():
            raise VaultConfigError(
                f"vault root {vault} exists but is not a directory; "
                "move it aside or remove it before use"
            ) from None
    try:
        os.chmod(vault, 0o700)
    except OSError:
        pass
    if taxonomy_is_set(vault):
        taxonomy = resolve_taxonomy(vault)
        keep = set(taxonomy.folders) | _SYSTEM_DIRS
        for dirname in sorted(keep):
            (vault / dirname).mkdir(exist_ok=True)
        # Prune only truly empty top-level folders a taxonomy displaced.
        protected = keep | EXCLUDE_DIRS
        for child in vault.iterdir():
            if (
                child.name in protected
                or child.name.startswith(".")
                or child.is_symlink()
                or not child.is_dir()
            ):
                continue
            try:
                if not any(child.iterdir()):
                    child.rmdir()
            except OSError:
                pass
    else:
        for dirname in VAULT_DIRS:
            (vault / dirname).mkdir(exist_ok=True)

    # Ensure Templates symlink points to the skill templates
    templates_dir = resolve_templates_dir()
    templates_link = vault / "Templates"
    if templates_link.is_dir() and not templates_link.is_symlink():
        # Only create symlink if the directory is empty (freshly created by us)
        try:
            if not any(templates_link.iterdir()):
                templates_link.rmdir()
                templates_link.symlink_to(templates_dir)
        except OSError:
            pass
    elif not templates_link.exists():
        try:
            templates_link.symlink_to(templates_dir)
        except OSError:
            # Fall back to a plain directory if symlink fails
            templates_link.mkdir(exist_ok=True)
