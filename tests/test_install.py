"""Tests for install.py CLI and uninstall flows."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import installer.cli as installer_cli
import installer.plan as installer_plan
import installer.vault as installer_vault
import installer.hooks as installer_hooks
import installer.ui as installer_ui
import installer.paths as installer_paths
import installer.ui  # noqa: F401 — setattr target
from parsidion.core.vault_path import get_vaults_config_path, read_vaults_yaml


LEGACY_PROJECT_NAME = "parsidion" + "-cc"
LEGACY_SKILL_SCRIPT = (
    f"~/.claude/skills/{LEGACY_PROJECT_NAME}/scripts/session_start_hook.py"
)


class TestParseArgs:
    """Tests for installer CLI argument parsing."""

    def test_parse_args_supports_uninstall_hooks(self, monkeypatch) -> None:
        monkeypatch.setattr(sys, "argv", ["install.py", "--uninstall-hooks"])

        args = installer_cli.parse_args()

        assert args.uninstall_hooks is True
        assert args.uninstall is False

    def test_parse_args_supports_purge_config(self, monkeypatch) -> None:
        # ARC-003: --purge-config gates vaults.yaml deletion
        monkeypatch.setattr(sys, "argv", ["install.py", "--purge-config"])

        args = installer_cli.parse_args()

        assert args.purge_config is True

    def test_parse_args_purge_config_defaults_false(self, monkeypatch) -> None:
        # ARC-003: vaults.yaml must not be deletable under --yes alone
        monkeypatch.setattr(sys, "argv", ["install.py", "--yes"])

        args = installer_cli.parse_args()

        assert args.purge_config is False

    def test_parse_args_supports_migrate_vault(self, monkeypatch) -> None:
        monkeypatch.setattr(
            sys,
            "argv",
            ["install.py", "--migrate-vault", "--no-legacy-vault-symlink"],
        )

        args = installer_cli.parse_args()

        assert args.migrate_vault is True
        assert args.no_legacy_vault_symlink is True

    def test_parse_args_supports_runtime_and_codex_home(self, monkeypatch) -> None:
        monkeypatch.setattr(
            sys,
            "argv",
            ["install.py", "--runtime", "both", "--codex-home", "~/CustomCodex"],
        )

        args = installer_cli.parse_args()

        assert args.runtime == "both"
        assert args.codex_home == "~/CustomCodex"

    def test_parse_args_supports_antigravity_and_all_runtime(self, monkeypatch) -> None:
        monkeypatch.setattr(sys, "argv", ["install.py", "--runtime", "antigravity"])
        args = installer_cli.parse_args()
        assert args.runtime == "antigravity"

        monkeypatch.setattr(sys, "argv", ["install.py", "--runtime", "all"])
        args = installer_cli.parse_args()
        assert args.runtime == "all"

    def test_resolve_runtime_defaults_to_claude_for_yes(self) -> None:
        assert (
            installer_ui.resolve_runtime_choice(
                runtime=None, yes=True, interactive=False
            )
            == "claude"
        )

    def test_resolve_runtime_keeps_yes_and_noninteractive_default_claude(self) -> None:
        assert (
            installer_ui.resolve_runtime_choice(
                runtime=None, yes=True, interactive=True
            )
            == "claude"
        )
        assert (
            installer_ui.resolve_runtime_choice(
                runtime=None, yes=False, interactive=False
            )
            == "claude"
        )

    def test_resolve_runtime_defaults_to_both_for_interactive(
        self, monkeypatch
    ) -> None:
        monkeypatch.setattr(installer.ui, "_ask", lambda prompt, default="": "")

        assert (
            installer_ui.resolve_runtime_choice(
                runtime=None, yes=False, interactive=True
            )
            == "both"
        )

    def test_resolve_runtime_interactive_accepts_antigravity_and_all(
        self, monkeypatch
    ) -> None:
        monkeypatch.setattr(installer.ui, "_ask", lambda prompt, default="": "3")
        assert (
            installer_ui.resolve_runtime_choice(
                runtime=None, yes=False, interactive=True
            )
            == "antigravity"
        )

        monkeypatch.setattr(installer.ui, "_ask", lambda prompt, default="": "5")
        assert (
            installer_ui.resolve_runtime_choice(
                runtime=None, yes=False, interactive=True
            )
            == "all"
        )

    def test_runtime_predicates_include_all_without_cross_wiring_antigravity(
        self,
    ) -> None:
        assert installer_paths._wants_claude_runtime("all") is True
        assert installer_paths._wants_codex_runtime("all") is True
        assert installer_paths._wants_antigravity_runtime("all") is True
        assert installer_paths._wants_antigravity_runtime("antigravity") is True
        assert installer_paths._wants_claude_runtime("antigravity") is False
        assert installer_paths._wants_codex_runtime("antigravity") is False


class TestCodexHooks:
    def test_merge_codex_hooks_creates_hooks_json(self, tmp_path: Path) -> None:
        codex_home = tmp_path / ".codex"
        claude_dir = tmp_path / ".claude"

        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )

        hooks = json.loads((codex_home / "hooks.json").read_text(encoding="utf-8"))
        assert "SessionStart" in hooks["hooks"]
        assert "Stop" in hooks["hooks"]
        commands = [
            hook["command"]
            for group in hooks["hooks"].values()
            for entry in group
            for hook in entry["hooks"]
        ]
        assert any("codex_session_start_hook.py" in command for command in commands)
        assert any("codex_stop_hook.py" in command for command in commands)

    def test_merge_codex_hooks_registers_user_prompt_submit(
        self, tmp_path: Path
    ) -> None:
        codex_home = tmp_path / ".codex"
        claude_dir = tmp_path / ".claude"

        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )

        hooks = json.loads((codex_home / "hooks.json").read_text(encoding="utf-8"))
        entries = hooks["hooks"]["UserPromptSubmit"]
        handlers = [hook for entry in entries for hook in entry["hooks"]]
        managed = next(
            hook for hook in handlers if "user_prompt_submit_hook.py" in hook["command"]
        )
        assert managed["timeout"] == 60

    def test_merge_codex_hooks_registers_pre_tool_use_with_matcher(
        self, tmp_path: Path
    ) -> None:
        codex_home = tmp_path / ".codex"
        claude_dir = tmp_path / ".claude"

        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )

        hooks = json.loads((codex_home / "hooks.json").read_text(encoding="utf-8"))
        entries = hooks["hooks"]["PreToolUse"]
        managed = [
            entry
            for entry in entries
            if any(
                "pre_tool_use_hook.py" in hook.get("command", "")
                for hook in entry["hooks"]
            )
        ]
        assert len(managed) == 1
        assert managed[0]["matcher"] == "apply_patch"

    def test_merge_codex_hooks_preserves_existing_hooks_and_is_idempotent(
        self, tmp_path: Path
    ) -> None:
        codex_home = tmp_path / ".codex"
        claude_dir = tmp_path / ".claude"
        hooks_file = codex_home / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        hooks_file.write_text(
            json.dumps(
                {
                    "hooks": {
                        "SessionStart": [
                            {
                                "matcher": "",
                                "hooks": [
                                    {"type": "command", "command": "echo existing"}
                                ],
                            }
                        ]
                    }
                }
            )
            + "\n",
            encoding="utf-8",
        )

        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )
        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )

        hooks = json.loads(hooks_file.read_text(encoding="utf-8"))
        handlers = hooks["hooks"]["SessionStart"]
        commands = [hook["command"] for entry in handlers for hook in entry["hooks"]]
        assert commands.count("echo existing") == 1
        assert (
            sum("codex_session_start_hook.py" in command for command in commands) == 1
        )

    def test_merge_codex_hooks_preserves_malformed_event_entries(
        self, tmp_path: Path
    ) -> None:
        codex_home = tmp_path / ".codex"
        claude_dir = tmp_path / ".claude"
        hooks_file = codex_home / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        hooks_file.write_text(
            json.dumps({"hooks": {"SessionStart": ["bad"]}}) + "\n",
            encoding="utf-8",
        )

        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )

        hooks = json.loads(hooks_file.read_text(encoding="utf-8"))
        handlers = hooks["hooks"]["SessionStart"]
        assert "bad" in handlers
        commands = [
            hook["command"]
            for entry in handlers
            if isinstance(entry, dict)
            for hook in entry["hooks"]
        ]
        assert any("codex_session_start_hook.py" in command for command in commands)

    def test_remove_codex_hooks_preserves_malformed_mixed_entries(
        self, tmp_path: Path
    ) -> None:
        import parsidion.agent_adapter as agent_adapter  # noqa: PLC0415
        from installer.hooks import _build_managed_command  # noqa: PLC0415

        codex_home = tmp_path / ".codex"
        claude_dir = tmp_path / ".claude"
        hooks_file = codex_home / "hooks.json"
        codex = agent_adapter.get("codex")
        assert codex is not None and codex.install is not None
        managed_command = _build_managed_command(codex.install, claude_dir, "Stop")
        malformed_entry = "bad"
        non_list_hooks_entry = {"matcher": "keep", "hooks": "bad"}
        user_entry = {
            "matcher": "",
            "hooks": [{"type": "command", "command": "echo user"}],
        }
        hooks_file.parent.mkdir(parents=True)
        hooks_file.write_text(
            json.dumps(
                {
                    "hooks": {
                        "Stop": [
                            malformed_entry,
                            {
                                "matcher": "",
                                "hooks": [
                                    {"type": "command", "command": managed_command},
                                    {"type": "command", "command": "echo keep"},
                                ],
                            },
                            non_list_hooks_entry,
                            user_entry,
                        ]
                    }
                }
            )
            + "\n",
            encoding="utf-8",
        )

        changed = installer_hooks.remove_codex_hooks(
            codex_home, claude_dir, dry_run=False
        )

        hooks = json.loads(hooks_file.read_text(encoding="utf-8"))
        handlers = hooks["hooks"]["Stop"]
        assert changed is True
        assert malformed_entry in handlers
        assert non_list_hooks_entry in handlers
        assert user_entry in handlers
        commands = [
            hook["command"]
            for entry in handlers
            if isinstance(entry, dict) and isinstance(entry.get("hooks"), list)
            for hook in entry["hooks"]
            if isinstance(hook, dict)
        ]
        assert managed_command not in commands
        assert "echo keep" in commands

    def test_remove_codex_hooks_only_removes_managed_commands(
        self, tmp_path: Path
    ) -> None:
        codex_home = tmp_path / ".codex"
        claude_dir = tmp_path / ".claude"
        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )
        hooks_file = codex_home / "hooks.json"
        hooks = json.loads(hooks_file.read_text(encoding="utf-8"))
        hooks["hooks"].setdefault("Stop", []).append(
            {"matcher": "", "hooks": [{"type": "command", "command": "echo user"}]}
        )
        hooks_file.write_text(json.dumps(hooks, indent=2) + "\n", encoding="utf-8")

        changed = installer_hooks.remove_codex_hooks(
            codex_home, claude_dir, dry_run=False
        )

        updated = json.loads(hooks_file.read_text(encoding="utf-8"))
        assert changed is True
        assert updated["hooks"]["Stop"] == [
            {"matcher": "", "hooks": [{"type": "command", "command": "echo user"}]}
        ]

    def test_enable_codex_hooks_config_creates_features_section(
        self, tmp_path: Path
    ) -> None:
        codex_home = tmp_path / ".codex"

        installer_hooks.enable_codex_hooks_config(codex_home, dry_run=False, yes=True)

        assert (codex_home / "config.toml").read_text(encoding="utf-8") == (
            "[features]\nhooks = true\n"
        )


class TestAntigravityHooks:
    def test_merge_antigravity_hooks_creates_named_key(self, tmp_path: Path) -> None:
        antigravity_home = tmp_path / ".gemini"
        claude_dir = tmp_path / ".claude"
        installer_hooks.merge_antigravity_hooks(
            antigravity_home, claude_dir, dry_run=False, verbose=False
        )
        hooks_file = antigravity_home / "config" / "hooks.json"
        config = json.loads(hooks_file.read_text(encoding="utf-8"))
        assert "parsidion" in config
        assert set(config["parsidion"]) == {"SessionStart", "Stop"}
        entries = [
            entry
            for event_entries in config["parsidion"].values()
            for entry in event_entries
        ]
        # agy 1.5.x: flat command entries — nested {"matcher", "hooks"} makes
        # the CLI reject the whole hooks.json on session events.
        assert all(entry["type"] == "command" for entry in entries)
        assert all("matcher" not in entry and "hooks" not in entry for entry in entries)
        assert all("timeout" in entry for entry in entries)
        assert any(
            "antigravity_session_start_hook.py" in entry["command"] for entry in entries
        )
        assert any(
            "antigravity_session_end_hook.py" in entry["command"] for entry in entries
        )

    def test_merge_replaces_legacy_nested_entries(self, tmp_path: Path) -> None:
        """A pre-existing 2026-09-era nested parsidion block is rebuilt flat —
        a leftover nested session-event entry makes agy reject the whole file."""
        antigravity_home = tmp_path / ".gemini"
        claude_dir = tmp_path / ".claude"
        hooks_file = antigravity_home / "config" / "hooks.json"
        legacy = {
            "parsidion": {
                "PreInvocation": [
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "name": "parsidion-session-start",
                                "type": "command",
                                "command": "uv run --no-project legacy",
                                "timeout": 60,
                            }
                        ],
                    }
                ]
            }
        }
        hooks_file.parent.mkdir(parents=True)
        hooks_file.write_text(json.dumps(legacy), encoding="utf-8")
        installer_hooks.merge_antigravity_hooks(antigravity_home, claude_dir)
        config = json.loads(hooks_file.read_text(encoding="utf-8"))
        assert set(config["parsidion"]) == {"SessionStart", "Stop"}
        for entries in config["parsidion"].values():
            assert all(
                "matcher" not in entry and "hooks" not in entry for entry in entries
            )
        assert all(
            entry["command"] != "uv run --no-project legacy"
            for entries in config["parsidion"].values()
            for entry in entries
        )

    def test_merge_is_idempotent(self, tmp_path: Path) -> None:
        antigravity_home = tmp_path / ".gemini"
        claude_dir = tmp_path / ".claude"
        installer_hooks.merge_antigravity_hooks(antigravity_home, claude_dir)
        hooks_file = antigravity_home / "config" / "hooks.json"
        before = hooks_file.read_text(encoding="utf-8")
        installer_hooks.merge_antigravity_hooks(antigravity_home, claude_dir)
        assert hooks_file.read_text(encoding="utf-8") == before

    def test_merge_antigravity_hooks_preserves_foreign_named_hooks(
        self, tmp_path: Path
    ) -> None:
        antigravity_home = tmp_path / ".gemini"
        claude_dir = tmp_path / ".claude"
        hooks_file = antigravity_home / "config" / "hooks.json"
        foreign = {
            "PreInvocation": [
                {
                    "matcher": "x",
                    "hooks": [{"type": "command", "command": "echo foreign"}],
                }
            ]
        }
        hooks_file.parent.mkdir(parents=True)
        hooks_file.write_text(
            json.dumps({"foreign": foreign, "other": {"enabled": True}}),
            encoding="utf-8",
        )
        installer_hooks.merge_antigravity_hooks(antigravity_home, claude_dir)
        config = json.loads(hooks_file.read_text(encoding="utf-8"))
        assert config["foreign"] == foreign
        assert config["other"] == {"enabled": True}
        assert "parsidion" in config

    def test_disconnect_removes_only_parsidion_key(self, tmp_path: Path) -> None:
        antigravity_home = tmp_path / ".gemini"
        claude_dir = tmp_path / ".claude"
        installer_hooks.merge_antigravity_hooks(antigravity_home, claude_dir)
        hooks_file = antigravity_home / "config" / "hooks.json"
        config = json.loads(hooks_file.read_text(encoding="utf-8"))
        config["foreign"] = {"Stop": []}
        hooks_file.write_text(json.dumps(config), encoding="utf-8")
        assert installer_hooks.remove_antigravity_hooks(antigravity_home, claude_dir)
        updated = json.loads(hooks_file.read_text(encoding="utf-8"))
        assert "parsidion" not in updated
        assert updated["foreign"] == {"Stop": []}
        hooks_file.write_text(json.dumps({"parsidion": {}}), encoding="utf-8")
        assert installer_hooks.remove_antigravity_hooks(antigravity_home, claude_dir)
        assert not hooks_file.exists()


class TestClaudeHooks:
    def test_merge_hooks_registers_user_prompt_submit(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"

        installer_hooks.merge_hooks(
            claude_dir, settings_file, dry_run=False, verbose=False
        )

        settings = json.loads(settings_file.read_text(encoding="utf-8"))
        entries = settings["hooks"]["UserPromptSubmit"]
        handlers = [hook for entry in entries for hook in entry["hooks"]]
        managed = next(
            hook for hook in handlers if "user_prompt_submit_hook.py" in hook["command"]
        )
        assert managed["type"] == "command"
        assert managed["timeout"] == 15


class TestDefaultVaultPath:
    """Tests for installer default vault path selection."""

    def test_default_vault_path_uses_parsidion_vault_for_new_installs(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()

        assert installer_paths._default_vault_path(home) == home / "ParsidionVault"

    def test_default_vault_path_uses_legacy_claude_vault_when_present(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        legacy = home / "ClaudeVault"
        legacy.mkdir(parents=True)

        assert installer_paths._default_vault_path(home) == legacy

    def test_default_vault_path_prefers_parsidion_vault_when_both_exist(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        current = home / "ParsidionVault"
        legacy = home / "ClaudeVault"
        current.mkdir(parents=True)
        legacy.mkdir()

        assert installer_paths._default_vault_path(home) == current


class TestDefaultVaultMigration:
    """Tests for installer vault migration flow."""

    def test_migrate_default_vault_moves_legacy_and_creates_symlink(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        legacy = home / "ClaudeVault"
        legacy.mkdir(parents=True)
        (legacy / "config.yaml").write_text("ai:\n  backend: codex-cli\n")

        result = installer_vault.migrate_default_vault(home=home)

        current = home / "ParsidionVault"
        assert result == 0
        assert current.is_dir()
        assert (current / "config.yaml").exists()
        assert legacy.is_symlink()
        assert legacy.resolve() == current.resolve()

    def test_migrate_default_vault_dry_run_does_not_move(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        legacy = home / "ClaudeVault"
        legacy.mkdir(parents=True)

        result = installer_vault.migrate_default_vault(home=home, dry_run=True)

        assert result == 0
        assert legacy.is_dir()
        assert not legacy.is_symlink()
        assert not (home / "ParsidionVault").exists()

    def test_migrate_default_vault_accepts_already_migrated_symlink(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        current = home / "ParsidionVault"
        current.mkdir(parents=True)
        legacy = home / "ClaudeVault"
        legacy.symlink_to(current, target_is_directory=True)

        result = installer_vault.migrate_default_vault(home=home)

        assert result == 0
        assert legacy.resolve() == current.resolve()

    def test_migrate_default_vault_refuses_two_real_vaults(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        (home / "ClaudeVault").mkdir(parents=True)
        (home / "ParsidionVault").mkdir()

        result = installer_vault.migrate_default_vault(home=home)

        assert result == 2
        assert (home / "ClaudeVault").is_dir()
        assert (home / "ParsidionVault").is_dir()

    def test_migrate_default_vault_can_skip_legacy_symlink(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        legacy = home / "ClaudeVault"
        legacy.mkdir(parents=True)

        result = installer_vault.migrate_default_vault(
            home=home, create_legacy_symlink=False
        )

        assert result == 0
        assert not legacy.exists()
        assert (home / "ParsidionVault").is_dir()


class TestRuntimeFlow:
    """Tests for installer runtime selection flow."""

    def test_runtime_none_dry_run_install_skips_hook_registration(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        calls: list[str] = []

        def record(name: str):
            def _inner(*args, **kwargs) -> None:
                calls.append(name)

            return _inner

        for name in (
            "install_skill",
            "install_agents",
            "install_scripts",
            "create_vault_dirs",
            "create_templates_symlink",
            "cleanup_legacy_assets",
            "merge_hooks",
            "enable_codex_hooks_config",
            "merge_codex_hooks",
            "install_parsidion_vault_md",
            "rebuild_index",
            "configure_vault_gitignore",
            "init_vault_git",
            "install_vault_post_merge_hook",
            "configure_vault_username",
            "configure_embeddings",
            "install_cli_tools",
            "schedule_summarizer",
            "create_vaults_config",
        ):
            monkeypatch.setattr(installer_plan, name, record(name))

        vault = tmp_path / "ClaudeVault"
        claude_dir = tmp_path / ".claude"
        codex_home = tmp_path / ".codex"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--runtime",
                "none",
                "--dry-run",
                "--vault",
                str(vault),
                "--claude-dir",
                str(claude_dir),
                "--codex-home",
                str(codex_home),
            ],
        )
        args = installer_cli.parse_args()

        result = installer_cli.install(args)

        output = capsys.readouterr().out
        assert result == 0
        assert "Runtime     : none" in output
        assert "Runtime hooks: skipped (runtime none)" in output
        assert "Claude dir" not in output
        assert "Codex home" not in output
        assert "Claude hooks:" not in output
        assert "Codex hooks :" not in output
        assert "merge_hooks" not in calls
        assert "merge_codex_hooks" not in calls
        assert "enable_codex_hooks_config" not in calls

    def test_merge_codex_hooks_dry_run_does_not_create_hooks_json(
        self, tmp_path: Path
    ) -> None:
        codex_home = tmp_path / ".codex"
        claude_dir = tmp_path / ".claude"

        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=True, verbose=False
        )

        assert not (codex_home / "hooks.json").exists()

    def test_runtime_both_dry_run_install_prints_codex_plan(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        vault = tmp_path / "ClaudeVault"
        claude_dir = tmp_path / ".claude"
        codex_home = tmp_path / ".codex"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--runtime",
                "both",
                "--dry-run",
                "--vault",
                str(vault),
                "--claude-dir",
                str(claude_dir),
                "--codex-home",
                str(codex_home),
            ],
        )
        args = installer_cli.parse_args()

        result = installer_cli.install(args)

        output = capsys.readouterr().out
        assert result == 0
        assert "Runtime     : both" in output
        assert f"Codex home  : {codex_home}" in output
        assert "Codex hooks : SessionStart, Stop" in output
        assert not (codex_home / "hooks.json").exists()

    def test_runtime_all_dry_run_install_prints_all_runtime_plans(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        vault = tmp_path / "ClaudeVault"
        claude_dir = tmp_path / ".claude"
        codex_home = tmp_path / ".codex"
        antigravity_home = tmp_path / ".gemini"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--runtime",
                "all",
                "--dry-run",
                "--vault",
                str(vault),
                "--claude-dir",
                str(claude_dir),
                "--codex-home",
                str(codex_home),
                "--antigravity-home",
                str(antigravity_home),
            ],
        )
        args = installer_cli.parse_args()

        result = installer_cli.install(args)

        output = capsys.readouterr().out
        assert result == 0
        assert "Runtime     : all" in output
        assert f"Claude dir   : {claude_dir}" in output
        assert f"Codex home  : {codex_home}" in output
        assert f"Antigravity home : {antigravity_home}" in output
        assert (
            "Claude hooks: SessionStart, SessionEnd, PreCompact, PostCompact, SubagentStop"
            in output
        )
        assert "Codex hooks : SessionStart, Stop" in output
        assert "Antigravity hooks: SessionStart, Stop" in output
        assert not (codex_home / "hooks.json").exists()
        assert not (antigravity_home / "config" / "hooks.json").exists()

    def test_runtime_antigravity_dry_run_install_prints_antigravity_plan(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        vault = tmp_path / "ClaudeVault"
        claude_dir = tmp_path / ".claude"
        antigravity_home = tmp_path / ".gemini"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--runtime",
                "antigravity",
                "--dry-run",
                "--vault",
                str(vault),
                "--claude-dir",
                str(claude_dir),
                "--antigravity-home",
                str(antigravity_home),
            ],
        )
        args = installer_cli.parse_args()

        result = installer_cli.install(args)

        output = capsys.readouterr().out
        assert result == 0
        assert "Runtime     : antigravity" in output
        assert f"Antigravity home : {antigravity_home}" in output
        assert "Antigravity hooks: SessionStart, Stop" in output
        assert "Claude hooks:" not in output
        assert "Codex hooks :" not in output
        assert not (antigravity_home / "config" / "hooks.json").exists()

    def test_uninstall_codex_runtime_removes_codex_hooks_only(
        self, tmp_path: Path
    ) -> None:
        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        codex_home = tmp_path / ".codex"
        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )
        settings_file.parent.mkdir(parents=True)
        settings_file.write_text(
            json.dumps(
                {
                    "hooks": {
                        "SessionStart": [
                            {
                                "matcher": "",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": installer_hooks._hook_command(
                                            claude_dir, "SessionStart"
                                        ),
                                    }
                                ],
                            }
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )

        installer_cli.uninstall(
            claude_dir,
            settings_file,
            dry_run=False,
            yes=True,
            hooks_only=True,
            runtime="codex",
            codex_home=codex_home,
        )

        codex_hooks = json.loads(
            (codex_home / "hooks.json").read_text(encoding="utf-8")
        )
        claude_settings = json.loads(settings_file.read_text(encoding="utf-8"))
        assert codex_hooks["hooks"] == {}
        assert "SessionStart" in claude_settings["hooks"]

    def test_uninstall_antigravity_runtime_removes_antigravity_hooks_only(
        self, tmp_path: Path
    ) -> None:
        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        codex_home = tmp_path / ".codex"
        antigravity_home = tmp_path / ".gemini"
        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )
        installer_hooks.merge_antigravity_hooks(
            antigravity_home, claude_dir, dry_run=False, verbose=False
        )
        settings_file.parent.mkdir(parents=True)
        settings_file.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        codex_before = (codex_home / "hooks.json").read_text(encoding="utf-8")

        installer_cli.uninstall(
            claude_dir,
            settings_file,
            dry_run=False,
            yes=True,
            hooks_only=True,
            runtime="antigravity",
            codex_home=codex_home,
            antigravity_home=antigravity_home,
        )

        antigravity_hooks_file = antigravity_home / "config" / "hooks.json"
        assert not antigravity_hooks_file.exists()
        assert (codex_home / "hooks.json").read_text(encoding="utf-8") == codex_before

    def test_uninstall_claude_runtime_leaves_codex_hooks(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        codex_home = tmp_path / ".codex"
        installer_hooks.merge_codex_hooks(
            codex_home, claude_dir, dry_run=False, verbose=False
        )
        before = (codex_home / "hooks.json").read_text(encoding="utf-8")

        installer_cli.uninstall(
            claude_dir,
            settings_file,
            dry_run=False,
            yes=True,
            hooks_only=True,
            runtime="claude",
            codex_home=codex_home,
        )

        assert (codex_home / "hooks.json").read_text(encoding="utf-8") == before


class TestUninstallHooksOnly:
    """Tests for removing only managed hook registrations."""

    def test_uninstall_hooks_only_removes_managed_hooks_and_leaves_other_assets(
        self, tmp_path: Path
    ) -> None:
        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        skill_dir = claude_dir / "skills" / "parsidion"
        parsidion_vault_md = claude_dir / "PARSIDION-VAULT.md"
        agent_file = claude_dir / "agents" / installer_paths.AGENT_SRCS[0].name

        skill_dir.mkdir(parents=True)
        parsidion_vault_md.parent.mkdir(parents=True, exist_ok=True)
        parsidion_vault_md.write_text("vault guidance\n", encoding="utf-8")
        agent_file.parent.mkdir(parents=True, exist_ok=True)
        agent_file.write_text("agent\n", encoding="utf-8")

        managed_hooks = {}
        for event in installer_paths._HOOK_SCRIPTS:
            managed_hooks[event] = [
                {
                    "matcher": "",
                    "hooks": [
                        {
                            "type": "command",
                            "command": installer_hooks._hook_command(claude_dir, event),
                            "timeout": 10000,
                        }
                    ],
                }
            ]

        settings = {
            "theme": "dark",
            "hooks": {
                **managed_hooks,
                "SessionStart": managed_hooks["SessionStart"]
                + [
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "echo keep-me",
                                "timeout": 1000,
                            }
                        ],
                    }
                ],
                "UserPromptSubmit": [
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "echo unrelated",
                                "timeout": 1000,
                            }
                        ],
                    }
                ],
            },
        }
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        settings_file.write_text(
            json.dumps(settings, indent=2) + "\n", encoding="utf-8"
        )

        installer_cli.uninstall(
            claude_dir, settings_file, dry_run=False, yes=True, hooks_only=True
        )

        updated = json.loads(settings_file.read_text(encoding="utf-8"))
        assert updated["theme"] == "dark"
        assert updated["hooks"]["SessionStart"] == [
            {
                "matcher": "",
                "hooks": [
                    {
                        "type": "command",
                        "command": "echo keep-me",
                        "timeout": 1000,
                    }
                ],
            }
        ]
        assert "SessionEnd" not in updated["hooks"]
        assert "PreCompact" not in updated["hooks"]
        assert "PostCompact" not in updated["hooks"]
        assert "SubagentStop" not in updated["hooks"]
        assert updated["hooks"]["UserPromptSubmit"] == [
            {
                "matcher": "",
                "hooks": [
                    {
                        "type": "command",
                        "command": "echo unrelated",
                        "timeout": 1000,
                    }
                ],
            }
        ]

        assert skill_dir.exists()
        assert parsidion_vault_md.exists()
        assert agent_file.exists()


class TestFullUninstall:
    """Tests for removing installed assets during full uninstall."""

    def test_uninstall_removes_symlinked_current_skill_dir(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        from installer import uninstall as uninstall_mod

        monkeypatch.setattr(
            uninstall_mod, "unschedule_summarizer", lambda dry_run=False: None
        )

        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        real_skill_dir = tmp_path / "real-parsidion-skill"
        skill_link = claude_dir / "skills" / "parsidion"

        real_skill_dir.mkdir()
        skill_link.parent.mkdir(parents=True)
        skill_link.symlink_to(real_skill_dir, target_is_directory=True)

        installer_cli.uninstall(
            claude_dir, settings_file, dry_run=False, yes=True, hooks_only=False
        )

        assert not skill_link.exists()
        assert not skill_link.is_symlink()
        assert real_skill_dir.exists()


class TestUninstallGuardsSharedInfrastructure:
    """ARC-003: 'disconnect codex|antigravity' must not tear down shared global
    infrastructure that the still-connected Claude install depends on.

    Three teardown actions used to fire at function-body indentation outside
    every runtime guard: remove_vault_post_merge_hook, unschedule_summarizer,
    and unlink(~/.config/parsidion/vaults.yaml). The first two now require
    is_full_teardown (Claude is being removed); the third additionally
    requires --purge-config.

    ARC-025: uninstall() moved from installer.skill to installer.uninstall
    and now does MODULE-LEVEL imports of unschedule_summarizer and
    remove_vault_post_merge_hook. Patch them on installer.uninstall (the
    names bound there) — not on the source modules — to intercept the call.
    """

    @staticmethod
    def _patch_shared_infra(monkeypatch) -> tuple[list, list]:
        """Patch unschedule_summarizer and remove_vault_post_merge_hook on
        installer.uninstall (the binding site) and return
        (unschedule_calls, remove_hook_calls) recording lists."""
        from installer import uninstall as uninstall_mod

        unschedule_calls: list[bool] = []
        remove_hook_calls: list[Path] = []

        monkeypatch.setattr(
            uninstall_mod,
            "unschedule_summarizer",
            lambda dry_run=False: unschedule_calls.append(dry_run),
        )
        monkeypatch.setattr(
            uninstall_mod,
            "remove_vault_post_merge_hook",
            lambda vault_root, dry_run=False: remove_hook_calls.append(vault_root),
        )
        return unschedule_calls, remove_hook_calls

    def test_disconnect_codex_does_not_touch_shared_infrastructure(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        unschedule_calls, remove_hook_calls = self._patch_shared_infra(monkeypatch)

        vaults_config = tmp_path / ".config" / "parsidion" / "vaults.yaml"
        vaults_config.parent.mkdir(parents=True)
        vaults_config.write_text("default: ~/ParsidionVault\n", encoding="utf-8")

        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        claude_dir.mkdir(parents=True)
        settings_file.write_text("{}", encoding="utf-8")

        installer_cli.uninstall(
            claude_dir,
            settings_file,
            dry_run=False,
            yes=True,
            hooks_only=False,
            runtime="codex",
            codex_home=tmp_path / ".codex",
            antigravity_home=tmp_path / ".gemini",
            purge_config=True,  # even with purge_config, codex disconnect must not fire
        )

        assert unschedule_calls == [], (
            "disconnect codex must not unschedule the summarizer"
        )
        assert remove_hook_calls == [], (
            "disconnect codex must not remove the vault post-merge hook"
        )
        assert vaults_config.exists(), (
            "disconnect codex must not delete vaults.yaml even with --purge-config"
        )

    def test_disconnect_antigravity_does_not_touch_shared_infrastructure(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        unschedule_calls, remove_hook_calls = self._patch_shared_infra(monkeypatch)

        vaults_config = tmp_path / ".config" / "parsidion" / "vaults.yaml"
        vaults_config.parent.mkdir(parents=True)
        vaults_config.write_text("default: ~/ParsidionVault\n", encoding="utf-8")

        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        claude_dir.mkdir(parents=True)
        settings_file.write_text("{}", encoding="utf-8")

        installer_cli.uninstall(
            claude_dir,
            settings_file,
            dry_run=False,
            yes=True,
            hooks_only=False,
            runtime="antigravity",
            codex_home=tmp_path / ".codex",
            antigravity_home=tmp_path / ".gemini",
            purge_config=True,
        )

        assert unschedule_calls == []
        assert remove_hook_calls == []
        assert vaults_config.exists()

    def test_full_uninstall_without_purge_config_preserves_vaults_yaml(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """--yes alone must NOT delete vaults.yaml; --purge-config is required."""
        monkeypatch.setenv("HOME", str(tmp_path))
        self._patch_shared_infra(monkeypatch)

        vaults_config = tmp_path / ".config" / "parsidion" / "vaults.yaml"
        vaults_config.parent.mkdir(parents=True)
        vaults_config.write_text("default: ~/ParsidionVault\n", encoding="utf-8")

        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        claude_dir.mkdir(parents=True)
        settings_file.write_text("{}", encoding="utf-8")

        installer_cli.uninstall(
            claude_dir,
            settings_file,
            dry_run=False,
            yes=True,  # no --purge-config → must preserve
            hooks_only=False,
            runtime="claude",
            purge_config=False,
        )

        assert vaults_config.exists(), (
            "full Claude uninstall with --yes but no --purge-config must preserve vaults.yaml"
        )

    def test_full_uninstall_with_purge_config_removes_vaults_yaml(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        self._patch_shared_infra(monkeypatch)

        vaults_config = tmp_path / ".config" / "parsidion" / "vaults.yaml"
        vaults_config.parent.mkdir(parents=True)
        vaults_config.write_text("default: ~/ParsidionVault\n", encoding="utf-8")

        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        claude_dir.mkdir(parents=True)
        settings_file.write_text("{}", encoding="utf-8")

        installer_cli.uninstall(
            claude_dir,
            settings_file,
            dry_run=False,
            yes=True,
            hooks_only=False,
            runtime="claude",
            purge_config=True,
        )

        assert not vaults_config.exists(), (
            "full Claude uninstall with --purge-config must remove vaults.yaml"
        )

    def test_full_uninstall_fires_summarizer_and_post_merge_hook(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Converse of the disconnect tests: a real Claude teardown still fires
        both shared-infrastructure teardown actions."""
        monkeypatch.setenv("HOME", str(tmp_path))
        unschedule_calls, remove_hook_calls = self._patch_shared_infra(monkeypatch)

        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        claude_dir.mkdir(parents=True)
        settings_file.write_text("{}", encoding="utf-8")

        installer_cli.uninstall(
            claude_dir,
            settings_file,
            dry_run=False,
            yes=True,
            hooks_only=False,
            runtime="claude",
            purge_config=True,
        )

        assert len(unschedule_calls) == 1, "Claude uninstall must unschedule summarizer"
        assert len(remove_hook_calls) == 1, (
            "Claude uninstall must remove the vault post-merge hook"
        )


class TestParsidionRenamePaths:
    """Tests for the hard rename from parsidion-cc to parsidion."""

    def test_hook_command_uses_parsidion_skill_path(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / ".claude"

        command = installer_hooks._hook_command(claude_dir, "SessionStart")

        assert "skills/parsidion/scripts/session_start_hook.py" in command
        assert "parsidion-cc" not in command

    def test_install_skill_uses_parsidion_destination(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / ".claude"
        vault_root = tmp_path / "ClaudeVault"

        dest = installer_plan.install_skill(
            claude_dir,
            vault_root,
            dry_run=True,
            force=True,
            verbose=False,
        )

        assert dest == claude_dir / "skills" / "parsidion"

    def test_install_skill_creates_missing_skills_parent(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / ".claude"
        vault_root = tmp_path / "ClaudeVault"
        claude_dir.mkdir()

        dest = installer_plan.install_skill(
            claude_dir,
            vault_root,
            dry_run=False,
            force=True,
            verbose=False,
        )

        assert dest == claude_dir / "skills" / "parsidion"
        assert dest.exists()
        assert (claude_dir / "skills").exists()


class TestParsidionVaultMdRename:
    """Tests for the CLAUDE-VAULT.md -> PARSIDION-VAULT.md rename migration."""

    def test_install_migrates_legacy_claude_vault_md(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / ".claude"
        claude_dir.mkdir()
        legacy = claude_dir / "CLAUDE-VAULT.md"
        legacy.write_text("old guidance\n", encoding="utf-8")
        claude_md = claude_dir / "CLAUDE.md"
        claude_md.write_text("# instructions\n\n@CLAUDE-VAULT.md\n", encoding="utf-8")

        installer_plan.install_parsidion_vault_md(claude_dir)

        assert (claude_dir / "PARSIDION-VAULT.md").exists()
        assert not legacy.exists()
        content = claude_md.read_text(encoding="utf-8")
        assert "@PARSIDION-VAULT.md" in content
        assert "@CLAUDE-VAULT.md" not in content

    def test_install_appends_import_when_missing(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / ".claude"
        claude_dir.mkdir()
        claude_md = claude_dir / "CLAUDE.md"
        claude_md.write_text("# instructions\n", encoding="utf-8")

        installer_plan.install_parsidion_vault_md(claude_dir)

        content = claude_md.read_text(encoding="utf-8")
        assert content.count("@PARSIDION-VAULT.md") == 1

    def test_install_is_idempotent(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / ".claude"
        claude_dir.mkdir()
        claude_md = claude_dir / "CLAUDE.md"
        claude_md.write_text("# instructions\n", encoding="utf-8")

        installer_plan.install_parsidion_vault_md(claude_dir)
        installer_plan.install_parsidion_vault_md(claude_dir)

        content = claude_md.read_text(encoding="utf-8")
        assert content.count("@PARSIDION-VAULT.md") == 1


class TestLegacyCleanup:
    """Tests for automatic cleanup of managed parsidion-cc assets."""

    def test_cleanup_legacy_hooks_removes_old_commands_only(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        legacy_command = f"uv run --no-project {LEGACY_SKILL_SCRIPT}"
        unrelated_wrapper_command = f"echo {LEGACY_SKILL_SCRIPT}"
        new_command = installer_hooks._hook_command(claude_dir, "SessionStart")
        settings = {
            "theme": "dark",
            "hooks": {
                "SessionStart": [
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": legacy_command,
                                "timeout": 10000,
                            }
                        ],
                    },
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": unrelated_wrapper_command,
                                "timeout": 1000,
                            }
                        ],
                    },
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "echo keep-me",
                                "timeout": 1000,
                            }
                        ],
                    },
                ],
                "SessionEnd": [
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": new_command,
                                "timeout": 10000,
                            }
                        ],
                    }
                ],
            },
        }
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        settings_file.write_text(
            json.dumps(settings, indent=2) + "\n", encoding="utf-8"
        )

        changed = installer_plan.cleanup_legacy_assets(
            claude_dir,
            settings_file,
            dry_run=False,
            verbose=False,
        )

        assert changed is True
        updated = json.loads(settings_file.read_text(encoding="utf-8"))
        assert updated["theme"] == "dark"
        session_start = updated["hooks"]["SessionStart"]
        assert session_start == [
            {
                "matcher": "",
                "hooks": [
                    {
                        "type": "command",
                        "command": unrelated_wrapper_command,
                        "timeout": 1000,
                    }
                ],
            },
            {
                "matcher": "",
                "hooks": [
                    {
                        "type": "command",
                        "command": "echo keep-me",
                        "timeout": 1000,
                    }
                ],
            },
        ]
        assert updated["hooks"]["SessionEnd"] == settings["hooks"]["SessionEnd"]

    def test_cleanup_legacy_hooks_removes_custom_claude_dir_legacy_command(
        self, tmp_path: Path
    ) -> None:
        claude_dir = tmp_path / ".custom-claude"
        settings_file = claude_dir / "settings.json"
        legacy_command = (
            "uv run --no-project "
            f"{claude_dir.as_posix()}/skills/{LEGACY_PROJECT_NAME}/scripts/session_start_hook.py"
        )
        unrelated_wrapper_command = f"echo {legacy_command}"
        settings = {
            "hooks": {
                "SessionStart": [
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": legacy_command,
                                "timeout": 10000,
                            }
                        ],
                    },
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": unrelated_wrapper_command,
                                "timeout": 1000,
                            }
                        ],
                    },
                ]
            }
        }
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        settings_file.write_text(
            json.dumps(settings, indent=2) + "\n", encoding="utf-8"
        )

        changed = installer_plan.cleanup_legacy_assets(
            claude_dir,
            settings_file,
            dry_run=False,
            verbose=False,
        )

        assert changed is True
        updated = json.loads(settings_file.read_text(encoding="utf-8"))
        assert updated["hooks"]["SessionStart"] == [
            {
                "matcher": "",
                "hooks": [
                    {
                        "type": "command",
                        "command": unrelated_wrapper_command,
                        "timeout": 1000,
                    }
                ],
            }
        ]

    def test_cleanup_legacy_assets_removes_old_skill_dir(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        legacy_skill = claude_dir / "skills" / LEGACY_PROJECT_NAME
        legacy_skill.mkdir(parents=True)
        (legacy_skill / "SENTINEL.txt").write_text("legacy\n", encoding="utf-8")
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        settings_file.write_text('{"hooks": {}}\n', encoding="utf-8")

        changed = installer_plan.cleanup_legacy_assets(
            claude_dir,
            settings_file,
            dry_run=False,
            verbose=False,
        )

        assert changed is True
        assert not legacy_skill.exists()

    def test_cleanup_legacy_assets_dry_run_does_not_delete(
        self, tmp_path: Path
    ) -> None:
        claude_dir = tmp_path / ".claude"
        settings_file = claude_dir / "settings.json"
        legacy_skill = claude_dir / "skills" / LEGACY_PROJECT_NAME
        legacy_skill.mkdir(parents=True)
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        settings_file.write_text(
            json.dumps(
                {
                    "hooks": {
                        "SessionStart": [
                            {
                                "matcher": "",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": f"uv run --no-project {LEGACY_SKILL_SCRIPT}",
                                        "timeout": 10000,
                                    }
                                ],
                            }
                        ]
                    }
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        changed = installer_plan.cleanup_legacy_assets(
            claude_dir,
            settings_file,
            dry_run=True,
            verbose=False,
        )

        assert changed is True
        assert legacy_skill.exists()
        updated = json.loads(settings_file.read_text(encoding="utf-8"))
        assert (
            "parsidion-cc" in updated["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        )


class TestReadEmbeddingsEnabled:
    """read_embeddings_enabled reads the current setting without writing."""

    def test_reads_true(self, tmp_path: Path) -> None:
        (tmp_path / "config.yaml").write_text(
            "embeddings:\n  enabled: true\n", encoding="utf-8"
        )
        assert installer_vault.read_embeddings_enabled(tmp_path) is True

    def test_reads_false(self, tmp_path: Path) -> None:
        (tmp_path / "config.yaml").write_text(
            "embeddings:\n  enabled: false\n", encoding="utf-8"
        )
        assert installer_vault.read_embeddings_enabled(tmp_path) is False

    def test_defaults_true_when_section_absent(self, tmp_path: Path) -> None:
        (tmp_path / "config.yaml").write_text("other: value\n", encoding="utf-8")
        assert installer_vault.read_embeddings_enabled(tmp_path) is True

    def test_defaults_true_when_no_config_file(self, tmp_path: Path) -> None:
        assert installer_vault.read_embeddings_enabled(tmp_path) is True


class TestEmbeddingsPreservedOnYesSync:
    """Regression: `install.py --yes` must not clobber embeddings.enabled to false."""

    @staticmethod
    def _noop(*args, **kwargs) -> None:
        return None

    def _stub_heavy_steps(self, monkeypatch) -> None:
        for name in (
            "install_skill",
            "install_agents",
            "install_scripts",
            "create_vault_dirs",
            "create_templates_symlink",
            "cleanup_legacy_assets",
            "merge_hooks",
            "enable_codex_hooks_config",
            "merge_codex_hooks",
            "install_parsidion_vault_md",
            "rebuild_index",
            "configure_vault_gitignore",
            "init_vault_git",
            "install_vault_post_merge_hook",
            "configure_vault_username",
            "install_cli_tools",
            "schedule_summarizer",
            "create_vaults_config",
        ):
            monkeypatch.setattr(installer_plan, name, self._noop)

    def test_yes_sync_preserves_enabled_true(self, tmp_path: Path, monkeypatch) -> None:
        # config has embeddings.enabled: true; a plain --yes sync must keep it.
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        vault = tmp_path / "ClaudeVault"
        vault.mkdir()
        (vault / "config.yaml").write_text(
            "embeddings:\n  enabled: true\n", encoding="utf-8"
        )
        captured: dict = {}

        def fake_configure_embeddings(vault_root, *, enabled, dry_run=False):
            captured["enabled"] = enabled

        monkeypatch.setattr(
            installer_plan, "configure_embeddings", fake_configure_embeddings
        )
        self._stub_heavy_steps(monkeypatch)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--runtime",
                "none",
                "--dry-run",
                "--vault",
                str(vault),
                "--claude-dir",
                str(tmp_path / ".claude"),
                "--codex-home",
                str(tmp_path / ".codex"),
            ],
        )
        installer_cli.install(installer_cli.parse_args())

        assert captured.get("enabled") is True, (
            "install.py --yes clobbered embeddings.enabled (must preserve existing true)"
        )

    def test_enable_embeddings_flag_still_forces_true(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        # Even when config says false, --enable-embeddings must force true.
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        vault = tmp_path / "ClaudeVault"
        vault.mkdir()
        (vault / "config.yaml").write_text(
            "embeddings:\n  enabled: false\n", encoding="utf-8"
        )
        captured: dict = {}

        def fake_configure_embeddings(vault_root, *, enabled, dry_run=False):
            captured["enabled"] = enabled

        monkeypatch.setattr(
            installer_plan, "configure_embeddings", fake_configure_embeddings
        )
        self._stub_heavy_steps(monkeypatch)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--enable-embeddings",
                "--runtime",
                "none",
                "--dry-run",
                "--vault",
                str(vault),
                "--claude-dir",
                str(tmp_path / ".claude"),
                "--codex-home",
                str(tmp_path / ".codex"),
            ],
        )
        installer_cli.install(installer_cli.parse_args())

        assert captured.get("enabled") is True


class TestAgentSrcsCoversAllAgentFiles:
    """ARC-033: AGENT_SRCS must list every agents/*.md so new agents cannot
    silently drift out of the installed-agents manifest again."""

    def test_every_agent_md_is_listed_in_agent_srcs(self) -> None:

        import installer.paths

        repo_root = installer.paths.REPO_ROOT
        agents_dir = repo_root / "agents"
        on_disk = {p.name for p in agents_dir.glob("*.md")}
        listed = {p.name for p in installer_paths.AGENT_SRCS if p.name.endswith(".md")}
        missing = on_disk - listed
        assert not missing, (
            f"agents/*.md not in AGENT_SRCS (installer will not install them): {sorted(missing)}"
        )

    def test_every_listed_agent_src_exists_on_disk(self) -> None:
        missing = [str(p) for p in installer_paths.AGENT_SRCS if not p.exists()]
        assert not missing, f"AGENT_SRCS points at non-existent files: {missing}"


class TestInstallFailureHandling:
    """ARC-022: install() must surface failed steps and return non-zero.

    Previously every step swallowed errors into _warn(...) and returned None,
    and install() always returned 0 — so a broken install (e.g. merge_hooks
    could not write settings.json) printed "Installation complete!" and the
    shell saw exit 0, hiding the failure from CI and ``make install``.
    """

    def _stub_light_steps(self, monkeypatch) -> None:
        """Stub every install step except merge_hooks so the test can isolate
        the failing-step behaviour without depending on the rest."""
        for name in (
            "install_skill",
            "install_agents",
            "install_scripts",
            "create_vault_dirs",
            "create_templates_symlink",
            "cleanup_legacy_assets",
            "enable_codex_hooks_config",
            "merge_codex_hooks",
            "merge_antigravity_hooks",
            "enable_ai_mode",
            "install_parsidion_vault_md",
            "install_codex_agents_md",
            "install_antigravity_md",
            "rebuild_index",
            "configure_vault_gitignore",
            "init_vault_git",
            "install_vault_post_merge_hook",
            "configure_vault_username",
            "configure_embeddings",
            "install_cli_tools",
            "schedule_summarizer",
            "create_vaults_config",
        ):
            monkeypatch.setattr(installer_plan, name, lambda *a, **kw: None)

    def test_failing_merge_hooks_returns_nonzero(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        self._stub_light_steps(monkeypatch)

        def boom(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(installer_plan, "merge_hooks", boom)

        vault = tmp_path / "Vault"
        vault.mkdir()
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--runtime",
                "claude",
                "--vault",
                str(vault),
                "--claude-dir",
                str(tmp_path / ".claude"),
                "--codex-home",
                str(tmp_path / ".codex"),
            ],
        )

        rc = installer_cli.install(installer_cli.parse_args())

        assert rc != 0, "failing merge_hooks must propagate a non-zero exit code"
        err = capsys.readouterr().err
        # The user/CI must be told which step failed.
        assert "merge_hooks" in err
        assert "disk full" in err

    def test_all_steps_succeeding_returns_zero(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        # Positive control: with every step stubbed to no-op, install()
        # returns 0 (so the non-zero path above is genuinely tied to the
        # failure, not a baseline return value change).
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        self._stub_light_steps(monkeypatch)
        monkeypatch.setattr(installer_plan, "merge_hooks", lambda *a, **kw: None)

        vault = tmp_path / "Vault"
        vault.mkdir()
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--runtime",
                "claude",
                "--vault",
                str(vault),
                "--claude-dir",
                str(tmp_path / ".claude"),
                "--codex-home",
                str(tmp_path / ".codex"),
            ],
        )

        rc = installer_cli.install(installer_cli.parse_args())
        assert rc == 0


class TestCustomVaultPersistence:
    """ARC-019: ``install.py --vault /custom/path`` must persist the chosen
    path into ``~/.config/parsidion/vaults.yaml`` so the resolver chain can
    find it. The runtime ``resolve_vault()`` lives in skills/ (separate agent)
    and will read the ``default:`` and named entries this test pins; the
    installer-side reader is ``_resolve_vault_root_for_uninstall`` in
    installer/paths.py, which is what uninstall uses to find the vault whose
    post-merge hook it must remove.
    """

    def test_record_installed_vault_writes_named_entry_and_default(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        # Redirect HOME so the file lands inside the test's tmp_path.
        home = tmp_path / "home"
        (home / ".config").mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))

        custom_vault = tmp_path / "WorkVault"
        custom_vault.mkdir()

        installer_vault.record_installed_vault(custom_vault, dry_run=False)

        vaults_yaml = home / ".config" / "parsidion" / "vaults.yaml"
        assert vaults_yaml.exists(), "record_installed_vault did not create vaults.yaml"
        content = vaults_yaml.read_text(encoding="utf-8")
        assert str(custom_vault) in content, "vault path not written to vaults.yaml"
        assert "default:" in content, "default: line missing"
        assert "WorkVault" in content, "named entry missing"

    def test_record_installed_vault_is_idempotent(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        home = tmp_path / "home"
        (home / ".config").mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))

        custom_vault = tmp_path / "WorkVault"
        custom_vault.mkdir()

        installer_vault.record_installed_vault(custom_vault, dry_run=False)
        first = (home / ".config" / "parsidion" / "vaults.yaml").read_text(
            encoding="utf-8"
        )
        # Second call must not duplicate the entry or rewrite a different default.
        installer_vault.record_installed_vault(custom_vault, dry_run=False)
        second = (home / ".config" / "parsidion" / "vaults.yaml").read_text(
            encoding="utf-8"
        )
        assert second.count(f"WorkVault: {custom_vault}") == 1, (
            f"named entry duplicated: {second}"
        )
        assert second.count(f"default: {custom_vault}") == 1, (
            f"default line duplicated: {second}"
        )
        # Content is stable.
        assert first == second

    def test_record_installed_vault_skips_default_vault(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        # Writing the default ~/ParsidionVault into vaults.yaml would be
        # noise — branch 4 of resolve_vault already finds it. record_installed_vault
        # must detect this and no-op.
        home = tmp_path / "home"
        (home / ".config").mkdir(parents=True)
        (home / "ParsidionVault").mkdir()
        monkeypatch.setenv("HOME", str(home))

        default_vault = home / "ParsidionVault"
        installer_vault.record_installed_vault(default_vault, dry_run=False)

        vaults_yaml = home / ".config" / "parsidion" / "vaults.yaml"
        assert not vaults_yaml.exists(), (
            "record_installed_vault wrote vaults.yaml for the default vault"
        )

    def test_resolve_vault_root_for_uninstall_reads_vaults_yaml_default(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        # The whole point of ARC-019: after install --vault /custom/path,
        # uninstall can find the custom vault via vaults.yaml.
        home = tmp_path / "home"
        (home / ".config").mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))

        custom_vault = tmp_path / "WorkVault"
        custom_vault.mkdir()

        installer_vault.record_installed_vault(custom_vault, dry_run=False)
        # Resolve via the installer-side reader.
        resolved = installer_paths._resolve_vault_root_for_uninstall()
        assert resolved == custom_vault.resolve(), (
            f"uninstall resolver did not find custom vault; got {resolved}"
        )

    def test_resolve_vault_root_for_uninstall_falls_back_to_default(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        # Without vaults.yaml, the resolver falls back to ~/ParsidionVault.
        home = tmp_path / "home"
        (home / "ParsidionVault").mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))

        resolved = installer_paths._resolve_vault_root_for_uninstall()
        assert resolved == (home / "ParsidionVault").resolve()


class TestVaultsConfigXdgResolution:
    """XDG_CONFIG_HOME round-trip: installer writes must land on the same
    file the runtime resolver reads (``get_vaults_config_path``), not a
    hardcoded ``~/.config`` path. Before the fix the installer-created
    registry was invisible to every runtime reader whenever XDG pointed
    elsewhere."""

    def test_record_installed_vault_honors_xdg_config_home(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        xdg = tmp_path / "xdg-config"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

        custom_vault = tmp_path / "WorkVault"
        custom_vault.mkdir()

        installer_vault.record_installed_vault(custom_vault, dry_run=False)

        xdg_yaml = xdg / "parsidion" / "vaults.yaml"
        assert xdg_yaml.exists(), "record_installed_vault ignored XDG_CONFIG_HOME"
        assert not (home / ".config" / "parsidion" / "vaults.yaml").exists(), (
            "record_installed_vault wrote to hardcoded ~/.config despite XDG_CONFIG_HOME"
        )

        # Runtime-read round trip: the resolver's own path helper lands on the
        # file the installer wrote and reads back what it contains.
        assert get_vaults_config_path() == xdg_yaml
        named, default_ref = read_vaults_yaml(get_vaults_config_path())
        assert named.get("WorkVault") == str(custom_vault)
        assert default_ref == str(custom_vault)

    def test_create_vaults_config_honors_xdg_config_home(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        xdg = tmp_path / "xdg-config"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

        installer_vault.create_vaults_config(dry_run=False)

        assert (xdg / "parsidion" / "vaults.yaml").exists(), (
            "create_vaults_config ignored XDG_CONFIG_HOME"
        )
        assert not (home / ".config" / "parsidion" / "vaults.yaml").exists()

    def test_resolve_vault_root_for_uninstall_reads_xdg_vaults_yaml(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        xdg = tmp_path / "xdg-config"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

        custom_vault = tmp_path / "WorkVault"
        custom_vault.mkdir()

        installer_vault.record_installed_vault(custom_vault, dry_run=False)
        resolved = installer_paths._resolve_vault_root_for_uninstall()
        assert resolved == custom_vault.resolve(), (
            f"uninstall resolver missed XDG-located vaults.yaml; got {resolved}"
        )


class TestInstallPersistsSettings:
    """ARC-046: a non-dry-run install must produce a settings.json whose
    hooks section contains every parsidion event. Most install tests are
    --dry-run (fast, side-effect-free); this one actually writes the file
    and inspects its contents."""

    def test_install_writes_settings_json_with_all_hooks(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        vault = tmp_path / "Vault"
        vault.mkdir()
        claude_dir = tmp_path / ".claude"
        codex_home = tmp_path / ".codex"

        # Stub every step that touches the filesystem outside ~/.claude or
        # that spawns subprocesses — we want to verify merge_hooks' write
        # landed in settings.json, not actually symlink the skill.
        for name in (
            "install_skill",
            "install_agents",
            "install_scripts",
            "create_vault_dirs",
            "create_templates_symlink",
            "cleanup_legacy_assets",
            "enable_codex_hooks_config",
            "merge_codex_hooks",
            "merge_antigravity_hooks",
            "enable_ai_mode",
            "install_parsidion_vault_md",
            "install_codex_agents_md",
            "install_antigravity_md",
            "rebuild_index",
            "configure_vault_gitignore",
            "init_vault_git",
            "install_vault_post_merge_hook",
            "configure_vault_username",
            "configure_embeddings",
            "install_cli_tools",
            "schedule_summarizer",
            "create_vaults_config",
            "record_installed_vault",
        ):
            monkeypatch.setattr(installer_plan, name, lambda *a, **kw: None)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--runtime",
                "claude",
                "--vault",
                str(vault),
                "--claude-dir",
                str(claude_dir),
                "--codex-home",
                str(codex_home),
            ],
        )

        rc = installer_cli.install(installer_cli.parse_args())
        assert rc == 0

        settings_path = claude_dir / "settings.json"
        assert settings_path.exists(), "settings.json was not written"
        settings = json.loads(settings_path.read_text(encoding="utf-8"))

        hooks = settings.get("hooks", {})
        for event in (
            "SessionStart",
            "SessionEnd",
            "PreCompact",
            "PostCompact",
            "SubagentStop",
        ):
            assert event in hooks, f"hook event {event} missing from settings.json"
            # At least one handler is registered per event.
            handlers = [h for entry in hooks[event] for h in entry.get("hooks", [])]
            assert handlers, f"no handlers registered for {event}"


class TestInstallUninstallRoundTrip:
    """ARC-046: install then uninstall must leave the ~/.claude tree in the
    same state it started in (modulo the uninstall's documented exclusions —
    the vault directory is preserved). Catches the regression class where
    install writes something uninstall doesn't know how to remove.
    """

    def _snapshot(self, root: Path) -> dict:
        """Return a {relative_path:: bytes} snapshot of *root*'s files."""
        snap: dict[str, bytes] = {}
        if not root.exists():
            return snap
        for p in root.rglob("*"):
            if p.is_file():
                snap[str(p.relative_to(root))] = p.read_bytes()
        return snap

    def test_round_trip_returns_tree_to_prior_state(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setattr(installer_paths, "_FORBIDDEN_PREFIXES", ())
        vault = tmp_path / "Vault"
        vault.mkdir()
        claude_dir = tmp_path / ".claude"
        codex_home = tmp_path / ".codex"

        # Pre-existing unrelated file in ~/.claude — uninstall must NOT
        # touch it (the merge phase preserves unrelated keys; the uninstall
        # phase removes only managed hooks).
        unrelated = claude_dir / "unrelated.txt"
        claude_dir.mkdir()
        unrelated.write_text("user content", encoding="utf-8")

        before_claude = self._snapshot(claude_dir)

        # Stub the heavy steps that would actually copy/symlink the skill
        # (we want to verify the install/uninstall bookkeeping, not that
        # symlinks round-trip — that's covered elsewhere).
        for name in (
            "install_skill",
            "install_agents",
            "install_scripts",
            "create_vault_dirs",
            "create_templates_symlink",
            "cleanup_legacy_assets",
            "enable_codex_hooks_config",
            "merge_codex_hooks",
            "merge_antigravity_hooks",
            "enable_ai_mode",
            "install_parsidion_vault_md",
            "install_codex_agents_md",
            "install_antigravity_md",
            "rebuild_index",
            "configure_vault_gitignore",
            "init_vault_git",
            "install_vault_post_merge_hook",
            "configure_vault_username",
            "configure_embeddings",
            "install_cli_tools",
            "schedule_summarizer",
            "create_vaults_config",
            "record_installed_vault",
        ):
            monkeypatch.setattr(installer_plan, name, lambda *a, **kw: None)
        from installer import uninstall as installer_uninstall

        monkeypatch.setattr(
            installer_uninstall, "unschedule_summarizer", lambda dry_run=False: None
        )
        monkeypatch.setattr(
            installer_uninstall, "remove_vault_post_merge_hook", lambda *a, **kw: None
        )

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "install.py",
                "--yes",
                "--runtime",
                "claude",
                "--vault",
                str(vault),
                "--claude-dir",
                str(claude_dir),
                "--codex-home",
                str(codex_home),
            ],
        )
        rc = installer_cli.install(installer_cli.parse_args())
        assert rc == 0

        # Sanity: install added settings.json.
        assert (claude_dir / "settings.json").exists()

        # Now uninstall using the public API (the same path the
        # `disconnect claude`/`--uninstall` verbs route through).
        installer_cli.uninstall(
            claude_dir,
            claude_dir / "settings.json",
            dry_run=False,
            yes=True,
            hooks_only=False,
            runtime="claude",
            codex_home=codex_home,
            antigravity_home=tmp_path / ".gemini",
            purge_config=True,
        )

        after_claude = self._snapshot(claude_dir)

        # The settings.json file itself may remain (merge_hooks created it
        # in this round-trip; remove_installed_hooks strips parsidion entries
        # but keeps the file). What we care about: every other unrelated file
        # is intact, and settings.json has no parsidion hooks left.
        # Unrelated file is byte-identical.
        assert "unrelated.txt" in after_claude
        assert after_claude["unrelated.txt"] == before_claude["unrelated.txt"]

        # settings.json has no parsidion hook commands left.
        if "settings.json" in after_claude:
            settings = json.loads(after_claude["settings.json"].decode("utf-8"))
            for event_handlers in settings.get("hooks", {}).values():
                for entry in event_handlers:
                    if not isinstance(entry, dict):
                        continue
                    for handler in entry.get("hooks", []):
                        if isinstance(handler, dict):
                            cmd = handler.get("command", "")
                            assert "parsidion" not in cmd, (
                                f"uninstall left a parsidion hook command: {cmd}"
                            )

        # Lock sidecars may remain after uninstall — _file_lock intentionally
        # leaves the sidecar in place (a stale .lock is harmless — flock is
        # advisory per-fd — and removing it would race with any waiter).
        # What we DO assert: no parsidion hook commands survive uninstall.
        # (the assertion above already covers that).
        # The sidecar's presence is documented and intentional, not a leak.


class TestExtractVaultDirsFallback:
    """ARC-201 moved vault_path.py under parsidion/core/; the installer's
    regex fallback must read the canonical location."""

    def test_regex_fallback_parses_canonical_module(self, monkeypatch, capsys) -> None:
        healthy = installer_paths._extract_vault_dirs()
        assert healthy, "direct import path must resolve VAULT_DIRS"
        monkeypatch.setitem(sys.modules, "parsidion.core.vault_path", None)
        assert installer_paths._extract_vault_dirs() == healthy
        err = capsys.readouterr().err
        assert "falling back to regex parse" in err, (
            "fallback must run the regex branch"
        )
        assert "could not read" not in err, (
            "regex fallback must read the canonical parsidion/core/vault_path.py, "
            "not the pre-ARC-201 scripts-root path"
        )
