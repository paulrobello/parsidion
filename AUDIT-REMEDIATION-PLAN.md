# Audit Remediation Plan — 2026-12-06 (commit f9e8987)

This is the execution playbook for every finding in `AUDIT.md`. Entries follow the phase order of
its `## Remediation Plan`, so `/fix-audit` agents can work top to bottom without re-analyzing.

Board cards carry the tag `audit-2026-12-06`. Look up each card id with
`kanban item search --project parsidion --query "[<ID>]" --substring`.

## Conventions for every entry

- Work in a git worktree, never on `main`. Bootstrap it first: `uv sync --all-extras` at the
  root, `cd visualizer && bun install`, `cd parsidion-mcp && uv sync`.
- Script paths below are relative to the repo root. `$S` means `skills/parsidion/scripts` — run `S=skills/parsidion/scripts` in your shell first. (Not `$S`: on case-insensitive macOS that collides with the repo's own `scripts/` directory.)
- Line numbers are from commit `f9e8987`. Re-read the file before every edit, because earlier
  phases shift them.
- On macOS, `~/.claude/skills/parsidion` is a symlink to the main checkout, not to your worktree.
  Never test a hook against the installed copy expecting to see worktree code.
- **Never run any writer entry point** (`update_index.py`, `vault_doctor.py`, `vault-merge`,
  `vault-supersede`, `vault-new`, `summarize_sessions.py`) without `--vault <tmp fixture>`.
  Until ARC-303 lands, a rejected `CLAUDE_VAULT` silently writes the production vault. This
  happened during the audit (commits `31cf458e5d`, `56325f936b` and `4aeceb65d0` in
  `~/ParsidionVault`).
- Phase gate: `make checkall`. Done gate: `make checkall-ci`.

---

## Phase 1 — Security (sequential)

### [SEC-301] Summarizer may emit persistent `type: rule` notes
- **Files**:
  - `$S/parsidion/summarizer/prompt.py:156`
  - `$S/parsidion/summarizer/notes.py:225-245` (`_validate_frontmatter`)
  - `$S/parsidion/core/rule_triggers.py:39-64` (`load_rule_notes`) and `_rule_from_path` in
    the same file
  - `skills/parsidion/templates/prompts/summarize-session.md:50` (context only, no edit needed)
  - Tests: `tests/test_summarizer_*.py`, `tests/test_rule_triggers*.py` (find them with
    `rg -l 'rule_triggers|_validate_frontmatter' tests`)
- **Steps**:
  1. Add a module-level constant in `summarizer/_state_const.py`:
     `_AI_WRITABLE_NOTE_TYPES: frozenset[str] = _VALID_NOTE_TYPES - {"rule"}`.
  2. In `prompt.py:156`, change to `valid_types = ", ".join(sorted(_AI_WRITABLE_NOTE_TYPES))`
     and update the import on line 38.
  3. In `notes.py`, `_validate_frontmatter`, right after the `_VALID_NOTE_TYPES` check, add:
     ```python
     if note_type == "rule":
         return "AI-generated notes may not use type 'rule' (rules are human-authored)"
     if "triggers" in fm:
         return "AI-generated notes may not set 'triggers' (rule-only field)"
     ```
     Confirm `_validate_frontmatter` runs only on AI output. Run `get_symbol_context` on
     `_validate_frontmatter` with `repository_id=parsidion` and check every caller. If a
     human-path caller exists, add an `ai_generated: bool = True` keyword and pass `False` there.
  4. In `rule_triggers.py`, `_rule_from_path`, return `None` (skip the note) when its frontmatter
     has a non-empty `session_id` and `provenance != "explicit"`. Human-authored rules from
     `vault-new --type rule` have no `session_id`. Reviewed AI rules opt back in by setting
     `provenance: explicit`.
  5. Do **not** edit the 26 existing AI-written `Rules/*.md` notes. Add a `CHANGELOG.md`
     `[Unreleased]` "Security" entry telling users that AI-written rules are now inert until they
     are reviewed, and how to re-enable one (`provenance: explicit`). The user decides which ones
     to keep. List them with: `grep -l '^session_id:' ~/ParsidionVault/Rules/*.md`.
- **Method**:
  - This uses defense in depth. The writer refuses to create rules, and the reader refuses to
    inject unreviewed AI rules, which also covers rules that already exist.
  - Pitfalls:
    - `note_index` rows may not carry `session_id`, so `_rule_from_path` must read frontmatter
      from disk. It already reads the file; check before adding a second read.
    - The `always` sentinel stays valid for human rules.
- **Verify**:
  - `uv run pytest tests -q -k "rule or validate_frontmatter or summarizer"`
  - A new test: `_validate_frontmatter` returns an error string for a note with `type: rule`.
  - A new test: `load_rule_notes` on a tmp vault with one rule that has `session_id` and one
    without returns only the second.
  - A new test: the rendered summarizer prompt does not contain `rule`. Render
    `build_summarizer_prompt` or the equivalent, then assert `"rule" not in` the type list.

---

## Phase 2 — Architecture (sequential, blocking)

### [ARC-302] Full rebuild uses a stale note_index writer that skips `note_variants`
- **Files**:
  - `$S/update_index.py:111` (the import), with call sites at `:280`, `:393` and `:489`
  - `$S/parsidion/cli/index/db.py` (delete)
  - `$S/parsidion/core/note_index.py:460-559` and `:915-940` (`_full_rebuild_fallback`)
  - `tests/test_incremental_note_index.py:224-237` (`_snapshot`), `:290`, `:447`, `:547`, `:567`
  - `tests/test_stdlib_only.py:171`
- **Steps**:
  1. `update_index.py:111`: replace the import with
     `from parsidion.core.note_index import _write_note_index_to_db  # re-export`. Keep the name
     bound on `update_index`, because tests monkeypatch `update_index._write_note_index_to_db`.
  2. Find every importer with
     `rg -n 'cli\.index\.db|cli/index/db' $S tests parsidion-mcp`. Repoint each one to
     `parsidion.core.note_index`.
  3. Delete `$S/parsidion/cli/index/db.py`. Remove `"parsidion.cli.index.db"` from
     `_ENFORCEMENT_SCOPE` in `tests/test_stdlib_only.py`. If `cli/index/__init__.py` re-exports
     from `db`, repoint that as well.
  4. Error contract. In `core/note_index.py`, wrap the body of `_write_note_index_to_db` from
     the connection open through commit in `try: ... except sqlite3.Error as exc:`. Log through
     the module's existing debug/stderr pattern, roll back, and `return False`. This matches the
     docstring and makes the `if not written` branch at `:931-938` live again. Keep `True` on
     success.
  5. Change `_snapshot` in `tests/test_incremental_note_index.py` so it also returns
     `sorted(conn.execute("SELECT path, stem FROM note_variants").fetchall())` (wrap it in
     try/except for a missing table, returning `[]`).
  6. Add a regression test:
     1. Build a fixture vault containing `Patterns/foo.md` and `Research/foo.md` (a duplicate
        stem).
     2. Run an incremental build.
     3. Delete the non-winning file.
     4. Run `main(["--full", "--vault", str(tmp)])`.
     5. Assert that `note_variants` has no row for the deleted path.
     6. Run incremental again and assert both snapshots are equal.
- **Method**:
  - The two copies are 0.996 similar, so a copy that has drifted is the only plausible cause.
    The core copy is authoritative because the ENH-067 incremental path depends on its variant
    rows.
  - Before deleting, run `get_impact` on `_write_note_index_to_db` (repo `parsidion`) to list
    every dependent.
  - Pitfall: `cli/index/build.py` uses a lazy `import update_index as _ui` (see ARC-304). Do not
    touch that in this entry.
- **Verify**:
  - `uv run pytest tests/test_incremental_note_index.py tests/test_stdlib_only.py -q`
  - `rg -n 'cli.index.db' $S tests` returns nothing
  - `make checkall`

### [ARC-303] Writer CLIs silently fall back to the default vault on a rejected override
- **Files**:
  - `$S/parsidion/core/vault_path.py:674-720` (the warning ContextVar and drain) and
    `:785-935` (`resolve_vault`)
  - Writers:
    - `$S/update_index.py:312`
    - `$S/parsidion/doctor/cli.py:356`
    - `$S/parsidion/vault_merge.py:777`
    - `$S/parsidion/vault_new.py:190`
    - `$S/parsidion/vault_supersede.py:176`
    - `$S/summarize_sessions.py:1236`
    - `$S/parsidion/vault_conflicts.py` (its `--execute` path; find the `resolve_vault(`
      call)
- **Steps**:
  1. In `vault_path.py`, add:
     ```python
     def resolve_vault_for_write(explicit: str | None = None, cwd: str | None = None) -> Path:
         """resolve_vault() for entry points that write: a rejected CLAUDE_VAULT or
         .claude/vault override raises instead of silently selecting the default vault."""
         drain_resolution_warnings()
         vault = resolve_vault(explicit=explicit, cwd=cwd)
         warnings = drain_resolution_warnings()
         if warnings:
             raise VaultConfigError("; ".join(warnings))
         return vault
     ```
     Export it in `__all__` and from `parsidion.core` if `resolve_vault` is exported there.
  2. Replace `resolve_vault(explicit=args.vault, cwd=os.getcwd())` with
     `resolve_vault_for_write(...)` at each writer site listed above. Each `main` should catch
     `VaultConfigError`, print `error: <msg>` to stderr, and return exit code 2. Several mains
     already handle `VaultConfigError` for `--vault`; reuse that handler.
  3. `summarize_sessions.py:938` (the `--all-vaults` candidate list) uses argument-less
     `resolve_vault()` as one candidate. Leave it alone, because `--all-vaults` enumerates
     registered vaults by design.
  4. Do **not** change the hooks. They keep the fail-open fallback (SEC-P001).
  5. Tests: write a test for each writer that sets `CLAUDE_VAULT=<unregistered tmp>` and
     monkeypatches the default vault to a second tmp dir. Assert a non-zero exit and that the
     second tmp dir is unchanged (check that no `CLAUDE.md` exists and no `.git` commit
     happened).
- **Method**:
  - The ContextVar-based warning list already exists, and the hooks drain it. Writers simply
    never consulted it.
  - Pitfall: drain once before resolving, so that stale warnings from earlier in the same
    process cannot cause a false failure.
- **Verify**:
  - `uv run pytest tests -q -k "vault_for_write or resolution_warning"`
  - Manual check, with a fixture as the default vault:
    `CLAUDE_VAULT=/tmp/nope uv run $S/update_index.py; echo $?` prints `2` and an error.
    Set `PARSIDION_TEST_DEFAULT_VAULT` the way the test fixtures do, never the real vault.

---

## Phase 3a — Security (parallel)

### [SEC-302] Visualizer note GET and history return any vault file
- **Files**: `visualizer/app/api/note/route.ts:50-61`,
  `visualizer/app/api/note/history/route.ts:37-47`, plus `rejectNonNotePath` wherever it is
  defined (`rg -n 'export function rejectNonNotePath' visualizer`).
- **Steps**:
  1. In the GET handler of `note/route.ts`, path mode, call `rejectNonNotePath(relPath)` right
     after `guardPath` and return its response if it rejects. Mirror the POST handler's usage.
  2. Do the same in `note/history/route.ts`.
  3. Add route tests asserting that `GET /api/note?path=config.local.yaml` and
     `?path=.git/config` return 400 or 403, and that `?path=Patterns/x.md` still returns 200.
- **Method**: this mirrors SEC-008 on the MCP side.
  - Pitfall: `rejectNonNotePath` must allow `Daily/YYYY-MM/DD-user.md` and other subfolder
    notes. Read its body first.
- **Verify**: `cd visualizer && bun test app/api/note && bunx tsc --noEmit && bun run lint`

### [SEC-303] The `claude -p` backend always disables tools
- **Files**: `$S/parsidion/core/ai_backend.py:499-521` (claude command builder). The grok
  reference is `:942`.
- **Steps**:
  1. Append `"--tools", ""` to the claude `cmd` list unconditionally, before the prompt and
     model args. Confirm the flag first with `claude --help | grep -A2 -- '--tools'`. If the
     installed CLI lacks it, use `"--allowedTools", ""` and record which flag you used in a
     comment that states the constraint.
  2. Update the tests that assert the exact claude argv (`rg -n "'-p'|\"-p\"" tests/test_ai_backend*.py`).
- **Method**:
  - The prompt AI never needs tools, and untrusted transcript text is its input. Today, when
    `_minimal_claude_config_dir()` returns `None`, the run inherits `~/.claude` permissions.
  - Pitfall: do not also drop `--strict-mcp-config` handling if it exists.
- **Verify**: `uv run pytest tests -q -k ai_backend`

### [SEC-304] Enforce the mutation body cap without Content-Length
- **Files**: `visualizer/lib/apiAuth.ts:251-253`
- **Steps**:
  1. In the mutation branch, return 411 Length Required when `content-length` is absent on a
     body-carrying method (POST, PUT, PATCH, DELETE with a body). Keep the existing 413 for
     oversize bodies.
  2. Add `apiAuth.test.ts` cases: a missing Content-Length returns 411, and an oversize body
     returns 413.
- **Method**:
  - Rejecting is simpler than streaming a capped read, and browser `fetch` with a JSON body
    always sets Content-Length.
  - Pitfall: confirm the visualizer's own client never sends a chunked body. Check
    `rg -n 'duplex|ReadableStream' visualizer/lib visualizer/components`.
- **Verify**: `cd visualizer && bun test lib/apiAuth && bun run build`

### [SEC-305] Override vulnerable transitive JS dependencies
- **Files**: `visualizer/package.json` (`overrides`), `visualizer/bun.lock`
- **Steps**:
  1. Add these overrides beside the existing ones: `cross-spawn: ">=7.1.1"`,
     `browserslist: ">=4.28.7"`, `zod: ">=4.6.6"`, `markdown-it: ">=14.3.3"`, `ws: ">=8.23.0"`,
     `source-map-js: ">=1.2.2"`, `baseline-browser-mapping: ">=2.11.0"`,
     `minimatch: ">=11.0.8"`, `@humanfs/node: ">=0.16.8"`.
  2. Run `cd visualizer && bun install && bun audit`.
  3. **Keep `typescript` at `^6`** (watch card `01a045ff`). If `ncu` or the install bumps it,
     revert it.
- **Method**:
  - All of these packages are dev or build-time transitives, so overrides are the least
    invasive fix.
  - Pitfall: `zod` 4.x minor bumps can change error shapes. Grep for direct zod use before
    accepting.
- **Verify**:
  - `cd visualizer && bun audit` shows no critical or high findings
  - `make visualizer-check`
  - `make docs-api` (typedoc uses markdown-it)

---

## Phase 3b — Architecture (parallel)

### [ARC-301] MCP `vault_health` and visualizer search/health invoke moved scripts
- **Files**:
  - `parsidion-mcp/src/parsidion_mcp/tools/ops.py:23` (`SCRIPTS_DIR`), `:155` (`vault_health`),
    `:97` (`vault_doctor`)
  - `parsidion-mcp/tests/test_ops.py:84-191`
  - `visualizer/lib/scriptResolver.ts:19-36`
  - `visualizer/lib/searchServer.ts:48-80`
  - `visualizer/lib/vaultStatsServer.ts:250-300`
  - `visualizer/lib/runScript.ts:89-105` (no `env` option today)
  - The reference pattern is `$S/session_start_hook.py:262-275`, which sets `PYTHONPATH`
    to the scripts root.
- **Steps**:
  1. MCP `vault_health`. Replace the subprocess with an in-process call:
     ```python
     from parsidion.core import vault_health as _vh
     report = _vh.compute_health_report(resolved_vault, skip_metadata=fast)
     ```
     Serialize it exactly as `parsidion/cli/stats/health.py:34-...` does for `--json`. Read that
     file and reuse its serializer function, or import it if it is a function. Keep the
     `OpsToolError` contract by wrapping exceptions.
  2. MCP `vault_doctor` (`SCRIPTS_DIR / "vault_doctor.py"`). That file does still exist at the
     scripts root, so verify it runs with `ls $S/vault_doctor.py` and leave it alone.
     Fix the `SCRIPTS_DIR` comment (lines 11-22) so it no longer lists `vault_stats.py`.
  3. Visualizer `runScript.ts`. Add an optional `env?: NodeJS.ProcessEnv` to `RunScriptOptions`
     and pass `env: opts.env ?? process.env` to `spawn`.
  4. Visualizer `scriptResolver.ts`. Make `findParsidionScript(name)` also probe
     `<root>/parsidion/<name>` for each candidate root (override, installed, source), after the
     flat path. Add
     `export function parsidionScriptsRoot(scriptPath: string): string`, which returns the
     directory that contains the `parsidion/` package: the parent of the script's directory when
     the script is under `parsidion/`, otherwise the script's directory.
  5. `searchServer.ts` and `vaultStatsServer.ts`. Pass
     `env: { ...process.env, PYTHONPATH: parsidionScriptsRoot(script) }` to `runScript`.
     `summarize_sessions.py` stays at the scripts root and is unaffected, but apply the same env
     for consistency.
  6. Contract tests:
     - **Python**: in `parsidion-mcp/tests/test_ops.py`, add an un-mocked test that calls
       `vault_health(vault=<tmp fixture>, fast=True)` and asserts the JSON parses and has an
       `overall` key.
     - **TS**: in `scriptResolver.test.ts`, assert that `findParsidionScript('vault_search.py')`
       and `findParsidionScript('vault_stats.py')` resolve against the real repo tree when
       `cwd = visualizer/`.
     - **Smoke**: add a test that runs
       `uv run --no-project <resolved vault_stats.py> --help` with `PYTHONPATH` set and expects
       exit 0. Gate it on `uv` being available.
- **Method**:
  - Moving the MCP call in-process removes the path dependency entirely; the server already
    imports `parsidion.core`.
  - The visualizer must keep the subprocess, because it is TypeScript.
  - Pitfalls:
    - `uv run --no-project script.py` honors the PEP 723 header, so fastembed is still
      installed for `vault_search.py`.
    - `-m` would lose that header, so do not switch to `-m`.
  - Use `get_symbol_context` on `findParsidionScript` (repo `parsidion`) to enumerate every
    caller.
- **Verify**:
  - `make checkall-mcp`
  - `cd visualizer && bun test lib/scriptResolver lib/searchServer lib/vaultStatsServer`
  - With `make visualizer` running:
    - `curl -s 'http://127.0.0.1:3999/api/health?fast=1'` returns JSON with a 200 status
    - `curl -s 'http://127.0.0.1:3999/api/search?q=hook'` returns 200

### [ARC-304] Remove test-patch-shaped layering
- **Files**: `$S/parsidion/cli/index/build.py:93-120`,
  `$S/parsidion/doctor/_state.py:146-200`, the 24 `_active_vault()` / `_rel()` call sites
  in `doctor/` (`rg -n '_active_vault\(|_rel\(' $S/parsidion/doctor`), and the tests that
  patch `update_index.parse_frontmatter` or `vault_doctor._vault_path`.
- **Steps**:
  1. Give `build_index` a parameter, `parse: Callable[..., ...] = parse_note_record`, imported
     from `parsidion.core.note_index`. Delete the lazy `import update_index as _ui`.
     `update_index` passes its own `_parse_note_record` if tests still need to patch it there.
  2. Retarget tests that patch `update_index.parse_frontmatter`. Patch
     `parsidion.core.frontmatter.parse_frontmatter`, or pass `parse=`.
  3. Doctor. Introduce `@dataclass(frozen=True) class DoctorContext: vault: Path` in
     `doctor/_state.py`. Build it once in `doctor/cli.py:main` and pass it explicitly through the
     run functions. Delete the `sys.modules["vault_doctor"]` lookups. Keep `_state._vault_path`
     only as a temporary module global that `main` sets, if the change would otherwise be too
     large; record that decision in the commit body.
  4. Retarget tests that patch `vault_doctor._vault_path` to construct a `DoctorContext`.
- **Method**:
  - Behavior must not depend on which modules happen to be imported.
  - Do this in two commits (index, then doctor) and run `make checkall` between them.
  - Run `get_impact` on `_active_vault` before step 3.
- **Verify**:
  - `uv run pytest tests -q -k "doctor or build_index or update_index"`
  - `rg -n 'sys.modules\["vault_doctor"\]|import update_index' $S/parsidion` returns nothing
  - `make checkall`

### [ARC-305] Split `installer/hooks.py` (after QA-301) <!-- doc-path: audit-snapshot -->
- **Files**: `installer/hooks.py` (1,086 lines) and its importers
  (`rg -n 'from installer.hooks|installer\.hooks' installer tests install.py`)
- **Steps**:
  1. Run `audit_repository` with `sections=["decomposition"]` and
     `file_path="installer/hooks.py"` (repo `parsidion`) to confirm the clusters at the current
     HEAD.
  2. Create the package `installer/hooks/` with these modules:
     - `io.py`: `_atomic_write_json`, `_atomic_write_text`, `_file_lock`
     - `identity.py`: command identity and normalization (`:146-260`) plus `remove_legacy_hooks`
     - `runtime.py`: `_merge_runtime_hooks` through `remove_codex_hooks`, plus `merge_hooks`
     - `antigravity.py`: `:580-700`
     - `codex_config.py`: `:715-860`
  3. `installer/hooks/__init__.py` re-exports every name the old module exposed, including the <!-- doc-path: example -->
     private names tests import. Generate the list with
     `python -c "import installer.hooks as h; print(sorted(vars(h)))"` before the split.
  4. Merge `_find_hook_entry` and `_find_hook_handler` into one finder that returns
     `(entry, handler)`.
  5. Use `git mv installer/hooks.py installer/hooks/runtime.py` first, so history follows the
     largest chunk.
- **Method**:
  - Behavior-preserving. The re-export layer keeps monkeypatch targets working, but a test that
    patches `installer.hooks.X` while code calls `runtime.X` will silently stop patching. Grep
    for `monkeypatch.setattr(.*installer.hooks` and retarget those to the defining submodule.
- **Verify**:
  - `uv run pytest tests -q -k "install or hook or merge"`
  - `uv run install.py --dry-run --claude-dir <tmp>` prints the same plan as before the split
    (diff the outputs)

### [ARC-306] Delete the retired ImportError shims and the dead branch 4
- **Files**: the 15 shims under `$S/parsidion/`: `vault_common.py`, `vault_config.py`,
  `vault_path.py`, `vault_fs.py`, `vault_index.py`, `vault_hooks.py`, `vault_adaptive.py`,
  `vault_constants.py`, `vault_health.py`, `vault_links.py`, `vault_metrics.py`,
  `ai_backend.py`, `parsight_backend.py`, `subproc_util.py`, `transcript_reader.py`. Also
  `$S/parsidion/core/vault_path.py:925-935` and the CI or test stub assertion
  (`rg -n 'ImportError.*parsidion.core|retired' tests .github`).
- **Steps**:
  1. Confirm each file is a stub: `wc -l` is about 10, and its body raises `ImportError`. Delete
     only confirmed stubs.
  2. Delete the `sys.modules.get("vault_common")` branch-4 block and its `VAULT_ROOT` mutation
     warning in `vault_path.py`.
  3. Delete or update the tests that assert the stubs raise.
  4. Add a CHANGELOG `[Unreleased]` "Removed" entry naming the modules.
- **Method**:
  - Pitfall: the wheel lists these modules. Confirm `pyproject.toml` package discovery is
    glob-based rather than an explicit list.
  - Run `make wheel-install` afterwards.
- **Verify**:
  - `make checkall-ci`
  - `uv run python -c "import parsidion.core.vault_path"` works

### [ARC-307] Remove the pycache-only leftover directories
- **Files**: `$S/{core,session_start,doctor,cli,summarizer}/` (untracked) and the
  `Makefile` `clean` target
- **Steps**:
  1. `find $S -maxdepth 1 -type d \( -name core -o -name session_start -o -name doctor -o -name cli -o -name summarizer \) -exec sh -c 'test -z "$(find "$1" -type f ! -path "*/__pycache__/*")"' _ {} \; -print`
     lists only the directories that hold nothing outside `__pycache__`. Remove exactly those.
  2. In the Makefile `clean` target, add
     `find skills/parsidion/scripts -mindepth 1 -maxdepth 1 -type d -empty -delete`, placed after
     the `__pycache__` removal.
- **Verify**: `make clean && ls $S` shows none of these directories, and `make test` passes.

### [ARC-308] One vault-path helper per concern
- **Files**: `visualizer/lib/vaultResolver.ts:91` (`getVaultsConfigPath`),
  `installer/vault.py:733` (`_default_vault_path`); the canonical versions are in
  `$S/parsidion/core/vault_path.py:69,163`.
- **Steps**:
  1. Installer: replace `_default_vault_path` with
     `from parsidion.core.vault_path import default_vault_root`. Both modules are stdlib-only.
     Make sure the installer already puts the scripts root on `sys.path`; check how
     `installer/*` imports `parsidion.core`.
  2. Visualizer: extend `vault_resolve.py` output to include the `vaults.yaml` path, or accept
     the duplication with a parity-fixture vector. Prefer adding a `config_path` field to the
     resolver JSON and reading it in `vaultResolver.ts`.
- **Verify**: `uv run pytest tests/test_vault_resolver_parity.py -q` and
  `cd visualizer && bun test lib/vaultResolver`

### [ARC-309] One `_swallow_debug`
- **Files**: `$S/parsidion/core/parsight_backend.py:93`,
  `$S/pre_tool_use_hook.py:175`, `$S/user_prompt_submit_hook.py:261`, and the target
  `$S/parsidion/core/vault_hooks.py`
- **Steps**:
  1. Add
     `def swallow_debug(prefix: str, stage: str, exc: BaseException, *, enabled: bool) -> None`
     to `vault_hooks.py`. It writes `f"[{prefix}] {stage}: {exc!r}"` to stderr when `enabled`.
  2. Replace the three local copies with thin calls that keep their call signatures, or update
     the call sites directly.
- **Verify**: `uv run pytest tests -q -k "pre_tool_use or prompt_submit or parsight_backend"` and
  `uv run pytest tests/test_stdlib_only.py -q`

---

## Phase 3c — Code Quality (parallel)

### [QA-301] Claude hook timeouts must be in seconds, with a migration
- **Files**:
  - `installer/paths.py:66-84` (`_HOOK_OPTIONS`)
  - `installer/hooks.py:931-990` (the Claude merge path; the default `"timeout": 10000` is at
    `:979`)
  - `$S/parsidion/agent_adapter.py:138-139,504`
  - Tests: `tests/test_agent_adapter.py:266-273,643`, `tests/test_install.py:511`,
    `tests/test_merge_hooks_safety.py:308-362`, `tests/test_installer_hooks.py:27`
  - **Do not change** `$S/parsidion/core/vault_constants.py:31-37` (`HOOK_TIMEOUTS_MS`).
    It holds measurement budgets in milliseconds, which `vault_health` and `vault-stats --hooks`
    compare against `duration_ms`. Only update its comment so it says the installer registers
    seconds.
- **Steps**:
  1. `paths.py`: change the values to `"SessionStart": {"timeout": 60}`,
     `"UserPromptSubmit": {"timeout": 15}` and `"PreToolUse": {"timeout": 10}`. Update the
     comments to say "seconds".
  2. `hooks.py:979`: change the default to `"timeout": 10`.
  3. `agent_adapter.py:504`: change to `timeout_unit="s"`, and change the docstring at
     `:139` to "'s' for every runtime (Claude Code reads seconds)".
  4. Migration: in the Claude merge loop (`hooks.py` around `:938-975`), widen the existing
     update logic so that any managed handler (identified by `_find_hook_handler`) whose
     `timeout` is an int ≥ 1000 counts as needing an update. Set its timeout to the desired
     value, or to `max(1, old // 1000)` for events not in `_HOOK_OPTIONS`. That covers
     `PreCompact`, `PostCompact`, `SubagentStop` and `SessionEnd`, which hold `10000` today.
     Touch only parsidion-managed handlers, never user hooks.
  5. Update the tests to the second values. Add tests for:
     - `merge_hooks` on a settings.json holding `{"timeout": 60000}` for SessionStart and
       `10000` for PreCompact rewrites them to `60` and `10`
     - no managed Claude handler timeout exceeds 600 after any install
  6. Re-check health scoring. `vault_health` and `cli/stats/operations.py` read
     `HOOK_TIMEOUTS_MS` (milliseconds) and are unaffected. Confirm with
     `uv run pytest tests/test_stats_operations.py tests/test_session_start_hook.py -q`.
- **Method**:
  - The Claude Code hooks reference, fetched 2026-12-06, says the timeout is "Seconds before
    canceling". Codex and antigravity already use seconds.
  - Pitfalls:
    - `SessionEnd` is `async: true`. Claude Code does not enforce `timeout` on async command
      hooks, but SessionEnd's shared budget is raised to match the largest per-hook timeout, up
      to 60 s. A value of `10` is correct.
    - Card `01a07e9f` (2026-09-07) attributed roughly 61 s SessionStart kills to the 60 s
      registration. After this fix the host timeout really is 60 s, so watch
      `vault-stats --hooks` for new kills and keep the `session_start_hook` AI-budget clamp
      (`:316`) below 60 s.
- **Verify**:
  - `uv run pytest tests -q -k "hook or install or adapter"`
  - On a tmp copy: `uv run install.py --dry-run --claude-dir <tmp copy of ~/.claude>` reports
    "Update hook … timeout=60", and after a real `--claude-dir <tmp>` install,
    `jq '[.hooks[][]?.hooks[]?.timeout]' <tmp>/settings.json` shows no value ≥ 1000
  - After the merge, `make install`, then
    `jq '[.hooks[][]?.hooks[]? | select(.command|test("parsidion")) | .timeout]' ~/.claude/settings.json`
    shows only values ≤ 60

### [QA-302] Thread `vault=` through config reads (after ARC-303)
- **Files**:
  - `$S/parsidion/core/vault_fs.py:443,463,480` (`write_hook_event`), `:937`
    (`git_commit_vault`), `:1060` (`get_vault_username`) and `today_daily_path`
  - `$S/pre_compact_hook.py:406-434`
  - `$S/subagent_stop_hook.py:73,109,161,180,217`
  - `$S/parsidion/core/otlp_metrics.py:87-103`
  - `$S/parsidion/core/vault_links.py:423`
- **Steps**:
  1. In `vault_fs.py`, pass `vault=vault` to each `get_config` call inside functions that hold a
     resolved `vault`. In `write_hook_event`, resolve `vault` before the first `get_config`.
  2. Change the signature to `get_vault_username(vault: Path | None = None)`, call
     `get_config("vault", "username", "", vault=vault)`, and pass `vault` from
     `today_daily_path` and every other caller. Enumerate callers with `get_symbol_context` on
     `get_vault_username`.
  3. `pre_compact_hook.py`: pass `vault=vault_path` at `:417` and `:434`.
  4. `subagent_stop_hook.py`: move `resolve_vault(cwd=cwd)` (currently around `:161`) above the
     `enabled` read at `:109`, then pass `vault=` at every `get_config`.
  5. `otlp_metrics.py` and `vault_links.py`: thread the caller's vault into these functions.
     Add an optional `vault` parameter where none exists.
  6. Add an AST gate, `tests/test_config_vault_threading.py`. For every function under `$S` <!-- doc-path: example -->
     (excluding tests) whose parameters or locals include `vault` or `vault_path`, assert that
     every `get_config(...)` call has a `vault=` keyword. Use `ast.Call`, not grep: multi-line
     calls defeat grep. Allowlist the intentional default-vault readers by qualified name.
- **Method**:
  - ARC-101's contract (the `get_config` docstring) already requires this. Some callers simply
    never adopted it.
  - Pitfall: `get_config` caches per vault, so passing `vault` cannot slow hooks down.
- **Verify**:
  - `uv run pytest tests/test_config_vault_threading.py tests -q -k "vault_fs or subagent or pre_compact"`
  - A new test: two tmp vaults, A with `git.auto_commit: false` and B as the default with
    `true`. `git_commit_vault(vault=A)` returns `False` and makes no commit.

### [QA-303] Reduce critical-complexity hot-path functions (includes ARC-310)
- **Files**: `$S/parsidion/vault_merge.py:198` (`_merge_notes`, 48),
  `$S/update_index.py:301` (`main`, 37), `$S/parsidion/core/vault_metrics.py:359`
  (35), `$S/parsidion/core/note_index.py:952` (33),
  `$S/parsidion/doctor/frontmatter.py:567` (31), `$S/session_start_hook.py:737` (27),
  `$S/build_graph.py:843` (25)
- **Steps** (one commit per function, behavior-preserving):
  1. `_merge_notes`: extract `_union_list(a, b, *, casefold: bool = False) -> list[str]`, which
     coerces a str to `[str]` and does an order-preserving dedupe. Use it for the `sources`
     block (`:285-298`) and the `triggers` block (`:301-316`). Extract
     `_merge_scalar_fm(fm_a, fm_b) -> dict`.
  2. `update_index.main`: extract `_resolve_mode(args)`, `_persist_index(...)` and
     `_render_docs(...)`. Do this after ARC-302 and QA-309.
  3. `session_start_hook.main`: move stage blocks into existing `session_start/` modules as
     functions that take an explicit context.
  4. Leave the remaining functions unless a test exercises the branch you touch.
- **Method**: re-measure with `audit_repository` (`sections=["cyclomatic_complexity"]`,
  `target=<fn>`, repo `parsidion`) after each change.
- **Verify**: `make checkall`, and each target's cyclomatic complexity at or below 20 per
  `audit_repository`

### [QA-304] Split `core/note_index.py` (after ARC-302)
- **Files**: `$S/parsidion/core/note_index.py` (1,845 lines)
- **Steps**:
  1. Run `audit_repository` (`sections=["decomposition"]`,
     `file_path="skills/parsidion/scripts/parsidion/core/note_index.py"`).
  2. Create the package `core/note_index/`:
     - `rows.py` (`:186-562`)
     - `schema.py` (`ensure_*_schema` and the writer)
     - `state.py` (`:676-889`)
     - `incremental.py` (`:915-1180`)
     - `query.py` (`:1183-1505`)
     - `snapshot.py` (`:1566-1845`)
  3. `__init__.py` re-exports every public and private name previously imported from the
     module. Generate the list from `rg -n 'from parsidion.core.note_index import' -A6` across
     the repo plus the tests' monkeypatch targets.
  4. Add each new module to `_ENFORCEMENT_SCOPE` in `tests/test_stdlib_only.py`.
- **Method**: same monkeypatch pitfall as ARC-305. Retarget
  `monkeypatch.setattr("parsidion.core.note_index.X")` to the defining submodule.
- **Verify**: `make checkall-ci`, plus the R12 spot check:
  `uv run $S/update_index.py --vault <fixture>` timing is unchanged (±10%)

### [QA-305] Consolidate the remaining TUI and CLI copies (recurrence of ARC-202)
- **Files**: `$S/parsidion/vault_conflicts.py:406,443`,
  `$S/parsidion/vault_review.py:522,561`, `$S/parsidion/vault_tui.py:255`,
  `$S/parsidion/cli/stats/cli.py:112`, `$S/parsidion/doctor/cli.py:100`,
  `$S/summarize_sessions.py:344`, `$S/parsidion/cli/search/metadata.py:40`
- **Steps**:
  1. In `vault_tui.py`, add
     `run_list_tui(stdscr, items, *, render_row, on_key, title) -> Any`, which owns the curses
     loop, scrolling, resize and quit handling. Port `vault_conflicts._run_tui` and
     `vault_review._run_tui` to it, keeping their key bindings in their own `on_key`.
  2. Add `add_vault_arg(parser)` to a shared CLI helper module (for example
     `parsidion/cli/_args.py`). Use it in the three `_build_parser` functions. Keep each flag's
     help text.
  3. Make `cli/search/metadata.query` delegate to `core.note_index.query_note_index`, mapping
     its arguments.
- **Method**: card `01a1d89e` (ARC-202) wanted a shared TUI scaffold, but three `_run_tui`
  copies remain. Curses is hard to unit-test, so put the logic in pure functions (`on_key`
  state transitions) and test those.
- **Verify**: `uv run pytest tests -q -k "tui or review or conflicts or search"`, and a manual
  smoke run of `vault-review --list` and `vault-conflicts --scan-only --no-ai --vault <fixture>`

### [QA-306] Test destructive CLI branches; measure hook subprocess coverage (after QA-305)
- **Files**: new tests under `tests/`, and the coverage configuration in `pyproject.toml`
- **Steps**:
  1. `vault_supersede`: write tests for `--execute`, `--revert`, a missing replacement, and an
     already-superseded note.
  2. `summarizer/dedup.py:325-356` (merge path): test with a stub AI backend.
  3. `doctor/daily.py:116-162` (collision branches): test `run_migrate_daily_notes` when the
     target file already exists.
  4. Add `[tool.coverage.run] parallel = true`, `concurrency = ["thread", "multiprocessing"]`,
     and a `sitecustomize`/`COVERAGE_PROCESS_START` hook in `tests/conftest.py` for the
     subprocess hook tests.
- **Verify**: `uv run pytest tests --cov -q`. `vault_supersede`, `summarizer/dedup` and
  `doctor/daily` should each be ≥ 70%, and `subagent_stop_hook.py` should be > 0%.

### [QA-307] Honest react-hooks dependencies
- **Files**: `visualizer/components/VaultStats.tsx:161,171,183` (highest risk),
  `visualizer/app/page.tsx:44,146,199`, `visualizer/components/HistoryView.tsx:41,70`,
  `visualizer/components/UnifiedSearch.tsx:74`, `visualizer/lib/useNoteContent.ts:88,114`,
  `visualizer/lib/useSigmaInstance.ts:170` (`:494,499` are justified, so keep them),
  `visualizer/lib/useVaultFiles.ts:161`
- **Steps**:
  1. `VaultStats.tsx`: wrap `fetchPending`, `fetchStatus`, `refreshVaultView` and `flashMsg` in
     `useCallback` with honest dependency lists. Read `progress` inside the effect through a
     `useRef` that is updated on every render. Remove the three disables.
  2. For every other site, either make the dependency list honest or replace the disable with a
     comment stating why the effect must not re-run (the constraint), as `useSigmaInstance.ts`
     does.
- **Verify**: `cd visualizer && bun run lint && bun test && bun run build`.
  `rg -c 'eslint-disable.*react-hooks' visualizer/app visualizer/components visualizer/lib`
  should be ≤ 3, and each remaining site should carry a reason.

### [QA-308] Remove compat shims that only tests read
- **Files**: `$S/parsidion/agent_adapter.py:250-280` (the `config_validator`,
  `instructions_filename`, `build_entry`, `entry_timeout` and `timeout_unit` property shims),
  `$S/parsidion/core/vault_index.py:101,444` (`find_notes_by_tag`), and
  `tests/test_agent_adapter.py:591,655,672,675`
- **Steps**:
  1. Run `get_symbol_context` on each shim (repo `parsidion`). Delete a shim only if all of its
     readers are tests, then migrate those tests to `adapter.install.*`.
  2. `find_notes_by_tag`: delete it and its `__all__` entry, unless `parsidion-mcp` or the
     visualizer reaches it (`rg -n find_notes_by_tag parsidion-mcp visualizer`).
- **Verify**: `uv run pytest tests/test_agent_adapter.py tests/test_index_enhancements.py -q`
  and `make checkall-mcp`

### [QA-309] Shrink the `update_index` re-export layer (after ARC-302)
- **Files**: `$S/update_index.py:38-50,96,104-132`, and the tests that patch
  `update_index.<name>`
- **Steps**:
  1. List the patch targets: `rg -n "update_index\.[A-Za-z_]+" tests | sort -u`.
  2. For each re-exported name, retarget its tests to the owning module. Then drop it from
     `update_index` unless `update_index.main` itself uses it.
  3. Remove the imports that only existed for compatibility (`argparse`, `json`, `re`,
     `subprocess`, `datetime`) once ruff reports them unused.
- **Verify**: `uv run ruff check $S/update_index.py` and
  `uv run pytest tests -q -k update_index`

### [QA-310] Type the untyped returns
- **Files**: `$S/parsidion/cli/search/embeddings.py:120`,
  `$S/parsidion/cli/stats/_common.py:24`
- **Steps**: under `if TYPE_CHECKING:`, import `fastembed.TextEmbedding` and
  `rich.console.Console`. Annotate the returns as `-> "TextEmbedding | None"` and
  `-> "Console"`, then remove the `# type: ignore`.
- **Verify**: `uv run pyright $S/parsidion/cli` reports 0 errors, and
  `uv run pytest tests/test_stdlib_only.py -q` still passes, since these are lazy imports.

---

## Phase 3d — Documentation (parallel; DOC-302 after QA-301)

### [DOC-301] `vault-conflicts --execute` mutates notes
- **Files**: `CLAUDE.md:445-455` (the component 10 paragraph)
- **Steps**: replace the last two sentences of that paragraph with:
  "Flags: `--threshold`, `--top`, `--vault`/`-V`, `--scan-only`, `--json`, `--no-ai`,
  `--execute` (apply keep-A/keep-B resolutions through the supersession contract; without it,
  resolutions are previewed only). Detection is read-only; only `--execute` changes notes."
  Add a `vault-conflicts --execute` example line to the CLI block near `CLAUDE.md:180`.
- **Verify**: the flag list matches the output of
  `uv run --no-project $S/parsidion/vault_conflicts.py --help`, run with `PYTHONPATH=$S`.

### [DOC-302] Hook timeout docs state seconds (after QA-301)
- **Files**: `README.md:314-320` (the hook table) and `:619-624` (Troubleshooting JSON),
  `docs/ARCHITECTURE.md:304-310`, `CLAUDE.md:426`
- **Steps**: change the quoted JSON `"timeout": 60000` to `"timeout": 60`, and likewise
  `15000` → `15` and `10000` → `10`. Add one sentence beside the README hook table: "Claude Code
  hook `timeout` values are in seconds; reinstalling migrates older millisecond registrations."
- **Verify**: `rg -n '60000|15000|10000' README.md docs/ARCHITECTURE.md CLAUDE.md` returns only
  `HOOK_TIMEOUTS_MS` mentions, if any.

### [DOC-303] `--fix-all` help text
- **Files**: `$S/parsidion/doctor/cli.py:140-146`
- **Steps**: set the help to:
  "Run every fix mode and apply: frontmatter repair, tag dedup, prefix stripping (bulk rename +
  wikilink rewrite), subfolder migration, daily-note migration, permission tightening.
  Equivalent to --fix-frontmatter --fix-tags --strip-prefixes --migrate-subfolders
  --migrate-daily-notes --fix-permissions --execute. Never implies --prune-trash."
  Cross-check it against the flags set at `cli.py:392-399`.
- **Verify**: `uv run $S/vault_doctor.py --help | grep -A6 -- --fix-all`

### [DOC-304] `--vault` help text
- **Files**: `$S/parsidion/doctor/cli.py:125`
- **Steps**: set the help to "Vault path or registered name (default: project .claude/vault,
  CLAUDE_VAULT, the vaults.yaml default, then ~/ParsidionVault)."
- **Verify**: `uv run $S/vault_doctor.py --help | grep -A2 -- --vault`

### [DOC-305] README resolution-step count and AI usage
- **Files**: `README.md:497`, `README.md:650`, `README.md:653`
- **Steps**:
  1. Line 497: change "four-step" to "five-step".
  2. Line 650: change to "…are pure Python by default; they call the configured prompt AI
     backend only when `session_start_hook.ai_model` / `--ai` (note selection) or
     `session_stop_hook.ai_model` (session classification) is set."
  3. Line 653, last sentence: change to "Off unless enabled; the interactive installer offers
     it with a default of yes, and `--yes` installs leave it off unless `--enable-ai` is
     passed." First confirm the installer default in `installer/cli.py` or `installer/plan.py`
     (`rg -n 'enable_ai|Enable AI' installer`), and adjust the wording if the default differs.
- **Verify**: re-read the lines against `installer/` and `vault_schema.py` defaults.

### [DOC-306] CLAUDE.md says doc generation "still reads every note"
- **Files**: `CLAUDE.md:83-84`
- **Steps**: replace both lines with:
  "# The DB update re-parses only changed notes (the vault walk and the reverse-link
  re-inversion still scale with vault size); CLAUDE.md/TAGS.md/MANIFEST.md are rendered from
  note_index rows (ENH-067 follow-up, 76e2004): measured 5.49s -> 1.43s on a 16.5k-note vault."
- **Verify**: `git show 76e2004 --stat` confirms `render_docs_from_rows`, and
  `rg -n 'still reads every note' CLAUDE.md` returns nothing.

### [DOC-307] Document the `grind-*` Makefile targets
- **Files**: the `CLAUDE.md` Makefile table (near line 300) and `CONTRIBUTING.md`
- **Steps**: list the targets with `grep -E '^grind-[a-z-]+:' Makefile`, then add one table row
  per target, plus a note: "operator-only: drives the headless `/work-loop` grind; not part of
  the dev workflow."
- **Verify**: every `grind-*` target in the Makefile appears in CLAUDE.md.

### [DOC-308] `--antigravity-home` metavar
- **Files**: `installer/cli.py` (the `--antigravity-home` add_argument)
- **Steps**: add `metavar="PATH"`.
- **Verify**: `uv run install.py --help | grep antigravity-home` shows `PATH`.

### [DOC-309] Waive the deliberate fixture wikilink
- **Files**: `tests/fixtures/prompts/golden/repair-frontmatter/001-wrong-type.content.md:6`
- **Steps**: first confirm whether the golden test compares file bytes
  (`rg -n '001-wrong-type' tests`). If it does, do not edit the fixture; add the path to the
  `doc_links` waiver mechanism used by `scripts/check_doc_links.py` instead. Otherwise, append
  `<!-- doc-path: example -->` to the line.
- **Verify**: `make doc-links-check` shows 0 high-confidence broken links, and
  `uv run pytest tests -q -k golden` passes.

---

## Phase 4 — Verification

1. `make checkall-ci` passes in the remediation worktree.
2. Run `make install`, then check:
   - `jq` the `~/.claude/settings.json` timeouts (QA-301)
   - MCP `vault_health` returns JSON (ARC-301)
   - visualizer `/api/search` and `/api/health` return 200 (ARC-301)
3. Run `vault-stats --hooks 20 --hooks-window 1` after a few sessions to confirm that no new
   SessionStart timeouts appear now that the host timeout really is 60 s.
4. Close each `audit-2026-12-06` card only after its own Verify commands pass.
