"""Antigravity (agy) named-hooks registration and removal.

Stdlib-only — no third-party dependencies.
"""

from __future__ import annotations

import json
from pathlib import Path

from installer.colors import bold, dim
from installer.hooks.io import _atomic_write_json, _file_lock
from installer.hooks.runtime import (
    _adapter,
    _build_entry,
    _build_managed_command,
    _spec,
)
from installer.ui import _err, _ok, _print, _step, _warn


# ---------------------------------------------------------------------------
# Antigravity hook management
# ---------------------------------------------------------------------------


def _antigravity_hooks_file(home: Path) -> Path:
    """Return the Antigravity global named-hooks configuration path."""
    return home / "config" / "hooks.json"


def _antigravity_safe_to_edit(home: Path, hooks_file: Path) -> bool:
    """Reject config paths whose symlink resolution escapes *home* (SEC-116)."""
    try:
        resolved_home = home.resolve()
        resolved_file = hooks_file.resolve()
    except OSError as exc:
        _warn(f"Cannot resolve Antigravity hook path {hooks_file} ({exc}); skipping.")
        return False
    if not resolved_file.is_relative_to(resolved_home):
        _warn(
            f"Refusing to follow symlink {hooks_file} -> {resolved_file}: "
            f"target is outside {resolved_home}."
        )
        return False
    return True


def _read_named_hooks(hooks_file: Path) -> dict | None:
    """Read a named-hooks JSON object, returning None for unsafe input."""
    if not hooks_file.exists():
        return {}
    try:
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        _warn(f"Could not read {hooks_file}: {exc}; skipping Antigravity hook update")
        return None
    if not isinstance(data, dict):
        _warn(f"{hooks_file} is not a JSON object; skipping Antigravity hook update")
        return None
    return data


def merge_antigravity_hooks(
    antigravity_home: Path,
    claude_dir: Path,
    dry_run: bool = False,
    verbose: bool = False,
) -> None:
    """Merge Parsidion's named hook into Antigravity's global hooks.json."""
    adapter = _adapter("antigravity")
    spec = _spec(adapter)
    hooks_file = _antigravity_hooks_file(antigravity_home)
    if not _antigravity_safe_to_edit(antigravity_home, hooks_file):
        return
    with _file_lock(hooks_file):
        data = _read_named_hooks(hooks_file)
        if data is None:
            return
        named = data.get("parsidion", {})
        if not isinstance(named, dict):
            _warn(f"{hooks_file} has a non-object parsidion hook; skipping update")
            return
        # Rebuild Parsidion's own block fresh from the spec: flat command
        # entries (agy CLI's parser rejects nested {"matcher", "hooks"}
        # entries on session events — live-verified 2026-11-22, agy 1.5.14).
        # Wholesale per-event replacement also retires the 2026-09-era
        # nested PreInvocation wiring; a leftover nested entry would make
        # agy reject the whole hooks.json. Sibling top-level hook names
        # (other tools' registrations) are preserved untouched.
        fresh: dict[str, object] = {}
        added: list[str] = []
        skipped: list[str] = []
        for event in spec.event_scripts:
            command = _build_managed_command(spec, claude_dir, event)
            entry = _build_entry(spec, event, command)
            fresh[event] = [entry]
            if named.get(event) == [entry]:
                skipped.append(event)
                _print(
                    f"  Antigravity hook {event} already registered",
                    verbose_only=True,
                    verbose=verbose,
                )
                continue
            _step(
                f"Register Antigravity hook {bold(event)}: {dim(command)}",
                dry_run=dry_run,
            )
            added.append(event)
        if dry_run:
            return
        if added or named != fresh:
            data["parsidion"] = fresh
            try:
                _atomic_write_json(hooks_file, data)
                _ok(f"Updated {hooks_file}")
            except OSError as exc:
                _err(f"Could not write {hooks_file}: {exc}")
        elif skipped:
            _ok("All Antigravity hooks already registered")


def remove_antigravity_hooks(
    antigravity_home: Path,
    claude_dir: Path,
    dry_run: bool = False,
) -> bool:
    """Remove only Parsidion's named Antigravity hook key."""
    del claude_dir  # retained for the common runtime-helper call signature
    hooks_file = _antigravity_hooks_file(antigravity_home)
    if not _antigravity_safe_to_edit(antigravity_home, hooks_file):
        return False
    with _file_lock(hooks_file):
        data = _read_named_hooks(hooks_file)
        if data is None or not hooks_file.exists():
            return False
        if "parsidion" not in data:
            _warn("No Parsidion Antigravity hook registrations found.")
            return False
        _step("Remove Antigravity parsidion hooks", dry_run=dry_run)
        if dry_run:
            return True
        del data["parsidion"]
        try:
            if data:
                _atomic_write_json(hooks_file, data)
            else:
                hooks_file.unlink()
            _ok(f"Updated {hooks_file}")
        except OSError as exc:
            _err(f"Could not update {hooks_file}: {exc}")
            return False
        return True
