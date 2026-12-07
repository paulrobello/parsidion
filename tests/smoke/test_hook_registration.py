"""ENH-069: what the installer registers must match what Claude Code reads.

QA-301: the installer wrote hook ``timeout`` values in milliseconds
(``SessionStart: 60000``) while Claude Code reads seconds and caps the contract
at the 600 s default, so hooks ran for hours instead of a minute. Unit tests
asserted the settings.json *shape* they themselves produced. This test runs the
real installer into a throwaway ``HOME`` and checks the written registrations
against the consumer's contract.
"""

from __future__ import annotations

import json
import shlex
import shutil
from pathlib import Path

import pytest

from tests.smoke.conftest import REPO_ROOT, SmokeEnv, isolated_env, run_isolated

pytestmark = [
    pytest.mark.skipif(shutil.which("uv") is None, reason="uv not on PATH"),
    pytest.mark.timeout(300),
]

# Claude Code contract: ``timeout`` is in seconds and defaults to 600.
_MAX_TIMEOUT_SECONDS = 600


@pytest.fixture(scope="module")
def installed_settings(
    smoke_env: SmokeEnv, tmp_path_factory: pytest.TempPathFactory
) -> dict:
    # A dedicated HOME: the installer writes config.yaml, initializes a vault
    # repository and rebuilds the index in the vault it targets, none of which
    # belongs in the shared fixture vault. The default vault under this HOME is
    # a throwaway, and the installer's own vault guard rejects /tmp-style
    # paths, so no --vault is passed.
    home = tmp_path_factory.mktemp("installer-home")
    proc = run_isolated(
        [
            "uv",
            "run",
            "--no-project",
            str(REPO_ROOT / "install.py"),
            "--yes",
            "--force",
            "--claude-dir",
            str(home / ".claude"),
            "--skip-agent",
            "--no-rebuild-graph",
        ],
        isolated_env(home),
        home,
    )
    assert proc.returncode == 0, (
        f"install.py failed (exit {proc.returncode}):\n"
        f"{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}"
    )
    settings = json.loads(
        (home / ".claude" / "settings.json").read_text(encoding="utf-8")
    )
    # The installer abbreviates paths under HOME as ``~``; Claude Code expands
    # them against the user's home, so record which home that is.
    settings["_smoke_home"] = str(home)
    return settings


def _parsidion_handlers(settings: dict) -> list[tuple[str, dict]]:
    found: list[tuple[str, dict]] = []
    for event, entries in settings["hooks"].items():
        for entry in entries:
            for handler in entry.get("hooks", []):
                if "parsidion" in handler.get("command", ""):
                    found.append((event, handler))
    return found


def test_installer_registers_parsidion_hooks(installed_settings: dict) -> None:
    events = {event for event, _ in _parsidion_handlers(installed_settings)}
    assert {"SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse"} <= events


def test_hook_timeouts_are_seconds(installed_settings: dict) -> None:
    for event, handler in _parsidion_handlers(installed_settings):
        timeout = handler.get("timeout")
        if timeout is None:
            continue
        assert isinstance(timeout, int) and not isinstance(timeout, bool), (
            f"{event}: timeout {timeout!r} is not an int"
        )
        assert 1 <= timeout <= _MAX_TIMEOUT_SECONDS, (
            f"{event}: timeout {timeout} outside 1..{_MAX_TIMEOUT_SECONDS} "
            "(Claude Code reads seconds; milliseconds were registered?)"
        )


def test_hook_commands_point_at_existing_scripts(installed_settings: dict) -> None:
    for event, handler in _parsidion_handlers(installed_settings):
        tokens = shlex.split(handler["command"])
        scripts = [t for t in tokens if t.endswith((".py", ".sh"))]
        assert scripts, f"{event}: no script path in command {handler['command']!r}"
        for script in scripts:
            resolved = Path(script.replace("~", installed_settings["_smoke_home"], 1))
            assert resolved.is_file(), f"{event}: hook script missing: {script}"
