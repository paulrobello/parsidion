# pi Extension Install

Install, configure, and smoke-test the Parsidion extension for the [pi](https://github.com/earendil-works/pi) coding agent (and for [omp](https://github.com/can1357/oh-my-pi), a fork of pi that loads the same extension). The pi adapter is a TypeScript extension that shells out to Parsidion's Python hook scripts, so the same vault and queue path used by Claude Code, Codex CLI, and Antigravity CLI works for pi sessions too.

## Table of Contents

- [Overview](#overview)
- [Install](#install)
- [omp (oh my pi)](#omp-oh-my-pi)
- [Effective Anthropic / GLM Configuration](#effective-anthropic--glm-configuration)
- [Smoke Tests](#smoke-tests)
- [Troubleshooting](#troubleshooting)
- [Related Documentation](#related-documentation)

## Overview

The pi adapter extension source is included in the Parsidion repo at:

- `extensions/pi/parsidion/parsidion.ts`
- `extensions/pi/parsidion/parsidion.md`
- `extensions/pi/parsidion/lib/parsidion-status.ts`
- `extensions/pi/parsidion/lib/scriptRunner.ts`
- `extensions/pi/parsidion/lib/transcript.ts`
- `extensions/pi/parsidion/lib/promptRecall.ts`
- `extensions/pi/parsidion/lib/compactRestore.ts`
- `extensions/pi/parsidion/lib/contextRows.ts`

The six `lib/` helpers are dependency-free modules, each pinned by a bun:test unit test (`lib/scriptRunner.test.ts`, `lib/transcript.test.ts`, `lib/compactRestore.test.ts`, `lib/contextRows.test.ts`, `parsidion-status.test.ts`, `promptRecall.test.ts`). Run them with `make pi-extension-check` (bun test over the extension directory plus a transpile check of `parsidion.ts`; part of `make checkall-ci`).

It registers Parsidion's SessionStart, SessionEnd, PreCompact, SubagentStop, and UserPromptSubmit hooks against pi's lifecycle events, then drives the same Python scripts (`session_start_hook.py`, `session_stop_hook.py`, `pre_compact_hook.py`, `subagent_stop_hook.py`, `user_prompt_submit_hook.py`) the other runtimes use; pi's `session_compact` event also drives `session_start_hook.py` with `source: "compact"` to re-inject the pre-compact snapshot (Claude Code's PostCompact stdout is never injected, so `post_compact_hook.py` is logging-only and is not invoked here). Per-prompt vault recall runs on `before_agent_start` (10 s hook timeout; `/`-prefixed skill invocations are skipped), matching the UserPromptSubmit parity the Claude Code and Codex registrations have. Hook transcripts come from the session file pi assigns; when no session file exists (ephemeral sessions), the extension synthesizes one under `~/.claude/pi-vault-hooks/` from the session branch (`lib/transcript.ts` maps pi `SessionEntry` shapes to Claude-Code transcript lines; compaction summaries are included so pre-compaction context survives). When the branch serializes to nothing at shutdown, the extension falls back to the last non-empty snapshot taken at `turn_end`, and skips the hook entirely if that is empty too — a 0-byte transcript is never written or queued. The Python side accepts transcript roots under `~/.claude/`, `~/.pi/` (for example `~/.pi/agent/sessions/`), and `<cwd>/.pi/`. The extension imports pi's API from the legacy `@mariozechner/*` npm scope; pi's and omp's extension loaders alias that scope (alongside `@earendil-works` and `@oh-my-pi`) to their bundled runtime modules, so the same source loads unchanged in both runtimes. The exception is `pi-tui`: omp 19 refuses to load an extension that imports it, so `lib/contextRows.ts` draws the injected-context message as a plain `{ render(width) }` rows object, which both runtimes accept.

## Install

Install it globally for pi (recommended helper):

```bash
./scripts/install-pi-extension
```

For live development (so extension updates track this repo automatically):

```bash
./scripts/install-pi-extension --symlink
```

Manual install (without helper):

```bash
mkdir -p ~/.pi/agent/extensions/lib
cp extensions/pi/parsidion/parsidion.ts ~/.pi/agent/extensions/parsidion.ts
cp extensions/pi/parsidion/parsidion.md ~/.pi/agent/extensions/parsidion.md
cp extensions/pi/parsidion/lib/parsidion-status.ts ~/.pi/agent/extensions/lib/parsidion-status.ts
cp extensions/pi/parsidion/lib/scriptRunner.ts ~/.pi/agent/extensions/lib/scriptRunner.ts
cp extensions/pi/parsidion/lib/transcript.ts ~/.pi/agent/extensions/lib/transcript.ts
cp extensions/pi/parsidion/lib/promptRecall.ts ~/.pi/agent/extensions/lib/promptRecall.ts
cp extensions/pi/parsidion/lib/compactRestore.ts ~/.pi/agent/extensions/lib/compactRestore.ts
cp extensions/pi/parsidion/lib/contextRows.ts ~/.pi/agent/extensions/lib/contextRows.ts
```

The seven code files are required (`parsidion.md` is optional — `--no-doc` skips it): `parsidion.ts` imports `./lib/parsidion-status`, `./lib/scriptRunner`, `./lib/transcript`, `./lib/promptRecall`, `./lib/compactRestore`, and `./lib/contextRows`, so an install missing any lib file fails to load.

Then in pi:

```text
/reload
/parsidion
```

`/parsidion` shows:

- resolved script directory
- transcript/session details
- queued vault-context chunks and processed-subagent counters
- effective Anthropic / GLM config status

## omp (oh my pi)

omp is an extension-only runtime like pi and reuses this same TypeScript extension source, installed into omp's own extensions directory instead:

```bash
uv run install.py connect omp
uv run install.py disconnect omp
```

The extension lands in `$PI_CONFIG_DIR/agent/extensions` (default `~/.omp/agent/extensions`; override with `install.py connect omp --omp-home <dir>`). omp's extension loader resolves the extension's `@mariozechner/*` imports — it aliases the `@oh-my-pi`, `@mariozechner`, and `@earendil-works` scopes to its bundled pi packages — and emits every lifecycle event the extension binds (`session_start`, `before_agent_start`, `session_before_compact`, `session_compact`, `turn_end`, `session_shutdown`). omp's task tool emits no `subagent:result` custom messages, so subagent-transcript capture is a graceful no-op there. Verified against the installed omp (`@oh-my-pi/pi-coding-agent`) extension API: all six bound events are declared in its type definitions, and no `subagent:result` message type exists in the package.

## Effective Anthropic / GLM Configuration

For Anthropic / GLM-compatible settings, status precedence is:

1. real environment variable
2. the vault's `config.yaml` `anthropic_env` section (vault located via `CLAUDE_VAULT`, read as a directory path — named vaults are not resolved here — else the default vault location)
3. unset

Secret values such as `ANTHROPIC_AUTH_TOKEN` are masked in status output. Python hook scripts remain authoritative for runtime behavior; the pi extension only reports effective status.

## Smoke Tests

From the `parsidion` repo root, run these to validate the pi hook wiring:

```bash
# 0) Isolated temp vault. CLAUDE_VAULT is allowlisted (SEC-P001) to named
#    vaults and the default vault path, so an arbitrary mktemp dir is silently
#    ignored — register it as a named vault under a temp XDG config instead.
TMP_VAULT=$(mktemp -d)
TMP_CONFIG=$(mktemp -d)
mkdir -p "$TMP_CONFIG/parsidion"
printf 'vaults:\n  smoke: %s\n' "$TMP_VAULT" > "$TMP_CONFIG/parsidion/vaults.yaml"
export CLAUDE_VAULT=smoke XDG_CONFIG_HOME="$TMP_CONFIG"

# 1) SessionEnd hook against a pi transcript path
TEST_TXT="$HOME/.pi/agent/sessions/--tmp--/pi-session-test.jsonl"
mkdir -p "$(dirname "$TEST_TXT")"
printf '%s\n' \
  '{"type":"message","message":{"role":"assistant","content":[{"type":"text","text":"Root cause was a missing lock."}]}}' \
  > "$TEST_TXT"
printf '%s' "{\"cwd\":\"$PWD\",\"transcript_path\":\"$TEST_TXT\"}" \
  | uv run --no-project skills/parsidion/scripts/session_stop_hook.py

# 2) SubagentStop hook against a pi subagent transcript path
printf '%s' "{\"cwd\":\"$PWD\",\"agent_transcript_path\":\"$TEST_TXT\",\"agent_id\":\"pi-smoke-1\",\"agent_type\":\"Explore\"}" \
  | uv run --no-project skills/parsidion/scripts/subagent_stop_hook.py

# 3) Summarizer dry-run on explicit pi transcript entry
SESSIONS_FILE=$(mktemp)
printf '%s\n' "{\"session_id\":\"pi-smoke-summarizer\",\"transcript_path\":\"$TEST_TXT\",\"project\":\"mypi\",\"categories\":[\"error_fix\"],\"timestamp\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\",\"source\":\"subagent\",\"agent_type\":\"Explore\"}" > "$SESSIONS_FILE"
env -u CLAUDECODE uv run --no-project skills/parsidion/scripts/summarize_sessions.py \
  --sessions "$SESSIONS_FILE" --vault "$TMP_VAULT" --dry-run

# cleanup
rm -f "$TEST_TXT" "$SESSIONS_FILE"
rm -rf "$TMP_VAULT" "$TMP_CONFIG"
```

Expected behavior:

- hooks print `parsed 1 assistant message(s)`, return `{}`, and do not reject pi transcript paths
- `pending_summaries.jsonl` is created in `TMP_VAULT` when categories are significant
- summarizer prints `[dry-run mode — nothing will be written]` and a `Done. 1 session(s) processed:` line; a transcript written moments earlier is reported `1 deferred (active)` (120 s grace), and note-writing is write-gate decided, so `0 written` is normal for this minimal sample

## Troubleshooting

If script discovery fails, set one of:

```bash
export PARSIDION_SCRIPTS_DIR="$HOME/Repos/parsidion/skills/parsidion/scripts"
# or
export PARSIDION_DIR="$HOME/Repos/parsidion"
```

Script resolution order is `PARSIDION_SCRIPTS_DIR`, then
`PARSIDION_DIR/skills/parsidion/scripts`, then the installed
`~/.claude/skills/parsidion/scripts` — nothing else. For repo-local
development (running hooks from a parsidion checkout), export
`PARSIDION_SCRIPTS_DIR`; the extension deliberately does not search
cwd-relative sibling directories, so cloning an untrusted repository named
`parsidion` beside a workspace cannot inject hook scripts into pi/omp
sessions (SEC-003). Hook subprocesses also receive only an allowlisted
environment (`PATH`, `HOME`, `USER`, `SHELL`, `TERM`, `LANG`/`LC_ALL`,
`TMPDIR`, `CLAUDE_VAULT`, `PARSIDION_*`, `LC_*`/`XDG_*`, `PARSIGHT_MCP_URL`,
and the Anthropic/proxy variables — the `SAFE_ENV_KEYS` list in
`extensions/pi/parsidion/lib/scriptRunner.ts`) rather than the full
`process.env`.

Then in pi:

```text
/reload
/parsidion
```

## Related Documentation

- [AGENT-ADAPTERS.md](AGENT-ADAPTERS.md) — The runtime-adapter registry that drives `connect`/`disconnect` for every supported runtime (claude/codex/antigravity/pi/omp + external drop-ins)
- [ARCHITECTURE.md](ARCHITECTURE.md) — Hook scripts, transcript compatibility, and accepted roots
- [README.md](../README.md) — Project overview and installation
