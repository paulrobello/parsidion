# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- **omp 19 loads the extension again** — omp replaced the `pi-tui` component API and refuses any extension importing `@mariozechner/pi-tui`, so vault context, recall and transcript capture were all off under omp. The injected-context message is now a plain `{ render(width) }` rows object (`lib/contextRows.ts`) that omp and pi both accept.

## [0.37.0] - 2026-12-07

### Added
- **`vault-rules` CLI (`ENH-070`)** — review, approve, demote and retire the AI-written rule notes that 0.36.0 made inert: `list` shows every rule with its active/inert status, `match "<prompt>"` / `match --path FILE` preview what would fire, `show STEM` inspects one rule, and `approve`/`demote`/`retire --execute` flip a rule's review status and rebuild the target vault's index. Active/inert classification is single-sourced in `core.rule_triggers.rule_status()`, shared by the hook loaders and the CLI.
- **Unmocked runtime-path smoke gate (`ENH-069`)** — `make smoke` (in `make checkall-ci` and a new CI `smoke` job) runs the real external entry points against a disposable vault under a temp `HOME`: the script paths parsidion-mcp and the visualizer hard-code, the MCP `vault_health`/`vault_doctor`/`rebuild_index` tools, the visualizer `/api/search` and `/api/health` routes, and the installer's hook registrations (timeouts must be seconds, 1..600, and hook scripts must exist). It fails on f9e8987, where ARC-301 and QA-301 were both live defects that mocked unit tests missed. `make test` now ignores `tests/smoke`.

### Changed
- **Visualizer fetch effects restructured (QA-307 follow-up)** — all seven `react-hooks/set-state-in-effect` suppressions are gone: the vault-switch overlay is raised by the Toolbar's selection event, the new-note tab opens directly from the creation event (the `pendingOpenStem` effect handoff is deleted), HistoryView resets per-note state during render on note-identity change and raises the diff-loading flag at selection time, UnifiedSearch keys semantic results/errors/loading by query (a keystroke invalidates stale hits by derivation), `useVaultFiles` resets the connection status during render on vault change, and `useNoteContent` flags the externally-modified banner during render on a watcher bump while editing. New render tests cover HistoryView's note-switch reset, UnifiedSearch's query-keyed derivation, and the editing flag.

- **Bounded embeddings-spawn wait (`ENH-071`)** — `update_index.py` replaces the fixed 1-second sleep after spawning the background embeddings run with a bounded wait that returns the moment a fast-failing child dies at import: measured 1.154 s → 0.091 s (12.7×) on the fast-fail path, healthy-spawn path unchanged within noise. The regression test's fast-fail ceiling now derives from `_EMBED_SPAWN_GRACE_S` so it scales with the constant instead of flaking under host load.

### Fixed
- **Multi-vault callers read the vault being acted on (`ENH-072`)** — seven callers that held a resolved vault but still read the default vault's paths/config are fixed (session-start context builder, vault-review, stats dashboard hooks, vault-export note collection, doctor daily notes, search backend/config reads, update-index pid file), and `tests/test_vault_threading_gate.py` fails on any argument-less `resolve_vault()` call outside an allowlist. A cross-vault isolation test proves a `--vault A` run leaves the default vault untouched.

## [0.36.0] - 2026-12-07

Security and data-integrity remediation of the 2026-12-06 audit (33 issues):

### Security
- **Summarizer can no longer create persistent `type: rule` notes (SEC-301)** — the summarizer prompt no longer offers `rule`, `_validate_frontmatter` rejects `type: rule` and any `triggers` key in AI output (including merge rewrites), and rule discovery skips any rule carrying a summarizer `session_id` unless it has `provenance: explicit`. **Existing AI-written rules are now inert until reviewed.** List them with `grep -l '^session_id:' ~/ParsidionVault/Rules/*.md`, then re-enable each one you keep by adding `provenance: explicit` to its frontmatter. Human-authored rules (`vault-new --type rule`, no `session_id`) are unaffected.
- **Visualizer note reads restricted to note paths (SEC-302)** — `GET /api/note` and `/api/note/history` now apply the same note-only path rule as mutations; `config.local.yaml`, `.git/config` and other non-note files return 400 instead of their contents.
- **`claude -p` prompt-AI calls run without tools (SEC-303)** — the backend passes `--tools ""` unconditionally, so untrusted transcript text can never act through Claude Code's permission allowlist even when the minimal-config fallback fails.
- **Visualizer mutations require Content-Length (SEC-304)** — body-carrying requests without it get 411; oversize bodies still get 413; malformed values get 400.
- **Vulnerable transitive JS dependencies overridden (SEC-305)** — 17 `overrides` in the visualizer; `bun audit` went from 1 critical + 9 high to clean.

### Removed
- **15 retired `raise ImportError` shims (ARC-306)** — `parsidion/{vault_common,vault_config,vault_path,vault_fs,vault_index,vault_hooks,vault_adaptive,vault_constants,vault_health,vault_links,vault_metrics,ai_backend,parsight_backend,subproc_util,transcript_reader}.py` no longer ship. Importing a retired `parsidion.<name>` now raises `ModuleNotFoundError` instead of a deprecation `ImportError`; import from `parsidion.core.<name>` (`vault_common` was split across `core.vault_config`/`vault_path`/`vault_fs`/`vault_index`/`vault_hooks`/`vault_adaptive`). The dead `resolve_vault()` branch that warned on a mutated `vault_common.VAULT_ROOT` is also gone.
- **Test-only compat shims (QA-308)** — the `AgentAdapter` property shims and `core.vault_index.find_notes_by_tag` are deleted; use `adapter.install.*` and `query_note_index` instead.

### Fixed
- **MCP `vault_health` and the visualizer's `/api/search` and `/api/health` work again (ARC-301)** — ARC-201 (0.29.0) moved `vault_stats.py` and `vault_search.py` into the `parsidion/` package but left these callers pointing at the old flat paths, so all three failed on every call while mocked tests stayed green. `vault_health` now computes the report in-process via `parsidion.core.vault_health`. The visualizer resolver also probes `parsidion/<name>`, and `runScript` gained an `env` option so the spawned scripts get `PYTHONPATH` set to the scripts root. New un-mocked contract tests cover both. `vault_resolve.py --list` additionally emits `config_path` (the `vaults.yaml` location), pinned against the visualizer's own copy by a parity test (ARC-308).
- **Writer CLIs fail closed on a rejected vault override (ARC-303)** — `update_index.py`, `vault_doctor.py`, `vault-merge`, `vault-new`, `vault-supersede`, `summarize_sessions.py` and `vault-conflicts --execute` now resolve through the new `resolve_vault_for_write()`, which raises `VaultConfigError` (printed as `error: ...`, exit 2) when `CLAUDE_VAULT` or `.claude/vault` is rejected, instead of silently writing the default vault. Hooks keep their fail-open fallback.
- **`update_index.py --full` now maintains `note_variants` (ARC-302)** — the CLI package carried a stale second copy of `_write_note_index_to_db` that never wrote `note_variants`, so a full rebuild left duplicate-stem variant rows behind and diverged from the incremental path. `cli/index/db.py` is deleted and every caller uses the single writer in `parsidion.core.note_index`, which now returns `False` on a `sqlite3.Error` (rolling back) instead of raising.
- **Multi-vault config reads follow the vault being acted on (QA-302)** — `git_commit_vault`, `write_hook_event`, `get_vault_username` and the hook/CLI paths now read the config of the resolved vault instead of the cwd/default vault's, guarded by a new AST gate test.
- **Claude Code hook `timeout` units fixed to seconds (QA-301)** — the installer wrote milliseconds (`60000`/`15000`/`10000`), which Claude Code reads as seconds, so hooks could run for hours before being killed. Fresh installs register 60/15/10 s; reinstalling migrates existing parsidion-managed registrations by dividing by 1000.
- **Documentation synced to the implementation (DOC-301..308)** — README vault-resolution and installer AI-default sections, `vault-conflicts --execute`, doc generation from `note_index` rows, hook timeout units, doctor help text, the operator-only `grind-*` Makefile targets, and every module path left stale by the shim deletions and package splits.
- **`make docs-api` and the Pages deploy work under the SEC-305 overrides** — the blanket `minimatch: ">=11.0.8"` override forced typedoc onto a minimatch whose `Minimatch.prototype.matchOne` is removed, crashing entry-point discovery. typedoc now lives in an isolated `tools/docs-api` tree (own lockfile, minimatch 10.x) instead of visualizer devDependencies, and `make docs-api` self-installs it; the visualizer's `bun audit` stays clean. The root CI typecheck job also gained `import-untyped` suppressions on `cli/search/embeddings.py`'s lazy fastembed imports (the job installs no search extra).

## [0.35.0] - 2026-12-03

Visualizer fixes, branding suite, and living-docs sync:

### Added
- **Branding suite** — knowledge-graph mark (SVG master at `assets/branding/`), favicon/icon suite, PWA manifest + themed metadata with origin-gated OG/Twitter cards, and share-card renders built against a synthetic fixture vault (no private vault data).

### Changed
- **Dependency refresh** — root, `parsidion-mcp`, visualizer, and GitHub Actions action pins.
- **Living docs sync** — 24 documents synced to the implementation, including a regenerated slide-2 architecture infographic (new title, current module names, 13-folder vault, deck-palette SVG master checked in at `assets/branding/vault-architecture-infographic.svg`).
- **Share-card recipe resolves the real vault via the canonical resolver** (ENH-009) — `render-share-images.py` delegates to `vault_resolve.py` instead of hardcoding `~/ParsidionVault`, and unexpected resolver failures raise instead of silently weakening the privacy cross-check.

### Fixed
- **Visualizer graph renders again under sigma 4.0.6** — sigma v4 replaces `styles.nodes` wholesale (dropping the default color/size/label attribute bindings) and flipped `itemSizesReference` to `"positions"`, which composited every node into a canvas-filling `#666` blank stage. Both are re-asserted: `DEFAULT_STYLES.nodes` is spread and `itemSizesReference: 'screen'` restores screen-pixel sizes. The write-only `originalColor` attribute stores are also removed.
- **Semantic-search fallback path repaired** — the hooks' fallback script path and child env were wrong, silently degrading recall to nothing; both fixed (`afba528`).

## [0.34.0] - 2026-11-25

Grok backend context lockdown completed:

### Fixed
- **`grok-cli` minimal-context calls stop ingesting Claude's config** — grok ≥ 1.0.70 grew per-vendor compat suppression, and `_run_grok_prompt` now sets all six `GROK_CLAUDE_*_ENABLED=false` vars under `minimal_context` (the default), closing the hardcoded cross-agent discovery of `~/.claude` that ignored `GROK_HOME` and cwd. Measured on a one-word task with the full lockdown shape (scratch home, clean cwd, tools off, system-prompt override): 30,649 → 17,140 input tokens (−44%) per call, identical output. Pre-1.0.70 grok ignores the unknown vars.

## [0.33.0] - 2026-11-23

Antigravity CLI integration family and doc-link gating:

### Added
- **`make doc-links-check` gate** — `make checkall` fails on high-confidence broken markdown doc links via parsight's link graph; the leg skips cleanly when parsight is unavailable or its index is stale, so CI and catch-up indexing stay green. `tests/fixtures/` sources are excluded and `<!-- doc-path: ... -->` waivers are honored.

### Fixed
- **The Antigravity CLI (`agy`) integration actually works now** — the installer's nested hook-schema entries were silently rejected by agy 1.5.x's parser since the 2026-09 wiring, so no parsidion hook ever fired. Hooks are now written as flat command entries (nested entries remain valid only on PreToolUse/PostToolUse), the native 1.5.x `SessionStart` event injects vault context before the first model call, and `Stop` payloads feed the session-end pipeline. Live-verified end-to-end with real `agy -p` runs.
- **Antigravity sessions summarize instead of dead-lettering** — the summarizer's transcript extraction had no branch for agy 1.5.x records (`USER_EXPLICIT`/`USER_INPUT`, `MODEL`/`PLANNER_RESPONSE`), so every queued agy session preprocessed to zero dialogue and died as `transcript_read` after 3 attempts.

## [0.32.0] - 2026-11-21

Summarizer queue-hygiene family:

### Fixed
- **Active-session queue rows no longer defer forever** — a summarizer row pending longer than 6 hours processes on the next run even while its transcript is hot (17h-invisible-stall class).
- **Unparseable frontmatter blocks are salvaged instead of dead-lettering** — a leading frontmatter block with delimiters present but unparseable content is cut so the synthesizer wraps the body; every refused note is also persisted to `~/.claude/logs/` for diagnosis instead of being lost with the dead letter.
- **`--run-doctor` no longer kills its own doctor leg** — the doctor's per-call AI timeout is derived from the summarizer ceiling (half of it) and the default ceiling rises to 1800s (a real `--fix-all` runs ~13m on a 12k-note vault).
- **Vault hygiene hardening** — project detection, summarizer note/dedup hygiene, doctor checks, merge, and health-scoring fixes pinned by a 519-line regression suite.

## [0.31.0] - 2026-11-17

Vanished-cwd hardening family (rounds 1–3), manifest fix, and gate parity:

### Added
- **`safe_cwd()` in the shared core** — the one helper every hook and CLI funnel uses for process-cwd fallbacks: the cwd, or the home dir when it has vanished.

### Changed
- **`make checkall-ci` now runs the docs-api leg** — the CI-parity gate covers CI's API-reference build job (ARC-206 build check, not a committed snapshot).

### Fixed
- **A worktree deleted mid-session no longer crashes the vault hooks** — session_start degrades to the home dir; session_stop/subagent_stop's session-end pipeline still reads the transcript, updates the daily note and queue; pre_compact still snapshots; user_prompt_submit and pre_tool_use run their recall instead of skipping; the codex/antigravity/pi SessionStart adapter path is covered too. Pinned by subprocess regressions reproducing the deleted-cwd shape.
- **No-cwd `resolve_vault()`/`get_config()` callers no longer raise** on a vanished process cwd, including the empty-cwd-string detonation (`realpath(".")` needs `getcwd()`).
- **Index manifests cleared in emptied folders** — relocating a folder's last note leaves a "(0 notes)" MANIFEST instead of stale entries, in both full and incremental modes.

## [0.30.0] - 2026-11-17

Multi-vault support and incremental indexing (ENH-067/ENH-068, personal-vault work):

### Added
- **Personal vaults** — per-vault taxonomy (`taxonomy.folders` / `default_folder`), multi-vault bootstrap and maintenance; multiple named vaults register in `~/.config/parsidion/vaults.yaml`.
- **Incremental note_index** (ENH-067) — index updates apply per-note on the write paths instead of full rebuilds, and generated docs (CLAUDE.md / TAGS.md / MANIFEST.md) derive from stored rows: end-to-end index runs measured 5.49s → 1.43s on a 16.5k-note vault.
- **SEC-108 injection framing** (ENH-068) — untrusted-content framing added to the prompt templates with a gate that keeps it there.
- **Vault Visualizer launch guide** in the skill.

### Changed
- **Named vaults resolve through the shared resolver everywhere** — `build_graph --vault NAME`, hook vault selection, and the visualizer VaultSelector agree on `vaults.yaml` (whose `default:` now wins over `VAULT_ROOT`).
- **Visualizer seams split** — ReadingPane render extracted into `reading-pane/` subcomponents with a `useNoteEditing` hook; HUDPanel split into `hud/` section components; installer `cli.main` / `install_skill` stage helpers extracted from complexity hotspots.
- **MULTI_VAULT guidance** — account/customer/policy numbers are identifiers, allowed in vault notes (Paul's ruling 2026-11-16); live-auth secrets stay in parvault.

### Fixed
- **session_start hook survives malformed stdin** — whitespace/garbage payloads degrade to an empty payload instead of crashing (crash-storm signature, pinned by tests).
- **note_index backfills after the embeddings child lands** on db-missing runs; `--vault` threads to the embeddings child and leg failures propagate to the exit code.
- **Legacy docs slideshows** — impeccable design findings fixed (gradient text → solid accents, side-tab borders → tinted surfaces, contrast bumps), one all-caps label shortened.

## [0.29.0] - 2026-11-14

Audit remediation (2026-11-13 fable audit, 25 issues — per-issue evidence on the fix-audit board cards; commits 7cd3b6c..60266c6):

### Added
- **`parsidion.*` wheel namespace** — the wheel ships only `parsidion*` packages; the generic top-level `core`/`cli`/`doctor`/`summarizer`/`session_start` names and 49 flat modules no longer install into site-packages, eliminating silent sibling-dependency collisions. Core modules physically moved under `skills/parsidion/scripts/parsidion/` (21 by-path entry scripts stayed at the scripts root, so installed hook command strings are unchanged).
- **Installer hooks unit suite** — dedicated tests for settings.json merge idempotency, foreign-hook preservation, managed-only removal, and SEC-003 command quoting.
- **Default-vault-path parity fixture** — installer and core default-path resolution pinned identical across the input matrix.
- **`yaml_lite` emit→parse round-trip suite** and resolver-memoization spawn-count tests.
- **CI `docs-api` artifact job** — the API reference is generated in CI (SHA-pinned actions) and published to Pages under `/api/` instead of a committed snapshot.

### Changed
- **Flat re-export shims retired** — `vault_common` and the other 14 flat shims now raise a deprecation `ImportError` naming their `parsidion.core.*` replacement (target release 0.29.0); every in-repo consumer migrated to the canonical surface; the CI wheel job asserts each stub raises.
- **`docs/api` snapshot untracked** (gitignored; generated by CI) — the `docs-api-check` drift gate and normalization machinery removed.
- **Shared write-path logic single-homed** — `recall_context.py` owns the retrieval hooks' excerpt/context/settings/cooldown helpers; `_to_shared_payload` lives on the adapter registry; `backup_note` and the note-index SQL have one home each.
- **God files split** — `core/frontmatter.py`, `core/note_index.py`, and `agent_pipeline.py` extracted; `core/vault_index.py` remains the walk + re-export surface.
- **Typed hook config** — retrieval-hook settings coerce malformed values to schema-typed defaults; 18 `# type: ignore[arg-type]` suppressions deleted.
- **Stdlib-only gate extended** to the `summarizer/`, `doctor/`, and `cli/` subpackages (three real violations found and fixed by the extended gate).
- **ruff B904 enabled repo-wide** — four `raise ... from err` fixes.
- **Scratch hygiene** — `.superpowers/` untracked, `.claude/commmands/` typo dir removed, screenshots relocated to `docs/`.

### Fixed
- **Hook command strings are shell-quoted** (SEC-003) — spaced home paths can no longer word-split `uv run` hook commands; unspaced installs produce byte-identical strings.
- **`yaml_lite.dump_scalar` rendered `None` as the string `"None"`** — 44 schema defaults now emit `null`.
- **Template resolution after the namespace move** — `resolve_templates_dir()` sibling depth corrected (three parents, not two); repo-source runs no longer read stale templates from the installed symlink.
- **Untrusted-data framing** added to `summarize-chunk.md` (SEC-001) and `repair-frontmatter.md` (SEC-002).
- **Installer strings** list all eight vault CLIs (DOC-001); `--enable-ai` help matches actual backend/timeout behavior (DOC-002); 14 stale doc module paths fixed and 17 illustrative citations waived with parsight's `doc-path: example` marker (DOC-003).
- **`_get_all_notes_as_results`** routed through the core note-index helpers (single SQL home); grep-path output byte-identical.

## [0.28.0] - 2026-11-11

### Added

- **`/cut-release` slash command** — version bump across `pyproject.toml`, `vault_common.__version__`, and the uv lock, changelog + README updates, the release gate, and the atomic commit, tag, and push in one flow.

### Changed

- **Post-compact snapshots re-inject via SessionStart** — PostCompact hook stdout is never injected into model context (documented Claude Code behavior, doc-verified), so snapshot re-injection moved to the SessionStart `source=compact` path; the Claude Code hook layer and the pi extension both re-inject there now, and the PostCompact hook stays registered for observability logging only.

### Fixed

- **Summarizer frontmatter resilience** — sessions whose transcripts would produce frontmatter-less notes no longer dead-letter: default frontmatter is synthesized from session metadata, and write-gate skip verdicts are bound to actual transcript content instead of backend noise.
- **Visualizer health poll** — the poll built `/api/health&fast=1` without a vault parameter; it now always carries the vault query parameter.
- **Generated indexes keep explicit vault scope** — indexes generated for a non-default vault no longer lose their vault scoping.
- **Installer pi-extension sync** — extension lib modules are enumerated from disk instead of hardcoded, so new extension modules sync without installer edits.

### Dependencies

- Python and visualizer packages refreshed to latest stable; the visualizer migrated to sigma 4 (typedoc snapshot regenerated). TypeScript remains held at ^6.

## [0.27.0] - 2026-10-28

### Added

- **OTLP usage telemetry for the hook layer and vault CLIs** — the real usage path (session hooks, `vault-*` CLIs, `update_index.py`) now pushes one OTLP/HTTP JSON gauge datapoint per event (`parsidion_hook_events` `{hook, project}`, `parsidion_cli_invocations` `{tool}`) so the par-obs Prometheus finally has live `parsidion_*` series; gauges, not counters, because one-shot processes cannot keep counter state — panels count with `count_over_time` (documented in `docs/OBSERVABILITY.md`). New stdlib-only `core/otlp_metrics.py`, config-gated via the new `otlp` section (`enabled` + `endpoint` required; auth headers in `OTEL_EXPORTER_OTLP_HEADERS` syntax, secrets in `config.local.yaml`); pushes run on a daemon thread bounded by `wait_s` so a wedged network costs a hook at most half a second, never a hang. The exporter sends a named `User-Agent` — Cloudflare bot protection rejects the default python-urllib signature with error 1010.

## [0.26.0] - 2026-10-25

### Added

- **Vault sprawl enforcement** — the doctor scan now reports a `TRASH_SIZE` finding once `.trash` exceeds 1,000 files, backed by a new `trash-size` rule; pruning is opt-in via `--prune-trash --trash-retention-days N --execute` and is deliberately never implied by `--fix-all`.
- **Static-only post-merge indexing** — `PARSIDION_STATIC_ONLY=1` (per-invocation: `PARSIDION_STATIC_ONLY=1 git pull`) skips the embeddings step of the vault post-merge hook v3 and update_index's background embed/parsight launches; docs now also cover that `git merge --squash` fires the hook and that it auto-commits generated index files.
- **CI-parity gate** — new `make checkall-ci` adds wheel build + clean-room import smoke (`make wheel-install`), `make parity-fixtures-check`, `make docs-api-check`, and the pi-extension tests (`make pi-extension-check`) to the fast `checkall`.
- **Linked-worktree vault resolution** — `--vault`/`CLAUDE_VAULT` now accept a Git worktree of an already-allowlisted vault, verified reciprocally via the registered root's own `git worktree list` (fail-closed; arbitrary paths still rejected).

### Changed

- **Subfolder AI vetting is batched** — first-word clusters are vetted in calls of ~50 instead of one 45k-char prompt, so default-invocation runs (nightly `--fix-all`) no longer time out at 120s and skip every cluster; a failed batch now skips only its own clusters, and per-cause failure reporting (timeout/disabled/launch/non-zero) is retained per batch.
- **`build_embeddings.py` honors `embeddings.enabled`** — direct runs (notably the vault post-merge hook) on a vault with embeddings disabled now exit early instead of rebuilding the 160MB index; `--force` overrides. `update_index.py` still maintains `note_index`.
- **Summarizer prompt 1.1.0** — generated notes must label rejected/abandoned experiments as such, separate measured evidence from hypothesis, carry causal uncertainty with lowered confidence, and avoid resource-exhaustion claims without trace evidence. The prompt-eval harness now retains full outputs, names failed required patterns, and supports `--case` single-case reruns.
- **Summarizer visibility** — a flushed heartbeat line names the backend and timeout before each in-flight summarize AI call; the links phase is pinned idempotent by tests, and its previously unbounded in-process semantic lookup is diagnosed and queued for bounding.

### Fixed

- `parsight_backend` again detects daemon watcher coverage: the folded `watch` tool (ENH-066) is called with `{"action":"list"}` instead of the retired `list_watched_paths` (which logged `-32602` on every session prompt).
- Doctor strip-prefixes resolves `_run_reindex` through the `vault_doctor` shim so test patches take effect (previously ran a real index-rebuild subprocess; surfaced as a 10s pytest timeout after the dependency refresh).
- The oversized-request embedding-service test no longer flakes on the SEC-018 socket-close race (peer close is treated as the refusal it is).
- parsidion-mcp integration smoke tests run against a registered temp vault instead of walking the live `~/ParsidionVault`.

### Dependencies

- Python: fastembed 0.9.1, Pillow 13.0.0, ruff 0.17.2, fastmcp 4.1.3, and transitive refreshes; manifest floors synced. Held: huggingface-hub <2.0 (fastembed constraint).
- Visualizer: Next 16.4.3, React 19.3.1, happy-dom 21, chokidar 6. Held: TypeScript ^6 (typescript-eslint/typedoc reject 7), sigma 3 (v4 API migration), eslint-config-next 16.3.8 + react-hooks 7.0.1 (7.1.1 lint regressions).
- CI: actions/checkout v7.0.1, astral-sh/setup-uv v10.3.2 (verified SHA), oven-sh/setup-bun v2.2.0 — all latest.

## [0.25.0] - 2026-09-24

### Added

- **Configurable summarizer doctor timeout** — `summarizer.doctor_timeout` is now configurable, defaulting to 600 seconds, so deployments can tune the post-summary doctor stage for their vault size and environment.

### Fixed

- **Installer launchd environment** — the summarizer launchd plist now includes `PATH`, allowing launchd jobs to resolve `claude`, `uv`, `git`, and `parsight` in non-login environments.
- **Vault health and doctor reliability** — `compute_health_report` honors `Path` vault arguments instead of falling back to default vault resolution, and test timestamps are dynamically window-anchored to prevent time-rot in hook-latency checks.

### Changed

- **Installer teardown safety** — tests now protect the live scheduler during pytest cleanup so uninstall fixtures do not touch the user's launchd plist.

## [0.24.1] - 2026-09-11

### Fixed

- **vault_doctor positional note paths** — explicit `notes` positionals are anchored to the vault root instead of the process CWD, so `vault_doctor.py Daily/<note>.md` works from any directory; a positional that does not resolve to a file under the vault exits 1 with a clean, name-naming error instead of a raw `ValueError` traceback.
- **summarizer adaptive tail window** — a byte-bounded tail window (`summarizer.transcript_tail_bytes`, 256 KiB default) that lands entirely inside a telemetry-dense stretch (codex `event_msg`/`token_count`, claude `attachment` records) no longer false-dead-letters the session as `transcript_read`; the window regrows geometrically (4×, capped at 8 MiB) until dialogue is found, with oversized single lines still field-truncated.

## [0.24.0] - 2026-09-08

### Added

- **PreToolUse file-scoped vault recall** — new `pre_tool_use_hook.py` (registered at a 10s timeout) injects vault recall scoped to the file being read or edited, inside SEC-108 untrusted-content framing with fail-open `{}` when nothing matches; also wired into the codex runtime via `install.py connect codex`.
- **Trigger-scoped rule notes** — new `type: rule` notes with a required `triggers` frontmatter list (kebab-case keywords, fnmatch path patterns, or the `always` sentinel). Matched rules lead the injection body on prompt-submit (keyword match against the prompt) and pre-tool-use (pattern match against the file path); non-matching rules are never injected. `vault_doctor` gains a `rule-triggers` check and the visualizer threads the rule type through its TS type lists.
- **Improvement forks** — new `type: fork` notes (What-to-Build / Why / Where) captured by the summarizer into `Forks/` and surfaced at session start for the current project; scaffold with `vault-new --type fork`.
- **Note supersession contract** — `status: superseded` plus `superseded_by` frontmatter retires a wrong-or-replaced note across every retrieval surface (`note_index` status filter, semantic search, session-start and prompt-submit recall, backlink suggestions, graph and analytics) while keeping it on disk for audit. Ship-side: `vault-supersede NOTE REPLACEMENT --execute`, `vault-conflicts --execute` keep-A/keep-B resolution, a doctor rule, and `vault-search --include-superseded` for history queries.
- **`active_vault_scope` (ARC-001)** — explicit `--vault` scoping mechanism routed through conflicts, `build_embeddings`, doctor, merge, export, and review tools; tests migrate from `VAULT_ROOT` constant patches to the public vault channels.

### Fixed

- **SessionStart AI selector budget** — the selector's AI timeout is clamped under the registered hook timeout (50% share, configurable stage timing emitted as `stages_ms`), preventing silent runtime cancellation at the hook deadline.
- **SessionEnd payload drops** — the stop wrapper's suffixed `mktemp` template created literal-name files that EEXIST-collided and dropped session-end payloads; it now uses a plain `mktemp` template.
- **hook latency windowing** — `vault_health` windows `hook_latency` at the hook's last timeout breach instead of an unbounded window.
- **parsight `find_code` cap** — queries are clamped to the daemon's 4096-character boundary instead of failing the whole call.
- **summarizer dead letters** — dead-lettered entries carry the specific `write_note` refusal reason instead of an opaque failure kind.

### Changed

- **Makefile** — adopts the par-grind target conventions (`checkall` composition unchanged).
- **Docs** — reference documentation synced to the current implementation.

## [0.23.3] - 2026-09-04

### Fixed

- **summarizer prompt timeout fallback** — `_DEFAULT_SUMMARIZER_AI_TIMEOUT = 180s` in `summarizer/_state_const.py`, used as the default fallback in `summarizer/pipeline.py` and `summarizer/transcript.py` when `summarizer.ai_timeout` is unset or `None`, preventing large transcripts from prematurely timing out against the 30s hook default into `dead_letters.jsonl`.
- **doctor required-fields tags rule** — aligned `doctor/_state.py:REQUIRED_FIELDS_KNOWLEDGE` with `note_schema.py:68` to include `tags`, ensuring `vault_doctor` flags missing or empty tags on non-daily knowledge notes as `MISSING_FIELD` (Daily notes remain exempt).
- **note_index staleness and disabled embeddings fallback** — `_note_index_enabled` in `core/vault_index.py` now falls back to filesystem walk when `embeddings.enabled` is false (unless `search.use_note_index: true` is explicitly configured) or when `note_index_age()` exceeds `search.max_index_age_seconds` (configurable, default `None`).
- **note_index metadata write decoupling** — removed `embeddings.enabled` guard in `cli/index/db.py:_write_note_index_to_db`, allowing metadata-only `note_index` table writes to keep `embeddings.db` fresh whenever the file exists even if vector generation is disabled.
- **vault path string tolerance in config cache** — `_load_config_cached` in `core/vault_config.py` now explicitly coerces string vault arguments to `Path` objects, preventing `TypeError` on string path arguments.

## [0.23.2] - 2026-09-02

### Fixed

- **pi/omp extension installer** — `scripts/install-pi-extension` and the `disconnect` removal list now ship/remove all six extension files, including `lib/transcript.ts` and `lib/promptRecall.ts`; fresh `connect pi` / `connect omp` installs no longer fail on a missing module.
- **prompt-AI failure logs** — `_log_backend_failure` preserves the stderr *tail* (codex exec echoes the prompt before the terminal error), so `no_result_backend` failures name the failing call instead of hiding it behind a head-truncated snippet.
- **doctor frontmatter list-boundary detection** — `vault_doctor.py`'s frontmatter-syntax scan now reports `STRAY_FM_LIST_ITEM` for an indented `- item` line that trails a closed inline list, a blank/comment line, or any other non-continuation line — matching `parse_frontmatter`'s own list-termination semantics instead of silently accepting orphaned list items. `_auto_fix_stray_list_items` deterministically repairs the immediately-adjacent case (a `- item` line directly following a balanced inline list), preserving any `[[wikilinks]]` found in the stray lines; a blank/comment/non-key line interrupting the sequence is detection-only and still requires manual repair.
- **vault_links wikilink continuation preservation** — `inject_related_links` now recovers `[[wikilinks]]` from an immediately-adjacent malformed indented continuation trailing an inline `related:` list before rewriting the field, instead of silently discarding them.

### Changed

- **Gemini CLI → Antigravity cutover** — replaced the consumer Gemini CLI runtime with the Antigravity adapter (`agy`), using named `PreInvocation`/`Stop` hooks in `~/.gemini/config/hooks.json`, `ephemeralMessage` injection via `injectSteps`, and transcripts under `~/.gemini/antigravity-cli/brain/<conversationId>/.system_generated/logs/`; `GEMINI.md` instructions remain in use. Google shut down Gemini CLI for consumers on 2026-06-18; enterprise licenses are unaffected.
- **summarize-session eval rubric** — the golden-fixture fields `frontmatter_valid` and `related_links_min` are now consumed by the evaluator instead of carried unread (weights: write-gate 25, tags 20, type 15, frontmatter 15, must-mention 15, related links 10). The rubric's frontmatter list parsing now accepts both inline (`[a, b]`) and YAML block-style (`- item`) `tags:`/`related:` shapes — block-style outputs previously scored as empty (golden-set mean 73.1 → 87.5 with the fix).

## [0.23.1] - 2026-08-28

Documentation sync release: every document in `docs/` plus the root `README.md`
and `CLAUDE.md` (17 documents) verified against the current implementation and
corrected where drifted. No code changes.

### Fixed

- **Root `CLAUDE.md`** — four installed agents listed (research-agent, vault-explorer, project-explorer, vault-deduplicator) instead of one; the misattributed `--extension-dir` flag removed from install.py's flags; `vault_new.py` added as the twelfth architecture component.
- **`README.md`** — release highlights refreshed, missing `--omp-home`/`--purge-config` option rows added, module count corrected to ~130.
- **`docs/ARCHITECTURE.md`** — `build_graph.py` data flow corrected in the system diagram (reads `embeddings.db`, writes vault-root `graph.json`); file-layout trees completed (architecture PNG, slideshow walkthroughs, `lib/transcript.ts`).
- **`docs/VISUALIZER.md`** — stale state-surface keys replaced (`fetchNoteContent`, `resolveWikilink`, ~70 keys), force-layout start temperature corrected to `startTemperature` (0.8), `/api/summarize` 409 body documented (ARC-040 shape), file tree completed with 15 missing test files.
- **`docs/EMBEDDINGS.md`** — `open_embeddings_db()` naming, missing 4th vault-resolution step (the `vaults.yaml` top-level `default:` key), legacy `par-mem` backend alias, in-process parsight semantic leg (PRF-101), `--top` 1–1000 bound.
- **`docs/USAGE.md`** — `update_index` graph flags and `vault-review --list/--clear` documented.
- **`docs/PROMPTS.md`** — `frontmatter_valid`/`related_links_min` annotated as fixture fields the evaluator does not read; `note_count` added to detect-conflicts expected fields; `--model-tier` documented.
- **`docs/PARSIGHT.md`** — SessionStart serves parsight queries in-process (PRF-101); the `vault_search.py` subprocess remains only for the embeddings fallback.
- **`docs/PI_EXTENSION.md`** — manual install now includes the fifth required file (`lib/transcript.ts`; `parsidion.ts` imports `./lib/transcript`, so a four-file install fails to load — the installer script still ships four files, tracked on the board).
- **`docs/MULTI_VAULT.md`, `docs/MCP.md`** — the `vault` parameter takes a vault name or a *registered* vault path, not an arbitrary absolute path (SEC-P001 allowlist).
- **`docs/VAULT_SYNC.md`** — `git.auto_commit: false` off-switch noted; corrupted-`embeddings.db` cleanup now globs WAL siblings.
- **`docs/AGENTCHROME.md`** — stale `chrome_path` TOML key replaced with `[launch]` `executable` (verified against agentchrome 1.63.0).
- **`docs/EMBEDDINGS_EVAL.md`** — paragraph-split regex notation (`\n{2,}`), Rich-table-before-files output ordering, 60 s SessionStart timeout wording.
- **`docs/MCP.md`, `docs/AGENT-ADAPTERS.md`, `docs/README.md`** — style-guide callout normalization and stale index-row/precision fixes.

## [0.23.0] - 2026-08-27

Audit remediation cycle plus the ENH-020..024 enhancement wave, AI-backend context
lockdown, and gate-hole fixes. 23 of 25 findings from the 2026-08-26 audit are resolved
(architecture/performance-heavy, security and doc fixes included); 2 remain skipped
pending open backlog decisions. Full report: `AUDIT-REMEDIATION.md` in the merge commit.
2026-08-27 follow-up: both decisions were made ("wire" in both cases) and the two
skipped findings (ARC-105, QA-104) are now resolved too — 25 of 25. See the addendum
in `AUDIT-REMEDIATION.md`.

### Added

- **Managed warm embedding service** (ENH-020) — `embeddings.service_enabled` now drives a supervised lifecycle for `vault_embed_serve` (idle exit, per-connection stall bounds), callers try the warm socket before spawning, and the service gate honours a per-call `-B` backend override.
- **Reverse-link adjacency in `note_index`** (ENH-021) — `incoming_stems` persists the inverted `related` graph at index time so consumers stop deriving it from outgoing links.
- **vec0 ANN table for embeddings search** (ENH-022) — sqlite-vec ANN lookup with exact-scan parity and fallback, wired behind the search extra.
- **SessionStart latency benchmark** (ENH-023) — `make bench-hooks` runs the ENH-023 harness with a budget gate at N=500/5000.
- **AI-backend context lockdown** — `codex_cli.minimal_context` runs `codex exec` against a scratch auth-only `CODEX_HOME` (auto-wiped past 50 MB), `claude_cli.minimal_context` against a scratch `CLAUDE_CONFIG_DIR`, and `grok_cli.minimal_context` against a scratch `GROK_HOME`; codex-cli model tiers default to gpt-5.6-luna/terra. Measured to cut selector-prompt token bloat from cross-agent state discovery.
- **`candidates_ms` stage timing** in SessionStart hook events, and a de-branded select-notes prompt for the AI note selector.
- **Hook event on `git_commit_vault` failure** (ARC-110) — vault git failures surface in `hook_events.log` instead of passing silently.

### Fixed

- **`vaults.yaml` top-level `default:` key honored** — `resolve_vault` branch 4 and the visualizer's server default now resolve the key (vault name or registered path, through the SEC-P001 allowlist), making custom-vault installs (`install.py --vault`) the default without an env var, as ARC-019 always promised. Pinned by 7 new cross-language parity vectors.
- **`render_vaults_yaml` double insert and caller-dict mutation** (QA-104) — the old line-rewriter inserted an entry twice when the name was shadowed by a top-level key and mutated the caller's dict; both fixed and pinned by the structured-model rewrite (33 tests, 8,960-input differential harness).
- **Vault threading through config/DB lookups** (ARC-101) — every hook-path `get_config`/`load_typed_config` call now receives the payload-resolved vault instead of silently re-resolving from process cwd, fixing multi-vault correctness.
- **`load_config` shared-dict cache** (QA-101) — the public function now returns a per-call deep copy; the cached shared dict moved to a private `_load_config_cached`, matching the documented isolation contract.
- **Security hardening** (SEC-201..206) — `parsidion-mcp`'s `vault_write` gates hidden paths and excluded dirs like the read path; grok's tool-disabling flags no longer ride on `minimal_context`; `session_stop_wrapper.sh` creates logs owner-only; slug-collision note merges back up the existing note first; the external adapter loader checks file ownership; parsight subprocess env is narrowed to a minimal allowlist.
- **In-process parsight semantic search** (PRF-101) — SessionStart calls `parsight_search` directly instead of shelling out through `uv run`, cutting a 0.5-8s subprocess tower on every session.
- **Embeddings decay ordering** (ARC-102) — the embeddings search backend now applies decay before sorting/truncating, matching its documented "sorted by score descending" contract.
- **Doctor locking, health dimensions, and dead-letter documentation** (DOC-101..109) — corrected stale claims about a PID-based doctor lock (it's an flock), seven vs. eight health dimensions, dead-letter reason codes, and six missing docstrings.
- **Pi/omp extension never writes 0-byte synthetic session-stop transcripts** — ephemeral omp sessions (`--no-session`) could hand `session_shutdown` a branch that serializes to nothing; the transcript was written anyway as 0 bytes, so those sessions were never summarized (~89 empty transcripts since ~Apr 2026). The `SessionEntry` serialization now lives in `lib/transcript.ts` with a union-pinned regression suite, compaction summaries are included, a `turn_end` snapshot backs up cleared branches, and the hook is skipped when there is no content.
- **Installer honors `XDG_CONFIG_HOME` for `vaults.yaml`** — all four installer-side sites (template creation, install recording, uninstall resolution, `--purge-config` removal) now resolve through the same `get_vaults_config_path()` the runtime resolver uses, instead of a hardcoded `~/.config`.
- **Pi/omp installer file lists** — `lib/scriptRunner.ts` (and now `lib/transcript.ts`) are included in extension installs; the pi extension resolves the default vault as `ParsidionVault` before legacy `ClaudeVault`.
- **Dead-letter arc013 test join race** — the concurrency test's join race is closed and inode-retry exhaustion now warns.

### Changed

- **Installer-side adapter data split into `InstallerSpec`** (ARC-105) — the eleven ENH-006 installer-declarative fields moved off `AgentAdapter` onto a frozen `InstallerSpec` carried as `install` (None for pi/omp); the flat names remain as read-only deprecated compat properties for one release. `runtime_env_value` and `instructions_filename` are now real reads (they previously worked only because their values coincided with the hardcoded ones).
- **Import surface collapsed onto `core/`** (ARC-103) — `session_start/`, `summarizer/`, `cli/`, and `agent_adapter.py` now import via `from core import X` instead of the flat `vault_common`-style shims; the shims themselves remain as the external compatibility surface.
- **`docs-api` scrub ported from Makefile perl to Python** (ARC-104) — `scripts/normalize_docs_api.py` now owns all normalization rules, verified byte-exact against the prior perl output and with a hard failure on an empty needle instead of a silent no-op.
- **Per-run `note_index` snapshot for SessionStart** (PRF-104) — one DB read per hook run instead of one per query, plus a precomputed reverse-link adjacency for graph neighbor lookups.
- **YAML dialects consolidated onto `core/yaml_lite`** (ENH-024) — key/value splitting and quote stripping come from one shared tokenizer used by the config parser, the vaults.yaml reader, and the frontmatter parser.
- **CI gates close two test-coverage holes** — the sqlite_vec-gated search suites now run via `make test-search` (a CI gate had silently skipped every search-extra suite, hiding 6 vacuous decay tests), and the pi-extension CI job runs the full `bun test` suite instead of a single file.
- Documentation synced to the current implementation across all docs, and dependencies plus GitHub Actions updated to latest stable.
- Removed completed audit artifacts after this remediation cycle.

## [0.22.1] - 2026-08-27

Patch release for configurable dead-letter notices in SessionStart context.

### Added

- **Dead-letter notice suppression** — add `session_start_hook.show_dead_letter_notice`, disabled by default, to suppress the dead-letter queue warning while allowing it to be re-enabled per vault.

## [0.22.0] - 2026-08-26

Cross-platform documentation-build reproducibility release. CI now canonicalizes generated API documentation and removes checkout-specific path data, while release artifacts and vault metadata remain deterministic and valid.

### Fixed

- **Deterministic API documentation CI** — sort TypeDoc entry points, scrub machine-path tokens from generated search indexes, canonicalize TypeDoc assets, and make the documentation drift gate independent of checkout paths and filesystem ordering.

### Changed

- Removed completed audit artifacts after the 0.21.0 remediation release.

## [0.21.0] - 2026-08-25

Audit remediation and hardening release. All 93 findings from the 2026-08-23 audit are resolved (security-heavy), the par-mem search backend is renamed to parsight with legacy config aliases, the doctor gains per-rule selection, adaptive context gains time decay, the config reference is now generated from the typed schema and drift-gated in CI, every runtime shares one byte-bounded transcript reader, and `vault-stats --hooks` reports latency percentiles with a SessionStart budget alert.

### Added

- **Per-rule doctor selection** (ENH-015) — `vault_doctor.py --only RULE / --skip RULE` (repeatable, mutually exclusive) select rules by name from the new `--list-rules` catalog (name, kind, risk, description); the flags gate fix modes, scan checks, and the AI repair stage, and every scan ends with a per-rule found/fixed/skipped report.
- **Adaptive-context time decay** (ENH-016) — `adaptive_context.decay_days` (default 30) implements half-life decay of usefulness scores, so stale notes derank even when unused rather than only when clicked through.
- **Generated config reference** (ENH-017) — `docs/generated/config-reference.md` is generated from `core/vault_schema.py` by `scripts/gen_config_docs.py`; `make config-docs-check` fails CI when the committed reference drifts from the schema.
- **One byte-bounded transcript reader** (ENH-018) — every runtime (hooks, adapters, summarizer) reads transcript tails through `core/transcript_reader.py`, bounded by bytes with huge-line chunking, so a single multi-megabyte JSONL line can no longer blow the tail budget.
- **Hook latency percentiles** (ENH-019) — `vault-stats --hooks N --hooks-window D` renders a per-hook count/p50/p95/max/timeout table plus a SessionStart budget warning; feeds the `hook_latency` health component.

### Fixed

- `spawn_background_index` now launches with `--no-wait` and skips the manual index entirely when the parsight daemon watcher already covers the vault (root cause of the orphaned stuck par-mem index processes and writer contention).
- `summarize_sessions.py --retry-dead-letters` skips records whose transcript no longer exists instead of re-queueing un-summarizable entries.
- `vault-stats` mode dispatch (`_selected_mode` returned the first mode for every invocation) and an `IndexError` on a 0-byte `embeddings.db` with no `note_index` table.
- `--migrate-subfolders` and `--strip-prefixes` now rewrite plain-path body references (`Patterns/foo.md`), not just wikilinks, so moves no longer leave stale links behind.

### Security

- **2026-08-23 audit remediation** — all 93 findings from the 2026-08-23 audit resolved (0 Critical / 19 High / 34 Medium / 40 Low; details in `AUDIT-REMEDIATION.md`). Highlights: DNS-rebinding-to-RCE chain in the visualizer closed (Host allowlist + note-only mutation paths on `/api/note`); pi/omp extension no longer resolves hook scripts from a cwd-relative sibling; `atomic_write_text` uses `O_EXCL|O_NOFOLLOW`; config-sourced binaries and API endpoints ownership-checked; `anthropic_env` network keys honored only from `config.local.yaml` or an untracked `config.yaml`; MCP `vault_read` restricted to notes; GitHub Actions pinned to SHAs; 17 further hardening items.

### Changed

- **par-mem renamed to parsight** — the search backend, config section (`parsight`), `parsight.binary` config key, and `parsight_backend` module are renamed, with legacy aliases (`par_mem` config section/backends) so deployed vault configs keep working; visualizer, MCP tools, tests, and docs updated.
- **Unified session-end pipeline** (ARC-002) — `session_stop_hook.py` is now a shim over `agent_adapter.run_session_end`; Codex/Gemini/omp gain config-gated AI classification and auto-summarize; every runtime uses one byte-bounded transcript reader.
- **Wheel manifest complete** (ARC-003) — non-editable installs no longer ship three broken console scripts; CI imports every script target and package from the built wheel.
- **Python floor raised to 3.13** (ARC-009); ruff target `py313`.
- **Single frontmatter emitter** (ARC-005) with a Python+TypeScript parity fixture; **single index-rebuild launcher** (ARC-004); `ai_backend`/`parmem_backend` moved under `core/` (ARC-006); typed config defaults on the schema (ARC-007); `install.py` decomposed into `installer/plan.py` + `installer/cli.py` (ARC-008).
- **Doctor pipeline refactored** (QA-005) — `DoctorOptions`/`ScanContext`/rule registry; `run_scan_and_repair` complexity 31→12 with byte-identical dry-run output.
- **Deterministic test gate** (QA-001) — the doctor e2e suite no longer flakes under coverage; 1599 tests green.
- **`docs/api` regenerated and made checkout-path-invariant** (DOC-003) — typedoc `gitRevision: main`, new `docs-api-checks` CI job, `docs/api` excluded from par-mem.
- Documentation synced across README/CLAUDE.md/docs for grok-cli, config keys, 60 s hook timeouts, `--fix-all`, and the omp runtime (DOC-001..027).

## [0.20.0] - 2026-08-20

Grok Build CLI backend release. The prompt-AI layer gains a third backend (`grok-cli`, grok-4.6), both CLI backends now run hermetically (no CLAUDE.md/AGENTS.md/skill-catalog ingestion), the AI selector's candidate pool is ranked and pruned Python-side, and every runtime gives the SessionStart hook the same 60 s budget.

### Added

- **grok-cli prompt AI backend** — `ai.backend: grok-cli` (also auto-resolved from `PARSIDION_RUNTIME=grok`). Single-turn prompts run via `grok --prompt-file <tmp> --verbatim -m <model>` (prompt on file, never argv — SEC-123 parity) using the CLI's own OAuth login; grok-4.6 headless measures 8–40 s per prompt, so `grok_cli.timeout` defaults to 120 s. New `grok_cli` config section (`command`, `timeout`, `minimal_context`, `system_prompt`); `ai_models.grok.{small,large}` default to `grok-4.6`. Binary resolution shares the SEC-117 gate with codex (`_resolve_configured_binary`).
- **Minimal-context mode for claude-cli and grok-cli** (`claude_cli.minimal_context` / `grok_cli.minimal_context`, default true). Verified live: grok appends every `CLAUDE.md`/`AGENTS.md` found from repo root to cwd plus its full skill catalog to the system prompt (injected instructions leaked verbatim into replies), and `--system-prompt-override` alone does **not** stop project-doc ingestion — so minimal mode also runs from an empty non-git scratch cwd (`--cwd` for grok, process cwd for claude) and, for grok, disables tools/subagents/web search. Claude's `--bare` was rejected for this purpose (it forbids OAuth/keychain auth). Both prompts are configurable via `<backend>_cli.system_prompt`.
- **Ranked + pruned AI-selector candidate pool** — `_build_candidates` now scores candidates Python-side (project match 30 > graph adjacency to project seeds 15 > adaptive usefulness ≤10 > recency ≤10 over a 10-day linear window > hubness ≤5, ties to newer mtime then path — deterministic, no embeddings) and caps the pool at `session_start_hook.ai_candidates_max` (default 48, `0` = unlimited ranked). Previously the pool was unordered and `_select_context_with_ai` embedded whichever prefix fit the 8000-char budget — on a 15k-note vault the selector saw an arbitrary prefix of 839 candidates. Live: pool 839 → 48 ranked in 0.56 s.
- **`claude_cli` config section** (`minimal_context`, `system_prompt`, `timeout`) and `ai_models.grok` in the typed config schema (golden snapshot 18 → 20 sections).

### Fixed

- **omp/pi "SessionStart hook exited with code 143"** — the extension killed `session_start_hook.py` at 12 s while the hook's documented worst case (AI selection + semantic blend + startup) is ~37 s; the fire-and-forget kill discarded all vault context. The AI cooldown stamp is now written after *any* completed backend attempt (success or failure), so a slow/hung backend rate-limits itself instead of re-paying the full `ai_timeout` on every session start.

### Changed

- **All SessionStart hook timeouts unified at 60 s** — Claude Code (`installer.paths._HOOK_OPTIONS`, applied to new registrations *and* existing lower-valued handlers on reinstall — legacy 10 s installs are raised automatically), gemini adapter (`entry_timeout` 10 s → 60 s), omp/pi extension (`HOOK_TIMEOUT_SESSION_START_MS`; was 12 s before 0.20.0). Codex already ran 60 s. The ARC-025 `--enable-ai-mode` 30 s special case is superseded and removed; `--enable-ai-mode` only drives the vault-config half now.

## [0.19.0] - 2026-08-19

### Added

- **omp (oh my pi) runtime support** — `install.py connect omp` / `disconnect omp`. omp is an extension-only runtime like pi: it reuses the same TypeScript extension source (`extensions/pi/parsidion/`), installed into `$PI_CONFIG_DIR/agent/extensions` (default `~/.omp/agent/extensions`; `--omp-home` overrides). Verified against omp 17.3.8: its extension loader resolves the extension's `@mariozechner/*` imports, emits every lifecycle event the extension binds (`session_start`, `before_agent_start`, `session_before_compact`, `session_compact`, `turn_end`, `session_shutdown`), and a headless run wrote a `SessionStart` event to `hook_events.log` with vault context injected. omp's task tool emits no `subagent:result` custom messages, so subagent-transcript capture is a graceful no-op there. `scripts/install-pi-extension` gained `--agent-name` so the post-install hint names the right runtime.

## [0.18.0] - 2026-08-12

Vault-doctor auto-repair release. Two malformed-frontmatter shapes that 0.17.0 taught the doctor to *detect* but deliberately left for a human (`NESTED_FM_KEY` and `SCALAR_LIST_FIELD`) are now repaired deterministically; and the prefix-subfolder migration no longer mangles compound slugs.

### Added
- **Deterministic frontmatter repair** — `NESTED_FM_KEY` (the `metadata:` mapping-wrapper shape) and `SCALAR_LIST_FIELD` (scalar `tags`/`sources`/`related`) now have Python-only repairs in a new orchestrator pre-pass that runs before issue classification. The doctor fixes them instead of leaving them for a human, with no AI backend call. The wrapper fix is byte-equivalent (`parse_frontmatter` already flattens indented keys to top level, so the rewrite just matches the parser's interpretation); a child key that duplicates a top-level key is dropped. Both codes stay in `DETECTION_ONLY_CODES` — the AI path is still never turned loose on structurally broken frontmatter.

### Fixed
- **Prefix-subfolder migration no longer mangles compound slugs** — first-word clustering plus the prompt-AI generic-word filter accepted common modifier prefixes (`client`, `code`, `env`, `id`, `admin`, `asset`) as "subjects", so `--fix-all` split compounds (`client-side-x` → `client/side-x`, `code-quality-x` → `code/quality-x`, `env-var-x` → `env/var-x`) and re-mangled the same notes on every run. A deterministic denylist (`_GENERIC_PREFIX_DENYLIST`) now blocks generic modifier / common-abbreviation prefixes before the AI filter, in both `find_prefix_clusters` and `find_subfolder_candidates`. Real subjects are coined / proper-noun terms (`serde`, `redis`, `extractor`, `token`, `ttl`, `subprocess`) and pass untouched; the AI filter still gates novel prefixes.

## [0.17.0] - 2026-08-11

Vault-doctor integrity release. Five malformed-frontmatter shapes that `parse_frontmatter` silently mis-read — and that the scan therefore reported as clean — are now detected; the backlink writer no longer appends a duplicate `related:` key; and broken-wikilink repair no longer substitutes a daily journal note for a real target. 85 notes in the reference vault were repaired as a result, recovering 50 tags that had been collapsed into unsearchable strings.

### Added
- **Frontmatter-syntax checks** — five new issue codes read the raw frontmatter text, the only place these defects are still visible: `NESTED_FM_KEY` (indented mapping key, previously a stderr warning only), `UNTERMINATED_FM_LIST` (inline list opened with `[` but never closed, stored as the scalar `[`), `ORPHAN_FM_BRACKET` (stray `]` as the first body line), `SCALAR_LIST_FIELD` (`tags`/`related`/`sources` holding a bare scalar, which collapses to one string), and `DUPLICATE_FM_KEY` (same top-level key twice; the parser is last-wins). Measured over 7951 notes: 56 `SCALAR_LIST_FIELD` (45 of them `tags`, so those notes contributed nothing to `TAGS.md` and were unfindable by tag), 35 `DUPLICATE_FM_KEY`, 3 `ORPHAN_FM_BRACKET`. The checks mirror the parser's own state machine (block scalars, block sequences) so supported shapes stay silent.
- **`--retry-dead-letters`** — re-queues retryable dead-lettered sessions into the pending queue, removing them from `dead_letters.jsonl` first so `_dead_lettered_ids` no longer feeds them straight back to `_early_gate`. Pairs with `--reason` / `--min-age-days` / `--max-count`. Most `no_result` dead-letters are transient and succeed on a later attempt; the 3-strike graveyard was losing them permanently.

### Changed
- **`no_result` dead-letters are disambiguated** — the opaque kind splits into `no_result_timeout` / `no_result_empty` / `no_result_backend`, so the retry filter can target a specific cause.
- **Frontmatter-syntax codes are detection-only** — none are in `REPAIRABLE_CODES`; the AI repair path is deliberately not turned loose on structurally broken frontmatter.

### Fixed
- **`inject_related_links` no longer appends a duplicate `related:` key** — `_RELATED_FIELD_RE` required the line to end right after an optional `[...]`, so two shapes present in the vault never matched and fell through to the append branch: the daily-note template placeholder (which carried a trailing `#` comment) and a bare scalar value. 35 notes accumulated duplicate top-level keys; `parse_frontmatter` is last-wins, so the data stayed correct and nothing surfaced it. Replaced with a line-scan (`_related_field_spans` / `_replace_related_field`) recognising all seven shapes — clean inline, trailing comment, scalar, block sequence, bare key, empty inline, and an inline list wrapped across lines — that stops at the next top-level key so a malformed field cannot swallow the fields below it, rewrites the first field in place, and drops any others so an already-duplicated note is healed rather than grown. The generating trailing comment is gone from `templates/daily.md`.
- **Broken-wikilink repair no longer substitutes a daily note** — `_find_link_replacement`'s semantic `vault-search` fallback ranked journal pages highest for a link that is really a project name (`[[par-rt-db]]`, `[[fix-audit-remediation]]`), and its only success test was "does it resolve". One `--fix-all` run rewrote all four of its repairs to `[[10-probello]]`, `[[30-probello]]`, `[[29-probello]]`, `[[08-probello]]`, after which the re-scan reported the notes clean so nothing surfaced the downgrade. `Daily/` notes are now skipped in the semantic fallback and in `_find_semantic_candidates`; an explicit exact link to a daily note still resolves. The repair prefers dropping an unreplaceable link over substituting a loosely-related one, and `BROKEN_WIKILINK` now qualifies for a candidate list (a broken-link-only note previously got an empty list while still being told every link must resolve, so the model invented a target it could guess from the note's own `date:`).
- **Doctor repairs commit themselves** — the repair phase now commits under a message naming the repair. The reindex that follows stages only `CLAUDE.md`/`TAGS.md`/`MANIFEST.md`, so repaired notes previously sat uncommitted until an unrelated later hook swept them into a `chore(vault): session notes` commit that never mentioned them.
- **Detection-only defects keep re-reporting** — `should_skip` treats state status `skipped` as permanent (unlike `ok`, which expires after `STATE_STALE_DAYS`), so a note whose only issues were the new codes would be announced on one run and hidden forever after. Such notes are now left out of `doctor_state.json` entirely.
- **Misleading `--run-doctor` help string** — it claimed the doctor ran "before summarizing" in terms that overstated the coupling.

## [0.16.1] - 2026-08-08

Session-start semantic search is decoupled from the local `embeddings.db`: under `search.backend: par-mem` the retrieval path no longer silently no-op'd when the local fastembed DB was absent or deleted — the gate is now the configured backend, so par-mem serves retrieval without it.

### Fixed
- **Session-start semantic search no longer depends on the local `embeddings.db`** — `_run_semantic_search` and its caller `_select_seed_notes` gated `vault_search` on the local fastembed DB existing, so under `search.backend: par-mem` the par-mem retrieval path still silently no-op'd when the DB was absent or deleted. The gate is now the configured backend: `embeddings.db` is required only for the local-embeddings path (an explicit `embeddings` backend, or `auto` when par-mem is unavailable). par-mem serves retrieval without it, so removing the now-unused `embeddings.db` is safe.

## [0.16.0] - 2026-08-02

Vault memory-capture and persistence hardening: the summarizer no longer silently drops valuable sessions to a single stochastic write-gate skip, and vault git auto-commit self-heals from stale locks (the root causes of a 4-day commit stall, fixed). Plus the visualizer `Home` container decomposition finishes and a `GraphCanvas` interactions hook lands.

### Added
- **Stale `.git/index.lock` self-heal** — `git_commit_vault` detects and clears a lock left by a killed git process before staging, only when it is older than 300 s and no live process holds it (best-effort `lsof` cross-check). A stale lock had silently blocked every vault commit for days.
- **`GraphCanvas` interactions hook** (`QA-008`) — right-click context-menu actions, path-finding, and the toast banner extracted into `useGraphCanvasInteractions`; `GraphCanvas.tsx` 706 → 618 LOC.
- **Visualizer SSE route integration tests** (`ENH-012`) — end-to-end coverage for the `vault/events` Server-Sent-Events stream (open connection → write a note → assert a `file:created` frame arrives; abort → assert no further frame, proving the chokidar watcher is released) and ETag/304 + content-change cases for the `graph` route, via a shared `readNextSSEData` helper. Routes unchanged; 258 visualizer tests pass.

### Changed
- **Visualizer `Home` container triad complete** (`ARC-008`) — `ReadingPanePanel` extracted as the third sibling container (after `GraphPanel`/`SidebarPanel`), prop-drilled to match them; `Home` 382 → 373 LOC. The audit's suggested context/provider lift was judged unnecessary (`noteRefreshTrigger` threads cleanly as a single integer prop).

### Fixed
- **Summarizer no longer loses sessions to a single write-gate skip** — the write-gate decision is stochastic on borderline sessions (a session dead-lettered "skip" produced a high-quality note when re-evaluated with identical input), but a skip was made permanently sticky on the first decision, silently dropping valuable sessions. Skips now get a retry budget: re-queued (bumping a `skips` counter) up to `_MAX_SKIPS` (2) before sticky dead-lettering, mirroring the failure retry path.
- **Vault git auto-commit stall** — `git_commit_vault` exited 1 on its `:(exclude)config.yaml` pathspec because `config.yaml` is gitignored (the installer default), so it silently bailed before committing. The exclude is now emitted only when `config.yaml` is not already gitignored (checked via `git check-ignore`); secrets stay protected either way.
- **Misleading session-start warning** — "dead-lettered after repeated failures" overstated it (~78% of dead-letters are write-gate skips, many at 0 attempts); reworded to "(write-gate skips or failed summarization)".

## [0.15.0] - 2026-07-31

The ENH-001…008 enhancement backlog ships — a ~3× smaller `graph.json`, incremental graph rebuilds, an opt-in persistent embedding service, a DB-first metadata read path, shared Python↔TypeScript parity fixtures, a documented agent-adapter registry, a composite vault-health score, and externalized versioned prompts with a full eval harness. Plus a determinism fix for par-mem body-link enrichment.

### Added
- **Graph: cap semantic edges per node (top-K nearest neighbours)** (`ENH-001`) — `build_graph.py` keeps each note's strongest 15 neighbours (configurable via `--max-neighbors`; `0` restores all-pairs) instead of emitting every pair above the floor, cutting the live vault's `graph.json` from 47.5 MB / 376k edges to ~15.6 MB / 110k edges (mean degree 67.6 → 15.8) while preserving every `[[wikilink]]` edge.
- **Incremental graph generation** (`ENH-002`) — `--incremental` recomputes only notes whose mtime changed since `meta.generated` (a `schema_version` forces a full rebuild on format change), making freshness cheap enough to default on.
- **Persistent embedding service** (`ENH-003`) — an opt-in AF_UNIX daemon (`embeddings.service_enabled`) lets short-lived `vault_search` callers share one warm ~67 MB ONNX model instead of each cold-loading it; an in-process embedding cache is shared across the summarizer's dedup/backlink calls.
- **`note_index` as the metadata read path** (`ENH-004`) — `find_notes_by_project/tag/type/recent` are now DB-first (walk fallback retained for mutation paths), removing the class of walk-vs-DB disagreement.
- **Shared Python↔TypeScript parity fixtures** (`ENH-005`) — vault-resolution vectors and the `graph.json` JSON Schema are emitted from the Python side and consumed by both test suites, so cross-language drift becomes a CI failure (`make parity-fixtures-check`).
- **`AgentAdapter` registry** (`ENH-006`) — a documented, data-only extension point (claude/codex/gemini/pi + opt-in external drop-ins) drives `connect`/`disconnect` and the installer's merge/remove; the five codex/gemini hook shims collapse onto one parameterized module.
- **`vault-stats --health` composite score** (`ENH-007`) — one 0–100 vault-health grade with per-dimension grades and next actions; the default output of bare `vault-stats`.
- **Externalized versioned prompts + eval harness** (`ENH-008`) — the six prompts live as templates under `templates/prompts/` with a strict variable contract (`prompt_templates.render`), and `tools/eval/prompt_eval_run.py` scores all six against golden cases via a per-prompt evaluator dispatch (render/parse/score; no AI billed by the test suite).

### Changed
- **Prompt-eval harness is per-prompt** — the driver dispatches over `tools/eval/evaluators/` (one module per prompt); each prompt has its own output shape and rubric rather than the former note-specific monolith.
- **Documentation synced** — ARCHITECTURE, MCP, PROMPTS, VISUALIZER, EMBEDDINGS, EMBEDDINGS_EVAL, AGENT-ADAPTERS, MCPL, README, VAULT_SYNC reconciled to the current implementation.

### Fixed
- **par-mem body-link enrichment is now deterministic** — `build_graph.py` gates the enrichment on a fresh index (`parmem_backend.vault_index_fresh`) and records the outcome in `meta.parmem_body_status`, so a stale / mid-catch-up index no longer makes two builds over identical input diverge (0 then 234 body-links seconds apart).
- **`note_index` str-tolerance** — consistent type coercion across the read-path surface.

## [0.14.0] - 2026-07-30

### Security
- **Next.js 16.2.10 → 16.2.11** (`8e5d549`) — visualizer dependency bump tracking the upstream security release.
- **Audit remediation (SEC-101…132)** — closed a remote-code-execution path in the vault git `post-merge` hook (`--no-project` now on every `uv run`; stale `parsidion-cc` hooks now regenerate instead of being skipped); made the visualizer no longer expose unauthenticated vault read/write to the LAN (token enforced on every route, server bound to loopback); reverted the shipped config template's default AI endpoint to Anthropic (was a third-party gateway); and hardened `~/.claude/settings.json` handling (bail on parse error instead of reset-to-`{}`; atomic write + `.bak`), vault `.gitignore` (globs so `.bak`/`conflicts/` are covered), filesystem permissions (0600 on the queue/logs/configs, 0700 on the vault root + logs dir), injected-note untrusted-content framing, subprocess argv/`codex_cli` injection guards, symlink-escape prevention in vault walks, and ~15 lower-severity items. The shipped config template no longer routes nightly summarization to a third-party endpoint.

### Fixed
- **`make checkall` no longer rewrites source files** (`ARC-006`) — the `parsidion-mcp` gate now uses non-mutating `fmt-check`/`lint`, so the project's own verification command can be run read-only (unblocking every fix that follows).
- **Non-editable installs import cleanly** (`ARC-001`) — the 7 modules omitted from `[tool.setuptools] py-modules` are now declared; a clean-room `pip install` of the wheel imports `vault_common`/`vault_search`/`vault_links`/`ai_backend` successfully (CI smoke test added).
- **Visualizer note writes no longer target the wrong vault** (`ARC-002`) — POST/PUT now read the vault from the request body as well as the query string, eliminating a silent cross-vault overwrite path.
- **`disconnect codex|gemini` no longer tears down shared infrastructure** (`ARC-003`) — the nightly summarizer schedule, the vault `post-merge` hook, and `vaults.yaml` are now preserved unless the full Claude uninstall runs (and `vaults.yaml` needs an explicit `--purge-config`).
- **Summarizer correctness** (`ARC-010/012/013/027/030`) — the `knowledge` note type is now writable; one raising session no longer cancels its siblings via the task group; dead-letter pruning is lock-safe; non-retryable failures dead-letter on attempt 1 instead of burning 3 AI calls; `--no-project`/`--vault` are forwarded to spawned subprocesses so the index stops going stale / backlinks stop hitting the wrong vault.
- **Custom `--vault` installs are now persisted** (`ARC-019`) — written to `~/.config/parsidion/vaults.yaml` so installed hooks resolve the chosen vault instead of silently falling back to the default.
- **Visualizer performance/robustness** (`ARC-015/036/039/040/041`) — the 47.5 MB `graph.json` is streamed with an mtime ETag (304 on match) plus a delta endpoint; git subprocesses are bounded (timeout/abort/stderr cap); SSE has a cancel handler + keepalive; conflicts return a consistent HTTP 409; server-only modules carry `import 'server-only'`.
- **`vault_doctor --fix-all`** adds a permission-repair pass (0600/0700) and writes generated index files atomically; `vault-merge` writes atomically and inlines note bodies instead of handing a child agent filesystem access.
- **Lifecycle hooks** bound transcript reads by bytes (not just lines) and re-add the transcript-path allowlist.
- Numerous documentation corrections across `CLAUDE.md`, `README.md`, `docs/`, `SECURITY.md`, and `CONTRIBUTING.md` (`DOC-001…040`) — phantom flags, dead symbol references, reversed behavior descriptions, and stale signatures fixed against the current code.

### Added
- **Tests** — Python suite grew 840 → 1010 and the visualizer suite 60 → 226: first-ever coverage for the `SubagentStop`/`PostCompact` lifecycle hooks, every visualizer API route, the vault path-traversal guards (`vaultResolver`), the `vault-review` destructive paths, and a per-route auth-enforcement test that prevents a new route from forgetting its guards.
- **Shared modules** — `agent_adapter` registry (the 5 codex/gemini agent-extension hooks collapse to thin shims and now emit hook events), `subproc_util.run_with_pgkill` (one process-group-kill implementation shared by the Claude and Codex backends), async `findNote` (de-triplicated across note routes), a bounded `runScript` helper, and an extracted Brandes-betweenness utility.

### Changed
- **par-mem flagged as coming soon across docs** (`66c06f5`) — the README, hook reference, and visualizer docs now state plainly that par-mem itself is not yet publicly available. The integration is ready in parsidion and activates once par-mem ships; parsidion works fully without it.
- **Config schema reconciled** (`ARC-011`) — the six keys the code genuinely reads are now declared in `_CONFIG_SCHEMA` (eliminating six spurious validation warnings at every session start); the `ai`/`ai_models`/`codex_cli` backend-selection sections are documented in the shipped template.

## [0.13.0] - 2026-07-24

### Added
- **Optional par-mem code-memory search backend** — vault semantic search can now be served by [par-mem](docs/PARSIGHT.md) (renamed parsight in 0.21.0), a local Rust code-memory daemon, instead of the local embeddings-only cosine search. _(par-mem itself is not yet publicly available — coming soon; the integration is ready in parsidion and activates once par-mem ships, with silent embeddings fallback until then.)_ `search.backend` selects `auto` (par-mem when available and indexed, silent fallback to embeddings — the default), `par-mem` (par-mem only, no fallback), `embeddings` (today's path unconditionally), or `none`; a new `par_mem:` config section (`enabled`/`binary`/`timeout_s`) and a `vault-search --backend/-B` flag control it per query. par-mem absent means parsidion behaves byte-for-byte as before.
- **Hybrid BM25+vector+graph vault search** — when routed to par-mem, queries hit its always-on daemon (MCP over HTTP) instead of the local `embeddings.db` cosine index, and results are enriched from `note_index` and re-scored with parsidion's existing temporal decay.
- **par-mem freshness triggers** — `update_index.py`/`rebuild_index()` kick a detached background `par-mem index` on every rebuild, and the SessionStart/SessionEnd hooks hold/release a live `par-mem watch` on the vault, so the par-mem-side index tracks vault edits without manual intervention.
- **vault-explorer code-memory bridge** — the agent now also consults par-mem's code graph (`par-mem find-code`/`find-symbol`) for code-shaped questions, merging hits into its `## Answer`/`## Sources` response alongside vault notes.
- **parsidion-mcp `code_search` tool** — exposes the par-mem code-memory bridge to Claude Desktop and other MCP clients, with backend-aware pre-checks that raise a clear error instead of degrading silently (MCP callers can choose another tool).
- **docs/PARSIGHT.md** — the full integration guide (renamed from `docs/PAR-MEM.md` in 0.21.0): configuration, requirements, score semantics, degradation matrix, index freshness, and troubleshooting.
- **graph.json body-link enrichment** — `build_graph.py` merges par-mem's in-body doc links (`par-mem doc-links`) into wiki edges when the integration is enabled; `--no-parmem` opts out.
- Visualizer: semantic vault search behind the `?` search prefix (`GET /api/search` → `vault_search.py`, par-mem backend with embeddings fallback), Linked Notes section in the reading pane (wiki-edge neighbors incl. par-mem body links), `body links` HUD stat from `meta.parmem_body_links`, and a `make visualizer-check` gate (tsc + eslint + bun test) wired into `make checkall`.
- **Configurable dead-letter retention** — `dead_letters.jsonl` no longer grows without bound: write-gate-skipped sessions are now sticky (a stop-hook re-queue is caught by the `_DEAD` guard), so every transient session was retained forever. A new `summarizer.dead_letter_retention_days` config (default `7`; `<=0` disables) prunes entries older than N days once per summarizer run.

### Fixed
- **Summarizer chunk explosion on huge-line transcripts** — large codex subagent transcripts with few-but-huge lines (e.g. a 9.2 MB rollout across 339 lines) bypassed `transcript_tail_lines` and produced hundreds of hierarchical chunks, timing out the AI backend ("no result") and dead-lettering the session after 3 attempts. A new `transcript_tail_bytes` config (default `262144`) bounds the raw tail by bytes (`read_last_n_lines` drops oldest lines until the budget is met, always keeping the most recent line), collapsing ~325 chunks to ~10 on the worst case.
- **vault-doctor flagged fenced/inline code as broken wikilinks** — the `BROKEN_WIKILINK` scanner ran over the entire document including code blocks, so legitimate config syntax (TOML array-of-tables like `[[bin]]`, `[[keys.command]]`) was reported as broken links — 11 false-positive warnings and 3 spurious repair "failures" every run. It now scans only text outside protected regions, sharing the `vault_links._iter_unprotected_spans` tracker so the scanner and the migration rewriter never disagree about what counts as a link.
- **Dangling wikilinks, in-flight transcripts, and sticky dead-letters** — three recurring queue/link-hygiene fixes: (1) a post-write validator strips `[[link]]` wikilinks the summarizer backend invents that resolve to no vault note (the recurring `[[<project>]]` "hub" link that mirrors the `project` field but points at nothing), dropping them from `related:` and reducing body links to display text outside code; (2) a transcript whose mtime is within a 120 s grace window is treated as still being written and deferred to a later run, stopping racy partial notes from resumed/long-lived sessions; (3) write-gate-skipped sessions are now recorded in `dead_letters.jsonl` so a stop-hook re-queue is caught by a new `_DEAD` guard instead of re-billing an AI call to re-evaluate a session already judged transient.
- **Vault auto-commit clobbered unrelated staged changes** — committing vault writes staged and committed changes that were already staged for an unrelated reason; it now preserves unrelated staged work.

### Changed
- **Documentation synced to the implementation** — `CLAUDE.md`, `README.md`, and the `docs/` set were verified against the codebase: corrected vault path defaults (`~/ParsidionVault/` with legacy `~/ClaudeVault/` fallback), the `parsidion-mcp` tool count (six → seven, +`code_search`), `config.local.yaml` precedence, the `vault_common` ARC-005 module split, the Makefile target list, and the reversed `SCRIPTS_DIR`/`TEMPLATES_DIR` mapping; documented the visualizer Path Finder (BFS wiki-link path tracing).

## [0.12.2] - 2026-07-12

### Fixed
- **Summarizer dead-lettered notes the model emitted with empty or absent `tags`** — a recurring failure mode on long, dense transcripts (notably read-only audit/review subagents) was valid frontmatter with `tags: []` or no `tags` line at all. `inject_project_tag` only repaired the inline `tags: []` case when a usable project was known, so these notes were refused at validation, re-queued, and dead-lettered after 3 attempts even though their content was fine. `write_note` now runs a `_backfill_tags_if_empty` salvage step (sibling to the existing preamble / closing-delimiter / related-field salvages) that derives a non-empty tag list from the note `type`, the session `project`, and `categories` before validation — normalizing to vault form (lowercase, underscores → hyphens, leading dots stripped). Existing non-empty tags are never clobbered. Tests: `test_backfill_*` in `test_summarizer_queue_fixes.py`.

## [0.12.1] - 2026-07-03

### Fixed
- **Summarizer misclassified fenced write-gate decisions as failures** — when the prompt-AI backend wrapped its `{"decision": "skip"|"merge"}` JSON in a ```` ```json ```` markdown fence, the write-gate's `startswith("{")` check missed it; the decision fell through to `write_note`, failed frontmatter validation, and the session was reported as failed (or "No result from AI backend") instead of a deliberate skip. The summarizer now strips one surrounding code fence before parsing the decision (regression test: `test_summarizer_one_preserves_skip_write_gate_when_fenced`).
- **`claude -p` failures were silently swallowed** — `_run_claude_prompt` returned `None` on either a non-zero exit *or* empty stdout and discarded stderr entirely, so empty-result summarizer failures were impossible to diagnose. It now logs `rc`/`stdout_len`/`stderr` to stderr on any empty or failed call.

### Changed
- **`claude -p` now runs with `--output-format json`** — the assistant's final answer is read from the envelope's `result` field (populated even when the response includes thinking, which is not emitted to `-p` stdout), with a raw-stdout fallback for older/non-JSON output. The envelope also yields `subtype`/`session_id` for diagnostics.

## [0.12.0] - 2026-07-02

### Added
- **Visualizer force-layout performance** — the per-frame simulation now snapshots visible nodes' positions/velocities into flat typed arrays once per frame and runs gravity, repulsion, and edge-attraction over those arrays instead of doing per-pair graphology attribute lookups (a large constant-factor win with identical physics). Above `BARNES_HUT_THRESHOLD` (1000 visible nodes) exact O(n²) repulsion is replaced by grid-based (linked-cell half-shell) approximate repulsion; below it the exact path is retained. The `hideIsolated` visibility rule is now a single shared `isEffectivelyIsolated()` predicate used by both the physics loop and the node reducer.
- **Visualizer SSE live-reload** — the custom `ws` Node server (`server.ts`) is retired in favor of native `next dev`/`next start` plus a Server-Sent Events route (`app/api/vault/events`). The route preserves SEC-009 vault validation, the `Sec-Fetch-Site` cross-origin guard, reference-counted per-vault `chokidar` watchers, and identical `file:created/deleted/modified` + `graph:rebuilt` payloads; `useVaultFiles` moves to `EventSource` with an unchanged public contract. `ws`/`tsx`/`@types/ws` and `tsconfig.server.json` are removed.
- **Visualizer modal focus traps** — a shared `useFocusTrap` hook (Tab/Shift+Tab cycling, focus restoration, optional initial-focus target) now traps keyboard focus in `ConfirmDialog` (defaulting to the safe Cancel action), `NewNoteDialog`, and `ConflictDialog`. `ConflictDialog` also gains `role="dialog"`/`aria-modal`/`aria-label` and Escape-to-cancel.
- **Dead-letter queue for failed summarizations** — pending sessions that fail 3 consecutive summarizer runs are purged to `<vault>/dead_letters.jsonl` (full entry + `attempts` + `last_failure` + timestamp) instead of retrying — and re-billing an AI call — forever. `vault-stats --pending` shows a Dead Letters section (count + 3 most recent with project/reason), and the session-start hook warns when dead letters exist. The file is gitignored by the installer.
- **Pre-mutation backups in `vault_doctor`** — before every execute-mode note mutation or rename (including the nightly `--fix-all` cron), the original file is copied to `<vault>/.trash/backup/<YYYY-MM-DD>/<relative-path>` (first version of the day wins; prune freely). All 9 note-write sites also converted to a new shared `vault_fs.atomic_write_text()` (tmp + rename, preserves permission bits), so a killed run can no longer truncate a note.
- **Fence-aware wikilink rewriting** — new `vault_links.sub_wikilinks_outside_code()` / `replace_wikilinks_outside_code()` skip fenced code blocks (```` ``` ````/`~~~`, unclosed fence protects the remainder) and inline code spans while still processing frontmatter. Adopted at every naive `[[stem]]` replacement site in `vault_doctor` (prefix clusters, strip-prefixes, daily-note migration, broken-wikilink repair) and `vault_merge`, so notes documenting wikilink syntax survive renames/merges untouched.
- **`vault-merge --from-preview`** — a dry-run merge now caches the AI-merged body under `<vault>/.merge_previews/` keyed by sha256 of both source notes; `--execute --from-preview` applies exactly the previewed merge without a second AI call (clear fallback to a fresh call if either note changed), deleting the preview on success. The whole execute mutation sequence is also guarded by a non-blocking flock so concurrent merges fail fast instead of interleaving.
- **`config.local.yaml` overlay** — an optional, always-gitignored local config deep-merged over `config.yaml` at load time (precedence: defaults → config.yaml → config.local.yaml → CLI args), so secrets or machine-specific overrides can stay local while a secret-free `config.yaml` is git-synced.
- **Frontmatter parse warnings surfaced as hook events** — `update_index.py` now emits an `IndexRebuild` event via `write_hook_event` including `parse_warnings` count + up to 5 samples (nested-mapping keys, non-string tags), making previously stderr-only warnings visible via `vault-stats --hooks N`.
- **Non-ASCII-safe `slugify()`** — accented titles transliterate via NFKD (`Café Notes` → `cafe-notes`); titles that are entirely non-ASCII (e.g. CJK) fall back to a stable `note-<sha1[:8]>` slug so distinct titles never collide or produce empty filenames. ASCII behavior unchanged (`vault-new` still rejects unrepresentable ASCII titles).

### Fixed
- **Visualizer cross-vault data safety** — note read/save/create/delete and the history/diff views never sent the selected `?vault=`, so editing while a non-default vault was selected silently read, overwrote, or deleted files in the *default* vault. All note API calls are now vault-scoped, and save/delete resolve by explicit vault-relative `path` (server-side too) instead of a first-match stem, so same-stem notes in different folders (e.g. multiple `MANIFEST.md`) no longer clobber each other.
- **Visualizer editing correctness** — a background graph reload (summarizer finishing, a `graph:rebuilt` event) no longer drops the reading pane out of edit mode and discards unsaved changes; body wikilinks render and navigate again (react-markdown v10 was stripping the `wikilink:` protocol); saving a note no longer deletes unrecognized frontmatter keys such as `provenance`/`session_id`; and the content cache no longer resurrects a deleted note's text over a freshly recreated file. Conflict detection is now based on the server file's `mtime` (echoed by the client) rather than a client wall-clock timestamp, so it is correct under clock skew (LAN/tunnel access) and across consecutive saves.
- **Visualizer graph interactions** — layout auto-stop now notifies the HUD (the pause/run button no longer desyncs on a settled sim); the type and "show daily" filter chips take effect immediately instead of only on the next graph rebuild; gradient edge coloring uses the live similarity threshold; dragging a settled node reheats the simulation so neighbors react; and residual canvas shadow/path-highlight state no longer leaks across renders.
- **Visualizer local-network exposure** — the WebSocket/SSE live-reload endpoint now rejects cross-origin connections, all read-only API routes enforce a `Sec-Fetch-Site` same-origin guard, and `resolveVault` is an allowlist (previously a denylist that accepted `/` and `$HOME`), so a malicious page the user visits can no longer drive localhost filesystem walks or surveil vault activity. `guardPath` now resolves symlinks (`realpath`) before the containment check, and `chokidar` watchers are reference-counted and closed on disconnect instead of leaking.
- **Summarizer queue integrity** — `remove_processed()` rewrote `pending_summaries.jsonl` via in-place truncate (a kill mid-rewrite lost queued sessions, including ones appended concurrently by other Claude instances); now atomic tmp + rename under the exclusive flock. An AI "merge" decision with a missing/unresolvable target fell through to the generic write path with raw decision JSON (misleading frontmatter error, entry wedged forever); now fails explicitly with the real reason. `claim_summarizer_lock()` was an unlocked read-check-write (two near-simultaneous SessionEnd hooks could run duplicate summarizers); now flock-guarded. Progress counters mislabeled stale/skipped entries as "written" and never incremented errors; `vault-stats --summarizer-progress` now reports written/skipped/errors accurately.
- **`build_embeddings.py` full rebuild could wipe the semantic index** — `DELETE FROM note_embeddings` committed in its own transaction *before* loading the embedding model (a fallible network fetch); any failure left search empty until a manual rebuild. Delete + inserts now commit as one transaction after the model loads.
- **`migrate_pending_paths()` raced live hooks** — it read the pending queue unlocked and flocked the brand-new tmp file instead of the real one, so the nightly doctor run could silently drop a session queued by a concurrent session-stop hook. Now locks the real file for the whole read-transform-replace (plus an inode re-check in `append_to_pending()`).
- **Nightly `--fix-all` subfolder migration bypassed the AI cluster filter** — `run_migrate_subfolders` grouped notes by first hyphen-word with no `_filter_clusters_with_claude` call, so cron could move `fixing-a/b/c.md` into a junk `Debugging/fixing/` folder and auto-commit it. The filter now applies in both dry-run and execute; if the AI backend is unavailable, unvetted clusters are skipped. Also: `--fix-all` now reindexes after AI frontmatter repairs (it never did — the index stayed stale nightly), underscore→hyphen tag normalization no longer rewrites later block-sequence fields (e.g. `sources:` URLs), and `run_strip_prefixes` survives mid-batch rename failures without leaving vault-wide broken wikilinks.
- **`vault-merge` could destroy a note on AI failure** — any backend output ≥50 chars (including refusal/error prose) was accepted and written over note A while note B was trashed. Output is now validated against the merge contract and an invalid merge aborts (exit 1) before any write or trash; the keeper write is atomic (tmp + rename) and note B is only trashed after it succeeds. Dangling `[[loser]]` links inside the keeper's own body are now unwrapped to plain text.
- **Silent tag loss via YAML scalar coercion** — `tags: [2026, python]` parsed `2026` as `int`, which the indexer silently dropped (unfindable via `vault-search --tag 2026`, and `note_index` disagreed with `note_embeddings`). Frontmatter list items (`tags`/`sources`/`related`) now stay strings; non-string legacy tags are coerced with a warning. Config nesting deeper than 2 levels now warns and skips the key instead of silently mis-attaching it.
- **Unlocked read-modify-write races** — `vault_adaptive.py`'s shared cross-project JSON state (`vault_last_seen.json`, `note_usefulness.json`) and the hook-event log rotation lost updates under parallel sessions; both are now flock-guarded with atomic writes. `graph.json` is written via tmp + rename so the live-reading visualizer can't observe truncated JSON. `update_index.py`'s singleton PID guard is now an atomic `O_CREAT|O_EXCL` claim with stale-PID recovery instead of a check-then-write race.
- **`inject_related_links()` matched the whole file** — a body line starting with `related:` (e.g. a note quoting the frontmatter schema) could be clobbered instead of the frontmatter field; the regex is now scoped to the frontmatter block (fixing a latent newline-swallowing bug in the process) and the write is atomic.
- **Curses TUI crashes** — `vault-review`: rejecting the last entry from the transcript popup crashed with IndexError on the next keypress (surfaced as a misleading "terminal does not support curses"); popup dimensions went negative on tiny terminals; approving the final entry never auto-closed the popup. `vault-search --interactive`: hard-coded row offsets crashed on ≤3-row terminals, and returning from `$EDITOR` leaked arrow-key escape bytes into the query buffer. All fixed.
- **`vault-stats --timeline` mixed clocks** — buckets used rolling 24-hour windows while labels used calendar dates, so the histogram shifted depending on time of day; now buckets by local calendar day.
- **SQLite connections leaked on error paths** in `update_index.py` and `vault_index.py`; `vault-new` silently wrote a hidden `.md` file for titles with no slug-safe characters (now a clear error); `session_stop_wrapper.sh` silently dropped the session when `mktemp` failed (now logs and degrades cleanly).

### Security
- **`config.yaml` can no longer leak API keys into vault git history** — the file is documented as a home for `ANTHROPIC_API_KEY`/`ANTHROPIC_AUTH_TOKEN` (`anthropic_env`), but was never gitignored and `git_commit_vault()`'s `git add -A` swept it into auto-commits (and, via multi-machine sync, onto remotes). The installer now gitignores `config.yaml`/`config.local.yaml`/`dead_letters.jsonl`, auto-commits exclude the vault-root `config.yaml` via git pathspec, and the template documents how to untrack a pre-existing copy. Also replaced a fragile `str.startswith()` path-containment check in `summarize_sessions.py` with `Path.is_relative_to()`.


---

## Archive

Releases **0.1.0 through 0.11.x** have been moved to a separate archive file to keep
this changelog scannable:

➜ **[docs/archive/CHANGELOG-0.11-and-older.md](docs/archive/CHANGELOG-0.11-and-older.md)**

That archive covers `parsidion-cc` (the pre-0.7.0 project name), the 0.6.0 rebrand to
`parsidion`, and every patch through 0.11.1.

[Unreleased]: https://github.com/paulrobello/parsidion/compare/v0.25.0...HEAD
[0.25.0]: https://github.com/paulrobello/parsidion/compare/v0.24.1...v0.25.0
[0.24.1]: https://github.com/paulrobello/parsidion/compare/v0.24.0...v0.24.1
[0.23.2]: https://github.com/paulrobello/parsidion/compare/v0.23.1...v0.23.2
[0.23.1]: https://github.com/paulrobello/parsidion/compare/v0.23.0...v0.23.1
[0.23.0]: https://github.com/paulrobello/parsidion/compare/v0.22.1...v0.23.0
[0.22.1]: https://github.com/paulrobello/parsidion/compare/v0.22.0...v0.22.1
[0.22.0]: https://github.com/paulrobello/parsidion/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/paulrobello/parsidion/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/paulrobello/parsidion/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/paulrobello/parsidion/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/paulrobello/parsidion/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/paulrobello/parsidion/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/paulrobello/parsidion/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/paulrobello/parsidion/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/paulrobello/parsidion/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/paulrobello/parsidion/compare/v0.12.2...v0.13.0
[0.12.2]: https://github.com/paulrobello/parsidion/compare/v0.12.1...v0.12.2
[0.12.1]: https://github.com/paulrobello/parsidion/compare/v0.12.0...v0.12.1
[0.12.0]: https://github.com/paulrobello/parsidion/compare/v0.11.1...v0.12.0
