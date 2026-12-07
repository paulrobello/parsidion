"""ENH-072: a ``--vault A`` run must leave the default vault B untouched.

Vault A disables ``git.auto_commit`` and ``event_log``; default vault B enables
both. If any helper under ``update_index.py`` re-resolves the vault instead of
using the one ``main`` chose, it reads B's config (or writes into B) and the
assertions below fail. Runs the real script in a subprocess against tmp vaults
with ``HOME`` and ``XDG_CONFIG_HOME`` redirected, so nothing can reach the real
``~/ParsidionVault``.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "parsidion" / "scripts"

_NOTE = (
    "---\ndate: 2026-12-01\ntype: pattern\ntags: [x]\n"
    'related: ["[[{stem}]]"]\n---\n\n# {stem}\n'
)


def _git(vault: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(vault), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _make_vault(root: Path, name: str, flag: str) -> Path:
    vault = root / name
    (vault / "Patterns").mkdir(parents=True)
    (vault / "Patterns" / f"note-{name}.md").write_text(
        _NOTE.format(stem=f"note-{name}"), encoding="utf-8"
    )
    (vault / "config.yaml").write_text(
        f"git:\n  auto_commit: {flag}\n"
        f"event_log:\n  enabled: {flag}\n"
        "parsight:\n  enabled: false\n"
        "embeddings:\n  enabled: false\n",
        encoding="utf-8",
    )
    (vault / "hook_events.log").write_text('{"hook": "seed"}\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(vault)], check=True)
    _git(vault, "config", "user.email", "t@example.invalid")
    _git(vault, "config", "user.name", "t")
    _git(vault, "add", "-A")
    _git(vault, "commit", "-q", "-m", "seed")
    return vault


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "absent"


def test_vault_flag_run_leaves_default_vault_untouched(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    xdg = tmp_path / "xdg"
    (xdg / "parsidion").mkdir(parents=True)
    vault_a = _make_vault(tmp_path, "A", "false")
    vault_b = _make_vault(tmp_path, "B", "true")
    (xdg / "parsidion" / "vaults.yaml").write_text(
        f"default: b\nvaults:\n  a: {vault_a}\n  b: {vault_b}\n", encoding="utf-8"
    )
    log_a = vault_a / "hook_events.log"
    log_b = vault_b / "hook_events.log"

    b_head = _git(vault_b, "rev-parse", "HEAD")
    b_commits = _git(vault_b, "rev-list", "--count", "HEAD")
    b_log = _digest(log_b)
    b_files = sorted(p.name for p in vault_b.iterdir())
    a_commits = _git(vault_a, "rev-list", "--count", "HEAD")
    a_log = _digest(log_a)

    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"CLAUDE_VAULT", "VAULT_ROOT", "XDG_CONFIG_HOME"}
    }
    env.update(
        HOME=str(home),
        XDG_CONFIG_HOME=str(xdg),
        PARSIDION_STATIC_ONLY="1",
        PARSIGHT_MCP_URL="http://127.0.0.1:1/mcp",
    )
    result = subprocess.run(
        [sys.executable, str(_SCRIPTS / "update_index.py"), "--vault", str(vault_a)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr

    assert (vault_a / "CLAUDE.md").exists(), "run did not target vault A"
    assert not (vault_b / "CLAUDE.md").exists()
    assert _git(vault_b, "rev-parse", "HEAD") == b_head
    assert _git(vault_b, "rev-list", "--count", "HEAD") == b_commits
    assert _git(vault_b, "status", "--porcelain") == ""
    assert _digest(log_b) == b_log
    assert sorted(p.name for p in vault_b.iterdir()) == b_files
    assert _git(vault_a, "rev-list", "--count", "HEAD") == a_commits, (
        "A has git.auto_commit: false but received a commit"
    )
    assert _digest(log_a) == a_log, (
        "A has event_log.enabled: false but an event was logged"
    )
    assert not home.joinpath("ParsidionVault").exists()
