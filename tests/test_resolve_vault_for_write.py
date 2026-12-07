"""ARC-303: writer CLIs fail closed when a vault override is rejected."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Generator
from pathlib import Path

import pytest

from parsidion.core import vault_path

_SCRIPTS_DIR = (
    Path(__file__).resolve().parent.parent / "skills" / "parsidion" / "scripts"
)
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


class _Env:
    def __init__(self, home: Path, default: Path, rejected: Path) -> None:
        self.home = home
        self.default = default
        self.rejected = rejected


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[_Env]:
    """HOME in a tmp dir, an empty default vault, and an unregistered CLAUDE_VAULT."""
    home = tmp_path / "home"
    default = home / "ParsidionVault"
    rejected = tmp_path / "unregistered-vault"
    for d in (home, default, rejected):
        d.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("VAULT_ROOT", raising=False)
    monkeypatch.setenv("CLAUDE_VAULT", str(rejected))
    monkeypatch.chdir(tmp_path)
    vault_path.resolve_vault.cache_clear()  # type: ignore[attr-defined]
    vault_path.drain_resolution_warnings()
    yield _Env(home, default, rejected)
    vault_path.resolve_vault.cache_clear()  # type: ignore[attr-defined]
    vault_path.drain_resolution_warnings()


def _snapshot(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_resolve_vault_for_write_raises_on_rejected_env(env: _Env) -> None:
    with pytest.raises(vault_path.VaultConfigError, match="CLAUDE_VAULT"):
        vault_path.resolve_vault_for_write(cwd=env.home)


def test_resolve_vault_for_write_raises_on_rejected_project_marker(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLAUDE_VAULT")
    project = env.home / "proj"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "vault").write_text("no-such-name\n", encoding="utf-8")
    with pytest.raises(vault_path.VaultConfigError, match="no-such-name"):
        vault_path.resolve_vault_for_write(cwd=project)


def test_resolve_vault_for_write_ignores_stale_warnings_and_cache(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A previous (cached) resolution recorded a warning...
    vault_path.resolve_vault(cwd=env.home)
    # ...but the override is now gone, so a writer must not fail on it.
    monkeypatch.delenv("CLAUDE_VAULT")
    assert vault_path.resolve_vault_for_write(cwd=env.home) == env.default


def test_resolve_vault_for_write_rejects_cached_bad_override(env: _Env) -> None:
    # The first (cached) resolution consumed the warning; the writer variant
    # must still see the rejected override on its own call.
    vault_path.resolve_vault(cwd=env.home)
    vault_path.drain_resolution_warnings()
    with pytest.raises(vault_path.VaultConfigError):
        vault_path.resolve_vault_for_write(cwd=env.home)


def test_resolve_vault_for_write_accepts_explicit_default(env: _Env) -> None:
    assert vault_path.resolve_vault_for_write(str(env.default)) == env.default.resolve()


def _writer(module: str, argv: list[str]) -> tuple[Callable[[], None], list[str]]:
    mod = importlib.import_module(module)
    return mod.main, argv


_WRITERS: list[tuple[str, list[str]]] = [
    ("update_index", ["update_index.py"]),
    ("parsidion.doctor.cli", ["vault_doctor.py", "--fix-frontmatter"]),
    ("parsidion.vault_merge", ["vault-merge", "--scan"]),
    ("parsidion.vault_new", ["vault-new", "--type", "pattern", "--title", "Probe"]),
    ("parsidion.vault_supersede", ["vault-supersede", "a", "b"]),
    ("parsidion.vault_rules", ["vault-rules", "approve", "a", "--execute"]),
    ("summarize_sessions", ["summarize_sessions.py"]),
    ("parsidion.vault_conflicts", ["vault-conflicts", "--execute"]),
]


@pytest.mark.parametrize(
    ("module", "argv"), _WRITERS, ids=[module for module, _ in _WRITERS]
)
def test_writer_exits_2_and_leaves_default_vault_untouched(
    env: _Env,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    module: str,
    argv: list[str],
) -> None:
    if module == "summarize_sessions":
        # PEP 723 entry with the anyio dependency; the dev-group CI env has
        # none, and the entry's own behavior under test needs no anyio.
        pytest.importorskip("anyio")
    main, args = _writer(module, argv)
    monkeypatch.setattr(sys, "argv", args)
    before_default = _snapshot(env.default)
    before_rejected = _snapshot(env.rejected)

    with pytest.raises(SystemExit) as excinfo:
        main()

    assert excinfo.value.code == 2
    assert "error:" in capsys.readouterr().err
    assert _snapshot(env.default) == before_default == []
    assert _snapshot(env.rejected) == before_rejected == []
