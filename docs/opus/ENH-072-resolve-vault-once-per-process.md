# ENH-072 — Resolve the vault once per entry point and thread it explicitly

## Goal

Every CLI and hook entry point resolves the vault exactly once, at `main`. The resulting `Path`
is passed explicitly to every helper that reads config, opens `embeddings.db` or writes files.
No helper calls argument-less `resolve_vault()` again.

Today `resolve_vault` is the top bridge symbol in the repo: 128 callers, betweenness 0.093.
Each helper that re-resolves can land on a different vault than the one `main` chose, and the
2026-12-06 audit found three defects from that root cause:

- QA-302: config reads come from the default vault.
- ARC-303: a silent default-vault fallback.
- The earlier `embeddings.enabled` default-vault issue.

ARC-303 and QA-302 fix the known sites. This enhancement removes the class of bug so it cannot
recur.

## Current-state context

- `skills/parsidion/scripts/parsidion/core/vault_path.py:785` defines
  `resolve_vault(explicit=None, cwd=None)`, with five-step precedence. Branch 4 (default) is
  marked deprecated (ARC-003).
- ARC-001 added an "explicit-vault scope" that `doctor/cli.py:361` and `vault_merge.py:780`
  enter, so argument-less `resolve_vault()` returns the explicit vault inside it. Find the
  context manager with `rg -n 'explicit-vault scope|def .*vault_scope' skills`. Its existence
  shows that threading is incomplete.
- `get_config(section, key, default, vault=None)` falls back to `_load_config_cached`, which
  calls `resolve_vault()` (`core/vault_config.py:329-330`).
- Prior card ARC-101 (`01a04125fabf`, done) set the threading contract. QA-302 records where it
  was not applied.

## Implementation

1. **Measure first.** List the argument-less calls with:
   ```bash
   rg -n 'resolve_vault\(\)' skills/parsidion/scripts --glob '!**/test*'
   ```
   Also run parsight `get_symbol_context` on `resolve_vault` (repository `parsidion`, full
   width) to list callers, including keyword-only and multi-line call shapes. Record the count
   on the card as the baseline.
2. **Classify each argument-less call:**
   - (a) An entry point's own resolution. Keep it, but it must take `explicit=`/`cwd=` from the
     CLI or hook input.
   - (b) A helper with a caller that already has a vault. Add a `vault: Path | None = None`
     parameter, pass it from the caller, and keep the `resolve_vault()` fallback only for
     backwards compatibility.
   - (c) A helper that no caller can give a vault. This is a design smell; document it in the
     commit.
3. **Convert class (b) in batches by package,** one commit per batch, running `make checkall`
   between batches:
   1. `core/` (vault_fs, vault_links, otlp_metrics, vault_index, note_docs)
   2. `summarizer/`
   3. `doctor/` (may coincide with ARC-304's `DoctorContext`; sequence after it)
   4. `cli/`
   5. the hooks
4. **Add a gate,** `tests/test_vault_threading_gate.py`, which extends QA-302's AST gate:
   - Fail on any `resolve_vault()` call with no arguments outside an allowlist of entry-point
     functions (`main`, hook `main`s, and the `--all-vaults` enumerator in
     `summarize_sessions.py`).
   - Fail on any `get_config(...)` call without `vault=` outside the same allowlist.
   - Use `ast.Call` matching, not grep.
5. **Retire the ARC-001 explicit-vault scope** once the gate passes with no scope users left.
   Delete the context manager and its two `with` sites. Skip this step if any library caller
   still needs it, and say why in the commit.
6. **Docs:** add one sentence to CLAUDE.md "Key File Paths in Code": "Entry points resolve the
   vault once and pass it down; helpers never call `resolve_vault()` without arguments (enforced
   by `tests/test_vault_threading_gate.py`)."

## Files to touch

- `skills/parsidion/scripts/parsidion/core/*.py`, `summarizer/*.py`, `doctor/*.py`, `cli/**/*.py`,
  and the hook scripts under `skills/parsidion/scripts/` (the exact set comes from step 1)
- `tests/test_vault_threading_gate.py` (new)
- `CLAUDE.md`

## Sequencing

Do this after ARC-303 and QA-302 (they fix the live defects) and after ARC-304 (DoctorContext).
This is a structural follow-up and does not block any fix.

## Verify

1. `rg -n 'resolve_vault\(\)' skills/parsidion/scripts --glob '!**/test*' | wc -l` is down from
   the step-1 baseline, with every survivor on the gate's allowlist.
2. `uv run pytest tests/test_vault_threading_gate.py -q` passes. Prove the gate fails when it
   should: temporarily add `resolve_vault()` to a helper, confirm the gate fails, then revert.
3. A cross-vault test passes: two tmp vaults, A with `git.auto_commit: false` and
   `event_log.enabled: false`, B as the default with both true. Run
   `summarize_sessions.py --vault A --dry-run`, or `update_index.py --vault A`. B's `.git` and
   `hook_events.log` are unchanged, and A has no new commit.
4. `make checkall-ci` exits 0.

## Rollback

The batches are independent commits, so revert from the newest batch backwards. Each new
`vault=` parameter defaults to `None` with the old fallback, so partial reverts stay safe.
