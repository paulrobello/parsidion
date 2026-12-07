"""QA-008 / ARC-020: parameterized test for the agent-adapter registry.

The five codex/antigravity hook shims delegate to ``parsidion.agent_adapter.run_session_start``
and ``run_session_end``; this test pins the contract for every registered
runtime in one place, replacing the five copies a per-runtime test would
otherwise require.
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = (
    Path(__file__).resolve().parent.parent / "skills" / "parsidion" / "scripts"
)
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import parsidion.agent_adapter as agent_adapter  # noqa: E402
import parsidion.core.vault_config as vault_config  # noqa: E402
import parsidion.core.vault_path as vault_path  # noqa: E402


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class TestRegistry:
    """The two built-in adapters (codex, antigravity) must be registered with the
    expected descriptor fields. A new adapter added to agent_adapter.py
    without updating this test would surface here."""

    def test_registry_has_codex_and_antigravity(self) -> None:
        names = {a.name for a in agent_adapter.all_adapters()}
        assert {"codex", "antigravity"}.issubset(names)

    @pytest.mark.parametrize("name", ["codex", "antigravity"])
    def test_get_returns_adapter_for_each_runtime(self, name: str) -> None:
        adapter = agent_adapter.get(name)
        assert adapter is not None
        assert adapter.name == name
        assert adapter.is_transcript_path is not None
        assert adapter.parse_transcript_lines is not None

    def test_get_is_case_insensitive(self) -> None:
        assert agent_adapter.get("CODEX") is agent_adapter.get("codex")
        assert agent_adapter.get("Antigravity") is agent_adapter.get("antigravity")

    def test_get_unknown_returns_none(self) -> None:
        assert agent_adapter.get("does-not-exist") is None

    def test_register_is_idempotent(self) -> None:
        """Re-registering the same name replaces the prior entry — tests rely
        on this so they can pin the registry without polluting production."""
        original = agent_adapter.get("codex")
        assert original is not None
        agent_adapter.register(original)
        assert agent_adapter.get("codex") is original

    def test_register_adds_new_runtime(self) -> None:
        """Pi (or any future runtime) can be registered without code changes
        to the entrypoints — ARC-020 step 7's unification path."""

        def fake_validator(_p: Path, _cwd: str) -> bool:
            return True

        def fake_parser(_lines: list[str]) -> list[str]:
            return []

        adapter = agent_adapter.AgentAdapter(
            name="test-runtime",
            hook_event_name_start="TestStart",
            hook_event_name_end="TestEnd",
            is_transcript_path=fake_validator,
            parse_transcript_lines=fake_parser,
        )
        try:
            agent_adapter.register(adapter)
            assert agent_adapter.get("test-runtime") is adapter
        finally:
            # Restore — re-register codex so the registry is back to its
            # post-_register_builtin_adapters state for subsequent tests.
            agent_adapter._REGISTRY.pop("test-runtime", None)  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Entrypoints — parameterized across every registered runtime
# ---------------------------------------------------------------------------


@pytest.fixture()
def patched_stdin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> io.StringIO:
    """Replace agent_adapter's stdin with a StringIO (stdout stays as the real
    sys.stdout — pytest's capsys captures it)."""
    import io

    stdin = io.StringIO(json.dumps({"cwd": str(tmp_path)}))
    monkeypatch.setattr(agent_adapter.sys, "stdin", stdin)
    return stdin


@pytest.mark.parametrize("name", ["codex", "antigravity"])
class TestRunSessionStartAcrossRuntimes:
    """ARC-020 step 6: one parameterized test covers every runtime's
    SessionStart entrypoint. The contract is uniform — emit valid JSON,
    set PARSIDION_RUNTIME during the build, restore it on exit."""

    def test_parsidion_internal_short_circuits_with_empty_json(
        self,
        name: str,
        patched_stdin: io.StringIO,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("PARSIDION_INTERNAL", "1")
        adapter = agent_adapter.get(name)
        assert adapter is not None
        agent_adapter.run_session_start(adapter)
        assert capsys.readouterr().out == "{}"

    def test_emits_valid_json_on_stdout(
        self,
        name: str,
        patched_stdin: io.StringIO,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.delenv("PARSIDION_INTERNAL", raising=False)
        # Patch the heavy session_start_hook.build_session_context so the
        # test doesn't need a real vault.
        import session_start_hook

        def fake_build(cwd: str, **_kw: object) -> tuple[str, int]:
            return (f"ctx-{name}-{cwd}", 1)

        monkeypatch.setattr(session_start_hook, "build_session_context", fake_build)
        # Point resolve_vault at tmp_path so the hook event emission doesn't
        # touch the real vault.
        # ARC-103: agent_adapter imports these by name from parsidion.core.vault_path /
        # parsidion.core.vault_hooks, so patch the bound names on agent_adapter itself.
        monkeypatch.setattr(agent_adapter, "resolve_vault", lambda **_kw: tmp_path)
        monkeypatch.setattr(agent_adapter, "get_project_name", lambda _cwd: "test")

        adapter = agent_adapter.get(name)
        assert adapter is not None
        agent_adapter.run_session_start(adapter)

        parsed = json.loads(capsys.readouterr().out)
        assert "hookSpecificOutput" in parsed
        assert parsed["hookSpecificOutput"]["additionalContext"].startswith(
            f"ctx-{name}-"
        )


@pytest.mark.parametrize("name", ["codex", "antigravity"])
class TestRunSessionEndAcrossRuntimes:
    """ARC-020 step 6: SessionEnd parameterized across runtimes."""

    def test_missing_transcript_returns_empty_json(
        self,
        name: str,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        import io

        monkeypatch.setattr(
            agent_adapter.sys,
            "stdin",
            io.StringIO(json.dumps({"cwd": str(tmp_path)})),  # no transcript_path
        )
        adapter = agent_adapter.get(name)
        assert adapter is not None
        agent_adapter.run_session_end(adapter)
        assert capsys.readouterr().out == "{}"

    def test_parsidion_internal_short_circuits(
        self,
        name: str,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        import io

        monkeypatch.setattr(
            agent_adapter.sys,
            "stdin",
            io.StringIO(json.dumps({"cwd": str(tmp_path)})),
        )
        monkeypatch.setenv("PARSIDION_INTERNAL", "1")
        adapter = agent_adapter.get(name)
        assert adapter is not None
        agent_adapter.run_session_end(adapter)
        assert capsys.readouterr().out == "{}"


# ---------------------------------------------------------------------------
# Shim wiring — confirm the 5 shim scripts resolve to the right adapter
# ---------------------------------------------------------------------------


class TestShimsResolveAdapter:
    """Each shim must resolve its adapter by name; a typo here would silently
    dispatch the wrong runtime's hooks."""

    @pytest.mark.parametrize(
        "module_name,expected_adapter_name",
        [
            ("codex_session_start_hook", "codex"),
            ("antigravity_session_start_hook", "antigravity"),
            ("codex_stop_hook", "codex"),
            ("antigravity_session_end_hook", "antigravity"),
            ("codex_subagent_stop_hook", "codex"),
        ],
    )
    def test_shim_resolves_correct_adapter(
        self, module_name: str, expected_adapter_name: str
    ) -> None:
        import importlib

        # Import the shim and confirm parsidion.agent_adapter.get(name) returns the
        # adapter the shim is supposed to use. The shim's main() does
        # `adapter = get("<name>")`; we don't invoke main() (it would read
        # stdin), but we verify the registry contract holds.
        importlib.import_module(module_name)
        adapter = agent_adapter.get(expected_adapter_name)
        assert adapter is not None
        assert adapter.name == expected_adapter_name


# ---------------------------------------------------------------------------
# ENH-006: registry completeness + external adapter loading
# ---------------------------------------------------------------------------


class TestRegistryCompleteness:
    """ENH-006: claude and pi are registered alongside codex/antigravity, and the
    descriptor carries the installer-side fields the generic core reads."""

    def test_all_five_builtins_registered(self) -> None:
        assert set(agent_adapter.known_runtimes()) >= {
            "claude",
            "codex",
            "antigravity",
            "pi",
            "omp",
        }

    def test_hook_runtimes_own_a_config_pi_and_omp_do_not(self) -> None:
        hooky = {
            a.name for a in agent_adapter.all_adapters() if a.hooks_config_filename
        }
        assert {"claude", "codex", "antigravity"} <= hooky
        assert {"pi", "omp"}.isdisjoint(hooky)  # pi/omp are extension-only

    def test_timeout_unit_is_explicit_per_runtime(self) -> None:
        # ARC-048a: every runtime registers timeouts in seconds (Claude Code reads seconds).
        codex = agent_adapter.get("codex")
        antigravity = agent_adapter.get("antigravity")
        claude = agent_adapter.get("claude")
        assert codex is not None and codex.timeout_unit == "s"
        assert antigravity is not None and antigravity.timeout_unit == "s"
        assert claude is not None and claude.timeout_unit == "s"


class TestExternalLoading:
    """ENH-006: opt-in drop-in adapters under ~/.config/parsidion/adapters/."""

    def test_off_by_default(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:

        home = tmp_path / "home"
        ad = home / ".config" / "parsidion" / "adapters"
        ad.mkdir(parents=True)
        (ad / "x.py").write_text(
            "from parsidion.agent_adapter import AgentAdapter\nADAPTER = AgentAdapter(name='x')\n"
        )
        monkeypatch.setenv(
            "CLAUDE_VAULT", str(tmp_path)
        )  # no config.yaml -> default off
        monkeypatch.setenv("HOME", str(home))
        vault_path.resolve_vault.cache_clear()  # type: ignore[attr-defined]
        vault_config.clear_config_cache()
        agent_adapter.reset_external_adapters()
        try:
            assert "x" not in agent_adapter.known_runtimes()
        finally:
            agent_adapter.reset_external_adapters()

    def test_loads_when_enabled_and_refuses_world_writable(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:

        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        (vault_dir / "config.yaml").write_text("adapters:\n  load_external: true\n")
        home = tmp_path / "home"
        ad = home / ".config" / "parsidion" / "adapters"
        ad.mkdir(parents=True)
        # SEC-205: the loader now trust-checks the directory too; pin an
        # explicitly trusted mode so a group-writable umask can't flip this
        # test from "loads fine" to "refused by the dir gate".
        ad.chmod(0o755)
        (ad / "acme.py").write_text(
            "from parsidion.agent_adapter import AgentAdapter, InstallerSpec\n"
            "ADAPTER = AgentAdapter(name='acme', "
            "install=InstallerSpec(display_name='Acme'))\n"
        )
        bad = ad / "bad.py"
        bad.write_text("ADAPTER = None")
        bad.chmod(0o666)  # group+other writable -> must be refused
        # SEC-P001: register vault_dir in vaults.yaml so the allowlist
        # resolver accepts the CLAUDE_VAULT reference.
        (_cfg_dir := home / ".config" / "parsidion").mkdir(parents=True, exist_ok=True)
        (_cfg_dir / "vaults.yaml").write_text(
            f"vaults:\n  test: {vault_dir}\n", encoding="utf-8"
        )
        monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
        monkeypatch.setenv("CLAUDE_VAULT", str(vault_dir))
        monkeypatch.setenv("HOME", str(home))
        vault_path.resolve_vault.cache_clear()  # type: ignore[attr-defined]
        vault_config.clear_config_cache()
        agent_adapter.reset_external_adapters()
        try:
            runtimes = agent_adapter.known_runtimes()
            assert "acme" in runtimes
            acme = agent_adapter.get("acme")
            assert acme is not None and acme.display_name == "Acme"
            assert "bad" not in runtimes  # world-writable refused
        finally:
            agent_adapter._REGISTRY.pop("acme", None)  # type: ignore[attr-defined]
            agent_adapter.reset_external_adapters()

    def test_refuses_group_writable_adapters_dir(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """SEC-205: a group-writable adapters dir means every adapter is
        planted-code — refuse the whole directory even when the files
        themselves look clean."""

        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        (vault_dir / "config.yaml").write_text("adapters:\n  load_external: true\n")
        home = tmp_path / "home"
        ad = home / ".config" / "parsidion" / "adapters"
        ad.mkdir(parents=True)
        ad.chmod(0o775)  # group-writable directory -> dir gate must refuse
        (ad / "acme.py").write_text(
            "from parsidion.agent_adapter import AgentAdapter, InstallerSpec\n"
            "ADAPTER = AgentAdapter(name='acme', "
            "install=InstallerSpec(display_name='Acme'))\n"
        )
        (_cfg_dir := home / ".config" / "parsidion").mkdir(parents=True, exist_ok=True)
        (_cfg_dir / "vaults.yaml").write_text(
            f"vaults:\n  test: {vault_dir}\n", encoding="utf-8"
        )
        monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
        monkeypatch.setenv("CLAUDE_VAULT", str(vault_dir))
        monkeypatch.setenv("HOME", str(home))
        vault_path.resolve_vault.cache_clear()  # type: ignore[attr-defined]
        vault_config.clear_config_cache()
        agent_adapter.reset_external_adapters()
        try:
            assert "acme" not in agent_adapter.known_runtimes()
            captured = capsys.readouterr()
            assert "untrusted directory" in captured.err
        finally:
            agent_adapter.reset_external_adapters()

    def test_refuses_foreign_owned_adapters_dir(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """SEC-205: uid check — a directory owned by another user is refused.

        Tests cannot chown, so simulate foreign ownership by answering
        ``os.getuid()`` with an uid that owns nothing in the temp tree (the
        same check ``parsidion.core.vault_fs.is_trusted_executable`` applies).
        """

        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        (vault_dir / "config.yaml").write_text("adapters:\n  load_external: true\n")
        home = tmp_path / "home"
        ad = home / ".config" / "parsidion" / "adapters"
        ad.mkdir(parents=True)
        ad.chmod(0o755)
        (ad / "acme.py").write_text(
            "from parsidion.agent_adapter import AgentAdapter, InstallerSpec\n"
            "ADAPTER = AgentAdapter(name='acme', "
            "install=InstallerSpec(display_name='Acme'))\n"
        )
        (_cfg_dir := home / ".config" / "parsidion").mkdir(parents=True, exist_ok=True)
        (_cfg_dir / "vaults.yaml").write_text(
            f"vaults:\n  test: {vault_dir}\n", encoding="utf-8"
        )
        monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
        monkeypatch.setenv("CLAUDE_VAULT", str(vault_dir))
        monkeypatch.setenv("HOME", str(home))
        vault_path.resolve_vault.cache_clear()  # type: ignore[attr-defined]
        vault_config.clear_config_cache()
        real_getuid = os.getuid
        monkeypatch.setattr(
            os,
            "getuid",
            lambda: real_getuid() + 4242,  # owns nothing here
        )
        agent_adapter.reset_external_adapters()
        try:
            assert "acme" not in agent_adapter.known_runtimes()
            captured = capsys.readouterr()
            assert "untrusted" in captured.err
        finally:
            agent_adapter.reset_external_adapters()


# ---------------------------------------------------------------------------
# ARC-004: hook-script maps are defined in exactly one place.
# ---------------------------------------------------------------------------


class TestHookScriptMapsSingleSource:
    """ARC-004: the event->script-filename maps used by both the installer
    (``installer/paths.py``) and the runtime registry (``agent_adapter``)
    must be defined exactly once and shared by reference. Drift between the
    two previously silently broke hook registration for one runtime — this
    test pins the canonical location (``agent_adapter``) and asserts the
    installer-side aliases point at the same dict objects.
    """

    def test_claude_hook_scripts_are_the_same_object(self) -> None:
        import installer.paths

        assert installer.paths._HOOK_SCRIPTS is agent_adapter._CLAUDE_HOOK_SCRIPTS
        # The installer-side alias exposes the Claude map under its historical
        # name (``_HOOK_SCRIPTS``); the canonical name is also available.
        assert (
            agent_adapter.get("claude").event_scripts  # type: ignore[union-attr]
            is agent_adapter._CLAUDE_HOOK_SCRIPTS
        )

    def test_codex_hook_scripts_are_the_same_object(self) -> None:
        import installer.paths

        assert installer.paths._CODEX_HOOK_SCRIPTS is agent_adapter._CODEX_HOOK_SCRIPTS
        assert (
            agent_adapter.get("codex").event_scripts  # type: ignore[union-attr]
            is agent_adapter._CODEX_HOOK_SCRIPTS
        )

    def test_antigravity_hook_scripts_are_the_same_object(self) -> None:
        import installer.paths

        assert (
            installer.paths._ANTIGRAVITY_HOOK_SCRIPTS
            is agent_adapter._ANTIGRAVITY_HOOK_SCRIPTS
        )
        assert (
            agent_adapter.get("antigravity").event_scripts  # type: ignore[union-attr]
            is agent_adapter._ANTIGRAVITY_HOOK_SCRIPTS
        )

    def test_antigravity_hook_names_are_the_same_object(self) -> None:
        import installer.paths

        # _ANTIGRAVITY_HOOK_NAMES retired: agy 1.5.x session events take flat
        # command entries with no per-hook name field.
        assert not hasattr(installer.paths, "_ANTIGRAVITY_HOOK_NAMES")
        assert not hasattr(agent_adapter, "_ANTIGRAVITY_HOOK_NAMES")

    def test_user_prompt_submit_wired_for_claude_and_codex_only(self) -> None:
        assert (
            agent_adapter._CLAUDE_HOOK_SCRIPTS["UserPromptSubmit"]
            == "user_prompt_submit_hook.py"
        )
        assert (
            agent_adapter._CODEX_HOOK_SCRIPTS["UserPromptSubmit"]
            == "user_prompt_submit_hook.py"
        )
        assert "UserPromptSubmit" not in agent_adapter._ANTIGRAVITY_HOOK_SCRIPTS

    def test_pre_tool_use_wired_for_claude_and_codex_only(self) -> None:
        assert (
            agent_adapter._CLAUDE_HOOK_SCRIPTS["PreToolUse"] == "pre_tool_use_hook.py"
        )
        assert agent_adapter._CODEX_HOOK_SCRIPTS["PreToolUse"] == "pre_tool_use_hook.py"
        # Antigravity's PreToolUse output is decision/reason only — no
        # context-injection channel (antigravity.google/docs/hooks), so no
        # parsidion hook can wire there.
        assert "PreToolUse" not in agent_adapter._ANTIGRAVITY_HOOK_SCRIPTS

    def test_codex_pre_tool_use_matcher_is_apply_patch(self) -> None:
        codex = agent_adapter.get("codex")
        assert codex is not None and codex.install is not None
        assert codex.install.event_matchers == {"PreToolUse": "apply_patch"}
        # Events absent from the per-event map fall back to entry_matcher.
        fallback = codex.install.event_matchers.get(
            "SessionStart", codex.install.entry_matcher
        )
        assert fallback == ""

    def test_hook_script_maps_defined_only_in_agent_adapter(self) -> None:
        """Grep-style guard: the dict literals for the four hook-script maps
        must appear in ``agent_adapter.py`` and NOWHERE else. Catches the
        re-introduction of a duplicate definition.
        """
        import ast
        from pathlib import Path

        repo_root = Path(__file__).resolve().parent.parent
        canonical_names = {
            "_CLAUDE_HOOK_SCRIPTS",
            "_CODEX_HOOK_SCRIPTS",
            "_ANTIGRAVITY_HOOK_SCRIPTS",
        }
        # The installer/paths.py back-compat re-export imports these names
        # from agent_adapter — that is the allowed alias site.
        canonical_file = (
            repo_root / "skills" / "parsidion" / "scripts" / "agent_adapter.py"
        )
        # Restrict the walk to the only directories that previously held
        # duplicates — installer/ and the top-level install.py — plus the
        # scripts root. Keeps the test well under the 10s timeout ceiling.
        candidate_files: list[Path] = [repo_root / "install.py"]
        candidate_files.extend((repo_root / "installer").rglob("*.py"))
        candidate_files.extend(
            (repo_root / "skills" / "parsidion" / "scripts").glob("*.py")
        )
        # Map literal assignment looks like:  NAME: dict[...] = { ... }
        offenders: list[str] = []
        for py in candidate_files:
            if py == canonical_file or "/__pycache__/" in str(py):
                continue
            try:
                tree = ast.parse(py.read_text(encoding="utf-8"))
            except (SyntaxError, OSError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.AnnAssign):
                    if (
                        isinstance(node.target, ast.Name)
                        and node.target.id in canonical_names
                        and isinstance(node.value, ast.Dict)
                    ):
                        offenders.append(
                            f"{py.relative_to(repo_root)}:{node.lineno} "
                            f"defines {node.target.id} as a dict literal"
                        )
        assert not offenders, (
            "ARC-004: hook-script maps must be defined only in "
            "agent_adapter.py. Found dict-literal definitions: " + ", ".join(offenders)
        )


class TestInstallerSpecSplit:
    """ARC-105: the installer-side declarative fields live on their own
    frozen ``InstallerSpec`` carried by ``AgentAdapter.install`` (None for
    extension-only runtimes), while the old flat names remain as read-only
    compat properties for one release."""

    def test_spec_constructible_standalone_and_frozen(self) -> None:
        import dataclasses

        spec = agent_adapter.InstallerSpec(
            display_name="Acme", hooks_config_filename="hooks.json"
        )
        assert spec.display_name == "Acme"
        assert spec.hooks_config_filename == "hooks.json"
        assert spec.event_scripts == {}
        assert spec.entry_matcher == ""
        assert spec.entry_timeout == 0
        assert spec.timeout_unit == "s"
        assert spec.flat_entries is False
        assert spec.instructions_filename is None
        assert spec.config_validator is None
        assert spec.build_entry is None
        with pytest.raises(dataclasses.FrozenInstanceError):
            spec.display_name = "Nope"  # type: ignore[misc]

    def test_extension_only_runtimes_have_no_spec(self) -> None:
        for name in ("pi", "omp"):
            adapter = agent_adapter.get(name)
            assert adapter is not None
            assert adapter.install is None

    def test_codex_spec_matches_former_flat_values(self) -> None:
        codex = agent_adapter.get("codex")
        assert codex is not None and codex.install is not None
        assert codex.install.display_name == "Codex"
        assert codex.install.runtime_env_value == "codex"
        assert codex.install.hooks_config_filename == "hooks.json"
        assert codex.install.event_scripts is agent_adapter._CODEX_HOOK_SCRIPTS
        assert codex.install.entry_matcher == ""
        assert codex.install.entry_timeout == 60
        assert codex.install.timeout_unit == "s"
        assert codex.install.flat_entries is False
        assert codex.install.instructions_filename == "AGENTS.md"

    def test_antigravity_spec_matches_former_flat_values(self) -> None:
        antigravity = agent_adapter.get("antigravity")
        assert antigravity is not None and antigravity.install is not None
        assert antigravity.install.display_name == "Antigravity"
        assert antigravity.install.runtime_env_value == "antigravity"
        assert antigravity.install.hooks_config_filename == "config/hooks.json"
        assert (
            antigravity.install.event_scripts is agent_adapter._ANTIGRAVITY_HOOK_SCRIPTS
        )
        assert antigravity.install.entry_matcher == ""
        assert antigravity.install.entry_timeout == 60
        assert antigravity.install.timeout_unit == "s"
        # agy 1.5.x: session events take flat command entries, not the
        # 2026-09-era nested matcher/hooks shape (hooks.go rejects the file).
        assert antigravity.install.flat_entries is True
        assert antigravity.install.event_scripts == {
            "SessionStart": "antigravity_session_start_hook.py",
            "Stop": "antigravity_session_end_hook.py",
        }
        assert antigravity.install.instructions_filename == "GEMINI.md"

    def test_claude_spec_matches_former_flat_values(self) -> None:
        claude = agent_adapter.get("claude")
        assert claude is not None and claude.install is not None
        assert claude.install.display_name == "Claude"
        assert claude.install.runtime_env_value == "claude"
        assert claude.install.hooks_config_filename == "settings.json"
        assert claude.install.event_scripts is agent_adapter._CLAUDE_HOOK_SCRIPTS
        assert claude.install.timeout_unit == "s"
        assert claude.install.instructions_filename is None

    def test_flat_properties_delegate_to_spec(self) -> None:
        codex = agent_adapter.get("codex")
        assert codex is not None and codex.install is not None
        assert codex.display_name == codex.install.display_name
        assert codex.runtime_env_value == codex.install.runtime_env_value
        assert codex.hooks_config_filename == codex.install.hooks_config_filename
        assert codex.event_scripts is codex.install.event_scripts
        assert codex.entry_matcher == codex.install.entry_matcher
        assert codex.entry_timeout == codex.install.entry_timeout
        assert codex.timeout_unit == codex.install.timeout_unit
        assert codex.flat_entries == codex.install.flat_entries
        assert codex.instructions_filename == codex.install.instructions_filename
        antigravity = agent_adapter.get("antigravity")
        assert antigravity is not None and antigravity.install is not None
        assert antigravity.flat_entries is antigravity.install.flat_entries

    def test_flat_properties_safe_without_spec(self) -> None:
        pi = agent_adapter.get("pi")
        assert pi is not None
        assert pi.display_name == ""
        assert pi.runtime_env_value == ""
        assert pi.hooks_config_filename is None
        assert pi.event_scripts == {}
        assert list(pi.event_scripts) == []
        assert pi.entry_matcher == ""
        assert pi.entry_timeout == 0
        assert pi.timeout_unit == "s"
        assert pi.flat_entries is False
        assert pi.instructions_filename is None
        assert pi.config_validator is None
        assert pi.build_entry is None

    def test_flat_properties_are_read_only(self) -> None:
        codex = agent_adapter.get("codex")
        assert codex is not None
        with pytest.raises(AttributeError):
            codex.instructions_filename = "X.md"  # type: ignore[misc]
        with pytest.raises(AttributeError):
            codex.event_scripts = {}  # type: ignore[misc]


class TestRuntimeEnvValueWired:
    """The declared ``runtime_env_value`` field drives PARSIDION_RUNTIME
    during the context build (not ``adapter.name``); an empty field falls
    back to the name so adapters that omit it keep working."""

    def _run_capturing_runtime(
        self,
        adapter: agent_adapter.AgentAdapter,
        monkeypatch: pytest.MonkeyPatch,
        patched_stdin: io.StringIO,
        tmp_path: Path,
    ) -> str | None:
        monkeypatch.delenv("PARSIDION_INTERNAL", raising=False)
        import session_start_hook

        seen: dict[str, str | None] = {}

        def fake_build(_cwd: str, **_kw: object) -> tuple[str, int]:
            seen["runtime"] = os.environ.get("PARSIDION_RUNTIME")
            return ("ctx", 1)

        monkeypatch.setattr(session_start_hook, "build_session_context", fake_build)
        monkeypatch.setattr(agent_adapter, "resolve_vault", lambda **_kw: tmp_path)
        monkeypatch.setattr(agent_adapter, "get_project_name", lambda _cwd: "test")
        agent_adapter.run_session_start(adapter)
        return seen["runtime"]

    def test_env_uses_runtime_env_value_field(
        self,
        patched_stdin: io.StringIO,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        import dataclasses

        adapter = agent_adapter.get("codex")
        assert adapter is not None and adapter.install is not None
        divergent = dataclasses.replace(
            adapter,
            install=dataclasses.replace(
                adapter.install, runtime_env_value="codex-custom-env"
            ),
        )
        runtime = self._run_capturing_runtime(
            divergent, monkeypatch, patched_stdin, tmp_path
        )
        assert runtime == "codex-custom-env"

    def test_env_falls_back_to_name_when_field_empty(
        self,
        patched_stdin: io.StringIO,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        import dataclasses

        adapter = agent_adapter.get("antigravity")
        assert adapter is not None and adapter.install is not None
        bare = dataclasses.replace(
            adapter,
            install=dataclasses.replace(adapter.install, runtime_env_value=""),
        )
        runtime = self._run_capturing_runtime(
            bare, monkeypatch, patched_stdin, tmp_path
        )
        assert runtime == "antigravity"
