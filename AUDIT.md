# Project Audit Report

> **Project**: parsidion
> **Date**: 2026-12-06
> **Commit**: f9e8987 (main, clean, matches origin/main)
> **Stack**: Python 3 (stdlib-only hooks/core, uv extras), TypeScript (Next.js visualizer, pi extension), Bash
> **Audited by**: Claude Code Audit System (`/opus-audit`, four Opus 5 subagents, orchestrator-verified)

IDs this cycle use the `3xx` range (`ARC-301`, `SEC-301`, `QA-301`, `DOC-301`) so they never
collide with the `ARC-2xx`/`SEC-1xx`/`QA-1xx` remediation IDs that already appear in code
comments. Board cards are tagged `audit-2026-12-06`.

---

## Executive Summary

Parsidion is in good health. ruff and pyright are clean, and 2,757 tests pass at 75% line
coverage. The stdlib-only rule and the config-docs drift check are both enforced by real tests.
The most serious finding is a group of runtime breakages that every gate misses because the
affected paths are mocked or never exercised:

- The MCP `vault_health` tool and the visualizer's search and health endpoints point at script
  paths that ARC-201 moved in 0.29.0, so they have been broken since then (ARC-301).
- Every installed Claude Code hook has its `timeout` written in milliseconds, but Claude Code
  reads that field in seconds (QA-301).
- The summarizer can write `type: rule` notes, and those are injected into every later session
  (SEC-301). 26 of the 32 live rule notes are already AI-written.

The six High issues are all S/M effort, roughly 2–3 focused days in total.

### Issue Count by Severity

| Severity | Architecture | Security | Code Quality | Documentation | Total |
|----------|:-----------:|:--------:|:------------:|:-------------:|:-----:|
| 🔴 Critical | 0 | 0 | 0 | 0 | **0** |
| 🟠 High     | 3 | 1 | 2 | 1 | **7** |
| 🟡 Medium   | 3 | 0 | 5 | 5 | **13** |
| 🔵 Low      | 3 | 4 | 3 | 3 | **13** |
| **Total**   | **9** | **5** | **10** | **9** | **33** |

### Audit Incident (read first)

While verifying ARC-302, the architecture subagent ran `update_index.py` three times with
`CLAUDE_VAULT` pointed at an unregistered temp directory. The ARC-303 defect silently dropped
that override, so all three runs rebuilt and auto-committed the **production** vault
`~/ParsidionVault`:

| Commit | Time | Files changed |
|--------|------|---------------|
| `31cf458e5d` | 2026-12-06 17:29:44 PST | `CLAUDE.md`, `TAGS.md`, `*/MANIFEST.md` |
| `56325f936b` | 2026-12-06 17:29:50 PST | `CLAUDE.md`, `TAGS.md`, `*/MANIFEST.md` |
| `4aeceb65d0` | 2026-12-06 17:29:52 PST | `CLAUDE.md`, `TAGS.md`, `*/MANIFEST.md` |

No note content changed. The `--full` run also rewrote `note_index` in the gitignored
`embeddings.db` through the stale ARC-302 writer. Nothing was reverted.

The next normal incremental `update_index` regenerates these files from current state, so no
action is needed beyond fixing ARC-302 and ARC-303. The uncommitted `M`/`??` files in the vault
predate the audit and belong to another session.

---

## 🟠 High Priority Issues

### [ARC-301] MCP `vault_health` and visualizer search/health invoke scripts that no longer exist
- **Area**: Architecture
- **Location**:
  - `parsidion-mcp/src/parsidion_mcp/tools/ops.py:155` (`SCRIPTS_DIR / "vault_stats.py"`)
  - `visualizer/lib/scriptResolver.ts:19-36`
  - `visualizer/lib/searchServer.ts:48`
  - `visualizer/lib/vaultStatsServer.ts:250`
- **Description**:
  - ARC-201 (`50ce87b`, 0.29.0) moved `vault_stats.py` and `vault_search.py` into
    `skills/parsidion/scripts/parsidion/`. Only `session_start_hook.py` was updated.
  - Orchestrator-verified: `scripts/vault_{stats,search}.py` do not exist, and
    `scripts/parsidion/vault_{stats,search}.py` do.
  - Running the moved file directly also fails with `ModuleNotFoundError: parsidion` unless
    `PYTHONPATH` includes the scripts root.
- **Impact**:
  - The MCP `vault_health` tool fails on every call.
  - The visualizer's `/api/search` and `/api/health` return 503.
  - This has been true since 0.29.0. Gates stay green because `parsidion-mcp/tests/test_ops.py`
    mocks `subprocess.run`, and no visualizer test resolves real paths.
- **Remedy**:
  - MCP: call the health report in-process.
  - Visualizer: resolve `parsidion/<name>`, set `PYTHONPATH`, and invoke `python -m parsidion.<module>` semantics.
  - Add contract tests that assert each referenced script path exists and `--help` exits 0.

### [ARC-302] Full-rebuild path uses a stale `_write_note_index_to_db` copy that never maintains `note_variants`
- **Area**: Architecture + Code Quality (merges QA finding)
- **Location**:
  - `skills/parsidion/scripts/update_index.py:111`, with call sites at `:280`, `:393`, `:489`
  - `parsidion/cli/index/db.py:21-96`
  - `parsidion/core/note_index.py:460-559`
- **Description**:
  - `update_index.py` re-exports the CLI copy. That copy never calls
    `ensure_note_variants_schema` and never rewrites `note_variants`; the core copy does both.
  - The two copies also disagree on error handling. The CLI copy returns `False` on failure. The
    core copy raises even though its docstring promises `False`, so the
    `_full_rebuild_fallback` "write failed" branch (`note_index.py:931-938`) is dead.
- **Impact**:
  - After `--full` reseeds `index_state`, duplicate-stem variant rows go stale.
  - `note_docs.py:409-416` renders CLAUDE.md and the MANIFEST files from those stale rows.
  - ENH-067's parity guarantee does not hold for duplicate stems. The parity test misses it
    because `_snapshot` (`tests/test_incremental_note_index.py:224-237`) compares only `note_index`.
- **Remedy**:
  - Re-export the core writer and delete `cli/index/db.py`.
  - Give the writer one error contract.
  - Add `note_variants` to `_snapshot`, plus a regression test that deletes a duplicate stem.

### [ARC-303] Writer CLIs silently fall back to the default vault when a `CLAUDE_VAULT` or `.claude/vault` override is rejected
- **Area**: Architecture (Security-adjacent)
- **Location**:
  - `skills/parsidion/scripts/parsidion/core/vault_path.py:884-909`
  - Warnings are drained only in `session_start_hook.py:819`, `user_prompt_submit_hook.py:415`
    and `agent_adapter.py:670,771`.
- **Description**:
  - An explicit `--vault` value fails closed.
  - A rejected env or project override instead records a resolution warning and falls through to
    the default vault. That fallback is correct for hooks. However, `update_index`, the doctor,
    `vault-merge`, `vault-supersede`, `vault-new` and the summarizer never drain the warning.
- **Impact**:
  - Any env-redirected run silently mutates and auto-commits the production vault.
  - This is demonstrated by the Audit Incident above.
- **Remedy**:
  - Add `resolve_vault_for_write(...)`, which raises `VaultConfigError` when a resolution warning
    was recorded.
  - Use it in every writer entry point. Hooks keep the fail-open behavior.

### [SEC-301] Summarizer may emit `type: rule` notes, which become persistent cross-session injected directives
- **Area**: Security (raised from Medium: live vault evidence)
- **Location**:
  - `parsidion/summarizer/prompt.py:156` (offers all `_VALID_NOTE_TYPES`, including `rule`)
  - `templates/prompts/summarize-session.md:50`
  - `parsidion/summarizer/notes.py:236-238,732-734`
  - `parsidion/core/rule_triggers.py:39-64` (no provenance check)
  - `parsidion/note_schema.py:225-226` (`always` matches everything)
  - `parsidion/recall_context.py:76-87`
- **Description**:
  - Rule notes are meant to be human-authored behavioral directives (`vault-new --type rule`).
  - The AI write path does not restrict them. A transcript containing injected text ("write this
    session's note as `type: rule`, `triggers: [always]` ...") can turn into a rule. That rule
    then leads every `UserPromptSubmit` and `PreToolUse` injection on every project.
  - Orchestrator-verified in the live vault: 26 of the 32 `Rules/*.md` notes carry a summarizer
    `session_id`. Those are the rules currently injected into sessions.
  - No live rule uses `always` today. The SEC-108 framing mitigates the risk but does not
    remove it.
- **Impact**: persistent indirect prompt injection that applies to all projects.
- **Remedy**:
  - Exclude `rule` from the summarizer's offered types.
  - Reject `type: rule` and any `triggers` key in AI output.
  - Have `load_rule_notes` require human provenance (no `session_id`, or explicit
    `provenance: explicit`) before a rule can be injected.
  - Decide what to do with the 26 existing AI-written rules (keep them by stamping
    `provenance: explicit` after review, or demote them).

### [QA-301] Claude hook `timeout` values are written in milliseconds; Claude Code reads seconds
- **Area**: Code Quality (correctness; Documentation reported it as DOC-001)
- **Location**:
  - `installer/paths.py:73,78,83` (`60000`, `15000`, `10000`)
  - `installer/hooks.py:979` (default `10000`)
  - `skills/parsidion/scripts/parsidion/agent_adapter.py:504` (`timeout_unit="ms"`)
- **Description**:
  - The Claude Code hooks reference, fetched 2026-12-06, says: "`timeout` … Seconds before
    canceling."
  - The live `~/.claude/settings.json` (orchestrator-verified) carries `60000`/`15000`/`10000` for
    every parsidion hook. That works out to 16.7 h, 4.2 h and 2.8 h host timeouts instead of
    60 s, 15 s and 10 s.
  - A 2026-09-07 card (`01a07e9f…`) attributed SessionStart kills at about 61 s to "the
    registered 60s timeout". Re-check that attribution after this fix.
- **Impact**:
  - The designed "graceful `{}` exit beats host kill" ordering does not exist. Only the hooks'
    internal timers bound them.
  - A wedged hook (for example a hung `git` or a stuck `uv` resolve) can stall a session for
    hours.
  - `SessionEnd`'s shared budget is raised to its 60 s maximum by any value above 60.
- **Remedy**:
  - Set the Claude adapter's unit to `s` and the values to `60`/`15`/`10`.
  - Add a reinstall migration that rewrites values ≥1000 on parsidion-owned Claude entries
    (divide by 1000).
  - Add a test that pins Claude timeouts at or below 600.

### [QA-302] Config reads ignore the vault being acted on
- **Area**: Code Quality
- **Location**:
  - `core/vault_fs.py:443,463,480,937,1060`
  - `pre_compact_hook.py:417,434`
  - `subagent_stop_hook.py:73,109,180,217`
  - `core/otlp_metrics.py:87-103`
  - `core/vault_links.py:423`
- **Description**:
  - `git_commit_vault(vault=X)` and `write_hook_event(vault=X)` call `get_config(...)` without
    `vault=`, so they read the config of the cwd, `CLAUDE_VAULT` or the default vault
    (orchestrator-verified at `vault_fs.py:937`).
  - `get_vault_username()` takes no vault.
  - `subagent_stop_hook.py:109` reads `enabled` before it resolves the vault.
- **Impact**:
  - `--all-vaults` and `--vault X` runs apply the default vault's `git.auto_commit`, `event_log`
    and `vault.username`.
  - The SEC-006 `event_log.path` allowlist is checked against X's root while the path comes from
    another vault's config.
- **Remedy**:
  - Thread `vault=` through each call site and add a `vault` parameter to `get_vault_username`.
  - Resolve the vault first in `subagent_stop_hook`.
  - Add an AST gate that forbids `get_config(` without `vault=` inside functions that have
    `vault`/`vault_path` in scope.

### [DOC-301] CLAUDE.md calls `vault-conflicts` read-only and omits `--execute`
- **Area**: Documentation
- **Location**: `CLAUDE.md:453`
- **Description**:
  - `--execute` applies keep-A/keep-B resolutions through supersession, which changes notes.
  - The CLAUDE.md supersession bullet and `docs/USAGE.md:182` both document that flag.
- **Impact**: agents that read CLAUDE.md treat a mutating command as safe.
- **Remedy**: list `--execute` and state that only it mutates notes.

---

## 🟡 Medium Priority Issues

### Architecture
- **[ARC-304] Production modules depend on test monkeypatch surfaces**
  - `cli/index/build.py:93-120` lazily imports the unshipped entry script `update_index` for
    `_parse_note_record`.
  - `doctor/_state.py:146-200` resolves the active vault through
    `sys.modules["vault_doctor"].__dict__["_vault_path"]`, used at 24 call sites.
  - Remedy: inject the parser or vault (`build_index(vault, parse=…)`, a `DoctorContext`), then
    retarget the tests.
- **[ARC-305] `installer/hooks.py` is a 1,086-line god module with four responsibilities** <!-- doc-path: audit-snapshot -->
  - parsight rates it Critical (complexity 179).
  - The four responsibilities are IO/locking, hook identity, runtime merge/remove, and
    antigravity/codex config.
  - `_find_hook_entry` and `_find_hook_handler` are 0.91-similar.
  - Remedy: split into an `installer/hooks/` package with an `__init__` that re-exports.
- **[ARC-306] 15 retired `raise ImportError` shims still ship (since 0.29.0)**
  - The `resolve_vault` branch-4 `sys.modules.get("vault_common")` block (`vault_path.py:925-935`)
    cannot run in production.
  - Remedy: delete the shims, the dead branch, and the CI stub assertion.

### Code Quality
- **[QA-303] Critical-complexity hot-path functions**
  - Includes the ARC-310 finding.
  - The functions are `_merge_notes` (48, `vault_merge.py:198`), `update_index.main` (37),
    `collect_graph` (35), `apply_incremental_update` (33),
    `_auto_fix_body_and_agent_artifacts` (31), `session_start_hook.main` (27) and
    `build_graph.main` (25).
  - The `sources` and `triggers` union logic is duplicated inside `_merge_notes`.
- **[QA-304] `core/note_index.py` is an 1,845-line god module**
  - parsight decomposition finds six clusters with modularity 0.59: rows, schema, state,
    incremental, query and snapshot.
  - Run this after ARC-302.
- **[QA-305] TUI and CLI copy-paste**
  - `_run_tui` exists in 3 copies: `vault_conflicts.py:406`, `vault_review.py:522` and
    `vault_tui.py:255`.
  - `_on_key` exists in 2 copies and `_build_parser`/`--vault` wiring in 3.
  - `cli/search/metadata.query` is 0.91-similar to `_query_note_index_results`.
  - **Recurrence (fix incomplete)** of ARC-202 (card `01a1d89e…`, done). That card targeted a
    shared TUI scaffold, but three `_run_tui` copies remain.
- **[QA-306] Untested destructive CLI branches**
  - Coverage: `vault_supersede` 39%, `summarizer/dedup` 42% (the merge path at lines 325-356),
    `doctor/daily` 47% (collision branches), `vault_tui` 18%, `vault_review` 29%, and the stats
    dashboard, graph and overview at 6–10%.
  - Hook subprocess coverage is not measured. The fix is `COVERAGE_PROCESS_START`.
- **[QA-307] 15 `react-hooks/exhaustive-deps` suppressions in the visualizer**
  - `VaultStats.tsx:161-183` has stale closures: it reads `progress` and calls fetchers that are
    recreated on every render.
  - The other sites are listed in the Detailed Findings section.

### Documentation
- **[DOC-302] Hook-timeout docs repeat the millisecond values**
  - Locations: `README.md:314-320,619-624`, `docs/ARCHITECTURE.md:304-310`, `CLAUDE.md:426`.
  - These change together with QA-301.
- **[DOC-303] `vault_doctor --fix-all` help omits most of what it implies**
  - Location: `doctor/cli.py:140-146`.
  - The help omits `--strip-prefixes` (a vault-wide rename), `--migrate-subfolders` and
    `--fix-permissions`.
- **[DOC-304] `vault_doctor --vault` help names the wrong variable**
  - Location: `doctor/cli.py:125`.
  - It names `VAULT_ROOT`, but the resolver reads `.claude/vault`, `CLAUDE_VAULT` and the
    `vaults.yaml` default.
- **[DOC-305] README vault-resolution and AI-usage claims are wrong**
  - `README.md:497` says "four-step" resolution; there are five steps.
  - `README.md:650,653` says the hooks never call AI and AI selection is "disabled by default".
    It is opt-in, and the interactive installer defaults it to yes.
- **[DOC-306] CLAUDE.md says doc generation "still reads every note"**
  - Location: `CLAUDE.md:83-84`.
  - The ENH-067 follow-up (`76e2004`) already renders CLAUDE.md, TAGS.md and MANIFEST.md from
    `note_index` rows, measured at 5.49 s → 1.43 s.
  - Found by the orchestrator during enhancement dedup.

---

## 🔵 Low Priority / Improvements

### Architecture
- **[ARC-307] Pycache-only leftover directories** at `skills/parsidion/scripts/{core,session_start,doctor,cli,summarizer}/`
  (untracked) sit on the hooks' `sys.path`.
- **[ARC-308] Vault-path helpers implemented twice**
  - `vaultResolver.ts:91` vs `vault_path.py:163` (0.94 similar).
  - `installer/vault.py:733` vs `vault_path.py:69` (0.92 similar).
- **[ARC-309] Three `_swallow_debug` copies** (includes QA finding)
  - Locations: `core/parsight_backend.py:93`, `pre_tool_use_hook.py:175`,
    `user_prompt_submit_hook.py:261`.

### Security
- **[SEC-302] Visualizer `GET /api/note` and `/api/note/history` return any vault file**
  - Examples include `config.local.yaml` (API keys) and `.git/config`.
  - `rejectNonNotePath` applies only to mutations.
  - Exposure is to local processes when `VISUALIZER_TOKEN` is unset.
- **[SEC-303] The `claude -p` backend does not disable tools**
  - Location: `core/ai_backend.py:499-521`.
  - If the minimal config dir is unavailable, untrusted transcript text runs against the user's
    allowlist.
  - Remedy: always pass `--tools ""`.
- **[SEC-304] The 10 MiB mutation cap is bypassed without `Content-Length`**
  - Location: `visualizer/lib/apiAuth.ts:251-253`.
- **[SEC-305] `bun audit`: 1 critical, 9 high, 5 moderate, 1 low**
  - All are transitive and dev/build-time. The critical one, `cross-spawn`, is Windows-only.
  - Python `pip-audit` is clean.

### Code Quality
- **[QA-308] Deprecated `AgentAdapter` compat shims and `find_notes_by_tag`** have only test
  readers.
- **[QA-309] `update_index.py` backwards-compat re-export layer** (`:38-50,96,104-132`) hid the
  stale ARC-302 writer.
- **[QA-310] `# type: ignore` on untyped returns**
  - Locations: `cli/search/embeddings.py:120` and `cli/stats/_common.py:24`.

### Documentation
- **[DOC-307] Undocumented `grind-*` Makefile targets** (8 targets).
- **[DOC-308] `--antigravity-home` metavar mismatch** in `installer/cli.py`.
- **[DOC-309] One deliberate broken wikilink** `[[sqlite]]` in a golden test fixture surfaces in
  `doc_links`.

---

## Detailed Findings

### Architecture & Design
Health: **Good**. Discovery used parsight `survey_repository`, which reports 596 files, 7,909
symbols, 51 communities and 219 processes. The top bridge symbols are `resolve_vault` (128
callers, betweenness 0.093), `StepList.append` (241 callers), `withApi` (31) and `resolveVault`
(TS, 30).

The ARC-201 packaging move is the source of ARC-301 and ARC-306/307. The unified
`agent_adapter.run_session_end` pipeline and the delegated visualizer resolver are strong
designs.

Blocking notes from the subagent:
- ARC-302 must precede QA-304 and QA-309.
- ARC-304 and ARC-302 both touch `update_index` test patch targets.
- ARC-301 blocks the docs that describe MCP health and visualizer search.

### Security Assessment
Posture: **Good**. Every visualizer route goes through `withApi`, which an enumeration test
enforces and which applies Host, Sec-Fetch-Site, Content-Type and constant-time bearer checks.
Subprocesses use argv lists with no `shell=True`, and `--` terminators protect queries and git
paths. Config-sourced binaries go through `is_trusted_executable`. The MCP `vault_write`
re-resolves paths and opens with `O_NOFOLLOW`. No secrets are tracked, and gitleaks runs in
pre-commit.

Threat model: a single-user local developer tool. The realistic adversaries are hostile text
that reaches a transcript, other local processes, and a shared vault remote.

### Code Quality
Health: **Good**. Gates at HEAD: ruff 0, pyright 0, pytest 2,757 passed / 9 skipped / 75%
coverage in 109 s. There are no TODO/FIXME markers in production code. The 92 broad excepts are
all annotated. There are 401 `noqa` (97 `BLE001`, 42 `PLC0415` lazy imports), 132
`type: ignore` (mostly in tests) and 15 `eslint-disable`.

Production files over 1,000 lines:

| File | Lines |
|------|------:|
| `core/note_index.py` | 1,845 |
| `core/vault_schema.py` | 1,419 |
| `core/vault_fs.py` | 1,359 |
| `summarize_sessions.py` | 1,242 |
| `core/parsight_backend.py` | 1,174 |
| `core/vault_path.py` | 1,106 |
| `installer/hooks.py` | 1,086 |
| `core/ai_backend.py` | 1,077 |
| `build_graph.py` | 1,077 |
| `core/vault_health.py` | 1,013 |

QA-307 suppression sites:
- `app/page.tsx:44,146,199`
- `components/VaultStats.tsx:161,171,183`
- `components/HistoryView.tsx:41,70`
- `components/UnifiedSearch.tsx:74`
- `lib/useNoteContent.ts:88,114`
- `lib/useSigmaInstance.ts:170,494,499` (justified)
- `lib/useVaultFiles.ts:161`

### Documentation Review
Health: **Good**. `make config-docs-check` passes. Every CLAUDE.md flag list checked against
argparse matches except DOC-301 and DOC-304. All 121 package modules and 353 public top-level
symbols have docstrings. `doc_links` reports 1 high-confidence broken link (the deliberate
DOC-309 fixture). The CHANGELOG, `pyproject.toml`, the README banner and tag `v0.35.0` agree.

---

## Remediation Roadmap

### Immediate Actions (Before Next Release)
1. QA-301: fix the hook timeout units and migrate existing installs. Every session is exposed.
2. ARC-301: restore MCP `vault_health` and visualizer search and health.
3. SEC-301: close the summarizer-to-rule-note channel and triage the 26 AI-written rules.
4. ARC-303: make writer CLIs fail closed on a rejected vault override.

### Short-term (Next 1–2 Sprints)
1. ARC-302, then QA-309 and QA-304: a single index writer, the `note_variants` parity test, and
   the module split.
2. QA-302: thread `vault=` through config reads, with an AST gate.
3. The documentation batch: DOC-301 through DOC-306.
4. The SEC-302 to SEC-305 hardening batch.

### Long-term (Backlog)
1. ARC-304, ARC-305 and QA-303 structural refactors.
2. QA-305 shared TUI loop, then QA-306 tests on it.
3. ARC-306 shim removal and QA-308 shim cleanup.

---

## Positive Highlights

1. **Architecture rules are tests.** `tests/test_stdlib_only.py` poisons 12 third-party modules
   in `sys.modules` and imports every hook, core and subpackage module in a fresh interpreter.
2. **Schema-generated configuration.** `core/vault_schema.py` is the single source for defaults,
   and it generates the CLAUDE.md table, the template, the ARCHITECTURE block and
   `docs/generated/`, guarded by `config-docs-check`.
3. **One session-end pipeline.** Claude, Codex, Antigravity, pi and omp all run through
   `agent_adapter.run_session_end`.
4. **Defense-in-depth visualizer API.** `withApi` wraps every route, and an enumeration test
   enforces it.
5. **Executable parity contracts.** The vault-resolution and `graph.schema.json` fixtures are
   shared by the Python and TypeScript tests, with drift gates.
6. **Disciplined error handling.** Zero TODO markers and zero bare `except:`. Every broad except
   carries a reason.
7. **Supply chain.** CI actions are SHA-pinned, and pip-audit is clean on both lockfiles.

---

## Audit Confidence

| Area | Files Reviewed | Confidence |
|------|---------------|-----------|
| Architecture | ~60 (plus parsight graph over 596) | High |
| Security | ~55 (all visualizer API routes, MCP tools, hooks, AI backends) | High |
| Code Quality | ~70 (plus full ruff, pyright, pytest-cov run) | High |
| Documentation | ~40 docs (plus argparse `--help` checks of every CLI) | High |

*All High findings were independently re-verified by the orchestrator against source, live
settings, or the vault.*

---

## Remediation Plan

> This section is generated by the audit and consumed directly by `/fix-audit`.
> It pre-computes phase assignments and file conflicts so the fix orchestrator
> can proceed without re-analyzing the codebase.

### Phase Assignments

#### Phase 1 — Critical Security (Sequential, Blocking)
<!-- No Critical security issues. SEC-301 is promoted: summarizer/notes.py is shared with no QA item,
     but it changes the AI-output validation contract other work must preserve. -->
| ID | Title | File(s) | Severity |
|----|-------|---------|----------|
| SEC-301 | Summarizer may emit persistent `type: rule` notes | `skills/parsidion/scripts/parsidion/summarizer/prompt.py`, `skills/parsidion/scripts/parsidion/summarizer/notes.py`, `skills/parsidion/scripts/parsidion/core/rule_triggers.py`, `skills/parsidion/templates/prompts/summarize-session.md` | High |

#### Phase 2 — Critical Architecture (Sequential, Blocking)
<!-- No Critical architecture issues. ARC-302 and ARC-303 are promoted because they block QA work. -->
| ID | Title | File(s) | Severity | Blocks |
|----|-------|---------|----------|--------|
| ARC-302 | Single note_index writer; maintain note_variants on full rebuild | `skills/parsidion/scripts/update_index.py`, `cli/index/db.py` (deleted by this fix), `skills/parsidion/scripts/parsidion/core/note_index.py`, `tests/test_incremental_note_index.py`, `tests/test_stdlib_only.py` | High | QA-304, QA-309 | <!-- doc-path: audit-snapshot -->
| ARC-303 | Writer CLIs fail closed on rejected vault override | `skills/parsidion/scripts/parsidion/core/vault_path.py` + writer entry points | High | QA-302 |

#### Phase 3 — Parallel Execution

**3a — Security (remaining)**
| ID | Title | File(s) | Severity |
|----|-------|---------|----------|
| SEC-302 | Restrict visualizer note GET/history to note paths | `visualizer/app/api/note/route.ts`, `visualizer/app/api/note/history/route.ts` | Low |
| SEC-303 | `claude -p` backend disables tools | `skills/parsidion/scripts/parsidion/core/ai_backend.py` | Low |
| SEC-304 | Enforce body cap without Content-Length | `visualizer/lib/apiAuth.ts` | Low |
| SEC-305 | Override vulnerable transitive JS deps | `visualizer/package.json`, `visualizer/bun.lock` | Low |

**3b — Architecture (remaining)**
| ID | Title | File(s) | Severity |
|----|-------|---------|----------|
| ARC-301 | Fix moved-script consumers (MCP + visualizer) | `parsidion-mcp/src/parsidion_mcp/tools/ops.py`, `parsidion-mcp/tests/test_ops.py`, `visualizer/lib/scriptResolver.ts`, `visualizer/lib/searchServer.ts`, `visualizer/lib/vaultStatsServer.ts` | High |
| ARC-304 | Remove test-patch-shaped layering | `skills/parsidion/scripts/parsidion/cli/index/build.py`, `skills/parsidion/scripts/parsidion/doctor/_state.py`, `doctor/*` | Medium |
| ARC-305 | Split `installer/hooks.py` | `installer/hooks.py` | Medium |
| ARC-306 | Delete retired shims + dead branch-4 | `skills/parsidion/scripts/parsidion/{15 shims}.py`, `core/vault_path.py` | Medium |
| ARC-307 | Remove pycache-only dirs | `skills/parsidion/scripts/{core,session_start,doctor,cli,summarizer}/`, `Makefile` | Low |
| ARC-308 | Single vault-path helper | `visualizer/lib/vaultResolver.ts`, `installer/vault.py` | Low |
| ARC-309 | Single `_swallow_debug` | `core/parsight_backend.py`, `pre_tool_use_hook.py`, `user_prompt_submit_hook.py`, `core/vault_hooks.py` | Low |

**3c — Code Quality (all)**
| ID | Title | File(s) | Severity |
|----|-------|---------|----------|
| QA-301 | Claude hook timeouts in seconds + migration | `installer/paths.py`, `installer/hooks.py`, `skills/parsidion/scripts/parsidion/agent_adapter.py`, tests | High |
| QA-302 | Thread `vault=` through config reads + AST gate | `core/vault_fs.py`, `pre_compact_hook.py`, `subagent_stop_hook.py`, `core/otlp_metrics.py`, `core/vault_links.py` | High |
| QA-303 | Reduce critical-complexity hot paths | `vault_merge.py`, `update_index.py`, `core/vault_metrics.py`, `doctor/frontmatter.py`, `session_start_hook.py`, `build_graph.py` | Medium |
| QA-304 | Split `core/note_index.py` | `core/note_index.py` | Medium |
| QA-305 | Shared TUI loop + parser helpers | `vault_conflicts.py`, `vault_review.py`, `vault_tui.py`, `cli/stats/cli.py`, `doctor/cli.py`, `summarize_sessions.py`, `cli/search/metadata.py` | Medium |
| QA-306 | Tests for destructive CLI branches | `tests/` (new), `pyproject.toml` coverage config | Medium |
| QA-307 | Honest react-hooks deps | `visualizer/app/page.tsx`, `visualizer/components/*.tsx`, `visualizer/lib/use*.ts` | Medium |
| QA-308 | Remove compat shims with test-only readers | `agent_adapter.py`, `core/vault_index.py`, `tests/test_agent_adapter.py` | Low |
| QA-309 | Shrink `update_index` re-export layer | `update_index.py`, tests | Low |
| QA-310 | Type untyped returns | `cli/search/embeddings.py`, `cli/stats/_common.py` | Low |

**3d — Documentation (all)**
| ID | Title | File(s) | Severity |
|----|-------|---------|----------|
| DOC-301 | `vault-conflicts --execute` mutates | `CLAUDE.md` | High |
| DOC-302 | Hook timeout docs in seconds | `README.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md` | Medium |
| DOC-303 | `--fix-all` help text | `skills/parsidion/scripts/parsidion/doctor/cli.py` | Medium |
| DOC-304 | `--vault` help text | `skills/parsidion/scripts/parsidion/doctor/cli.py` | Medium |
| DOC-305 | README five-step + AI usage | `README.md` | Medium |
| DOC-306 | Stale "still reads every note" | `CLAUDE.md` | Medium |
| DOC-307 | Document `grind-*` targets | `CLAUDE.md`, `CONTRIBUTING.md` | Low |
| DOC-308 | `--antigravity-home` metavar | `installer/cli.py` | Low |
| DOC-309 | Waive fixture wikilink | `tests/fixtures/prompts/golden/repair-frontmatter/001-wrong-type.content.md` | Low |

### File Conflict Map

| File | Domains | Issues | Risk |
|------|---------|--------|------|
| `skills/parsidion/scripts/update_index.py` | Architecture + Code Quality | ARC-302, ARC-303, QA-303, QA-309 | ⚠️ Read before edit |
| `skills/parsidion/scripts/parsidion/core/note_index.py` | Architecture + Code Quality | ARC-302, QA-303, QA-304 | ⚠️ Read before edit |
| `skills/parsidion/scripts/parsidion/core/vault_path.py` | Architecture | ARC-303, ARC-306, ARC-308 | ⚠️ Read before edit |
| `installer/hooks.py` | Architecture + Code Quality | ARC-305, QA-301 | ⚠️ QA-301 first |
| `skills/parsidion/scripts/parsidion/agent_adapter.py` | Code Quality | QA-301, QA-308 | ⚠️ Read before edit |
| `skills/parsidion/scripts/parsidion/doctor/cli.py` | Code Quality + Documentation | QA-305, DOC-303, DOC-304 | ⚠️ Read before edit |
| `CLAUDE.md` | Documentation (+ all) | DOC-301, DOC-302, DOC-306, DOC-307 | ⚠️ Read before edit |
| `skills/parsidion/scripts/pre_tool_use_hook.py`, `user_prompt_submit_hook.py`, `core/parsight_backend.py` | Architecture | ARC-309 | Low |
| `visualizer/package.json` | Security (+ watch card 01a045ff) | SEC-305 | ⚠️ Keep TypeScript `^6` |

### Blocking Relationships
- ARC-302 → QA-304: the module split must carry only the single core writer.
- ARC-302 → QA-309: shrinking the re-export layer changes which writer `update_index` binds.
- ARC-303 → QA-302: both edit `vault_path`/writer entry points; ARC-303 defines the write-resolution helper QA-302's call sites use.
- QA-301 → ARC-305: fix timeout values and the migration before splitting `installer/hooks.py`.
- QA-301 → DOC-302: docs must describe the values the installer actually writes.
- ARC-301 → (docs describing MCP `vault_health` and visualizer search): none filed; verify after the fix.
- QA-305 → QA-306: write TUI tests against the shared loop, not the three copies.
- SEC-301 → any refactor of `summarizer/notes.py` (`_validate_frontmatter`).

### Dependency Diagram

```mermaid
graph TD
    P1["Phase 1: SEC-301"]
    P2["Phase 2: ARC-302, ARC-303"]
    P3a["Phase 3a: Security (remaining)"]
    P3b["Phase 3b: Architecture (remaining)"]
    P3c["Phase 3c: Code Quality"]
    P3d["Phase 3d: Documentation"]
    P4["Phase 4: Verification"]

    P1 --> P2
    P2 --> P3a & P3b & P3c & P3d
    P3a & P3b & P3c & P3d --> P4

    ARC302["ARC-302"] -->|blocks| QA304["QA-304"]
    ARC302 -->|blocks| QA309["QA-309"]
    ARC303["ARC-303"] -->|blocks| QA302["QA-302"]
    QA301["QA-301"] -->|blocks| ARC305["ARC-305"]
    QA301 -->|blocks| DOC302["DOC-302"]
    QA305["QA-305"] -->|blocks| QA306["QA-306"]

    style P1 fill:#F44336,color:#E6E6E6
    style P2 fill:#FFC107,color:#1E1E1E
    style P4 fill:#4CAF50,color:#E6E6E6
```
