"""Hook registration and removal for all supported runtimes.

Handles merging and removing Parsidion-managed hooks in:
  - Claude Code settings.json
  - Codex hooks.json
  - Antigravity config/hooks.json

Layout (ARC-305): ``io`` (atomic writes, file lock), ``identity`` (command
identity and legacy cleanup), ``runtime`` (adapter-driven Claude/Codex
registration), ``antigravity``, ``codex_config`` (config.toml feature flag).
This package re-exports the former flat ``installer.hooks`` surface, including
the private names tests and sibling installer modules import. Patch a name on
the submodule that defines it, not here: a patch on this package does not
reach the submodule's own references.

Stdlib-only — no third-party dependencies.
"""

from __future__ import annotations

from pathlib import Path

from installer.hooks.antigravity import (
    _antigravity_hooks_file,
    _antigravity_safe_to_edit,
    _read_named_hooks,
    merge_antigravity_hooks,
    remove_antigravity_hooks,
)
from installer.hooks.codex_config import (
    _set_codex_hooks_in_features_section,
    _unset_codex_hooks_in_features_section,
    disable_codex_hooks_config,
    enable_codex_hooks_config,
)
from installer.hooks.identity import (
    _filter_hook_entries,
    _find_hook,
    _hook_already_registered,
    _hook_command,
    _is_legacy_managed_hook_command,
    _legacy_hook_command,
    _managed_hook_command,
    _normalize_hook_command,
    remove_legacy_hooks,
)
from installer.hooks.io import _atomic_write_json, _atomic_write_text, _file_lock
from installer.hooks.runtime import (
    _LEGACY_MS_TIMEOUT_THRESHOLD,
    _adapter,
    _build_entry,
    _build_managed_command,
    _merge_runtime_hooks,
    _read_runtime_hooks,
    _runtime_hooks_file,
    _spec,
    merge_codex_hooks,
    merge_hooks,
    remove_codex_hooks,
    remove_installed_hooks,
    remove_runtime_hooks,
)
from installer.paths import (
    _HOOK_MATCHERS,
    _HOOK_OPTIONS,
    _HOOK_SCRIPTS,
    LEGACY_SKILL_NAME,
    SKILL_NAME,
)

__all__ = [
    "LEGACY_SKILL_NAME",
    "Path",
    "SKILL_NAME",
    "_HOOK_MATCHERS",
    "_HOOK_OPTIONS",
    "_HOOK_SCRIPTS",
    "_LEGACY_MS_TIMEOUT_THRESHOLD",
    "_adapter",
    "_antigravity_hooks_file",
    "_antigravity_safe_to_edit",
    "_atomic_write_json",
    "_atomic_write_text",
    "_build_entry",
    "_build_managed_command",
    "_file_lock",
    "_filter_hook_entries",
    "_find_hook",
    "_hook_already_registered",
    "_hook_command",
    "_is_legacy_managed_hook_command",
    "_legacy_hook_command",
    "_managed_hook_command",
    "_merge_runtime_hooks",
    "_normalize_hook_command",
    "_read_named_hooks",
    "_read_runtime_hooks",
    "_runtime_hooks_file",
    "_set_codex_hooks_in_features_section",
    "_spec",
    "_unset_codex_hooks_in_features_section",
    "disable_codex_hooks_config",
    "enable_codex_hooks_config",
    "merge_antigravity_hooks",
    "merge_codex_hooks",
    "merge_hooks",
    "remove_antigravity_hooks",
    "remove_codex_hooks",
    "remove_installed_hooks",
    "remove_legacy_hooks",
    "remove_runtime_hooks",
]
