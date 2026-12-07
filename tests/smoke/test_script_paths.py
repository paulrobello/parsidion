"""ENH-069: every script path an external consumer hard-codes must run.

ARC-301 (0.29.0 - 0.35.x): ARC-201 moved ``vault_stats.py`` / ``vault_search.py``
under ``parsidion/`` but the MCP server and the visualizer kept spawning the old
flat paths. Unit tests mocked the subprocess, so nothing noticed.

The MCP half lives here: the ``SCRIPTS_DIR / "<script>"`` literals are
extracted from ``parsidion-mcp/src`` and each is executed with ``--help``. The
visualizer half is in ``visualizer/app/api/__smoke__/runtime.smoke.test.ts``
because the only faithful way to ask "where does the visualizer look for this
script" is to call its own ``findParsidionScript``.
"""

from __future__ import annotations

import re

import pytest

from tests.smoke.conftest import MCP_SRC, SCRIPTS_ROOT, SmokeEnv

pytestmark = pytest.mark.timeout(300)

_MCP_LITERAL = re.compile(r'SCRIPTS_DIR\s*/\s*"([^"]+)"')


def _mcp_names() -> list[str]:
    names: set[str] = set()
    for path in MCP_SRC.rglob("*.py"):
        names.update(_MCP_LITERAL.findall(path.read_text(encoding="utf-8")))
    return sorted(names)


def test_mcp_literals_are_discovered() -> None:
    """Guards the regex: an empty scan would make the parametrized test vanish."""
    assert _mcp_names(), (
        "no SCRIPTS_DIR / '<script>' literal found in parsidion-mcp/src"
    )


@pytest.mark.parametrize("name", _mcp_names())
def test_mcp_script_resolves_and_runs(smoke_env: SmokeEnv, name: str) -> None:
    # The MCP tools join SCRIPTS_DIR (the scripts root) directly: flat path only.
    script = SCRIPTS_ROOT / name
    assert script.exists(), (
        f"parsidion-mcp spawns SCRIPTS_DIR / '{name}' but {script} does not exist"
    )
    proc = smoke_env.run(["uv", "run", "--no-project", str(script), "--help"])
    assert proc.returncode == 0, f"{script} --help failed:\n{proc.stderr[-2000:]}"
    assert "usage" in proc.stdout.lower(), f"{script} --help printed no usage text"
