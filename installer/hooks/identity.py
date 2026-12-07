"""Hook command identity, normalization, lookup and legacy cleanup.

Stdlib-only — no third-party dependencies.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from installer.colors import bold
from installer.hooks.io import _atomic_write_json, _file_lock
from installer.paths import _HOOK_SCRIPTS, LEGACY_SKILL_NAME, SKILL_NAME
from installer.ui import _err, _ok, _step, _warn


# ---------------------------------------------------------------------------
# Hook command builders
# ---------------------------------------------------------------------------


def _managed_hook_command(claude_dir: Path, skill_name: str, event: str) -> str:
    """Return the managed hook command string for a skill and event."""
    script = _HOOK_SCRIPTS[event]
    script_path = claude_dir / "skills" / skill_name / "scripts" / script
    try:
        rel = script_path.relative_to(Path.home())
        # SEC-003: quote after the tilde — an unquoted `~` still tilde-expands
        # while the quoted tail keeps spaces (and other shell metacharacters)
        # from word-splitting the path.
        rel_str = f"~/{shlex.quote(rel.as_posix())}"
    except ValueError:
        rel_str = shlex.quote(script_path.as_posix())

    if script.endswith(".sh"):
        return rel_str
    return f"uv run --no-project {rel_str}"


def _hook_command(claude_dir: Path, event: str) -> str:
    """Return the hook command string for a given event.

    Uses ~ notation so the path is portable across user accounts.
    Shell scripts (.sh) are invoked directly; Python scripts are run via
    ``uv run --no-project`` to ensure the correct Python interpreter.
    """
    return _managed_hook_command(claude_dir, SKILL_NAME, event)


def _legacy_hook_command(claude_dir: Path, event: str) -> str:
    """Return the legacy managed hook command string for a given event."""
    return _managed_hook_command(claude_dir, LEGACY_SKILL_NAME, event)


# ---------------------------------------------------------------------------
# Hook entry helpers
# ---------------------------------------------------------------------------


def _normalize_hook_command(command: str) -> str:
    """Return *command* normalized for exact hook command comparisons."""
    return command.replace("\\", "/").strip()


def _is_legacy_managed_hook_command(command: str, claude_dir: Path, event: str) -> bool:
    """Return True when *command* is an exact managed parsidion-cc legacy hook."""
    return _normalize_hook_command(command) == _normalize_hook_command(
        _legacy_hook_command(claude_dir, event)
    )


def _find_hook(
    hooks_list: list[dict], command: str, *, nested_only: bool = False
) -> tuple[dict | None, dict | None]:
    """Return ``(entry, handler)`` for the hook matching *command*, or ``(None, None)``.

    *entry* is the ``{"matcher": ..., "hooks": [...]}`` wrapper (the matcher
    lives there, so the merge path needs it to compare and upgrade on
    reinstall); *handler* is the command object itself. Flat command objects
    (antigravity session events — agy CLI's parser rejects nested entries
    there) are their own entry and handler, unless *nested_only* is set, which
    skips them (Claude settings only ever carry the nested shape).
    """
    for entry in hooks_list:
        if not isinstance(entry, dict):
            continue
        if "hooks" not in entry:
            if not nested_only and entry.get("command", "") == command:
                return entry, entry
            continue
        hooks = entry.get("hooks", [])
        if not isinstance(hooks, list):
            continue
        for hook in hooks:
            if isinstance(hook, dict) and hook.get("command", "") == command:
                return entry, hook
    return None, None


def _hook_already_registered(hooks_list: list[dict], command: str) -> bool:
    """Return True if any entry in hooks_list already has this command."""
    return _find_hook(hooks_list, command)[1] is not None


def _filter_hook_entries(
    event_hooks: list[dict],
    predicate,
) -> tuple[list[dict], bool]:
    """Remove hook handlers matching *predicate* while preserving unrelated hooks.

    Empty hook entries are removed. Returns the filtered entries and whether
    anything changed.
    """
    filtered_entries: list[dict] = []
    changed = False

    for entry in event_hooks:
        if not isinstance(entry, dict):
            filtered_entries.append(entry)
            continue
        hooks = entry.get("hooks", [])
        if not isinstance(hooks, list):
            filtered_entries.append(entry)
            continue

        kept_hooks = []
        for hook in hooks:
            if isinstance(hook, dict) and predicate(hook):
                changed = True
                continue
            kept_hooks.append(hook)

        if kept_hooks:
            new_entry = dict(entry)
            new_entry["hooks"] = kept_hooks
            filtered_entries.append(new_entry)
        else:
            changed = True

    return filtered_entries, changed


def remove_legacy_hooks(
    claude_dir: Path,
    settings_file: Path,
    dry_run: bool = False,
) -> bool:
    """Remove managed legacy parsidion-cc hook registrations from settings.json."""
    with _file_lock(settings_file):
        if not settings_file.exists():
            return False

        try:
            settings = json.loads(settings_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            _warn(f"Could not read settings.json for legacy cleanup: {exc}")
            return False

        hooks_section: dict = settings.get("hooks", {})
        changed = False

        for event, _script_name in _HOOK_SCRIPTS.items():
            event_hooks: list[dict] = hooks_section.get(event, [])
            filtered, event_changed = _filter_hook_entries(
                event_hooks,
                lambda hook, event=event: _is_legacy_managed_hook_command(
                    str(hook.get("command", "")), claude_dir, event
                ),
            )
            if event_changed:
                _step(f"Remove legacy hook {bold(event)}", dry_run=dry_run)
                changed = True
                if filtered:
                    hooks_section[event] = filtered
                elif event in hooks_section:
                    del hooks_section[event]

        if changed and not dry_run:
            try:
                _atomic_write_json(settings_file, settings)
                _ok(f"Updated {settings_file}")
            except OSError as exc:
                _err(f"Could not write {settings_file}: {exc}")

        return changed
