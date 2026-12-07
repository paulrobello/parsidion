# ENH-069: Unmocked runtime-path smoke gate

## Goal

Add one `make smoke` target, wired into `make checkall-ci`, that drives every external entry
point the way its real consumer does. The 2026-12-06 audit found two High defects that every
gate missed:

- **ARC-301**: MCP `vault_health` and the visualizer's search and health endpoints invoke script
  paths that ARC-201 moved. They have been broken since 0.29.0.
- **QA-301**: the installer writes hook timeouts in milliseconds, but Claude Code reads seconds.

Both survived because the tests mock the boundary (`subprocess.run`, settings JSON shapes). This
gate tests the boundary itself, against a disposable fixture vault.

## Current-state context

- `make checkall` runs these legs, all unit-level:
  - fmt-check, lint, typecheck, test, test-graph, test-search, visualizer-check
  - checkall-mcp, config-docs-check, doc-links-check
- `make checkall-ci` adds parity-fixtures-check, wheel-install, pi-extension-check and docs-api.
  `wheel-install` is the only existing clean-room smoke, and it only imports modules.
- External invocation surfaces at f9e8987:
  - MCP tools, in `parsidion-mcp/src/parsidion_mcp/tools/ops.py`: `rebuild_index`,
    `vault_doctor`, `vault_health`. These shell out with `uv run --no-project <script>`.
  - Visualizer, in `visualizer/lib/scriptResolver.ts`: `findParsidionScript(name)` for
    `vault_search.py`, `vault_stats.py` and `summarize_sessions.py`.
  - Hook registrations: the commands and timeouts that `installer/hooks/runtime.py:merge_hooks` writes
    to `settings.json`.
  - PEP 723 entry scripts under `skills/parsidion/scripts/`, plus the `parsidion/*.py` CLIs.
- Constraint: smoke runs must never touch `~/ParsidionVault`. Until ARC-303 lands, a rejected
  `CLAUDE_VAULT` silently writes the default vault, so every invocation must pass an explicit
  `--vault <tmp>`, and the test must point `HOME` at a temp directory.

## Implementation

1. **Fixture.** Create `tests/smoke/conftest.py` with a session fixture `smoke_env` that:
   - makes `tmp_home = tmp_path_factory.mktemp("home")` and
     `vault = tmp_home / "SmokeVault"`
   - creates `Patterns/`, `Debugging/` and `Daily/`, and writes three minimal valid notes,
     copied from an existing test fixture (`rg -l 'type: pattern' tests/fixtures | head`)
   - writes `tmp_home/.config/parsidion/vaults.yaml` with `default: smoke` and
     `vaults: {smoke: <vault>}`
   - yields `env = {**os.environ, "HOME": str(tmp_home), "PYTHONPATH": "<repo>/skills/parsidion/scripts"}`
     with `CLAUDE_VAULT` removed
   - writes `config.yaml` with `git.auto_commit: false` and `embeddings.enabled: false`, so no
     model download happens
2. **Script-path contract** (`tests/smoke/test_script_paths.py`):
   - Parse every literal passed to `findParsidionScript('...')` in `visualizer/lib/*.ts`, using
     the regex `findParsidionScript\('([^']+)'\)`.
   - Parse every `SCRIPTS_DIR / "..."` literal in `parsidion-mcp/src`.
   - For each name, assert that it resolves the way the consumer resolves it, at the flat path
     or under `parsidion/`.
   - For each resolved path, run
     `uv run --no-project <path> --help` with the smoke env, and assert exit 0 and that stdout
     contains `usage`.
3. **MCP tools, unmocked** (`tests/smoke/test_mcp_ops.py`): import
   `parsidion_mcp.tools.ops`, then call:
   - `vault_health(vault=str(vault), fast=True)` and assert it parses as JSON with an
     `overall` key
   - `vault_doctor(vault=str(vault), errors_only=True)` and assert it returns a string without
     raising
   - `rebuild_index(vault=str(vault))`, or its current name, and assert `<vault>/CLAUDE.md`
     exists afterwards

   Mark the module `pytest.mark.skipif(shutil.which("uv") is None)`.
4. **Hook registration contract** (`tests/smoke/test_hook_registration.py`):
   - Run `uv run install.py --yes --claude-dir <tmp_home>/.claude --vault <vault> --skip-agent`
     with the smoke env. Read `install.py --help` for the current flag set before choosing flags.
   - Load `<tmp_home>/.claude/settings.json`.
   - For every handler whose command references parsidion, assert that `timeout`, when
     present, is an int with `1 <= t <= 600`. This encodes the Claude Code contract
     "timeout = seconds, default 600".
   - Extract the script path from each command with `shlex.split` and assert it exists.
5. **Visualizer API smoke** (`visualizer/app/api/__smoke__/runtime.smoke.test.ts`), gated on
   `process.env.PARSIDION_SMOKE === "1"`:
   - Set `process.env.HOME` to the smoke home. Point the vault env the visualizer reads at the
     fixture (check `lib/vaultResolver.ts`).
   - Call the route handlers directly (`GET` from `app/api/search/route.ts` and
     `app/api/health/route.ts`) with constructed `NextRequest`s that carry a valid Host header.
   - Assert status 200.
6. **Makefile.** Add:
   ```make
   smoke:  ## Unmocked runtime-path smoke against a disposable vault (ENH-069)
   	uv run pytest tests/smoke -q
   	cd visualizer && PARSIDION_SMOKE=1 bun test app/api/__smoke__
   ```
   Then append `smoke` to `checkall-ci`. Do not add it to `checkall`; it spawns uv several
   times and takes roughly 20-40 s.
7. **CI.** Add a `smoke` job to `.github/workflows/ci.yml` that mirrors the existing Python job
   setup (uv, bun) and runs `make smoke`. Pin actions by SHA (SEC-028 convention).
8. **Docs.** Add a `make smoke` row to the CLAUDE.md Makefile table and update the
   `checkall-ci` row.

## Files to touch

- `tests/smoke/{__init__.py,conftest.py,test_script_paths.py,test_mcp_ops.py,test_hook_registration.py}` (new)
- `visualizer/app/api/__smoke__/runtime.smoke.test.ts` (new)
- `Makefile`, `.github/workflows/ci.yml`, `CLAUDE.md`
- `pyproject.toml`: if `tests/` collection would pick up `tests/smoke` during `make test`, add
  `--ignore=tests/smoke` to the test target, or mark the files and deselect them

## Sequencing

Land after ARC-301 and QA-301. Until then the gate fails at f9e8987, which is the point: run it
once on f9e8987 and record both failures as proof the gate catches them.

## Verify

1. On a branch at f9e8987, with only this enhancement applied, `make smoke` fails in two places:
   `test_script_paths` (vault_stats.py and vault_search.py unresolvable) and
   `test_hook_registration` (a timeout of 60000 > 600).
2. After ARC-301 and QA-301 are merged, `make smoke` exits 0.
3. `make checkall-ci` exits 0 and includes the smoke leg.
4. `git -C ~/ParsidionVault log -1 --format=%H` is unchanged before and after `make smoke`.

## Rollback

Remove `smoke` from `checkall-ci` and the CI job. The tests are additive and isolated under
`tests/smoke/`, so deleting the directory fully reverts the change.
