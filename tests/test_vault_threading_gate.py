"""ENH-072: entry points resolve the vault once and thread it explicitly.

Root-cause gate for the QA-302 / ARC-303 / embeddings-enabled default-vault
bug class. Any argument-less ``resolve_vault()`` call, and any ``get_config()``
call without ``vault=``, is a place where a helper can land on a different
vault than the one the entry point chose. Each surviving site must be listed
in the allowlists below with the reason it is safe.

AST based, not grep: multi-line calls and ``resolve_vault(None)`` defeat line
matching. The allowlists are checked both ways, so an entry whose call has
since been threaded fails the gate and must be deleted.
"""

from __future__ import annotations

import ast
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "parsidion" / "scripts"

_COMPAT = (
    "optional-vault compat fallback: every in-repo caller passes the vault; "
    "kept for parsidion-mcp and tests that omit it"
)
_ENTRY = "entry-point resolution: no vault exists yet at this point"
_HOOK_FAIL_OPEN = "hook fail-open branch (SEC-P001): resolve_vault(cwd=...) just failed"
_CONFIG_BOOTSTRAP = "reads config before --vault is parsed or at import time"

# ``<relpath>::<function>`` -> reason. ``<module>`` marks module-scope calls.
_RESOLVE_ALLOWLIST: dict[str, str] = {
    # entry points and process-level resolution
    "pre_tool_use_hook.py::run_injection": _HOOK_FAIL_OPEN,
    "user_prompt_submit_hook.py::_run_recall": _HOOK_FAIL_OPEN,
    "summarize_sessions.py::_iter_registered_vaults": (
        "--all-vaults enumerator: the default vault is one of the vaults to visit"
    ),
    "parsidion/core/vault_config.py::_load_config_cached": (
        "argument-less config load IS the default-vault resolution; callers "
        "with a vault pass vault="
    ),
    "parsidion/core/vault_config.py::config_key_sources": (
        "mirrors _load_config_cached for argument-less callers"
    ),
    "parsidion/doctor/_state.py::_active_vault": (
        "doctor state accessor: reads the module vault set by doctor main(), "
        "falling back to the ARC-001 scope"
    ),
    "parsidion/doctor/_state.py::_rel": "same doctor-state fallback as _active_vault",
    # optional-vault compat fallbacks
    "parsidion/cli/search/embeddings.py::_embed_query": _COMPAT,
    "parsidion/cli/search/metadata.py::_apply_grep_filter": _COMPAT,
    "parsidion/cli/search/metadata.py::_get_all_notes_as_results": _COMPAT,
    "parsidion/cli/stats/rollups.py::run_monthly": _COMPAT,
    "parsidion/cli/stats/rollups.py::run_weekly": _COMPAT,
    "parsidion/cli/stats/summary.py::run_no_db_summary": _COMPAT,
    "parsidion/core/note_index/query.py::query_note_index": _COMPAT,
    "parsidion/core/note_index/snapshot.py::load_session_index_snapshot": _COMPAT,
    "parsidion/core/parsight_backend.py::_resolve_binary": _COMPAT,
    "parsidion/core/parsight_backend.py::_spawn_watch_command": _COMPAT,
    "parsidion/core/parsight_backend.py::daemon_watches_vault": _COMPAT,
    "parsidion/core/parsight_backend.py::doc_links_raw": _COMPAT,
    "parsidion/core/parsight_backend.py::ensure_vault_indexed": _COMPAT,
    "parsidion/core/parsight_backend.py::find_code_raw": _COMPAT,
    "parsidion/core/parsight_backend.py::parsight_search": _COMPAT,
    "parsidion/core/parsight_backend.py::spawn_background_index": _COMPAT,
    "parsidion/core/parsight_backend.py::vault_index_fresh": _COMPAT,
    "parsidion/core/vault_fs.py::append_to_pending": _COMPAT,
    "parsidion/core/vault_fs.py::ensure_vault_dirs": _COMPAT,
    "parsidion/core/vault_fs.py::existing_daily_path": _COMPAT,
    "parsidion/core/vault_fs.py::git_commit_vault": _COMPAT,
    "parsidion/core/vault_fs.py::migrate_pending_paths": _COMPAT,
    "parsidion/core/vault_fs.py::today_daily_path": _COMPAT,
    "parsidion/core/vault_fs.py::write_hook_event": _COMPAT,
    "parsidion/core/vault_health.py::compute_health_report": _COMPAT,
    "parsidion/core/vault_hooks.py::_configured_env_defaults": _COMPAT,
    "parsidion/core/vault_index.py::_walk_vault_notes": _COMPAT,
    "parsidion/core/vault_index.py::build_compact_index": _COMPAT,
    "parsidion/core/vault_index.py::build_context_block": _COMPAT,
    "parsidion/core/vault_index.py::note_index_age": _COMPAT,
    "parsidion/core/vault_links.py::find_related_by_semantic": _COMPAT,
    "parsidion/core/vault_metrics.py::collect_dead_letters": _COMPAT,
    "parsidion/core/vault_metrics.py::collect_hooks": _COMPAT,
    "parsidion/core/vault_metrics.py::collect_no_db_summary": _COMPAT,
    "parsidion/core/vault_metrics.py::collect_pending": _COMPAT,
    "parsidion/core/vault_metrics.py::collect_timeline": _COMPAT,
    "parsidion/core/vault_path.py::get_embeddings_db_path": _COMPAT,
    "parsidion/summarizer/dedup.py::read_project_names": _COMPAT,
    "parsidion/vault_review.py::_pending_path": _COMPAT,
    "parsidion/vault_tui.py::interactive_search": _COMPAT,
}

_GET_CONFIG_ALLOWLIST: dict[str, str] = {
    "build_embeddings.py::main": _CONFIG_BOOTSTRAP,
    "parsidion/vault_search.py::main": _CONFIG_BOOTSTRAP,
    "parsidion/cli/search/_common.py::<module>": (
        "import-time default model id, read before any vault is chosen"
    ),
}


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _is_argless_resolve(call: ast.Call) -> bool:
    """True for ``resolve_vault()``, ``resolve_vault(None)``, ``resolve_vault(explicit=None)``."""
    if _call_name(call) != "resolve_vault":
        return False
    if any(kw.arg is None for kw in call.keywords) or any(
        isinstance(a, ast.Starred) for a in call.args
    ):
        return False
    explicit = call.args[0] if call.args else None
    for kw in call.keywords:
        if kw.arg == "explicit":
            explicit = kw.value
    cwd_given = len(call.args) > 1 or any(kw.arg == "cwd" for kw in call.keywords)
    if cwd_given:
        return False
    return explicit is None or _is_none(explicit)


def _is_vaultless_get_config(call: ast.Call) -> bool:
    """True for ``get_config(...)`` with no ``vault=`` and no 4th positional."""
    if _call_name(call) != "get_config":
        return False
    if any(kw.arg is None for kw in call.keywords) or any(
        isinstance(a, ast.Starred) for a in call.args
    ):
        return False
    return len(call.args) < 4 and not any(kw.arg == "vault" for kw in call.keywords)


class _Collector(ast.NodeVisitor):
    def __init__(self) -> None:
        self._stack: list[str] = []
        self.resolve: list[tuple[str, int]] = []
        self.config: list[tuple[str, int]] = []

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._stack.append(node.name)
        self.generic_visit(node)
        self._stack.pop()

    visit_FunctionDef = _enter
    visit_AsyncFunctionDef = _enter

    def visit_Call(self, node: ast.Call) -> None:
        where = self._stack[-1] if self._stack else "<module>"
        if _is_argless_resolve(node):
            self.resolve.append((where, node.lineno))
        if _is_vaultless_get_config(node):
            self.config.append((where, node.lineno))
        self.generic_visit(node)


def _scan_source(source: str) -> _Collector:
    collector = _Collector()
    collector.visit(ast.parse(source))
    return collector


def _scan_tree() -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    resolve: dict[str, list[int]] = {}
    config: dict[str, list[int]] = {}
    for path in sorted(_SCRIPTS.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(_SCRIPTS).as_posix()
        collector = _scan_source(path.read_text(encoding="utf-8"))
        for where, lineno in collector.resolve:
            resolve.setdefault(f"{rel}::{where}", []).append(lineno)
        for where, lineno in collector.config:
            config.setdefault(f"{rel}::{where}", []).append(lineno)
    return resolve, config


def test_no_unlisted_argless_resolve_vault() -> None:
    resolve, _ = _scan_tree()
    offenders = sorted(
        f"{key}:{lines}"
        for key, lines in resolve.items()
        if key not in _RESOLVE_ALLOWLIST
    )
    assert not offenders, (
        "argument-less resolve_vault() outside the allowlist. Resolve the vault "
        "once in main() and pass it down (vault=...), or add the site to "
        "_RESOLVE_ALLOWLIST with a reason:\n  " + "\n  ".join(offenders)
    )


def test_no_unlisted_vaultless_get_config() -> None:
    _, config = _scan_tree()
    offenders = sorted(
        f"{key}:{lines}"
        for key, lines in config.items()
        if key not in _GET_CONFIG_ALLOWLIST
    )
    assert not offenders, (
        "get_config() without vault= outside the allowlist. Pass vault=<resolved "
        "vault>, or add the site to _GET_CONFIG_ALLOWLIST with a reason:\n  "
        + "\n  ".join(offenders)
    )


def test_allowlists_have_no_stale_entries() -> None:
    resolve, config = _scan_tree()
    stale = sorted(
        [f"resolve_vault: {k}" for k in _RESOLVE_ALLOWLIST if k not in resolve]
        + [f"get_config: {k}" for k in _GET_CONFIG_ALLOWLIST if k not in config]
    )
    assert not stale, (
        "allowlist entries whose call no longer exists; delete them:\n  "
        + "\n  ".join(stale)
    )


def test_detector_flags_every_argless_resolve_shape() -> None:
    source = (
        "def a():\n    return resolve_vault()\n"
        "def b():\n    return vault_path.resolve_vault(None)\n"
        "def c():\n    return resolve_vault(explicit=None)\n"
        "def d(v):\n    return resolve_vault(v)\n"
        "def e(c):\n    return resolve_vault(cwd=c)\n"
        "def f(v):\n    return resolve_vault(explicit=v)\n"
        "def g():\n    return resolve_vault(\n    )\n"
        "X = resolve_vault()\n"
    )
    found = _scan_source(source).resolve
    assert [w for w, _ in found] == ["a", "b", "c", "g", "<module>"]


def test_detector_flags_get_config_without_vault() -> None:
    source = (
        "def a():\n    return get_config('s', 'k')\n"
        "def b(v):\n    return get_config('s', 'k', 1, vault=v)\n"
        "def c(v):\n    return get_config('s', 'k', 1, v)\n"
        "def d():\n    return cfg.get_config('s', 'k',\n                          1)\n"
    )
    assert [w for w, _ in _scan_source(source).config] == ["a", "d"]
