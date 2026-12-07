# ENH-070: `vault-rules` CLI for reviewing and curating rule notes

## Goal

Give rule notes (`type: rule`) a first-class review workflow. Rule notes are the only vault
content injected into agent context without a relevance gate, so whoever controls them steers
every session.

After SEC-301, summarizer-written rules (those with a `session_id` and without
`provenance: explicit`) are inert until a human approves them. This CLI makes that approval
practical. It lists rules with their trigger coverage and origin, shows which rules would fire
for a prompt or path, and approves, demotes, or retires them through the existing supersession
contract.

## Current-state context

- Live vault at 2026-12-06: 32 notes in `Rules/`, 26 of them with a summarizer `session_id`
  (`grep -l '^session_id:' ~/ParsidionVault/Rules/*.md`).
- `skills/parsidion/scripts/parsidion/core/rule_triggers.py`:
  - `load_rule_notes(vault)` returns live rules (index first, with a walk fallback).
  - `_rule_from_path` parses triggers.
  - Matching lives in `parsidion/note_schema.py`, around lines 200-240. The `always` sentinel
    is at :225-226.
- `parsidion/recall_context.py:76-87` renders the "Vault rules — N rule(s) triggered" block.
- Supersession CLI: `parsidion/vault_supersede.py` (`vault-supersede NOTE REPLACEMENT --reason
  ... --execute`, `--revert`).
- CLI conventions:
  - entry points are registered in `pyproject.toml [project.scripts]`
  - the module lives in `skills/parsidion/scripts/parsidion/`
  - argparse with `--vault/-V`, dry-run by default and `--execute` to write (see
    `vault_supersede.py`)
  - stdlib-only, so add the module to `tests/test_stdlib_only.py` `_ENFORCEMENT_SCOPE`
- Frontmatter edits go through `parsidion.core.frontmatter` helpers. Writes must be atomic and
  must stay inside the vault (`is_path_inside_vault`).

## Implementation

1. **Prerequisite.** SEC-301 must land first. It defines the gate: `session_id` without
   `provenance: explicit` means the rule is inert. Read the SEC-301 implementation in
   `rule_triggers.py` and reuse its predicate. Export it as
   `rule_is_human_approved(fm) -> bool`; do not duplicate the logic.
2. **Module** `skills/parsidion/scripts/parsidion/vault_rules.py`, with argparse subcommands:
   - `list` (the default): prints a table of stem, status (`active`, `inert-unreviewed`, or
     `superseded`), origin (`human` or `ai:<session_id[:8]>`), triggers (comma-joined; flag
     `always`) and mtime. Supports `--json`.
   - `match "<prompt text>"` and `match --path <file>`: prints which rules would fire. Uses the
     same matcher functions the hooks use, imported rather than reimplemented.
   - `show STEM`: prints the frontmatter plus the first 40 body lines.
   - `approve STEM [--execute]`: sets `provenance: explicit` and appends a body line
     `> Rule approved by <$USER> on YYYY-MM-DD.`. Without `--execute` it prints the diff.
   - `demote STEM --to TYPE [--execute]`: rewrites `type: rule` to `TYPE`, which must be a
     valid non-rule type, removes `triggers`, and moves the file to that type's folder through
     the existing folder mapping (`note_schema` / `vault_new` type→folder). It updates
     wikilinks only if the stem changes; keep the stem.
   - `retire STEM REPLACEMENT --reason ... [--execute]`: delegates to `vault_supersede`'s
     function. Import it; do not shell out.
   - After any `--execute`, rebuild the index the way `vault_supersede` does
     (`run_index_rebuild` or its in-process equivalent) and `git_commit_vault(vault=vault, ...)`.
3. **Entry point.** Add `vault-rules = "parsidion.vault_rules:main"` to
   `pyproject.toml [project.scripts]`.
4. **Stdlib gate.** Add `parsidion.vault_rules` to `_ENFORCEMENT_SCOPE` in
   `tests/test_stdlib_only.py`.
5. **Tests** (`tests/test_vault_rules.py`, on a tmp vault with one human rule, one AI rule and
   one `always` rule):
   - `list --json` reports the correct status and origin for each rule.
   - `match` returns the `always` rule for any prompt, and the keyword rule only when its
     keyword appears.
   - `approve --execute` flips the AI rule to active, and `load_rule_notes` now returns it.
   - `demote --to pattern --execute` moves the file to `Patterns/`, removes `triggers`, and
     `load_rule_notes` no longer returns it.
   - Without `--execute`, nothing on disk changes (compare file hashes).
6. **Docs.** Add `vault-rules` to the CLAUDE.md CLI examples, add a line under the "Rule notes"
   bullet ("review AI-written rules with `vault-rules list` / `approve`"), and add it to the
   README CLI table and `docs/USAGE.md`.
7. **Skill.** Add one line to `skills/parsidion/SKILL.md` naming `vault-rules`. Do not change
   the description field (it was trigger-eval tuned).

## Files to touch

- `skills/parsidion/scripts/parsidion/vault_rules.py` (new)
- `skills/parsidion/scripts/parsidion/core/rule_triggers.py` (export the approval predicate)
- `pyproject.toml`, `tests/test_stdlib_only.py`, `tests/test_vault_rules.py` (new)
- `CLAUDE.md`, `README.md`, `docs/USAGE.md`, `skills/parsidion/SKILL.md`

## Verify

1. `uv run pytest tests/test_vault_rules.py tests/test_stdlib_only.py -q` passes.
2. `uv tool install --editable ".[tools]" --force && vault-rules list --vault <tmp fixture> --json`
   prints valid JSON whose statuses match the fixture.
3. `vault-rules match "run make checkall" --vault <fixture>` lists only the rules whose triggers
   include `checkall` or `make`, plus any `always` rule.
4. A dry run (without `--execute`) leaves `git -C <fixture> status --porcelain` empty.
5. `make checkall-ci` exits 0.

## Rollback

Remove the entry point and the module. SEC-301's gate is independent and stays. Notes changed by
`approve` keep `provenance: explicit`, which is harmless.
