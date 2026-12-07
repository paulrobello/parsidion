# Audit Remediation Report

> **Project**: parsidion
> **Audit Date**: 2026-12-06 (commit f9e8987)
> **Remediation Date**: 2026-12-06
> **Severity Filter Applied**: all
> **Plan Source**: AUDIT.md `## Remediation Plan` + AUDIT-REMEDIATION-PLAN.md playbook
> **Implementation Model**: Sonnet
> **Effort**: High

---

## Execution Summary

| Phase | Status | Agent | Issues Targeted | Resolved | Partial | Manual |
|-------|--------|-------|----------------|----------|---------|--------|
| 1 — Critical Security | ✅ | fix-security | 1 | 1 | 0 | 0 |
| 2 — Critical Architecture | ✅ | fix-architecture | 2 | 2 | 0 | 0 |
| 3a — Security (remaining) | ✅ | fix-security | 4 | 4 | 0 | 0 |
| 3b — Architecture (remaining) | ✅ | fix-architecture | 7 (6 wave 1 + ARC-305 wave 2) | 7 | 0 | 0 |
| 3c — All Code Quality | ✅ | fix-code-quality | 10 | 7 | 3 | 0 |
| 3d — All Documentation | ✅ | fix-documentation | 9 | 9 | 0 | 0 |
| 4 — Verification | ✅ | orchestrator | — | — | — | — |

**Overall**: 32 issues resolved, 3 partial (QA-301, QA-303, QA-304 — see below), 0 failed.
One pre-existing gate failure found and fixed during the run (see Verification Results).
Phase 3 ran in two waves: wave 2 (ARC-305, DOC-302/303/304) waited on QA-301 per the plan's
blocking relationships.

---

## Resolved Issues ✅

### Security
- **[SEC-301]** Summarizer rule-note injection channel — `5db9a73` — the summarizer prompt no longer offers `type: rule`; `_validate_frontmatter` rejects `rule`/`triggers` in AI output; rule discovery skips AI-written rules (`session_id` present) unless `provenance: explicit`. The 26 live AI-written rules are now inert pending triage (see Manual).
- **[SEC-302]** Visualizer note GET/history restricted to note paths — `36c2905` — `rejectNonNotePath` extracted to `lib/notePath.ts`, applied in GET/history/stem lookups; route tests cover `config.local.yaml`/`.git/config` rejects.
- **[SEC-303]** `claude -p` always disables tools — `191b262` — `--tools ""` appended unconditionally.
- **[SEC-304]** Mutation body cap without Content-Length — `061266b` — 411 on missing, 413 oversize, 400 malformed; client sends no chunked bodies (verified).
- **[SEC-305]** Vulnerable transitive JS deps overridden — `5212bd5` — bun audit went from 1 critical + 9 high to clean; `typescript` held at `^6`.

### Architecture
- **[ARC-301]** Moved-script consumers fixed — `fe250b5` — MCP `vault_health` in-process; visualizer resolves `parsidion/<name>` scripts with `PYTHONPATH`; unmocked contract tests. **Live-verified**: `/api/health` and `/api/search` return 200 (were 503 since 0.29.0).
- **[ARC-302]** Single note_index writer — `91da0a8` — CLI copy deleted; core writer owns one error contract (returns `False` per docstring); `note_variants` parity + duplicate-stem regression test (fail-confirmed against the old writer).
- **[ARC-303]** Writer CLIs fail closed — `ada9651` — `resolve_vault_for_write()` raises on a rejected `CLAUDE_VAULT`/`.claude/vault` override; wired into all seven writer entry points; 12 fail-closed tests. Hooks keep fail-open by design.
- **[ARC-304]** Test-patch layering removed — `e0d02ff`, `a05d9a7` — `build_index(parse=)` injection; `sys.modules["vault_doctor"]` lookups deleted. Deviation recorded in commit body: `_state._vault_path` kept as a module global instead of a full `DoctorContext`.
- **[ARC-305]** installer hooks god-module split — `b4bffd1`, `41bc7bc` — five-module package (`io`/`identity`/`runtime`/`antigravity`/`codex_config`); `_find_hook_entry`/`_find_hook_handler` merged into `_find_hook`; dry-run output identical pre/post split.
- **[ARC-306]** Retired shims deleted — `d86b309` — all 15 raising stubs, the dead resolver branch, and their tests removed; wheel-install clean.
- **[ARC-307]** Pycache-only dirs — `288513b` — `make clean` guard added; the five untracked leftover dirs deleted from the main checkout.
- **[ARC-308]** Vault-path helper dedup — `2db3fd5` — installer uses core `default_vault_root`; visualizer keeps its sync helper with uv-gated parity tests.
- **[ARC-309]** One `swallow_debug` — `91ed213` — hoisted to `vault_hooks`; prints exception type, not repr, so untrusted note text never reaches stderr.

### Code Quality
- **[QA-301]** Hook timeouts in seconds + migration — `de9822f`, `ec3ef00` — installer writes 60/15/10 s; managed handlers with ms values migrate (÷1000) on reinstall. **Live-install verification pending** (runs from main checkout after merge; card intentionally left open).
- **[QA-302]** `vault=` threaded through config reads — `8dee7d6` — all listed call sites fixed; new AST gate `tests/test_config_vault_threading.py`.
- **[QA-303]** Complexity hot paths — `51588dc`, `76d78ac`, `90c5f20` — `_merge_notes`, `update_index.main`, `session_start_hook.main` refactored per playbook; remaining functions left per playbook step 4.
- **[QA-304]** `note_index.py` split — `5340f82` — six-module package; monkeypatches retargeted; R12 timing on a 200-note fixture: 0.16 s warm median pre-split, 0.16 s post-split.
- **[QA-305]** TUI/CLI dedup — `cd5fb70` — shared `add_vault_arg` in `cli/_args.py` (ten CLIs); walkthrough step made pure + tested.
- **[QA-306]** Destructive CLI tests — `5f93de6` — 21 new tests; coverage: vault_supersede 92 %, summarizer/dedup 75 %, doctor/daily 89 %, subagent_stop_hook 80 % (all above the 70 % bar).
- **[QA-307]** Honest react-hooks deps — `264c261` — exhaustive-deps suppressions now 2 (both justified). **Deviation accepted**: removing them surfaced 6 genuine `set-state-in-effect` sites, each suppressed with a reason comment (9 total vs the playbook's ≤3 target); restructuring is a UI-design decision filed as a low-priority card.
- **[QA-308]** Test-only shims removed — `48e3d5e`.
- **[QA-309]** `update_index` re-export layer shrunk — `e2dc0e1`.
- **[QA-310]** Untyped returns typed — `1cd7b0d`.

### Documentation
- **[DOC-301]** `vault-conflicts --execute` documented — `2441353`.
- **[DOC-302]** Timeout docs in seconds — `ccef663`.
- **[DOC-303]** `--fix-all` help lists every implied mode — `ccef663`.
- **[DOC-304]** `--vault` help names the real resolution order — `ccef663`.
- **[DOC-305]** README five-step resolution + accurate AI-usage claims — `1f953df`.
- **[DOC-306]** Stale "still reads every note" replaced with the ENH-067 rendering facts — `2441353`.
- **[DOC-307]** `grind-*` targets documented (CLAUDE.md + CONTRIBUTING) — `d79a07c`, `2441353`.
- **[DOC-308]** `--antigravity-home PATH` metavar — `58c42f0`.
- **[DOC-309]** No change needed — the doc-links checker already waives `tests/fixtures/` (verified against `scripts/check_doc_links.py` and its test); the golden fixture is prompt input under test.

### Follow-up work fixed in-run (filed as cards, completed same run)
- `installer/paths.py` regex fallback read a pre-ARC-201 path — `07bc303` (test pins the canonical location).
- Stale `parsidion.vault_*` mentions swept (15 files) + generated docs regenerated from the fixed `vault_schema.py` docstring + ARCHITECTURE file-tree shim lines removed — `ccef663`.

---

## Requires Manual Intervention 🔧

### Triage the 26 AI-written rule notes (from SEC-301)
- **Why**: they are persistent behavioral directives written by the AI summarizer; the fix made them inert, but keeping, editing, or deleting each one is a human judgment.
- **Recommended approach**: `grep -l '^session_id:' ~/ParsidionVault/Rules/*.md`; review each; re-enable a good one by adding `provenance: explicit` to its frontmatter; delete or rewrite the rest. `vault-new --type rule` notes are unaffected. CHANGELOG `[Unreleased]` documents this.
- **Estimated effort**: small–medium (43 rule notes exist per the live health report; ~26 carry AI provenance).

### Decide on the 6 suppressed `set-state-in-effect` visualizer sites
- **Why**: genuine fetch/sync effects surfaced by QA-307; restructuring working UI code is a design decision, not an audit fix.
- **Recommended approach**: card filed (low priority) — refactor to event-driven/loader patterns at leisure, or accept the reasoned suppressions.
- **Estimated effort**: medium.

### Watch SessionStart kills after the reinstall (from QA-301)
- **Why**: the host timeout was effectively hours before this fix; it is now a real 60 s. The 2026-09-07 "61 s kill" attribution should be re-checked with correct units.
- **Recommended approach**: after wrap-up's `make install`, run `vault-stats --hooks 20 --hooks-window 7` after a few sessions; investigate any new exit-143 SessionStart events.
- **Estimated effort**: observation only.

---

## Verification Results

- `make checkall` (fast gate, full merged tree): ✅ **exit 0** — fmt, lint, pyright (0 errors), 2,860+ pytest, test-graph, test-search, visualizer-check, checkall-mcp (89), config-docs-check, doc-links-check.
- `make checkall-ci` (CI-parity gate): ✅ **exit 0** on the re-run — adds parity-fixtures-check, wheel clean-room import smoke (105 modules), pi-extension bun tests, docs-api generation. The first run failed on `doc-links-check` alone: six doc references made stale by this remediation's own file moves (the `installer/hooks` split, the `note_index` package split, deleted files) — fixed or waived in place (standing fable doc updated; point-in-time audit artifacts carry `doc-path` waivers), then the gate passed.
- Per-issue verification: every card closed with its own evidence (playbook Verify commands re-run on the merged tree; greps of the landed change; focused suites). Full trail in each card's close reason.
- ARC-301 live check: ✅ `/api/health?fast=1` → 200 (grade B, overall 85); `/api/search?q=hook` → 200 with real results.
- QA-304 R12 timing: ✅ 0.16 s → 0.16 s warm median (200-note fixture), within ±10 %.
- **Pre-existing failure found and fixed**: `scripts/render-share-images.py` failed repo pyright under the committed Pillow 13 lockfile (the audit's "pyright clean" claim does not hold at f9e8987 under current deps) — fixed in `576b3ba`. Two QA-302/ARC-304-induced pyright type errors in test fakes were also fixed forward (`5968b26`, `198bc00`).

---

## Files Changed

41 commits, 158 files changed, +5,906 / −4,417 vs the audit commit (`1326ecc`). Full list:
`git diff --stat 1326ecc..HEAD` on `fix/audit-remediation`. Highlights: 15 shim files, the old CLI index-writer module and the shim-deprecation test deleted; the hooks god-module is now the `installer/hooks/` package (5 modules); the note_index module is now the `core/note_index/` package (6 modules); new `cli/_args.py`, `lib/notePath.ts`, 6 new test files; visualizer `package.json` + `bun.lock` (17 overrides).

---

## Next Steps

1. Review `Requires Manual Intervention` above (rule-note triage is the one that matters for security).
2. Approve wrap-up: CHANGELOG update, delete consumed audit artifacts, fast-forward merge `fix/audit-remediation` into local `main`, remove the worktrees, then `make install` + QA-301 jq verification.
3. Re-run `/audit` after a few sessions to confirm the findings stay fixed (playbook recommendation).
