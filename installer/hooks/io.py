"""Atomic-write and file-lock primitives for hook-config read-modify-write cycles.

Stdlib-only — no third-party dependencies.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path


# ---------------------------------------------------------------------------
# Atomic-write + flock helpers (SEC-105 / ARC-018)
# ---------------------------------------------------------------------------
#
# Two composition primitives used by every config read-modify-write cycle:
#   * ``_atomic_write_*`` — crash-safe writes (tmp + os.replace, mode-preserving).
#   * ``_file_lock`` — POSIX flock sidecar serialising concurrent installers.
#
# Windows has no fcntl.flock; on that platform the context manager is a no-op
# (the tmp+replace write still protects against crash truncation, just not
# against a concurrent installer process — which is rare on Windows where
# symlinks aren't used and ``install_skill`` copytree is the slower path).

try:
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None  # type: ignore[assignment]


def _atomic_write_json(path: Path, data: dict) -> None:
    """Write *data* to *path* via tmp + ``os.replace`` so a crash mid-write
    cannot truncate the destination.

    Preserves the existing file's mode when *path* already exists (so a
    0600 ``settings.json`` stays 0600). The tmp file is created in the same
    directory so ``os.replace`` is atomic on POSIX and Windows. Reused by
    ARC-018 for the remaining config-write sites.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2) + "\n"
    mode = 0o644
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        # Destination does not exist yet — fall back to default umask-derived.
        pass
    tmp_fd, tmp_path = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as tmp:
            tmp.write(payload)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, data: str) -> None:
    """Write text *data* to *path* atomically (tmp + os.replace).

    Mirror of ``_atomic_write_json`` for non-JSON text files (TOML, YAML,
    shell hooks, markdown). Mode-preserving on an existing destination.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = 0o644
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        pass
    tmp_fd, tmp_path = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as tmp:
            tmp.write(data)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


@contextlib.contextmanager
def _file_lock(target: Path):
    """Hold an exclusive flock on ``<target>.lock`` for the duration of a RMW.

    Creates the sidecar lock file as a sibling of *target* (so they share a
    directory and therefore a lock namespace). No-op on Windows where
    ``fcntl`` is unavailable — the atomic write still guards against
    truncation, only the cross-process serialisation is lost.

    The sidecar is intentionally not removed on release: a stale ``.lock``
    file is harmless (flock is advisory and per-fd) and removing it would
    race with any waiter.
    """
    lock_path = target.parent / (target.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        if _fcntl is not None:
            _fcntl.flock(fd, _fcntl.LOCK_EX)
        try:
            yield
        finally:
            if _fcntl is not None:
                _fcntl.flock(fd, _fcntl.LOCK_UN)
    finally:
        os.close(fd)
