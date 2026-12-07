"""QA-302: every ``get_config`` call inside a function that holds a resolved
vault must pass ``vault=`` so multi-vault callers read the config of the vault
they operate on (ARC-101), not the process-cwd default.

AST based, not grep: multi-line calls defeat line matching.
"""

from __future__ import annotations

import ast
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "parsidion" / "scripts"
_VAULT_NAMES = frozenset({"vault", "vault_path"})

# Qualified ``<relpath>::<function>`` names that intentionally read the default
# vault's config even though a vault-named binding is in scope.
# The two CLI ``main`` functions read argparse defaults (``--model``, ``--top``,
# ``--min-score``) before ``--vault`` has been parsed, so no vault exists yet.
_ALLOWLIST: frozenset[str] = frozenset(
    {"build_embeddings.py::main", "parsidion/vault_search.py::main"}
)


def _is_get_config(call: ast.Call) -> bool:
    func = call.func
    return (isinstance(func, ast.Name) and func.id == "get_config") or (
        isinstance(func, ast.Attribute) and func.attr == "get_config"
    )


def _function_binds_vault(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    args = fn.args
    params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    if args.vararg:
        params.append(args.vararg)
    if args.kwarg:
        params.append(args.kwarg)
    if any(a.arg in _VAULT_NAMES for a in params):
        return True
    return any(
        isinstance(node, ast.Name)
        and isinstance(node.ctx, ast.Store)
        and node.id in _VAULT_NAMES
        for node in ast.walk(fn)
    )


def _missing_vault_calls(tree: ast.AST) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not _function_binds_vault(fn):
            continue
        for node in ast.walk(fn):
            if (
                isinstance(node, ast.Call)
                and _is_get_config(node)
                and not any(kw.arg == "vault" for kw in node.keywords)
            ):
                found.append((fn.name, node.lineno))
    return found


def test_get_config_calls_thread_the_resolved_vault() -> None:
    offenders: list[str] = []
    for path in sorted(_SCRIPTS.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(_SCRIPTS).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for name, lineno in _missing_vault_calls(tree):
            if f"{rel}::{name}" not in _ALLOWLIST:
                offenders.append(f"{rel}::{name}:{lineno}")
    assert not offenders, (
        "get_config() called without vault= inside a function that holds a "
        "resolved vault:\n  " + "\n  ".join(offenders)
    )


def test_gate_flags_a_multiline_call_missing_vault() -> None:
    source = (
        "def f(vault):\n"
        "    return get_config('a', 'b',\n"
        "                      True)\n"
        "def g(vault):\n"
        "    return get_config('a', 'b', True, vault=vault)\n"
        "def h():\n"
        "    return get_config('a', 'b', True)\n"
    )
    assert _missing_vault_calls(ast.parse(source)) == [("f", 2)]


def _scripts_on_path() -> None:
    import sys

    scripts = str(_SCRIPTS)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)


def test_git_commit_vault_honours_the_passed_vaults_config(
    tmp_path: Path, monkeypatch
) -> None:
    """Vault A disables auto_commit, default vault B enables it: committing to A
    must read A's config, not the default vault's."""
    import subprocess

    _scripts_on_path()
    from parsidion.core import vault_config, vault_fs

    vault_a = tmp_path / "A"
    vault_b = tmp_path / "B"
    for vault, flag in ((vault_a, "false"), (vault_b, "true")):
        vault.mkdir()
        (vault / "config.yaml").write_text(
            f"git:\n  auto_commit: {flag}\n", encoding="utf-8"
        )
        subprocess.run(["git", "init", "-q", str(vault)], check=True)
        (vault / "note.md").write_text("x\n", encoding="utf-8")

    monkeypatch.setattr(vault_fs, "resolve_vault", lambda *a, **k: vault_b)
    monkeypatch.setattr(vault_config, "resolve_vault", lambda *a, **k: vault_b)

    assert vault_fs.git_commit_vault("test", vault=vault_a) is False
    log = subprocess.run(
        ["git", "-C", str(vault_a), "log", "--oneline"],
        capture_output=True,
        text=True,
    )
    assert log.stdout.strip() == ""


def test_get_vault_username_reads_the_passed_vaults_config(tmp_path: Path) -> None:
    _scripts_on_path()
    from parsidion.core import vault_fs

    vault = tmp_path / "V"
    vault.mkdir()
    (vault / "config.yaml").write_text("vault:\n  username: alice\n", encoding="utf-8")
    assert vault_fs.get_vault_username(vault) == "alice"
    assert vault_fs.today_daily_path(vault).name.endswith("-alice.md")
