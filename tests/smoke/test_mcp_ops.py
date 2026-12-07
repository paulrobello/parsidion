"""ENH-069: the parsidion-mcp ops tools, unmocked, against a disposable vault.

ARC-301 broke ``vault_health`` (it spawned a script path that ARC-201 had moved)
while every unit test mocked ``subprocess.run``. Here the tools run for real in
a subprocess with an isolated ``HOME``, so their script resolution, ``uv``
spawn and vault resolution are all exercised.
"""

from __future__ import annotations

import json
import shutil
import sys
import textwrap

import pytest

from tests.smoke.conftest import MCP_SRC, SCRIPTS_ROOT, SmokeEnv

pytestmark = [
    pytest.mark.skipif(shutil.which("uv") is None, reason="uv not on PATH"),
    pytest.mark.timeout(300),
]

_DRIVER = textwrap.dedent(
    """
    import json, sys
    from parsidion_mcp.tools import ops

    vault = sys.argv[1]
    out = {}
    out["health"] = ops.vault_health(vault=vault, fast=True)
    out["doctor"] = ops.vault_doctor(vault=vault, errors_only=True)
    out["rebuild"] = ops.rebuild_index(vault=vault)
    print(json.dumps(out))
    """
)


def test_mcp_ops_tools_run_for_real(smoke_env: SmokeEnv) -> None:
    env = dict(smoke_env.env)
    env["PYTHONPATH"] = f"{SCRIPTS_ROOT}:{MCP_SRC}"
    proc = smoke_env.run_with_env(
        [sys.executable, "-c", _DRIVER, str(smoke_env.vault)], env
    )
    assert proc.returncode == 0, (
        f"ops driver failed (exit {proc.returncode}):\n{proc.stderr[-3000:]}"
    )
    result = json.loads(proc.stdout.strip().splitlines()[-1])

    health = json.loads(result["health"])
    assert "overall" in health, f"vault_health JSON has no 'overall': {list(health)}"
    assert isinstance(result["doctor"], str)
    assert isinstance(result["rebuild"], str)
    assert (smoke_env.vault / "CLAUDE.md").is_file(), (
        "rebuild_index did not write <vault>/CLAUDE.md"
    )
