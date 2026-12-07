"""Tests for rebuild_index and vault_doctor tools.

ARC-008: Updated to expect OpsToolError instead of sentinel error strings.
"""

import subprocess
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from parsidion_mcp.tools.ops import (
    OpsToolError,
    rebuild_index,
    vault_doctor,
    vault_health,
)


def _make_proc(returncode: int = 0, stdout: str = "ok", stderr: str = "") -> MagicMock:
    proc = MagicMock()
    proc.returncode = returncode
    proc.stdout = stdout
    proc.stderr = stderr
    return proc


# ---------------------------------------------------------------------------
# rebuild_index
# ARC-004: the subprocess now lives in core.vault_index.run_index_rebuild;
# these tests patch it where ops.py binds it (the vault_index module the
# tool calls), so they pin the wrapper's mapping of (reason, proc) ->
# result / OpsToolError. The argv contract itself is pinned by
# tests/test_run_index_rebuild.py at the repo root.
# ---------------------------------------------------------------------------


def test_rebuild_index_success() -> None:
    with patch("parsidion_mcp.tools.ops.vault_index.run_index_rebuild") as mock_run:
        mock_run.return_value = ("ok", _make_proc(stdout="Index rebuilt."))
        result = rebuild_index()

    assert result == "Index rebuilt."


def test_rebuild_index_nonzero_exit_raises() -> None:
    with patch("parsidion_mcp.tools.ops.vault_index.run_index_rebuild") as mock_run:
        mock_run.return_value = (
            "ok",
            _make_proc(returncode=1, stderr="something failed"),
        )
        with pytest.raises(OpsToolError, match="something failed"):
            rebuild_index()


def test_rebuild_index_timeout_raises() -> None:
    with patch("parsidion_mcp.tools.ops.vault_index.run_index_rebuild") as mock_run:
        mock_run.return_value = ("timeout", None)
        with pytest.raises(OpsToolError, match="timed out"):
            rebuild_index()


def test_rebuild_index_launch_failure_raises() -> None:
    with patch("parsidion_mcp.tools.ops.vault_index.run_index_rebuild") as mock_run:
        mock_run.return_value = ("launch", None)
        with pytest.raises(OpsToolError, match="not found"):
            rebuild_index()


def test_rebuild_index_timeout_is_30s() -> None:
    with patch("parsidion_mcp.tools.ops.vault_index.run_index_rebuild") as mock_run:
        mock_run.return_value = ("ok", _make_proc())
        rebuild_index()

    assert mock_run.call_args[1]["timeout"] == 30.0


# ---------------------------------------------------------------------------
# vault_doctor
# ---------------------------------------------------------------------------


def test_vault_doctor_scan_only_omits_fix_flag() -> None:
    with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
        mock_run.return_value = _make_proc(stdout="2 issues found.")
        result = vault_doctor(fix=False)

    cmd = mock_run.call_args[0][0]
    assert "--fix" not in cmd
    assert result == "2 issues found."


def test_vault_doctor_fix_true_includes_fix_flag() -> None:
    with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
        mock_run.return_value = _make_proc(stdout="Fixed 2 notes.")
        vault_doctor(fix=True)

    cmd = mock_run.call_args[0][0]
    assert "--fix" in cmd


def test_vault_doctor_errors_only_flag() -> None:
    with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
        mock_run.return_value = _make_proc()
        vault_doctor(errors_only=True)

    cmd = mock_run.call_args[0][0]
    assert "--errors-only" in cmd


def test_vault_doctor_limit_flag() -> None:
    with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
        mock_run.return_value = _make_proc()
        vault_doctor(limit=5)

    cmd = mock_run.call_args[0][0]
    assert "--limit" in cmd
    assert "5" in cmd


def test_vault_doctor_limit_none_omits_flag() -> None:
    with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
        mock_run.return_value = _make_proc()
        vault_doctor(limit=None)

    cmd = mock_run.call_args[0][0]
    assert "--limit" not in cmd


def test_vault_doctor_nonzero_exit_raises() -> None:
    with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
        mock_run.return_value = _make_proc(returncode=1, stderr="crashed")
        with pytest.raises(OpsToolError):
            vault_doctor()


def test_vault_doctor_timeout_raises() -> None:
    with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
        mock_run.side_effect = subprocess.TimeoutExpired(cmd="uv", timeout=120)
        with pytest.raises(OpsToolError, match="timed out"):
            vault_doctor()


def test_vault_doctor_timeout_is_120s() -> None:
    with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
        mock_run.return_value = _make_proc()
        vault_doctor()

    assert mock_run.call_args[1]["timeout"] == 120


# ---------------------------------------------------------------------------
# vault_health (ENH-007; ARC-301: computed in-process, no script path)
# ---------------------------------------------------------------------------


@pytest.fixture()
def fixture_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Register a minimal real vault in a temp vaults.yaml; return its name."""
    from parsidion.core import vault_path as _vp
    from parsidion.core.vault_config import clear_config_cache

    _vp.resolve_vault.cache_clear()  # type: ignore[attr-defined]
    clear_config_cache()
    vault = tmp_path / "vault"
    (vault / "Patterns").mkdir(parents=True)
    (vault / "Patterns" / "sample-note.md").write_text(
        "---\ndate: 2026-01-01\ntype: pattern\ntags: [x]\n"
        'confidence: high\nsources: []\nrelated: ["[[sample-note]]"]\n---\n'
        "# Sample\n\nBody.\n",
        encoding="utf-8",
    )
    cfg = tmp_path / "config" / "parsidion"
    cfg.mkdir(parents=True)
    (cfg / "vaults.yaml").write_text(
        f"vaults:\n  ops-health-test: {vault}\n", encoding="utf-8"
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("CLAUDE_VAULT", raising=False)
    return "ops-health-test"


def test_vault_health_real_report_is_valid_json(fixture_vault: str) -> None:
    """ARC-301 contract test: un-mocked call against a real fixture vault."""
    import json

    result = vault_health(vault=fixture_vault, fast=True)

    report = json.loads(result)
    assert "overall" in report
    assert "dimensions" in report
    assert report["vault"].endswith("vault")


def test_vault_health_does_not_spawn_subprocess(fixture_vault: str) -> None:
    with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
        vault_health(vault=fixture_vault, fast=True)

    mock_run.assert_not_called()


def test_vault_health_fast_flag_skips_metadata() -> None:
    with (
        patch("parsidion_mcp.tools.ops.vault_health_mod") as mock_vh,
        patch("parsidion_mcp.tools.ops.vault_path") as mock_vp,
    ):
        mock_vp.resolve_vault.return_value = Path("/tmp/work-vault")
        mock_vh.to_json.return_value = '{"overall": 100}'
        result = vault_health(vault="work-vault", fast=True)

    mock_vh.compute_health_report.assert_called_once_with(
        Path("/tmp/work-vault"), skip_metadata=True
    )
    mock_vp.resolve_vault.assert_called_once_with(explicit="work-vault")
    assert result == '{"overall": 100}'


def test_vault_health_without_vault_passes_none() -> None:
    with patch("parsidion_mcp.tools.ops.vault_health_mod") as mock_vh:
        mock_vh.to_json.return_value = "{}"
        vault_health()

    mock_vh.compute_health_report.assert_called_once_with(None, skip_metadata=False)


def test_vault_health_failure_raises_ops_tool_error() -> None:
    with patch("parsidion_mcp.tools.ops.vault_health_mod") as mock_vh:
        mock_vh.compute_health_report.side_effect = RuntimeError("boom")
        with pytest.raises(OpsToolError, match="boom"):
            vault_health()


# ---------------------------------------------------------------------------
# ARC-021: SCRIPTS_DIR resolved from imported package + vault parameter
# ---------------------------------------------------------------------------


class TestScriptsDirFromImportedPackage:
    """ARC-021 / ARC-200 step 1: SCRIPTS_DIR must come from the imported
    ``core`` package's location (its parent — the scripts root holding
    vault_doctor.py / update_index.py), not the hardwired ~/.claude path.
    On Unix this matches the symlinked install; on Windows (where the
    installer copies) it follows whatever the editable install points at —
    keeping import and subprocess consistent.
    """

    def test_scripts_dir_is_inside_imported_package(self) -> None:
        import parsidion.core as core

        from parsidion_mcp.tools.ops import SCRIPTS_DIR

        # SCRIPTS_DIR must be the scripts root that owns the imported core
        # package — the directory the process is actually importing from. A
        # drift here would mean we are subprocess-ing a different copy of the
        # code than the one we import.
        expected_root = Path(core.__file__).resolve().parent.parent.parent
        assert SCRIPTS_DIR == expected_root

    def test_scripts_dir_not_hardwired_to_home_claude(self, monkeypatch) -> None:
        # Even if ~/.claude/skills/parsidion/scripts does not exist, SCRIPTS_DIR
        # must still resolve (because it derives from __file__, not from $HOME).
        import os

        monkeypatch.setenv("HOME", "/nonexistent-home-" + str(os.getpid()))
        # Force a re-import to re-evaluate SCRIPTS_DIR (cached at module load).
        import importlib

        import parsidion_mcp.tools.ops as ops_mod

        importlib.reload(ops_mod)
        try:
            assert ops_mod.SCRIPTS_DIR.exists(), (
                f"SCRIPTS_DIR {ops_mod.SCRIPTS_DIR} does not exist; "
                "the resolution is not from the imported package"
            )
            assert (
                "vault_path" in str(ops_mod.SCRIPTS_DIR)
                or ops_mod.SCRIPTS_DIR.name == "scripts"
            )
        finally:
            # Restore the original module so other tests don't see the reload.
            importlib.reload(ops_mod)


class TestVaultParameterReachesArgv:
    """ARC-021: the optional *vault* parameter must reach the subprocess argv."""

    def test_rebuild_index_without_vault_omits_vault_flag(self) -> None:
        with patch("parsidion_mcp.tools.ops.vault_index") as mock_vi:
            mock_vi.run_index_rebuild.return_value = ("ok", _make_proc(stdout="x"))
            rebuild_index()

        # vault=None positionally: run_index_rebuild omits --vault for None,
        # letting the resolver's default precedence apply (pinned at the
        # subprocess owner in tests/test_run_index_rebuild.py).
        assert mock_vi.run_index_rebuild.call_args[0][0] is None

    def test_rebuild_index_with_vault_appends_vault_flag(self) -> None:
        with (
            patch("parsidion_mcp.tools.ops.vault_index") as mock_vi,
            patch("parsidion_mcp.tools.ops.vault_path") as mock_vp,
        ):
            mock_vi.run_index_rebuild.return_value = ("ok", _make_proc(stdout="x"))
            mock_vp.resolve_vault.return_value = Path("/tmp/my-vault")
            rebuild_index(vault="my-vault")

        assert mock_vi.run_index_rebuild.call_args[0][0] == Path("/tmp/my-vault")
        # resolve_vault was called with the explicit reference.
        mock_vp.resolve_vault.assert_called_once_with(explicit="my-vault")

    def test_vault_doctor_without_vault_omits_vault_flag(self) -> None:
        with patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run:
            mock_run.return_value = _make_proc(stdout="ok")
            vault_doctor()

        cmd = mock_run.call_args[0][0]
        assert "--vault" not in cmd

    def test_vault_doctor_with_vault_appends_vault_flag(self) -> None:
        with (
            patch("parsidion_mcp.tools.ops.subprocess.run") as mock_run,
            patch("parsidion_mcp.tools.ops.vault_path") as mock_vp,
        ):
            mock_run.return_value = _make_proc(stdout="ok")
            mock_vp.resolve_vault.return_value = Path("/tmp/work")
            vault_doctor(vault="work")

        cmd = mock_run.call_args[0][0]
        assert "--vault" in cmd
        assert "/tmp/work" in cmd
        mock_vp.resolve_vault.assert_called_once_with(explicit="work")
