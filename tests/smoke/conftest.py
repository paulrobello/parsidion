"""ENH-069 runtime-path smoke fixtures.

The smoke suite drives the real external entry points (entry scripts, MCP ops
tools, the installer's hook registration) as subprocesses with an isolated
``HOME`` and a disposable vault. Nothing here may touch the developer's real
vault: every subprocess runs with a temp ``HOME`` (so the *default* vault is
the fixture too) and, where a script takes one, an explicit ``--vault``.

The suite is skipped unless ``PARSIDION_SMOKE=1`` (set by ``make smoke``), so a
plain ``pytest tests/`` run stays fast and unit-level.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_ROOT = REPO_ROOT / "skills" / "parsidion" / "scripts"
MCP_SRC = REPO_ROOT / "parsidion-mcp" / "src"

_NOTES: dict[str, str] = {
    "Patterns/worker-pool-backoff.md": (
        "---\n"
        "date: 2026-07-31\n"
        "type: pattern\n"
        "tags: [worker-pool, backoff]\n"
        "confidence: high\n"
        "sources: []\n"
        'related: ["[[sqlite-lock-retry]]"]\n'
        "---\n"
        "# Worker pool backoff\n\n"
        "Use exponential backoff with jitter in the worker pool to avoid\n"
        "thundering herds when retrying failed jobs.\n"
    ),
    "Debugging/sqlite-lock-retry.md": (
        "---\n"
        "date: 2026-07-31\n"
        "type: debugging\n"
        "tags: [sqlite, locking]\n"
        "confidence: high\n"
        "sources: []\n"
        'related: ["[[worker-pool-backoff]]"]\n'
        "---\n"
        "# SQLite lock retry\n\n"
        "A database is locked error under concurrent writers is fixed by a\n"
        "busy timeout plus a bounded retry with backoff.\n"
    ),
    "Patterns/atomic-file-replace.md": (
        "---\n"
        "date: 2026-07-31\n"
        "type: pattern\n"
        "tags: [filesystem, atomic]\n"
        "confidence: medium\n"
        "sources: []\n"
        'related: ["[[worker-pool-backoff]]"]\n'
        "---\n"
        "# Atomic file replace\n\n"
        "Write to a temp file in the same directory, fsync, then rename over\n"
        "the target so readers never observe a partial file.\n"
    ),
}

# No git commits, no embedding-model download.
_VAULT_CONFIG = "git:\n  auto_commit: false\nembeddings:\n  enabled: false\n"


def _uv_dir(env_var: str, subcommand: list[str]) -> str | None:
    """Return the real uv cache/python dir so an isolated HOME does not re-download."""
    configured = os.environ.get(env_var)
    if configured:
        return configured
    try:
        result = subprocess.run(
            ["uv", *subcommand], capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = result.stdout.strip()
    return out if result.returncode == 0 and out else None


def isolated_env(home: Path) -> dict[str, str]:
    """Environment for a smoke subprocess: temp HOME, no vault override.

    ``UV_CACHE_DIR`` / ``UV_PYTHON_INSTALL_DIR`` keep pointing at the real
    locations (resolved before HOME changes) so uv reuses its caches.
    ``PARSIDION_STATIC_ONLY`` suppresses background embedding/parsight spawns.
    ``PYTHONPATH`` is deliberately absent: callers add what their consumer sets.
    """
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"CLAUDE_VAULT", "CLAUDECODE", "PYTHONPATH", "XDG_CONFIG_HOME"}
    }
    env["HOME"] = str(home)
    env["PARSIDION_STATIC_ONLY"] = "1"
    cache = _uv_dir("UV_CACHE_DIR", ["cache", "dir"])
    if cache:
        env["UV_CACHE_DIR"] = cache
    python_dir = _uv_dir("UV_PYTHON_INSTALL_DIR", ["python", "dir"])
    if python_dir:
        env["UV_PYTHON_INSTALL_DIR"] = python_dir
    return env


@dataclass(frozen=True)
class SmokeEnv:
    home: Path
    vault: Path
    env: dict[str, str]
    run: Callable[..., subprocess.CompletedProcess[str]]
    run_with_env: Callable[..., subprocess.CompletedProcess[str]]


def run_isolated(
    argv: list[str], env: dict[str, str], cwd: Path, timeout: float = 240.0
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if os.environ.get("PARSIDION_SMOKE") == "1":
        return
    skip = pytest.mark.skip(reason="runtime smoke runs only under `make smoke`")
    smoke_dir = Path(__file__).resolve().parent
    for item in items:
        if smoke_dir in Path(str(item.fspath)).resolve().parents:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def smoke_env(tmp_path_factory: pytest.TempPathFactory) -> SmokeEnv:
    """Disposable home plus a three-note vault registered as the default vault.

    The vault is ``<home>/ParsidionVault`` and the named default in
    ``vaults.yaml``, so code that reads the default vault's config regardless
    of ``--vault`` sees the fixture's config, never the real one.
    """
    home = tmp_path_factory.mktemp("home")
    vault = home / "ParsidionVault"
    for folder in ("Patterns", "Debugging", "Daily"):
        (vault / folder).mkdir(parents=True)
    for rel, body in _NOTES.items():
        (vault / rel).write_text(body, encoding="utf-8")
    (vault / "config.yaml").write_text(_VAULT_CONFIG, encoding="utf-8")
    cfg = home / ".config" / "parsidion"
    cfg.mkdir(parents=True)
    (cfg / "vaults.yaml").write_text(
        f"default: smoke\nvaults:\n  smoke: {vault}\n", encoding="utf-8"
    )
    env = isolated_env(home)

    def run(
        argv: list[str], timeout: float = 240.0
    ) -> subprocess.CompletedProcess[str]:
        return run_isolated(argv, env, home, timeout)

    def run_with_env(
        argv: list[str], custom_env: dict[str, str], timeout: float = 240.0
    ) -> subprocess.CompletedProcess[str]:
        return run_isolated(argv, custom_env, home, timeout)

    return SmokeEnv(home=home, vault=vault, env=env, run=run, run_with_env=run_with_env)
