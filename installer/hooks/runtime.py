"""Adapter-driven hook registration for Claude, Codex and the shared runtime core.

Stdlib-only — no third-party dependencies.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from installer.colors import bold, dim
from installer.hooks.identity import (
    _filter_hook_entries,
    _find_hook,
    _hook_already_registered,
)
from installer.hooks.io import _atomic_write_json, _file_lock
from installer.paths import _HOOK_MATCHERS, _HOOK_OPTIONS, SKILL_NAME
from installer.ui import _err, _ok, _print, _step, _warn

import parsidion.agent_adapter as agent_adapter  # ENH-006: runtime registry (scripts/ on sys.path via installer/__init__)

# Claude Code ``timeout`` is in seconds. Parsidion-managed handlers holding an
# int at or above this were registered in milliseconds by older installers.
_LEGACY_MS_TIMEOUT_THRESHOLD = 1000


# ---------------------------------------------------------------------------
# Runtime hook registration (shared core)
# ---------------------------------------------------------------------------
# _merge_runtime_hooks drives one read-modify-write pass over a runtime's hook
# config, adapter-driven (ENH-006). The per-runtime merge/remove wrappers below
# delegate here; the codex/antigravity file-helper + entry-shape code that used to
# live here collapsed into _read_runtime_hooks / _build_entry / the adapter.


def _merge_runtime_hooks(
    adapter: agent_adapter.AgentAdapter,
    runtime_home: Path,
    claude_dir: Path,
    dry_run: bool = False,
    verbose: bool = False,
) -> None:
    """Shared read-modify-write core for Parsidion-managed runtime hooks.

    Drives one RMW pass over the runtime's hook config file: take a flock,
    read+validate via ``_read_runtime_hooks`` (malformed JSON / wrong shape is
    reported with the runtime's label and skipped), then iterate
    ``adapter.event_scripts`` and register any event whose managed command is
    not already present. Malformed event entries (non-dict, non-list
    ``hooks``) are preserved verbatim — only our managed command is ever
    appended. Writes go through ``_atomic_write_json`` so a crash mid-write
    cannot truncate the file.

    ENH-006: driven by an ``AgentAdapter`` + the generic helpers, replacing the
    former ``_RuntimeHookSpec``.

    Args:
        adapter: Runtime descriptor; its ``install`` InstallerSpec carries the
            config filename / event scripts / entry shape (ARC-105).
        runtime_home: Config-directory root for the runtime (``~/.codex`` /
            ``~/.gemini``); the hook file is ``runtime_home / adapter.hooks_config_filename``.
        claude_dir: Claude Code config directory (``~/.claude``) — used to
            resolve the managed hook command paths.
        dry_run: When True, print registrations but skip the file write.
        verbose: When True, emit a line per already-registered event.
    """
    spec = _spec(adapter)
    label = adapter.display_name or adapter.name
    config_file = _runtime_hooks_file(spec, adapter.name, runtime_home)
    with _file_lock(config_file):
        data = _read_runtime_hooks(spec, adapter.name, config_file)
        if data is None:
            return

        hooks_section: dict = data["hooks"]
        added: list[str] = []
        skipped: list[str] = []

        for event in spec.event_scripts:
            command = _build_managed_command(spec, claude_dir, event)
            event_hooks = hooks_section.setdefault(event, [])
            if not isinstance(event_hooks, list):
                _warn(f"{label} hook event {event} is not a list; skipping")
                continue
            if _hook_already_registered(event_hooks, command):
                _print(
                    f"  {label} hook {event} already registered",
                    verbose_only=True,
                    verbose=verbose,
                )
                skipped.append(event)
                continue

            new_entry = _build_entry(spec, event, command)
            _step(
                f"Register {label} hook {bold(event)}: {dim(command)}",
                dry_run=dry_run,
            )
            if not dry_run:
                event_hooks.append(new_entry)
            added.append(event)

        if dry_run:
            return

        if added:
            try:
                _atomic_write_json(config_file, data)
                _ok(f"Updated {config_file}")
            except OSError as exc:
                _err(f"Could not write {config_file}: {exc}")
        elif skipped:
            _ok(f"All {label} hooks already registered")


# ---------------------------------------------------------------------------
# Codex hook management
# ---------------------------------------------------------------------------


def merge_codex_hooks(
    codex_home: Path,
    claude_dir: Path,
    dry_run: bool = False,
    verbose: bool = False,
) -> None:
    """Merge Parsidion-managed Codex hooks into ``CODEX_HOME/hooks.json``.

    Thin wrapper over the shared ``_merge_runtime_hooks`` core; all
    per-runtime behaviour (file path, reader, entry shape, timeout units)
    lives on the codex AgentAdapter (ENH-006).

    Args:
        codex_home: Path to the Codex config directory (``~/.codex`` on a
            default install). ``hooks.json`` is created or appended inside.
        claude_dir: Path to the Claude Code config directory (``~/.claude``)
            — used to resolve the managed hook command paths under
            ``skills/parsidion/scripts/``.
        dry_run: When True, print the registrations that would be made but
            leave ``hooks.json`` untouched.
        verbose: When True, emit a line per already-registered hook;
            otherwise already-registered events are silent.
    """
    _merge_runtime_hooks(_adapter("codex"), codex_home, claude_dir, dry_run, verbose)


# ---------------------------------------------------------------------------
# Generic runtime-hook core (ENH-006)
# ---------------------------------------------------------------------------
# Adapter-driven equivalents of the per-runtime helpers above. The remove side
# collapses onto ``remove_runtime_hooks``; the merge side follows in phase 3.


def _adapter(name: str) -> agent_adapter.AgentAdapter:
    """Look up a built-in adapter (always registered at agent_adapter import)."""
    adapter = agent_adapter.get(name)
    if adapter is None:
        raise RuntimeError(f"built-in adapter {name!r} is not registered")
    return adapter


def _spec(adapter: agent_adapter.AgentAdapter) -> agent_adapter.InstallerSpec:
    """Unwrap the adapter's InstallerSpec for the installer-side helpers.

    ARC-105: the helpers below consume purely installer-side declarative
    data, so they take the spec (+ the runtime name for messages). Raising
    here preserves the former ValueError a config-less adapter hit in
    ``_runtime_hooks_file``.
    """
    spec = adapter.install
    if spec is None:
        raise ValueError(f"adapter {adapter.name!r} has no installer spec")
    return spec


def _runtime_hooks_file(
    spec: agent_adapter.InstallerSpec, runtime_name: str, runtime_home: Path
) -> Path:
    """Resolve a runtime's hook-config file from its home dir + spec filename."""
    if spec.hooks_config_filename is None:
        raise ValueError(f"adapter {runtime_name!r} has no hook config file")
    return runtime_home / spec.hooks_config_filename


def _read_runtime_hooks(
    spec: agent_adapter.InstallerSpec, runtime_name: str, hooks_file: Path
) -> dict | None:
    """Read + validate a runtime hook config; None when unsafe to edit.

    Ensures a ``hooks`` sub-dict exists (matching the codex/antigravity readers).
    """
    label = spec.display_name or runtime_name
    if not hooks_file.exists():
        return {"hooks": {}}
    try:
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        _warn(f"Could not read {hooks_file}: {exc}; skipping {label} hook update")
        return None
    if not isinstance(data, dict):
        _warn(f"{hooks_file} is not a JSON object; skipping {label} hook update")
        return None
    hooks_section = data.setdefault("hooks", {})
    if not isinstance(hooks_section, dict):
        _warn(
            f"{hooks_file} has non-object hooks section; skipping {label} hook update"
        )
        return None
    return data


def _build_managed_command(
    spec: agent_adapter.InstallerSpec, claude_dir: Path, event: str
) -> str:
    """Build the managed hook command for (spec, event).

    ``.sh`` scripts run directly; Python via ``uv run --no-project`` — identical
    to the per-runtime ``_managed_*_hook_command`` builders.
    """
    script = spec.event_scripts[event]
    script_path = claude_dir / "skills" / SKILL_NAME / "scripts" / script
    try:
        rel = script_path.relative_to(Path.home())
        # SEC-003: quote after the tilde — see _managed_hook_command.
        display = f"~/{shlex.quote(rel.as_posix())}"
    except ValueError:
        display = shlex.quote(script_path.as_posix())
    if script.endswith(".sh"):
        return display
    return f"uv run --no-project {display}"


def _build_entry(spec: agent_adapter.InstallerSpec, event: str, command: str) -> dict:
    """Build the per-event hook entry dict from the spec's declarative fields.

    Matches the former ``_build_codex_entry`` / ``_build_antigravity_entry`` output
    exactly (key order included): a ``matcher`` + ``hooks`` list whose hook
    carries an optional ``name`` (Antigravity schema), ``type``, ``command``,
    ``timeout``. Flat-entry runtimes (antigravity session events; agy CLI's
    parser rejects nested entries there) emit bare command objects instead.
    """
    if spec.flat_entries:
        entry: dict[str, object] = {"type": "command", "command": command}
        if spec.entry_timeout:
            entry["timeout"] = spec.entry_timeout
        return entry
    hook: dict[str, object] = {"type": "command", "command": command}
    if spec.entry_timeout:
        hook["timeout"] = spec.entry_timeout
    matcher = spec.event_matchers.get(event, spec.entry_matcher)
    return {"matcher": matcher, "hooks": [hook]}


def remove_runtime_hooks(
    adapter: agent_adapter.AgentAdapter,
    runtime_home: Path,
    claude_dir: Path,
    dry_run: bool = False,
) -> bool:
    """Remove Parsidion-managed hook commands for *adapter* from its config.

    Generic collapse of remove_codex_hooks / remove_antigravity_hooks /
    remove_installed_hooks — identical behaviour, driven by the adapter's config
    filename, event scripts, and managed-command builder.
    """
    spec = adapter.install
    if spec is None or spec.hooks_config_filename is None:
        return False  # extension-only runtimes (e.g. pi) have no hook config
    label = adapter.display_name or adapter.name
    hooks_file = _runtime_hooks_file(spec, adapter.name, runtime_home)
    with _file_lock(hooks_file):
        data = _read_runtime_hooks(spec, adapter.name, hooks_file)
        if data is None:
            return False
        if not hooks_file.exists():
            _warn(f"{label} {spec.hooks_config_filename} not found: {hooks_file}")
            return False
        hooks_section: dict = data["hooks"]
        changed = False
        for event in spec.event_scripts:
            command = _build_managed_command(spec, claude_dir, event)
            event_hooks = hooks_section.get(event, [])
            if not isinstance(event_hooks, list):
                continue
            filtered, event_changed = _filter_hook_entries(
                event_hooks,
                lambda hook, command=command: hook.get("command", "") == command,
            )
            if event_changed:
                _step(f"Remove {label} hook {bold(event)}", dry_run=dry_run)
                changed = True
                if filtered:
                    hooks_section[event] = filtered
                elif event in hooks_section:
                    del hooks_section[event]
        if changed and not dry_run:
            try:
                _atomic_write_json(hooks_file, data)
                _ok(f"Updated {hooks_file}")
            except OSError as exc:
                _err(f"Could not write {hooks_file}: {exc}")
        elif not changed:
            _warn(f"No Parsidion {label} hook registrations found.")
        return changed


def remove_codex_hooks(
    codex_home: Path,
    claude_dir: Path,
    dry_run: bool = False,
) -> bool:
    """Remove only Parsidion-managed Codex hook commands from hooks.json.

    Thin wrapper over the shared ``remove_runtime_hooks`` core (ENH-006).
    """
    return remove_runtime_hooks(_adapter("codex"), codex_home, claude_dir, dry_run)


# ---------------------------------------------------------------------------
# Claude (settings.json) hook management
# ---------------------------------------------------------------------------


def merge_hooks(
    claude_dir: Path,
    settings_file: Path,
    dry_run: bool = False,
    verbose: bool = False,
    enable_ai_mode: bool = False,
) -> None:
    """Load settings.json, add vault hooks if missing, write back.

    SEC-105: a parse failure on a pre-existing settings.json is a hard
    bail-out that leaves the file untouched — never a reset to ``{}``. The
    previous behaviour silently discarded the user's ``permissions.allow``,
    ``permissions.deny``, ``env``, ``statusLine``, MCP servers, and every
    non-parsidion hook behind a single yellow warning on every install.

    ARC-018: the entire RMW cycle runs under a flock sidecar
    (``settings.json.lock``) so two concurrent installers — or an installer
    racing Claude Code's own settings write — cannot lose either side's
    changes. The write itself is the SEC-105 atomic tmp+replace.
    SessionStart's timeout comes from ``installer.paths._HOOK_OPTIONS``
    (60000ms — matches the codex and omp/pi runtimes) and is applied to both
    new registrations and existing lower-valued handlers in this same RMW
    cycle. *enable_ai_mode* no longer changes the timeout (the 60s budget
    covers every selector backend); it only drives the vault-config half in
    ``installer.skill``.
    """
    claude = _adapter("claude")
    claude_spec = _spec(claude)
    with _file_lock(settings_file):
        pre_existing = settings_file.exists()
        original_bytes: bytes | None = None
        settings: dict = {}
        if pre_existing:
            try:
                original_bytes = settings_file.read_bytes()
                settings = json.loads(original_bytes.decode("utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                # Bail out: do NOT reset to {} and do NOT write. Mirrors the
                # Codex/Antigravity readers at _read_codex_hooks/_read_antigravity_settings
                # and remove_installed_hooks. SEC-105.
                _err(
                    f"Could not parse {settings_file}: {exc}\n"
                    "       Leaving it untouched. Fix the syntax (often a stray "
                    "trailing comma) and re-run."
                )
                return
            if not isinstance(settings, dict):
                _err(f"{settings_file} is not a JSON object; leaving it untouched.")
                return
        else:
            _warn(f"{settings_file} not found — creating a minimal one")

        hooks_section: dict = settings.setdefault("hooks", {})
        added: list[str] = []
        skipped: list[str] = []

        for event in claude.event_scripts:
            command = _build_managed_command(claude_spec, claude_dir, event)
            event_hooks: list[dict] = hooks_section.setdefault(event, [])
            desired_options = _HOOK_OPTIONS.get(event, {})
            desired_matcher = _HOOK_MATCHERS.get(event, "")

            existing_entry, existing_handler = _find_hook(
                event_hooks, command, nested_only=True
            )
            if existing_handler is not None and existing_entry is not None:
                # Claude Code reads ``timeout`` in seconds; older installs
                # registered milliseconds (10000, 60000). A managed handler
                # still holding a millisecond-scale value is migrated, unless
                # the event already declares its own desired timeout.
                target_options = dict(desired_options)
                legacy_timeout = existing_handler.get("timeout")
                if (
                    "timeout" not in target_options
                    and isinstance(legacy_timeout, int)
                    and not isinstance(legacy_timeout, bool)
                    and legacy_timeout >= _LEGACY_MS_TIMEOUT_THRESHOLD
                ):
                    target_options["timeout"] = max(1, legacy_timeout // 1000)
                needs_update = any(
                    existing_handler.get(k) != v for k, v in target_options.items()
                )
                # The matcher is entry-level (PreToolUse carries "Read|Edit");
                # a pre-existing entry registered before matchers existed is
                # raised to its event's desired matcher on reinstall.
                needs_update = needs_update or (
                    existing_entry.get("matcher") != desired_matcher
                )
                if not needs_update:
                    _print(
                        dim(f"  Hook {event} already registered"),
                        verbose_only=True,
                        verbose=verbose,
                    )
                    skipped.append(event)
                    continue
                options_text = ", ".join(f"{k}={v}" for k, v in target_options.items())
                _step(
                    f"Update hook {bold(event)} options: {dim(options_text)}"
                    + (
                        f", matcher={desired_matcher}"
                        if existing_entry.get("matcher") != desired_matcher
                        else ""
                    ),
                    dry_run=dry_run,
                )
                if not dry_run:
                    existing_handler.update(target_options)
                    existing_entry["matcher"] = desired_matcher
                added.append(event)
                continue
            hook_handler: dict = {
                "type": "command",
                "command": command,
                "timeout": 10,
            }
            hook_handler.update(desired_options)

            new_entry: dict = {
                "matcher": desired_matcher,
                "hooks": [hook_handler],
            }
            _step(f"Register hook {bold(event)}: {dim(command)}", dry_run=dry_run)
            if not dry_run:
                event_hooks.append(new_entry)
            added.append(event)

        if dry_run:
            return

        if added:
            # SEC-105: before the first mutation of a pre-existing settings.json,
            # snapshot it to settings.json.bak so a botched merge is recoverable.
            # Overwrites any prior .bak. The write itself goes through
            # _atomic_write_json (tmp + os.replace, mode-preserving).
            if pre_existing and original_bytes is not None:
                backup = settings_file.with_suffix(settings_file.suffix + ".bak")
                try:
                    backup.write_bytes(original_bytes)
                    # SEC-025: write_bytes creates at umask (often 0644);
                    # the backup mirrors settings.json, which can carry
                    # hooks/env config, so inherit the source file's mode.
                    try:
                        backup.chmod(settings_file.stat().st_mode & 0o777)
                    except OSError:
                        pass
                    _print(
                        dim(f"  Backup of prior settings → {backup}"),
                        verbose_only=True,
                        verbose=verbose,
                    )
                except OSError as exc:
                    # Non-fatal: the atomic write below still protects against
                    # truncation. We just lose the convenience recovery file.
                    _warn(f"Could not write backup {backup}: {exc}")
            try:
                _atomic_write_json(settings_file, settings)
                _ok(f"Updated {settings_file}")
            except OSError as exc:
                _err(f"Could not write {settings_file}: {exc}")
        elif skipped:
            _ok("All hooks already registered")


def remove_installed_hooks(
    claude_dir: Path,
    settings_file: Path,
    dry_run: bool = False,
) -> bool:
    """Remove only Parsidion-managed hook registrations from settings.json.

    Thin wrapper over the shared ``remove_runtime_hooks`` core (ENH-006).
    Returns True when at least one managed hook registration was found.
    """
    return remove_runtime_hooks(
        _adapter("claude"), settings_file.parent, claude_dir, dry_run
    )
