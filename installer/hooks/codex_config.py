"""Codex ``config.toml`` hooks feature-flag management.

Stdlib-only — no third-party dependencies.
"""

from __future__ import annotations

import re
from pathlib import Path

from installer.hooks.io import _atomic_write_text, _file_lock
from installer.ui import _confirm, _err, _ok, _step, _warn


# ---------------------------------------------------------------------------
# Codex config feature flag
# ---------------------------------------------------------------------------


def _set_codex_hooks_in_features_section(content: str, *, yes: bool) -> str | None:
    """Return updated Codex config text, or None when no safe edit is available."""
    lines = content.splitlines()
    if not lines:
        return "[features]\nhooks = true\n"

    features_start: int | None = None
    features_end = len(lines)
    section_re = re.compile(r"^\s*\[([^\]]+)]\s*(?:#.*)?$")
    for index, line in enumerate(lines):
        match = section_re.match(line)
        if not match:
            continue
        section_name = match.group(1).strip()
        if section_name == "features":
            features_start = index
            features_end = len(lines)
            for end_index in range(index + 1, len(lines)):
                if section_re.match(lines[end_index]):
                    features_end = end_index
                    break
            break

    if features_start is None:
        suffix = "" if content.endswith("\n") else "\n"
        return content + suffix + "\n[features]\nhooks = true\n"

    codex_hooks_re = re.compile(
        r"^(\s*hooks\s*=\s*)(true|false)(\s*(?:#.*)?)$", re.IGNORECASE
    )
    codex_hooks_key_re = re.compile(r"^\s*hooks\s*=")
    for index in range(features_start + 1, features_end):
        match = codex_hooks_re.match(lines[index])
        if not match:
            if codex_hooks_key_re.match(lines[index]):
                _warn("Ambiguous hooks setting; leaving Codex config unchanged")
                return None
            continue
        value = match.group(2).lower()
        if value == "true":
            return content
        if not yes and not _confirm("Enable hooks in Codex config?", default=True):
            _warn("Codex hooks are disabled; add `hooks = true` manually")
            return None
        lines[index] = f"{match.group(1)}true{match.group(3)}"
        return "\n".join(lines) + "\n"

    insert_at = features_end
    lines.insert(insert_at, "hooks = true")
    return "\n".join(lines) + "\n"


def enable_codex_hooks_config(
    codex_home: Path,
    dry_run: bool = False,
    yes: bool = False,
) -> None:
    """Ensure CODEX_HOME/config.toml enables native Codex hooks."""
    config_file = codex_home / "config.toml"
    if config_file.exists():
        try:
            content = config_file.read_text(encoding="utf-8")
        except OSError as exc:
            _warn(f"Could not read {config_file}: {exc}")
            return
    else:
        content = ""

    updated = _set_codex_hooks_in_features_section(content, yes=yes)
    if updated is None:
        _warn("Add this manually to Codex config:\n[features]\nhooks = true")
        return
    if updated == content:
        _ok("Codex hooks already enabled")
        return

    _step(f"Enable Codex hooks in {config_file}", dry_run=dry_run)
    if dry_run:
        return
    with _file_lock(config_file):
        try:
            _atomic_write_text(config_file, updated)
            _ok(f"Updated {config_file}")
        except OSError as exc:
            _err(f"Could not write {config_file}: {exc}")


def _unset_codex_hooks_in_features_section(content: str) -> str:
    """Return Codex config text with the ``[features] hooks = true`` line removed.

    SEC-116 / ARC-022: closes the disconnect asymmetry where ``connect codex``
    flipped ``[features] hooks = true`` but ``disconnect codex`` left it set.
    A leftover ``hooks = true`` does not load parsidion hooks on its own
    (those are registered in hooks.json, which disconnect does remove) but
    it does enable the Codex native hooks feature unnecessarily. Removing
    the line entirely is the safest choice; if the user has other hooks
    configured, ``hooks = true`` is the Codex default and can be re-enabled
    manually. Idempotent: if the line is absent or already removed, the
    content is returned unchanged.
    """
    lines = content.splitlines(keepends=True)
    out: list[str] = []
    for line in lines:
        # Drop a single ``hooks = true`` line we recognize. Leave ``hooks = false``
        # untouched (the user explicitly disabled it) and leave ambiguous forms
        # (``codex_hooks = true``, custom keys) for the human to handle.
        if re.match(r"^\s*hooks\s*=\s*true\s*(?:#.*)?$", line, re.IGNORECASE):
            continue
        out.append(line)

    cleaned = "".join(out)
    # Drop an empty [features] section header left behind by the removal.
    cleaned = re.sub(
        r"\n\[features\]\s*(?=\n\[|\Z)",
        "\n",
        cleaned,
    )
    return cleaned


def disable_codex_hooks_config(
    codex_home: Path,
    dry_run: bool = False,
) -> None:
    """Revert the ``[features] hooks = true`` line added by ``enable_codex_hooks_config``.

    SEC-116: paired with ``enable_codex_hooks_config`` so disconnect
    leaves Codex config the way connect found it. No-ops when the line
    is absent. Ambiguous forms (``codex_hooks = true``, custom regex
    misses) are left for the human to edit.
    """
    config_file = codex_home / "config.toml"
    if not config_file.exists():
        return
    try:
        content = config_file.read_text(encoding="utf-8")
    except OSError as exc:
        _warn(f"Could not read {config_file}: {exc}")
        return

    updated = _unset_codex_hooks_in_features_section(content)
    if updated == content:
        return

    _step(f"Remove [features] hooks=true from {config_file}", dry_run=dry_run)
    if dry_run:
        return
    with _file_lock(config_file):
        try:
            _atomic_write_text(config_file, updated)
            _ok(f"Reverted Codex hooks flag in {config_file}")
        except OSError as exc:
            _err(f"Could not write {config_file}: {exc}")
