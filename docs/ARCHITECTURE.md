# Parsidion Architecture

An agent-agnostic markdown knowledge vault that gives coding assistants persistent memory, cross-session context, and a searchable store of everything they learn. Claude Code is the primary adapter; Codex CLI, Antigravity CLI (`agy`), pi, and omp are also supported. The system is augmented by lifecycle hooks, a research agent, a graph-colorized vault explorer, and a project explorer that catalogs cross-project patterns. [Obsidian](https://obsidian.md/) is **not required** — it is an optional viewer for graph visualization and note browsing.

## Table of Contents
- [Overview](#overview)
- [System Architecture](#system-architecture)
- [Component Details](#component-details)
  - [PARSIDION-VAULT.md — Always-On Guidance](#parsidion-vaultmd--always-on-guidance)
  - [Parsidion vault Skill](#parsidion-vault-skill)
  - [Hook Scripts](#hook-scripts)
  - [SubagentStop Hook](#subagentstop-hook)
  - [Session Summarizer](#session-summarizer)
  - [Vault Doctor](#vault-doctor)
  - [Graph Coverage Checker](#graph-coverage-checker)
  - [Research Agent](#research-agent)
  - [Vault Explorer Agent](#vault-explorer-agent)
  - [Project Explorer Agent](#project-explorer-agent)
  - [Vault Deduplicator Agent](#vault-deduplicator-agent)
  - [Vault Common Library](#vault-common-library)
  - [Index Generator](#index-generator)
  - [Metadata Query (vault-search filter mode)](#metadata-query-vault-search-filter-mode)
  - [Vault Links Library](#vault-links-library)
  - [CLI Utilities](#cli-utilities)
  - [Trigger Evaluation](#trigger-evaluation)
  - [Context Preview Script](#context-preview-script)
  - [Obsidian Integration](#obsidian-integration)
  - [Vault Visualizer](#vault-visualizer)
  - [parsidion-mcp](#parsidion-mcp)
- [Configuration](#configuration)
- [Data Flow](#data-flow)
- [File Layout](#file-layout)
- [Vault Note Lifecycle](#vault-note-lifecycle)
- [Obsidian Graph View](#obsidian-graph-view)
- [Related Documentation](#related-documentation)

## Overview

**Purpose:** Provide a structured, searchable, cross-linked knowledge base that persists across Claude Code sessions, replacing the flat auto memory with richly organized markdown notes.

**Key capabilities:**
- Always-on vault-first rule: check the vault before debugging or implementing (via `PARSIDION-VAULT.md`)
- Automatic context loading at session start — compact one-line-per-note index by default; full summaries opt-in via `verbose_mode`
- Automatic learning capture at session stop via transcript analysis
- Automatic learning capture from subagent transcripts via `SubagentStop` hook (vault-explorer and research-agent excluded to prevent recursion)
- Write-gate filter: transient sessions are skipped rather than saved
- Hierarchical summarization for long transcripts (chunk summaries from the backend’s small model, followed by note generation with its large model)
- Automated bidirectional backlinks injected after each new note write
- Working state snapshots before context compaction; snapshot re-injected after compaction by the SessionStart hook (`source == "compact"`)
- Per-prompt and per-file vault recall: `UserPromptSubmit` and `PreToolUse` hooks push relevant notes — and triggered `type: rule` directives — into context before the model answers or opens a file
- Note supersession: retire wrong or replaced notes without deleting them (`vault-supersede`); retired notes are excluded from every retrieval surface and restorable with `--revert`
- A dedicated research agent that saves findings to the vault
- Auto-generated lean root index (`CLAUDE.md`) with quick stats, conventions, recent activity, and folder pointers; full tag cloud in `TAGS.md`; detailed per-folder `MANIFEST.md` files
- Fast metadata search via `note_index` SQLite table in `embeddings.db`, updated during index rebuilds when the database exists — enables indexed tag/folder/type/project queries without O(n) file walks. Since ENH-021 each row also carries `incoming_stems` (JSON array of source stems, the reverse-link adjacency inverted from every note's `related` field at index time), so graph retrieval reads incoming links per note instead of re-deriving them; empty values (pre-ENH-021 indexes) fall back to deriving the inversion from `related`
- Graph retrieval at session start: Tier 1 expands the injected note set with 1-hop wikilink neighbours of selected notes; Tier 2 re-ranks by seed-cluster tag overlap + hubness (default on, configurable via `graph_expand`/`graph_expand_max`/`graph_rerank`)
- Obsidian graph view with domain-based color grouping
- Multi-runtime adapter support: Claude Code (primary), Codex CLI (`~/.codex/hooks.json`), Antigravity CLI (`agy`) (`~/.gemini/config/hooks.json`), pi agent (`extensions/pi/parsidion/`), and omp (`install.py connect omp` — reuses the pi extension, installed into `~/.omp/agent/extensions`)

**Runtime requirements:**
- Python 3.13+. The installer, hooks, and core library use only the standard library; the summarizer and optional search, graph, and MCP components have their own dependencies.
- `uv` for script execution
- [Obsidian](https://obsidian.md/) for vault browsing and graph view (optional; not required for any core functionality)

**Configuration:** All hooks and the summarizer read `~/ParsidionVault/config.yaml` for tuneable settings. A reference config with all defaults is shipped as `templates/config.yaml`. An optional `config.local.yaml` overlay (same vault directory, always gitignored) is deep-merged over `config.yaml`. Precedence: script defaults → `config.yaml` → `config.local.yaml` → CLI arguments.

## System Architecture

```mermaid
graph TB
    subgraph "Claude Code Runtime"
        CC[Claude Code Session]
        Hooks[Hook System]
    end

    subgraph "Parsidion"
        CVG[PARSIDION-VAULT.md]
        Skill[Parsidion vault Skill]
        Agent[Research Agent]
        VE[Vault Explorer Agent]
        PE[Project Explorer Agent]
        DD[Vault Deduplicator Agent]
        VC[parsidion.core]
        SSH[session_start_hook.py]
        SW[session_stop_wrapper.sh]
        STH[session_stop_hook.py]
        ASH[subagent_stop_hook.py]
        PCH[pre_compact_hook.py]
        POCH[post_compact_hook.py]
        UPS[user_prompt_submit_hook.py]
        PTU[pre_tool_use_hook.py]
        SUM[summarize_sessions.py]
        IDX[update_index.py]
        VD[vault_doctor.py]
        CGC[check_graph_coverage.py]
        EVAL[run_trigger_eval.py]
        BG[build_graph.py]
        VIZ[Vault Visualizer]
        MCP[parsidion-mcp]
    end

    subgraph "Obsidian Vault ~/ParsidionVault/"
        Config[config.yaml]
        Index[CLAUDE.md Index]
        Pending[pending_summaries.jsonl]
        EMB[(embeddings.db)]
        VG[graph.json]
        Daily[Daily/]
        Projects[Projects/]
        Languages[Languages/]
        Frameworks[Frameworks/]
        Patterns[Patterns/]
        Debugging[Debugging/]
        Tools[Tools/]
        Research[Research/]
        Knowledge[Knowledge/]
        Rules[Rules/]
        Forks[Forks/]
        History[History/]
        Graph[.obsidian/graph.json]
    end

    CC --> Hooks
    Hooks -->|SessionStart| SSH
    Hooks -->|SessionEnd| SW
    SW -->|launches| STH
    Hooks -->|SubagentStop| ASH
    Hooks -->|PreCompact| PCH
    Hooks -->|PostCompact| POCH
    Hooks -->|UserPromptSubmit| UPS
    Hooks -->|PreToolUse| PTU
    CC -->|invokes| Agent
    CC -->|invokes| VE
    CC -->|invokes| PE
    CC -->|invokes| DD

    SSH -->|reads| VC
    STH -->|reads| VC
    ASH -->|reads| VC
    PCH -->|reads| VC
    POCH -->|reads| VC
    UPS -->|reads| VC
    PTU -->|reads| VC
    IDX -->|reads| VC
    SUM -->|reads| VC
    VC -->|loads| Config
    Agent -->|saves to| Research
    VE -->|searches| Daily
    VE -->|searches| Projects
    VE -->|searches| Debugging
    VE -->|searches| Patterns
    VE -->|searches| Research
    PE -->|dispatches| VE
    PE -->|writes to| Projects
    DD -->|uses| VM[vault-merge]

    SSH -->|loads context from| Daily
    SSH -->|loads context from| Projects
    SSH -->|surfaces fork ideas from| Forks
    STH -->|writes to| Daily
    STH -->|queues to| Pending
    ASH -->|queues to| Pending
    SUM -->|reads| Pending
    SUM -->|creates notes in| Debugging
    SUM -->|creates notes in| Patterns
    SUM -->|creates notes in| Research
    PCH -->|writes to| Daily
    POCH -->|reads from| Daily
    IDX -->|generates| Index
    CGC -->|reads| Graph

    VD -->|reads| VC
    VD -->|reads/writes| Daily

    CVG -->|always-on vault-first rule| CC
    Skill -->|defines conventions| CC
    EVAL -->|reads description| Skill
    BG -->|reads| EMB
    BG -->|writes| VG
    VIZ -->|serves| VG
    IDX -->|upserts note_index| EMB
    MCP -->|reads/writes| VC

    classDef primary fill:#e65100,stroke:#ff9800,stroke-width:3px,color:#ffffff
    classDef active fill:#1b5e20,stroke:#4caf50,stroke-width:2px,color:#ffffff
    classDef external fill:#4a148c,stroke:#9c27b0,stroke-width:2px,color:#ffffff
    classDef data fill:#0d47a1,stroke:#2196f3,stroke-width:2px,color:#ffffff
    classDef warning fill:#ff6f00,stroke:#ffa726,stroke-width:2px,color:#ffffff
    classDef database fill:#1a237e,stroke:#3f51b5,stroke-width:2px,color:#ffffff
    classDef neutral fill:#37474f,stroke:#78909c,stroke-width:2px,color:#ffffff
    classDef alwayson fill:#004d40,stroke:#00bcd4,stroke-width:2px,color:#ffffff
    classDef sessionwrite fill:#880e4f,stroke:#c2185b,stroke-width:2px,color:#ffffff
    classDef visualizer fill:#006064,stroke:#00bcd4,stroke-width:2px,color:#ffffff

    class CC,Hooks primary
    class SSH,PE,VD,UPS,PTU active
    class Skill,Agent,VE,DD,SUM,MCP external
    class VC,IDX,CGC,BG data
    class PCH,POCH,EVAL warning
    class Config,Index,Pending,EMB database
    class Daily,Projects,Languages,Frameworks,Patterns,Debugging,Tools,Research,Knowledge,Rules,Forks,History,Graph,VG neutral
    class CVG alwayson
    class SW,STH,ASH sessionwrite
    class VIZ visualizer
```

## Component Details

### PARSIDION-VAULT.md — Always-On Guidance

**Location:** `PARSIDION-VAULT.md` (repo root) → installed to `~/.claude/PARSIDION-VAULT.md`

An unconditional guidance file loaded every Claude Code session via an `@PARSIDION-VAULT.md` import appended to `~/.claude/CLAUDE.md` by the installer. Unlike the parsidion skill, this file loads with no trigger needed.

**What it enforces:**

- **Vault-first debugging:** Before diagnosing any error, extract the key signal (exception class, package name, distinctive message phrase) and run `vault-search`. For questions that need several notes combined, dispatch `vault-explorer`. Apply documented fixes when matched; save new solutions when not.
- **Prior-art check:** Before writing non-trivial code, search `Patterns/`, `Frameworks/`, `Languages/`, and `Projects/` for existing implementations. Reuse and adapt proven code from other projects rather than writing from scratch.
- **Vault organization:** Enforces the subfolder rule (3+ notes sharing a prefix → move to a named subfolder; one level only) and reminds when to rebuild the index.
- **Saving solutions:** Specifies target folders by solution type (bug fix → `Debugging/`, reusable pattern → `Patterns/`, framework fix → `Frameworks/`, architectural decision → `Projects/<project>/`).

**Install behavior:** `install.py` copies `PARSIDION-VAULT.md` to `~/.claude/` and idempotently appends `@PARSIDION-VAULT.md` to `~/.claude/CLAUDE.md` if the line is not already present. Uninstall removes the file and strips the import line. Pre-rename installs (<= 0.13.x) are migrated on reinstall: the legacy `CLAUDE-VAULT.md` copy and its `@CLAUDE-VAULT.md` import line are removed.

### Parsidion vault Skill

**Location:** `skills/parsidion/SKILL.md`

The skill definition loaded into Claude Code's context. Establishes the philosophy, conventions, and anti-patterns for vault usage. It is not executable code -- it is a prompt artifact that shapes how Claude interacts with the vault.

**Auto-triggering:** The SKILL.md includes YAML frontmatter with a `name` and `description` field that enables Claude Code to automatically invoke the skill when users mention saving knowledge, checking vault notes, or persisting findings across sessions. The description was iteratively optimized using the trigger eval harness (see [Trigger Evaluation](#trigger-evaluation)).

**Key conventions enforced:**
- Search before create (no duplicates)
- Atomic notes (one concept per note)
- Mandatory YAML frontmatter on every note
- Wikilinks for cross-referencing
- Kebab-case filenames

### Hook Scripts

Python hook scripts execute at different points in coding-agent runtime lifecycles. Claude Code gets the full hook set (`SessionStart`, `SessionEnd`, `SubagentStop`, `PreCompact`, `PostCompact`, `UserPromptSubmit`, `PreToolUse`); Codex gets native `SessionStart`/`Stop`/`SubagentStop`/`UserPromptSubmit`/`PreToolUse` wrappers (note Codex's `timeout` field is in seconds, not milliseconds like Claude's `settings.json`); Antigravity runtime hooks provide `SessionStart` and `Stop` wrappers registered in `~/.gemini/config/hooks.json` with `--runtime antigravity` or `--runtime all`. All hooks read JSON from stdin, interact with the vault via `parsidion.core`, and write JSON to stdout. Each hook supports tuneable options via `~/ParsidionVault/config.yaml` and/or CLI arguments (precedence: script defaults → config.yaml → config.local.yaml → CLI args). Antigravity runtime hooks are separate from prompt AI backend selection and do not add a Gemini prompt backend. The installer does not register subagent capture for Antigravity.

Transcript compatibility:
- Claude Code JSONL (`type: "assistant" | "user"`)
- Codex JSONL under `~/.codex/sessions/`
- Antigravity JSONL under `~/.gemini/antigravity-cli/brain/<conversationId>/.system_generated/logs/transcript.jsonl`
- pi JSONL (`type: "message"` with `message.role: "assistant" | "user"`)

#### SessionStart Hook

**Script:** `skills/parsidion/scripts/session_start_hook.py`

**Runtime wrappers:** `codex_session_start_hook.py` and `antigravity_session_start_hook.py` set runtime hints and reuse the same context builder for Codex and Antigravity `SessionStart` events.

Fires when a Claude Code, Codex, or Antigravity session begins. The pi/omp extension invokes the same context builder. Loads relevant vault context into the conversation so the assistant has prior knowledge available immediately.

**CLI flags:** `--ai [MODEL]`, `--max-chars N`, `--verbose`, `--debug`

**Configurable options** (section `session_start_hook` in `config.yaml`):

| Key | Default | Description |
|-----|---------|-------------|
| `ai_model` | `null` (disabled) | Model for AI note selection |
| `max_chars` | `4000` | Maximum characters for injected context |
| `ai_timeout` | `25` | AI call timeout in seconds |
| `ai_cooldown_seconds` | `30` | Skip nested `claude -p` if AI SessionStart ran recently for this vault |
| `ai_single_flight` | `true` | Allow only one nested `claude -p` SessionStart selector per vault at a time |
| `ai_candidates_max` | `48` | Cap on the AI selector's ranked candidate pool (project > graph adjacency > adaptive usefulness > recency > hubness; `0` = unlimited) |
| `recent_days` | `3` | Days to look back for recent notes |
| `debug` | `false` | Append injected context + metadata to debug log in `$TMPDIR` |
| `verbose_mode` | `false` | When true, inject full note summaries; default is compact one-line index |
| `use_embeddings` | `true` | Blend semantic (embedding) matches into context selection; graceful fallback if `embeddings.db` is absent |
| `track_delta` | `true` | Prepend a "Since last session" delta of new/modified notes per project |
| `show_dead_letter_notice` | `false` | Include the dead-letter queue warning in SessionStart context |
| `graph_expand` | `true` | Tier 1 graph retrieval: splice in 1-hop wikilink neighbours of selected notes (best-connected first) |
| `graph_expand_max` | `8` | Cap on neighbour notes added per session by Tier 1 expansion |
| `graph_rerank` | `true` | Tier 2 graph retrieval: re-rank notes by seed-cluster tag overlap + hubness (`incoming_links`) |

**Standard behaviour:**
1. Determines the current project from the working directory
2. Ensures vault directories and today's daily note exist
3. Gathers project-specific notes (by `project` frontmatter field)
4. Gathers recent notes (modified within last `recent_days` days, configurable)
5. **Graph retrieval (Tier 1 + Tier 2)** when `graph_expand`/`graph_rerank` are enabled (defaults) and the `note_index` DB is present. Graph metadata is loaded once via `parsidion.core.note_index.load_graph_metadata()`:
   - **Tier 1 — neighbour expansion** (`graph_expand`, cap `graph_expand_max`): adds up to N 1-hop wikilink neighbours of the selected seed notes (both outgoing and incoming links), best-connected first (highest `incoming_links`). The pre-expansion seed snapshot is captured first so the rerank cluster reflects the intentional selection, not the added neighbours.
   - **Tier 2 — graph-aware rerank** (`graph_rerank`): stable re-sort of the merged candidate list by seed-cluster tag overlap (primary) and `incoming_links` hubness (secondary); notes with no graph signal keep their prior relative order.
   - Both tiers fall back gracefully to the existing retrieval path when `embeddings.db` or `note_index` is absent (no behaviour change for fresh vaults).
6. Builds a **Fork ideas** section from open `type: fork` notes tagged with the current project (`Forks/`) — mid-session improvement ideas captured by the summarizer are resurfaced at the next session start; superseded forks are excluded
7. Deduplicates and builds context: **compact mode** (default) injects one line per note — `[[stem]] (folder) — \`tags\``; **verbose mode** (`--verbose` or `verbose_mode: true`) injects full note summaries via `build_context_block()`
8. Returns the context as `additionalContext` in the hook output
9. When `debug` is enabled, appends the full context plus quality metadata (project, mode, char count, budget %, note count, elapsed time) to `$TMPDIR/parsidion-session-start-debug.log`

**AI-powered mode (`--ai [MODEL]`):**

Pass `--ai` (or `--ai <model-id>`) to the hook command, or set `session_start_hook.ai_model` in config.yaml, to enable intelligent note selection via the configured prompt AI backend (`claude-cli`, `codex-cli`, or `grok-cli`; see the `ai` section under [Configuration](#configuration)). When enabled:

1. Builds a ranked candidate pool: project-tagged notes first, then 1-hop wikilink neighbours when graph expansion is enabled, then remaining notes ranked by adaptive usefulness, recency, and hubness. The `ai_candidates_max` cap applies before prompt assembly. Tier 2 rerank does not apply in AI mode — the selector ranks the pool itself.
2. Builds a summarised candidate block (up to 8000 chars) from note titles and first 6 body lines
3. Sends the prompt through `ai_backend.run_ai_prompt` (the claude-cli path runs `claude -p` with `CLAUDECODE` unset so it can be called from within an active session); timeout is controlled by `session_start_hook.ai_timeout` (default 25 s)
4. The selected backend ranks and formats the most relevant notes as context (target ≤ `max_chars - 500` chars)
5. Falls back silently to standard behaviour on timeout, missing binary, or non-zero exit

Default model: the configured backend's small tier (`ai_models.<backend>.small` — e.g. `claude-haiku-4-5-20251001` for claude-cli, `grok-4.6` for grok-cli, which maps both tiers to the same model). Override with `--ai <model-id>` valid for the configured backend, or `session_start_hook.ai_model` in config.yaml.

**Hook timeout:** The installer registers a 60 s SessionStart timeout for Claude Code, Codex, and Antigravity (existing installs with a lower value are raised on reinstall), so no manual `settings.json` edit is needed when using AI mode. AI mode itself is enabled by config (`session_start_hook.ai_model` — what the installer's `--enable-ai` writes into the vault `config.yaml`), not by a command-line flag on the registration. For reference, the registration the installer writes:

```json
{
  "type": "command",
  "command": "uv run --no-project ~/.claude/skills/parsidion/scripts/session_start_hook.py",
  "timeout": 60000
}
```

**Latency observability and budget gate (ENH-019 + ENH-023):** Every SessionStart run appends a `stages_ms` object to its `hook_events.log` entry attributing wall time to the hook's internal stages — `delta_ms` (cross-session delta), `forks_ms` (open fork-ideas section), `ai_ms` (AI selector path, when enabled; its `candidates_ms` sub-stage measures the candidate-pool build feeding the selector), `seed_ms` (project/recent note queries), `semantic_ms` (embedding-search subprocess, when enabled), `graph_ms` (Tier 1+2 graph retrieval), and `assemble_ms` (context-body build). The keys are additive JSON; readers that don't know them ignore them, and `vault-stats --hooks N` renders the events unchanged. On top of the observational side, `make bench-hooks` (ENH-023) runs the hook against generated synthetic vaults (500 and 5000 notes) with the nondeterministic legs pinned off, reports per-stage medians, and exits nonzero when a size's median exceeds its budget — the pre-merge/pre-release gate for hook-latency regressions. See [tools/bench/](../tools/bench/) and [CONTRIBUTING.md](../CONTRIBUTING.md#benchmarking-hooks-on-demand).

#### SessionEnd Hook

**Script:** `skills/parsidion/scripts/session_stop_wrapper.sh` + `session_stop_hook.py`

**Runtime wrappers:** `codex_stop_hook.py` handles Codex `Stop`; `antigravity_session_end_hook.py` handles Antigravity `Stop` and parses Antigravity model transcript records.

Registered under the Claude `SessionEnd` hook event — fires once when the session terminates (unlike `Stop`, which fires after every agent turn). The shell wrapper reads stdin, outputs `{}` immediately (so Claude Code does not cancel it during fast exits), then spawns the Python script detached via `nohup`. Since ARC-002 the Python script is a thin shim: it keeps Claude's invocation guards and delegates to `agent_adapter.run_session_end`, the single session-end pipeline shared by every runtime (byte-bounded transcript tail, optional AI classification, daily-note update, queue append, `git_commit_vault`, auto-summarizer launch). Runtime-specific wrappers apply equivalent lifecycle handling for Codex and Antigravity.

**Configurable options** (section `session_stop_hook` in `config.yaml`):

| Key | Default | Description |
|-----|---------|-------------|
| `ai_model` | `null` (disabled) | Model for AI classification |
| `ai_timeout` | `25` | AI call timeout in seconds |
| `auto_summarize` | `true` | Auto-launch summarizer when pending entries exist |
| `auto_summarize_after` | `1` | Queue threshold to trigger auto-summarizer (0 = always) |
| `transcript_tail_lines` | `200` | Default transcript tail lines to parse |
| `pi_transcript_tail_lines` | `1000` | Fallback pi tail lines when default tail contains no assistant text |
| `transcript_tail_bytes` | `1500000` | Byte ceiling on the raw tail; bounds huge-line transcripts |

**Behavior:**
1. Reads a configurable transcript tail (`transcript_tail_lines`, default `200`)
2. Extracts assistant message text (Claude and pi JSONL formats)
3. If no assistant text is found and the transcript is under a pi root (`~/.pi` or `<cwd>/.pi`), retries with `pi_transcript_tail_lines` (default `1000`). Antigravity transcript parsing extracts model text from direct `role: "model"` records, message wrappers, content arrays, and `llm_response.candidates[].content.parts`.
4. Resolves AI model: CLI `--ai` → `session_stop_hook.ai_model` config → `null` (disabled)
5. Runs keyword-based heuristics to detect four categories:
   - **Error fixes** (keywords: "fixed", "root cause", "the fix", etc.)
   - **Research findings** (keywords: "found that", "documentation says", etc.)
   - **Patterns** (keywords: "pattern", "best practice", "architecture", etc.)
   - **Config/setup** (keywords: "configured", "installed", "set up", etc.)
6. Appends a session summary to today's daily note under `## Sessions`
7. Queues sessions with significant learnings (error_fix, research, or pattern categories) to `pending_summaries.jsonl` for AI-powered summarization. Uses `parsidion.core.vault_fs.flock_exclusive` (backed by `fcntl.flock` on macOS/Linux and `msvcrt.locking` on Windows CPython) for safe concurrent access; deduplicates by `session_id`.
8. Calls `git_commit_vault` to commit the updated daily note to the vault git repository (respects `git.auto_commit` config)
9. Auto-launches `summarize_sessions.py` as a detached background process if there are pending entries in the queue and `session_stop_hook.auto_summarize` is `true` (default)
10. Uses environment variable guards (`CLAUDE_VAULT_STOP_ACTIVE` and `PARSIDION_INTERNAL=1`) to prevent recursive invocation from Parsidion-launched CLI agents

**AI-powered mode (`--ai [MODEL]`):**

Pass `--ai` (or `--ai <model-id>`) to the hook command, or set `session_stop_hook.ai_model` in config.yaml, to enable semantic classification via the configured prompt AI backend. When enabled:

1. Samples the first 10 assistant messages (up to 1500 chars total)
2. Asks the backend to determine `should_queue`, `categories`, and a one-sentence `summary`; timeout is controlled by `session_stop_hook.ai_timeout` (default 25 s)
3. Skips queuing if `should_queue` is false (avoids storing routine sessions)
4. Falls back silently to keyword heuristics on timeout, missing binary, or non-zero exit

Default model: the configured backend's small tier (`ai_models.<backend>.small`). Override with `--ai <model-id>` or `session_stop_hook.ai_model` in config.yaml. The SessionEnd hook is registered `async` by the installer, so the AI call runs in the background and is not subject to a hook timeout.

#### PreCompact Hook

**Script:** `skills/parsidion/scripts/pre_compact_hook.py`

Fires before Claude Code compacts the conversation context. Snapshots the current working state so it survives compaction.

**CLI flags:** `--lines N`

**Configurable options** (section `pre_compact_hook` in `config.yaml`):

| Key | Default | Description |
|-----|---------|-------------|
| `lines` | `200` | Number of transcript lines to analyse |
| `transcript_tail_bytes` | `1500000` | Byte ceiling on the transcript tail read |

**Behavior:**
1. Reads the last N lines of the JSONL transcript (default 200, configurable via `--lines` or `pre_compact_hook.lines`)
2. Extracts the most recent user message as a task summary
3. Extracts file paths from transcript tool calls (up to 15) and captures the Git branch and uncommitted files when available
4. Appends a `## Pre-Compact Snapshot` section to today's daily note
5. Calls `git_commit_vault` to commit the snapshot (respects `git.auto_commit` config)

#### PostCompact Hook

**Script:** `skills/parsidion/scripts/post_compact_hook.py`

Fires after Claude Code compacts the conversation context. Observability only — no context injection: PostCompact hook stdout is NOT injected into model context (doc-verified 2026-11-10 against the Claude Code hooks reference; only UserPromptSubmit, UserPromptExpansion, SessionStart, and PostModelSwitch output reaches Claude). Snapshot re-injection is handled by the SessionStart hook, which Claude Code fires with `source == "compact"` right after a compaction (see [SessionStart Hook](#sessionstart-hook)).

**Behavior:**
1. Reads today's daily note (`Daily/YYYY-MM/DD-{username}.md`, legacy un-namespaced fallback)
2. Scans backwards for the most recent `## Pre-Compact Snapshot` section written by `pre_compact_hook.py`
3. Logs a `PostCompact` event to `hook_events.log` recording whether a snapshot was found (`snapshot_found`), visible via `vault-stats --hooks`
4. Always writes `{}` — re-injection happens in `session_start_hook.py`'s `source == "compact"` path, which appends the snapshot under the SEC-108 untrusted-data framing

#### UserPromptSubmit Hook

**Script:** `skills/parsidion/scripts/user_prompt_submit_hook.py`

Registered under `UserPromptSubmit` for Claude Code and Codex (the same script for both — Codex sends no `cwd`, so the script falls back to `os.getcwd()`), and mirrored in TypeScript by the omp/pi extension's `before_agent_start` handler. On every user prompt it queries the vault via parsight's hybrid retrieval and injects bounded note facts as `additionalContext` **before** the model answers — retrieval is pushed, so the model never needs a tool call to recall vault knowledge.

**Configurable options** (section `user_prompt_submit_hook` in `config.yaml`): `enabled`, `top_k` (3), `max_chars` (1500), `per_note_chars` (350), `min_term_matches` (2 — the distinct-token relevance gate between prompt and note title/tags/stem), `min_prompt_chars` (9 — shorter prompts skip retrieval), `probe_cache_seconds` (300), `recall_timeout_s` (7.0 — the per-prompt parsight budget, bounded so the hook's graceful `{}` exit always beats the host kill), `debug`.

**Behavior:**
1. Skips entirely when the prompt is too short, matches a noise pattern, or the hook is disabled
2. Probes parsight availability (a failed probe is negative-cached for `probe_cache_seconds`; a budget-burning failed search writes its own cooldown stamp)
3. Searches via `parsight_search` and gates each hit on distinct-token overlap — parsight RRF scores gate by rank, so `min_score` deliberately does not apply
4. Loads `type: rule` notes (`core/rule_triggers.py`) and injects those whose `triggers` keywords match the prompt — directives, not recall — leading the body within the same char budget
5. Injects bounded note excerpts inside the shared untrusted-content framing (SEC-108); never blocks — malformed stdin, any exception, or retrieval failures without a matching rule print `{}` and exit 0, with diagnostics on stderr only

#### PreToolUse Hook

**Script:** `skills/parsidion/scripts/pre_tool_use_hook.py`

Registered under `PreToolUse` with matcher `Read|Edit` for Claude Code and `apply_patch` for Codex (Codex payloads are Claude-shaped; the hook extracts file targets from the V4A patch body itself). Pushes file-scoped vault recall at the moment a file is opened — the agent never needs a tool call to see the `Debugging/` note covering exactly the file about to be read or edited.

**Configurable options** (section `pre_tool_use_hook` in `config.yaml`): `enabled`, `top_k` (3), `max_chars` (1500), `per_note_chars` (350), `min_term_matches` (2), `cache_seconds` (300 — per-file result cache, positive and negative, persisted across hook invocations), `parsight` (true — also run the semantic leg when the daemon is available; the local `note_index` scan always runs), `recall_timeout_s` (4.0), `debug`.

**Behavior:**
1. Extracts the file path from `tool_input` (or the first Add/Update/Move-to target of a Codex `apply_patch` body)
2. Runs the always-on local `note_index` scan (~ms): metadata rows scored by distinct-token overlap between file-derived tokens (basename stem + project name) and each note's title/tags/stem
3. Optionally runs the parsight semantic leg with a file-derived query, so a note whose title shares no token with the filename is still recalled
4. Loads `type: rule` notes and injects those whose `triggers` match the file path (fnmatch patterns or keywords), leading the body within the same char budget
5. Caches results (including "nothing found") per file for `cache_seconds` so re-reads of the same file are free; never blocks — every failure path prints `{}` and exits 0

#### SubagentStop Hook

**Script:** `skills/parsidion/scripts/subagent_stop_hook.py`

Fires (asynchronously, with `async: true`) when any subagent spawned via the `Agent` tool completes. Reads the subagent's own transcript (`agent_transcript_path`) to detect learnable content and queues it to `pending_summaries.jsonl` for the same AI summarization pipeline used by the SessionEnd hook.

**Configurable options** (section `subagent_stop_hook` in `config.yaml`):

| Key | Default | Description |
|-----|---------|-------------|
| `enabled` | `true` | Set `false` to disable subagent transcript capture entirely |
| `min_messages` | `null` | Minimum assistant message count before queuing (pi transcripts default to `1` when unset) |
| `excluded_agents` | `"vault-explorer,research-agent"` | Comma-separated agent types to skip |
| `transcript_tail_bytes` | `1500000` | Byte ceiling on the subagent transcript tail; bounds huge-line rollouts |

**Behavior:**
1. Checks `subagent_stop_hook.enabled` config (default `true`); exits immediately if disabled
2. Checks `agent_type` against the `excluded_agents` list — skips `vault-explorer` and `research-agent` by default to prevent recursive capture of vault system internals
3. Reads the subagent's `agent_transcript_path` under a byte ceiling (`transcript_tail_bytes`, default 1.5 MB) — line count is unbounded because subagent transcripts do their own message-count gating below
4. Skips subagents with fewer than `min_messages` assistant turns (for pi transcripts, the unset default floor is 1)
5. Runs the same keyword heuristics as SessionEnd to detect significant categories
6. Uses `agent_id` as the deduplication key (via a synthetic path stem) when available
7. Queues to `pending_summaries.jsonl` with `source: "subagent"` and `agent_type` metadata
8. Does **not** update the daily note (too noisy for frequent subagent calls)
9. Does **not** launch the summarizer (deferred to the next SessionEnd)
10. Uses `CLAUDE_VAULT_STOP_ACTIVE` environment guard to prevent recursive invocation

**Why `async: true`:** The hook runs in the background without blocking the subagent or the main session. The `pending_summaries.jsonl` queue is the rendezvous point — the SessionEnd hook's summarizer processes all queued entries, including those from subagents.

### Session Summarizer

**Location:** `skills/parsidion/scripts/summarize_sessions.py`

An on-demand PEP 723 script (requires `anyio`) that processes the `pending_summaries.jsonl` queue and generates structured vault notes using the configured prompt AI backend. `claude-cli` runs use `claude -p`; `codex-cli` runs use `codex exec`; `grok-cli` runs use `grok --prompt-file` with the CLI's own OAuth login (credentials under `~/.grok`). Antigravity runtime hooks can queue transcripts, but there is no Antigravity prompt backend yet. No Claude Agent SDK, Codex SDK, or Grok SDK is required for this path.

The note-writing and chunk-summarizer prompts are externalized versioned templates under `skills/parsidion/templates/prompts/`, rendered through the strict-variable loader in `prompt_templates.py`, and every AI-generated note is stamped with a `prompt_version: <id>@<semver>` field in its frontmatter. See [docs/PROMPTS.md](PROMPTS.md) for the template format, the variable contract, and the opt-in eval harness that scores a prompt edit against a golden transcript set.

**CLI flags:** `--sessions FILE`, `--dry-run`, `--model MODEL`, `--persist`, `--run-doctor`, `--rebuild-graph` / `--no-rebuild-graph` (tri-state override of the `rebuild_graph` config), `--graph-include-daily`, `--retry-dead-letters` (re-queue dead-lettered entries; pairs with `--reason CODE`, `--min-age-days N`, `--max-count N` — the valid reason codes are cataloged in [Dead-letter reason codes](USAGE.md#dead-letter-reason-codes)), `--vault PATH`, `--all-vaults` (process the default and every named vault in one run; mutually exclusive with `--vault` and `--sessions`)

**Configurable options** (section `summarizer` in `config.yaml`):

| Key | Default | Description |
|-----|---------|-------------|
| `model` | `null` | Explicit large-model override; `null` falls back to `ai_models.<backend>.large` |
| `max_parallel` | `5` | Concurrent summarization tasks |
| `transcript_tail_lines` | `400` | Transcript lines to read per entry |
| `transcript_tail_bytes` | `262144` | Byte ceiling on the raw tail; bounds huge-line transcripts (e.g. codex subagent rollouts) so cleaning/chunking cannot explode |
| `max_cleaned_chars` | `12000` | Maximum characters after cleaning |
| `ai_timeout` | `null` | Per-summarizer-prompt timeout in seconds (`null` = the summarizer's 180 s fallback) |
| `cluster_model` | `null` | Chunk-model for hierarchical summarization; `null` falls back to `ai_models.<backend>.small` |
| `dedup_threshold` | `0.80` | Cosine similarity threshold for embedding-based deduplication candidates |
| `dead_letter_retention_days` | `7` | Prune `dead_letters.jsonl` entries older than N days each run (write-gate skips are retried up to `_MAX_SKIPS` (2) before becoming sticky, so the file grows without this); `<=0` disables pruning |
| `doctor_timeout` | `1800` | Ceiling in seconds for the `--run-doctor` sub-run |
| `persist` | `null` | Legacy no-op |
| `rebuild_graph` | `false` | Rebuild visualizer `graph.json` after indexing (same as `--rebuild-graph` CLI flag) |
| `graph_include_daily` | `false` | Include Daily notes in graph rebuild (same as `--graph-include-daily` CLI flag) |
| `graph_incremental` | `true` | Rebuild `graph.json` incrementally — reuse the previous graph and recompute only changed notes (ENH-010; falls back to a full rebuild when the previous graph is missing or was built under different parameters) |

**Behavior:**
1. Reads entries from `pending_summaries.jsonl`
2. Pre-processes each transcript via `preprocess_transcript_hierarchical()`: if the cleaned dialogue fits within `max_cleaned_chars`, it is used as-is; if it exceeds the limit, it is split into chunks, each chunk is summarized by the backend small model (or explicit `cluster_model`), and the chunk summaries are concatenated for the final note prompt
3. **Deduplication:** finds similar existing notes before prompting the backend, using semantic search plus lexical and in-flight candidates
4. Calls the configured prompt backend with the transcript and candidate notes, up to `max_parallel` tasks at a time
5. **Write-gate filter:** applies the backend’s decision to skip the session, merge its insight into an existing note, or return a new note
6. Saves new notes to the appropriate vault subfolder (`Debugging/`, `Patterns/`, `Research/`, etc.) with YAML frontmatter
7. **Automated backlinks:** updates the new note’s `related` field and calls `vault_links.add_backlinks_to_existing()` to link existing notes back to it
8. Removes processed entries from the queue, rebuilds the vault index, and commits via `git_commit_vault`

**When using `ai.backend: claude-cli`, run from a separate terminal** (or with `env -u CLAUDECODE`) because nested Claude CLI invocations are blocked inside Claude Code. Codex-backed summarization uses `codex exec` and grok-backed summarization uses `grok --prompt-file`; neither is affected by the `CLAUDECODE` guard and neither requires the Claude Agent SDK. Run `grok` once interactively to complete its OAuth login before the first grok-backed summarization.

### Vault Doctor

**Location:** `skills/parsidion/scripts/vault_doctor.py` (thin re-export shim) + the stdlib implementations in the `skills/parsidion/scripts/parsidion/doctor/` subpackage (`_state.py`, `check.py`, `cli.py`, `daily.py`, `frontmatter.py`, `graph.py`, `headings.py`, `links.py`, `orchestrator.py`, `permissions.py`, `prefixes.py`, `protocol.py`, `scan.py`, `subfolder.py`, `tags.py`, `trash.py`, `worker.py`).

An on-demand diagnostic and repair tool that scans vault notes for structural issues and fixes them via the configured prompt AI backend (small tier by default; `claude -p`, `codex exec`, or `grok --prompt-file` depending on `ai.backend`). As of ARC-008 / QA-003, the original 3,128-line God module was decomposed into focused submodules behind a `Fixer`/`FixMode` protocol; every public and private symbol the original exposed remains importable from `vault_doctor`, so existing `import vault_doctor` callers and test `monkeypatch` sites keep working byte-for-byte. The shim re-exports doctor functions for existing callers; the implementations import shared dependencies from `parsidion.core`.

**Issue codes detected:**

| Code | Severity | Description |
|------|----------|-------------|
| `MISSING_FRONTMATTER` | error | No YAML frontmatter block |
| `MISSING_FIELD` | error | `date`/`type` missing (all notes); `confidence`/`related` missing (non-daily) |
| `INVALID_TYPE` | error | `type` not in allowed set |
| `INVALID_DATE` | warning | `date` not in YYYY-MM-DD format |
| `ORPHAN_NOTE` | warning | No `[[wikilinks]]` in `related` field; repaired with semantic candidates from `vault-search` |
| `BROKEN_WIKILINK` | warning | Link target not found in vault; auto-repaired via exact stem match, prefix-strip match, or a `vault-search` semantic lookup that never returns a `Daily/` note; removed if no match found |
| `SELF_REF` | warning | Note's `related` field contains a wikilink to itself (skipped for daily notes) |
| `HEADING_MISMATCH` | warning | No `# heading` in body; first `##` heading promoted to `#` when `--fix-headings` is enabled (default) |
| `FLAT_DAILY` | warning | `Daily/YYYY-MM-DD.md` instead of `Daily/YYYY-MM/DD.md` |
| `PREFIX_CLUSTER` | info | 3+ flat notes share a common prefix and could be reorganized into a subfolder |
| `NESTED_FM_KEY` | warning | Indented mapping key; the parser reads it as a top-level scalar |
| `UNTERMINATED_FM_LIST` | error | Inline list opens with `[` but never closes on the same line, so the parser stores it as the scalar `[` and mis-reads every following line |
| `ORPHAN_FM_BRACKET` | warning | Stray `]` left as the first body line by a collapsed inline list |
| `SCALAR_LIST_FIELD` | warning | `tags`/`related`/`sources` holds a bare scalar (`tags: a, b, c`), which collapses to one string and loses every entry |
| `DUPLICATE_FM_KEY` | warning | Same top-level key appears twice; the parser is last-wins, so the earlier value is silently discarded |

Daily notes are exempt from `confidence`, `related`, and orphan checks.

**Frontmatter-syntax checks.** The last five codes exist because `parse_frontmatter` implements a deliberately small YAML subset and never raises: a note using a shape outside that subset silently yields the wrong value, so the scan reported it clean while its tags or sources were quietly dropped. These checks read the raw frontmatter text — the only place the damage is still visible — and mirror the parser's own state machine (block scalars, block sequences) so supported shapes stay silent.

None of the five are in `REPAIRABLE_CODES`, so the AI repair path is never turned loose on structurally broken frontmatter. Two of them have deterministic repairs: since 0.18.0 a Python-only pre-pass (`_run_deterministic_frontmatter_fixes` in `doctor/orchestrator.py`, run before issue classification) repairs `NESTED_FM_KEY` and `SCALAR_LIST_FIELD` with no AI backend call. The other three (`UNTERMINATED_FM_LIST`, `ORPHAN_FM_BRACKET`, `DUPLICATE_FM_KEY`) are detection-only until a human fixes them. Because a `skipped` state entry is permanent (unlike `ok`, which expires after `STATE_STALE_DAYS`), a note whose only issues are detection-only codes is left out of `doctor_state.json` entirely, so every run re-reports it until a human fixes it.

**Prefix-cluster reorganization:** In `--fix` mode, after per-note repairs, the doctor also scans for groups of flat notes that share a common prefix and should be moved into a subfolder. Two cluster types are detected:
- **Exact-stem clusters:** one note's stem is the exact prefix of 2+ sibling notes (e.g. `gpu-voxel-ray-marching-optimizations`, `gpu-voxel-ray-marching-optimizations-0853`, …) — relationship is unambiguous, so these bypass the AI generic-word filter and are moved immediately.
- **First-word clusters:** 3+ notes share the same first `-`-delimited word, and the longest common word prefix names the subfolder. The configured prompt backend vets these clusters; unvetted clusters are not moved.

Notes are moved, wikilinks in all vault notes are updated, `doctor_state.json` is wiped for moved notes, and the vault index is rebuilt. Requires `PREFIX_CLUSTER_MIN = 3` notes per cluster (configurable in source).

**State file:** `<vault>/doctor_state.json` tracks per-note status across runs:
- `ok` — no issues; skipped for 7 days before re-checking
- `fixed` — a repair was applied (prompt AI backend or the deterministic frontmatter pre-pass); re-checked on next run
- `failed` — the prompt AI backend returned no output; retried next run
- `timeout` — the prompt AI backend timed out once; retried one more time
- `needs_review` — timed out on retry; skipped indefinitely, flagged for user
- `skipped` — only non-auto-repairable issues (`FLAT_DAILY`); skipped indefinitely

A legacy `pid` key in an old state file is inert residue. Since SEC-016 the doctor's singleton guard is an `flock` on `<vault>/.doctor.lock`, taken via `vault_fs.try_singleton_lock` in `doctor/cli.py` and released via `atexit`; the kernel releases it automatically when the holder dies, so there is no PID to inspect and no stale-PID handling.

**Additional CLI flags:**

| Flag | Default | Description |
|------|---------|-------------|
| `--fix-frontmatter` | off | Apply backend-suggested frontmatter repairs |
| `--fix` | off | Legacy alias for `--fix-frontmatter` (hidden from `--help`) |
| `notes` (positional) | all notes | Specific notes to check |
| `--fix-all` | off | Run all fix steps (frontmatter, tags, subfolder migration, daily-note migration, **`--strip-prefixes`**, and **`--fix-permissions`**); implies `--execute`. Because `--strip-prefixes` rewrites filenames and updates `[[wikilinks]]` vault-wide, run `--fix-all` on a clean git tree so a rename can be reverted. `--prune-trash` is deliberately not implied (.trash deletion is irreversible). Used by the nightly cron. |
| `--fix-tags` | off | Detect and merge duplicate tags; use `--execute` to apply |
| `--fix-sessions` | off | Detect notes sharing the same `session_id` and suggest consolidation (manual or via vault-deduplicator) |
| `--fix-headings` | on | Promote first `##` to `#` when no `#` heading exists |
| `--no-fix-headings` | — | Disable heading promotion |
| `--fix-permissions` | off | Tighten permissions on sensitive vault files (`chmod 0600` on secrets/config, `0700` on directories); use `--execute` to apply |
| `--strip-prefixes` | off | Strip redundant subfolder prefixes from filenames |
| `--migrate-subfolders` | off | Detect prefix clusters; use `--execute` to move files |
| `--migrate-daily-notes` | off | Rename legacy `Daily/YYYY-MM/DD.md` to `DD-{username}.md`; use `--execute` to apply |
| `--daily-username` | `$USER` | Username suffix for `--migrate-daily-notes` (defaults to `vault.username` config, then `$USER`) |
| `--execute` | off | Apply changes for `--migrate-subfolders`, `--fix-tags`, and `--migrate-daily-notes` |
| `--only RULE` / `--skip RULE` | — | Repeatable, mutually exclusive rule selection by name from `--list-rules`; gates fix modes, scan checks, and the AI repair stage (every scan ends with a per-rule found/fixed/skipped report) |
| `--list-rules` | — | Print the selectable rule catalog (name, kind, risk, description) and exit |
| `--model MODEL` | small tier | Model override for AI repair calls |
| `--vault PATH` | default vault | Target a specific vault (path or configured name) |
| `--jobs N` | `3` | Number of parallel repair workers |
| `--timeout SECS` | `120` | Timeout per AI repair call |
| `--limit N` | `0` | Max notes to repair (0 = unlimited) |
| `--errors-only` | off | Only report/repair notes with errors (skip warnings) |
| `--dry-run` | off | Report issues only; do not call the AI backend |
| `--prune-trash` | off | Delete `.trash` notes older than `--trash-retention-days`; previews without `--execute`. Opt-in only — never implied by `--fix-all` |
| `--trash-retention-days` | `7` | Retention window for `--prune-trash` |
| `--no-state` | off | Ignore state file and rescan all notes |

**Behavior:**
1. Takes an `flock` on `<vault>/.doctor.lock` (`vault_fs.try_singleton_lock`); exits if another instance already holds it, and releases the lock via `atexit` on exit — the kernel releases it on process death, so no stale-PID handling is needed
2. Auto-commits uncommitted vault files whose mtime is >= 15 minutes old (skips deletions; respects `git.auto_commit` config; no-op when vault has no `.git`)
3. Loads `doctor_state.json` and skips notes with `ok`/`skipped`/`needs_review` status
4. Scans remaining notes for issues using stdlib-only checks
5. Records clean notes as `ok` in state (skipped for 7 days)
6. In `--fix-frontmatter` mode: for `BROKEN_WIKILINK` issues, performs Python-only repair — tries exact stem match, then prefix-strip match, then a `vault-search` semantic lookup; replaces the link if a match is found or strips brackets if not. The semantic lookup never returns a `Daily/` note: journals name every project worked that day, so a link that is really a project name scores highest against a journal page, and substituting one satisfies "the link resolves" while destroying what the link meant. Dropping the link is preferred instead, since the backlink pass can refill `related` but a plausible wrong link is never revisited. If removing broken links empties the `related` field, injects semantic candidates (orphan repair). For `ORPHAN_NOTE` and other repairable issues, queries `vault-search` semantically to find up to 5 real candidate wikilinks, injects them into the repair prompt, then calls the configured prompt AI backend (small tier) per note to apply repairs. Falls back gracefully when `vault-search` is not installed or `embeddings.db` is absent. Uses `--jobs` parallel workers (default 3).
7. Commits the repaired notes under a message naming the repair, then reindexes. The reindex stages only `CLAUDE.md`/`TAGS.md`/`MANIFEST.md`, so without this step the repairs would sit uncommitted until an unrelated later hook swept them into a commit that never mentions them.
8. Saves state after each run; escalates double-timeout to `needs_review`
9. `--no-state` rescans all notes regardless of prior results

The vault health summary (clean count, pending repair, needs review, manual fix) is included in `CLAUDE.md` by `update_index.py` after each index rebuild.

### Graph Coverage Checker

**Location:** `skills/parsidion/scripts/check_graph_coverage.py`

A utility script that audits vault tags against the Obsidian graph color groups in `.obsidian/graph.json`. <!-- doc-path: example -->

**Behavior:**
1. Collects all tags used across vault notes
2. Compares against tags defined in each graph color group
3. Reports uncovered tags (used in vault but not in any color group)
4. Reports stale entries (in color groups but not used in any note)
5. Supports `--threshold N` to filter by minimum tag usage count and `--json` for scripting

### Research Agent

**Location:** `agents/research-agent.md`

A Claude Code agent definition (runs on Sonnet) that conducts technical research and saves structured findings to the vault.

**Workflow:**
1. Dispatches `vault-explorer` agent with the research topic to check for existing knowledge — proceeds to web research only for gaps not covered by existing notes
2. Uses NotebookLM (if available) for deep synthesis of source material
3. Uses Brave Search for web research; on Brave rate limits, looks for alternative search tools via `mcpl` only when that CLI is installed
4. Fetches raw HTML via `agentchrome dom get-html "css:html"`, pipes through `~/.claude/skills/parsidion/scripts/html-to-md.py` to get clean noise-free markdown (curl + html-to-md.py as fallback if agentchrome fails)
5. **Always** saves a vault note to the appropriate subfolder with YAML frontmatter — regardless of whether a project-specific destination (e.g. `docs/RESEARCH-NOTES.md` <!-- doc-path: example -->) was also requested
6. If a project-specific doc was requested, also saves there (following the project style guide, no frontmatter)
7. Runs `update_index.py` after saving vault notes
8. Provides a summary report of findings and gaps

### Vault Explorer Agent

**Location:** `agents/vault-explorer.md`

A read-only Claude Code agent (runs on Haiku) that searches the vault for relevant notes and returns a synthesized answer. It is the preferred way to query the vault programmatically — callers dispatch it with a natural language query and receive a structured response with a prose answer and source file paths.

**Trigger phrases:** "search the vault for X", "check the vault", "have we seen this before", "find vault notes about X", "check for prior art on X", "what do we know about X".

**Scope:** Read-only. Does not write files, create notes, or run `update_index.py`.

**Workflow (7 steps):**
1. **Semantic search** — runs `vault_search.py` with the full query; if 3+ results with score ≥ 0.35, skips to step 6
2. **Metadata search** — infers filters from the query (`--folder`, `--type`, `--tag`, `--project`, `--recent-days`) and runs `vault-search` with those flags; if 3+ results, skips to step 6; gracefully handles absent DB
3. **Orient** — reads `~/ParsidionVault/CLAUDE.md` for stats and folder pointers
4. **Extract signals** — identifies key search terms (exception class, package name, feature keyword)
5. **Search by priority folder** — Grep search across folders in priority order by query type:

   | Query type | Folders, in priority order |
   |---|---|
   | Error / exception / bug | `Debugging/` → `Frameworks/` → `Languages/` |
   | Feature / pattern / integration | `Patterns/` → `Frameworks/` → `Projects/` |
   | Cross-project / prior art | `Projects/` → `Patterns/` |
   | Library / tool / CLI | `Tools/` → `Frameworks/` |
   | Research / concepts | `Research/` → all folders |

6. **Rank and read** — ranks candidates by semantic score, then folder priority, then signal frequency; reads top 5 files
7. **Synthesize and return** — returns exactly two sections: `## Answer` (3–7 sentences) and `## Sources` (absolute paths with one-line relevance notes)

**Code-memory bridge (parsight):** When the query is code-shaped — it names a symbol, function, or error string tied to a specific repository, or asks where/how something is implemented — the agent also probes the parsight code-memory graph (gated by `parsight.enabled`/`parsight.binary` config; skipped silently when the daemon is unavailable) and merges code hits into `## Answer` and `## Sources` alongside the vault notes. It never indexes new repos; it is read-only.

**Conflicting guidance:** When recall surfaces notes that give conflicting guidance on the same point, the agent points the caller at `vault-conflicts` for resolution.

**Relationship to other agents:** When the vault has no relevant information, the agent recommends dispatching `research-agent` to research the topic externally and save findings to the vault.

### Project Explorer Agent

**Location:** `agents/project-explorer.md`

A Claude Code agent definition (runs on Opus) that deeply analyzes a software project and saves structured notes to the vault for cross-project pattern reuse.

**Trigger phrases:** "explore project", "analyze project", "document this project", "save project to vault", "catalog project features", "document project features".

**Scope:** Read-only analysis followed by vault writes. Does not modify project source files. Writes exclusively to `~/ParsidionVault/Projects/{project-slug}/` — a dedicated subfolder holding the project root note and all its feature notes.

**Workflow (10 steps):**
1. **Vault check** — semantic search + dispatches `vault-explorer` with `"project {name} architecture features"`; if a project folder already exists, reads the notes, fills gaps, cleans up outdated info (update or remove), and moves orphaned flat `Projects/` files prefixed with the slug into the subfolder
2. **Metadata discovery** — reads `README.md`, `CLAUDE.md`, `pyproject.toml`/`Cargo.toml`/`package.json`/`go.mod`, and `Makefile` to extract project name, language, frameworks, key deps, and entry points
3. **Architecture exploration** — Glob + Read to map top-level directory structure, identify key modules and their responsibilities, locate main entry points, note distinctive structural choices
4. **Feature extraction** — identifies 3–8 reusable features via README sections, `{binary} --help`, module filenames, and Makefile targets; for each: what it does, which files implement it, why it's reusable
5. **Pattern identification** — looks for project-level patterns: config handling, error handling, logging, design patterns (plugin, event-driven, strategy), testing approach, CLI conventions
6. **Load existing tags** — reads the `## Existing Tags` section of the vault `CLAUDE.md` and reuses existing tags wherever possible to avoid tag sprawl
7. **Write project root note** → `~/ParsidionVault/Projects/{project-slug}/{project-slug}.md` (creates or updates; legacy `{project-slug}-overview.md` / `overview.md` files are renamed to this shape): summary, tech stack, 2-level architecture tree, features with wikilinks, key conventions
8. **Write feature pattern notes** → `~/ParsidionVault/Projects/{project-slug}/{feature-slug}.md` for each reusable feature (minimum 3; no project-name prefix — the subfolder provides that context): summary, implementation with file:line refs, replication steps, key learnings
9. **Rebuild index** — runs `update_index.py` so all new notes are immediately searchable via `vault-search`
10. **Summary report** — paths created/updated, skipped features with reasons, index status

**Quality rules enforced:**
- No orphan notes — every `related` field must contain at least one `[[wikilink]]`
- No empty sections — omit headings rather than leaving them blank
- Absolute source paths in the `sources` frontmatter field (never `~`-prefixed)
- Kebab-case filenames without date suffixes (date goes in frontmatter)
- Search before create — updates existing pattern notes rather than creating duplicates

**Relationship to other agents:** Dispatches `vault-explorer` as sub-step 1 for the vault check. Feature pattern notes written in step 8 become available to future `vault-explorer` queries, closing the cross-project knowledge loop.

### Vault Deduplicator Agent

**Location:** `agents/vault-deduplicator.md`

A Claude Code agent definition (runs on Haiku) that scans `~/ParsidionVault/` for near-duplicate note pairs, evaluates each pair, merges confirmed duplicates, and rebuilds the vault index when done.

**Trigger phrases:** "deduplicate the vault", "find duplicate notes", "merge duplicate vault notes", "clean up vault duplicates", "vault has duplicates", "run vault-merge --scan", any request to find or consolidate near-duplicate notes.

**Scope:** Read-only scan followed by selective vault writes (merges) and trash moves. Does not modify project source files. Does not handle single targeted merges — use `vault-merge` directly for those.

**Workflow (4 steps):**
1. **Scan** — runs `vault-merge --scan` to list near-duplicate pairs sorted by cosine similarity
2. **Identify chains** — inspects for chain dependencies (a stem appearing as both NOTE_A in one pair and NOTE_B in another); chains must be processed sequentially within a single agent
3. **Batch into parallel groups** — groups independent pairs (no shared stems) into batches of up to 5, dispatched as parallel subagents (Haiku); for each pair: reads both notes, evaluates overlap (same `session_id`, timestamped variant, body subset), executes `vault-merge NOTE_A NOTE_B --no-index --execute` if confirmed, or skips if content is genuinely distinct
4. **Rebuild index** — after all subagents complete, runs `update_index.py` once

**Default scan threshold:** `0.92` (matches the `vault-merge --scan` default; the agent supplies it explicitly for deterministic results).

**Relationship to other tools:** Delegates the actual merge and index operations to `vault-merge` and `update_index.py`. Preferred NOTE_A is the base name (no timestamp suffix) so it survives the merge.

### Vault Common Library

**Location:** the stdlib library implementations in `skills/parsidion/scripts/parsidion/core/` (`yaml_lite.py`, `frontmatter.py`, `note_index.py`, `note_docs.py`, `vault_config.py`, `vault_schema.py`, `vault_path.py`, `vault_fs.py`, `vault_index.py`, `vault_hooks.py`, `vault_adaptive.py`, `vault_links.py`, `vault_constants.py`, `vault_metrics.py`, `vault_health.py`, `subproc_util.py`, `ai_backend.py`, `parsight_backend.py`, `transcript_reader.py`, `otlp_metrics.py`, `rule_triggers.py`). The former flat re-export shims (`vault_common.py`, `vault_config.py`, …) were retired in ARC-200 step 2: each `parsidion/<name>.py` file remains in the wheel as a raising stub whose ImportError names its `parsidion.core.*` replacement. `core/transcript_reader.py` is the unified byte-bounded transcript tail reader (ENH-018) and `core/vault_schema.py` is the typed config schema every config default derives from (ARC-007).

The shared utility library used by all hook scripts and the index generator. Uses only Python stdlib (no third-party dependencies). As of ARC-005, the implementation has been split into focused sub-modules; ARC-004 moved these implementations into the `core/` subpackage and added `tests/test_stdlib_only.py` (ARC-201 moved everything under the `parsidion.*` namespace and ARC-200 step 2 retired the re-export shims behind which the split originally hid), which enforces the stdlib-only constraint by importing every `core/*` module and hook in a fresh interpreter with 12 third-party modules (`rich`, `fastembed`, `sqlite_vec`/`sqlitevec`, `anyio`, `yaml`/`pyyaml`, `numpy`, `PIL`/`pillow`, `requests`, `aiohttp`) poisoned in `sys.modules` — a forbidden import, even a transitive one, fails the gate.

**Key functions:**

| Function | Purpose |
|----------|---------|
| `parse_frontmatter()` | Parse the supported YAML frontmatter subset (implemented in `core/frontmatter.py`) |
| `get_body()` | Returns markdown content after frontmatter |
| `extract_title()` | Extract H1 heading or stem as the note title |
| `get_embeddings_db_path()` | Return the path to `embeddings.db` |
| `ensure_note_index_schema(conn)` | Creates `note_index` table and 6 indexes (folder, note_type, project, mtime, tags, date) in an open SQLite connection; idempotently ALTER-migrates the `date`, `prompt_version`, and `incoming_stems` (ENH-021 reverse-link adjacency) columns onto older tables |
| `query_note_index(*, tag, folder, note_type, project, recent_days, limit)` | DB-first metadata query; returns `None` (not `[]`) when DB absent to signal file-walk fallback |
| `load_graph_metadata()` | Load per-note graph metadata (`path`, `related`, `incoming_links`, `tags`) from the `note_index` table; returns `None` when DB/table absent so graph-retrieval callers fall back gracefully |
| `parse_related_stems(related_str)` | Extract note stems from a `related` column value, accepting both bare comma-separated and `[[wikilink]]` form |
| `find_notes_by_project()` | Search by `project` frontmatter field — DB-first, falls back to file walk |
| `find_notes_by_tag()` | Search by tag in `tags` list — DB-first, falls back to file walk |
| `find_notes_by_type()` | Search by `type` frontmatter field — DB-first, falls back to file walk |
| `find_recent_notes()` | Find notes modified within N days — DB-first, falls back to file walk |
| `read_note_summary()` | Extract title + first few body lines |
| `build_compact_index()` | Build a compact one-line-per-note index string for context injection; moved here from `session_start_hook.py` and also used by `parsidion-mcp` |
| `build_context_block()` | Assemble notes into a character-budgeted context string (verbose mode) |
| `get_project_name()` | Derive project name from cwd or git root |
| `ensure_vault_dirs()` | Create missing vault directories and Templates symlink |
| `today_daily_path()` | Return the `Daily/YYYY-MM/DD-{username}.md` path for today |
| `create_daily_note_if_missing()` | Create today's daily note from template |
| `slugify()` | Convert text to kebab-case filename |
| `all_vault_notes()` | Return all `.md` files in the vault (excluding `EXCLUDE_DIRS`) |
| `git_commit_vault()` | Stage and commit vault changes; respects `git.auto_commit` config |
| `load_config()` | Load and cache `config.yaml` plus the local overlay for the selected vault |
| `get_config()` | Look up a config value by section/key with fallback default |
| `env_without_claudecode()` | Return `os.environ` copy with `CLAUDECODE` unset and `PARSIDION_INTERNAL=1` set for Parsidion-launched CLI agents; `_SAFE_ENV_KEYS` allowlist forwards `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_CUSTOM_HEADERS`, `ANTHROPIC_DEFAULT_{HAIKU,SONNET,OPUS}_MODEL`, `API_TIMEOUT_MS`, and `HTTPS_PROXY`/`HTTP_PROXY` so proxy/org/Bedrock configurations reach subprocesses |
| `apply_configured_env_defaults()` | Populate missing Anthropic-compatible runtime env vars from `~/ParsidionVault/config.yaml` `anthropic_env`; real environment variables still win |
| `flock_exclusive()` | Acquire an exclusive file lock (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows CPython) |
| `flock_shared()` | Acquire a shared lock on POSIX, or an exclusive lock on Windows CPython |
| `funlock()` | Release a file lock |
| `parse_transcript_lines()` | Extract assistant texts from JSONL transcript lines |
| `detect_categories()` | Keyword heuristic scanner returning category→excerpt mappings |
| `append_to_pending()` | Deduplication-safe queue writer for `pending_summaries.jsonl`; includes `source` and `agent_type` metadata |
| `write_hook_event()` | Append a structured JSON event to `hook_events.log` with rotation |
| `validate_config()` | Validate `config.yaml` and return a list of warning messages |
| `get_last_seen_path()` | Return path to `last_seen.json` (per-project session timestamp tracking) |
| `load_last_seen()` | Load per-project last-seen timestamps |
| `save_last_seen()` | Save a last-seen timestamp for a project |
| `extract_text_from_content()` | Extract plain text from a string or list-of-dicts content block |
| `read_last_n_lines()` | Efficiently read the last N lines of a file |
| `migrate_pending_paths()` | Migrate old-format pending entries to current schema |
| `get_usefulness_path()` | Return path to `usefulness.json` (adaptive context scoring) |
| `load_usefulness_scores()` | Load per-note usefulness scores for adaptive context |
| `get_injected_stems()` | Get list of note stems injected in the last session for a project |
| `save_injected_notes()` | Save the list of injected note stems for a project |
| `update_usefulness_scores()` | Update usefulness scores based on which injected notes were referenced |
| `TRANSCRIPT_CATEGORIES` | Keyword lists for four learning categories (error_fix, research, pattern, config_setup) |
| `TRANSCRIPT_CATEGORY_LABELS` | Human-readable labels for category keys |

**Configuration system:** `load_config()` reads the selected vault’s `config.yaml` on first call, deep-merges an optional `config.local.yaml` overlay (always gitignored) over it section-by-section, and caches the merged result for the process lifetime via `functools.lru_cache`. The file is parsed by `_parse_config_yaml()`, a stdlib-only YAML section walker that handles section keys and nested mappings such as `ai_models`; its scalar/comment tokenization comes from `core/yaml_lite.py` (see the shared YAML subset note below). `get_config(section, key, default)` provides the lookup API used by all hooks and the summarizer; `validate_config()` is available as a standalone helper that returns a list of human-readable warnings. Anthropic-compatible transport settings can also be defined in `anthropic_env` using their real env var names (for example `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, and `API_TIMEOUT_MS`), with precedence **environment > `anthropic_env` > default behavior**.

**Shared YAML subset (ENH-024):** `core/yaml_lite.py` is the single home of the YAML subset this project understands — the token-level rules (key/value splitting, quote stripping, scalar coercion, inline `[a, b]` arrays, quote-aware `# comment` stripping, and the dump/quoting policy that makes emitted values round-trip) shared by the three former hand-rolled dialects: the `config.yaml` parser (`vault_config._parse_config_yaml`), the note frontmatter parser (`frontmatter.parse_frontmatter` / `serialize_frontmatter`), and the `vaults.yaml` reader (`vault_path.read_vaults_yaml`). This subset — not YAML 1.2 — is the only YAML the project parses or emits; new syntax must be added there, with tests, in one place rather than as a fourth private dialect. `tests/test_yaml_lite.py` covers every quoting/comment/array rule, and differential fixtures under `tests/fixtures/yaml_lite/` pin each consumer's parse output byte-for-byte against the pre-consolidation parsers.

**Design decisions:**
- No external dependencies (stdlib only) for maximum portability in hook contexts
- Custom YAML parser via regex rather than importing `pyyaml`; the config parser (`_parse_config_yaml`) is similarly stdlib-only
- File walking excludes `.obsidian/`, `Templates/`, `.git/`, `.trash/`, `TagsRoutes/`
- ARC-005 split: implementation lives in focused submodules inside `parsidion/core/` (the former `vault_common.py` re-export facade was retired in ARC-200 step 2) (`vault_config`, `vault_schema`, `vault_constants`, `vault_path`, `vault_fs`, `vault_index`, `vault_hooks`, `vault_adaptive`, `vault_links`, `vault_metrics`, `vault_health`, `subproc_util`, `yaml_lite`, `frontmatter`, `note_index`, `note_docs`, plus `ai_backend`, `parsight_backend`, `transcript_reader`, `otlp_metrics`, `rule_triggers`) to reduce per-file LOC and improve maintainability. `core/rule_triggers.py` loads and matches `type: rule` note triggers, shared by the UserPromptSubmit and PreToolUse hooks

### Index Generator

**Location:** `skills/parsidion/scripts/update_index.py`

Rebuilds the vault’s `CLAUDE.md`, `TAGS.md`, and folder manifests from indexed note metadata when available, or parses notes directly on the full-build path. Includes a PID singleton guard (`~/ParsidionVault/index.pid`) that exits immediately if another instance is already running, preventing concurrent index rebuilds.

**Output:**
- Lean root `CLAUDE.md` with sections: **Quick Stats** (note count, last updated, vault health, stale count), **Top Tags** (top 20), **Recent Activity** (last 7 days, max 20), **Folders** (counts with MANIFEST pointers)
- `TAGS.md` with full tag cloud (frequency-sorted) and machine-readable tag list (used by the summarizer to avoid duplicating tags)
- **Staleness markers:** notes with zero incoming wikilinks AND older than 30 days are flagged `[STALE?]` in MANIFEST listings and the Quick Stats stale count. Notes are never auto-deleted — only surfaced for review.
- **Per-folder `MANIFEST.md` files:** a table-format index (Note | Tags | Summary) written inside each subfolder after every rebuild, allowing quick orientation within a domain without loading the full root index. Stale notes are marked with ⚠️.
- **`note_index` DB upsert:** incremental mode updates `note_index` before the docs are rendered, and full mode calls `_write_note_index_to_db()` after rendering to upsert note metadata and prune deleted rows. Rows include the `incoming_stems` reverse-link adjacency (ENH-021): after all notes' outgoing `related` links are parsed, the indexer inverts the map in one pass and stores each note's source stems as a JSON array — the full re-inversion each run keeps the column correct across incremental rebuilds too. The write is a no-op when `embeddings.db` does not yet exist; if the background embeddings build creates the database during the run, the indexer populates it before exiting.

### Metadata Query (vault-search filter mode)

**Location:** `skills/parsidion/scripts/parsidion/vault_search.py` (unified CLI)

`vault-search` operates in four modes depending on arguments:

- **Semantic mode** (positional `QUERY`): queries parsight when selected and available, or embeds the query with fastembed and retrieves top-K notes by cosine similarity. Results include a `score` field.
- **Metadata mode** (filter flags, no `QUERY`): queries the `note_index` table in `embeddings.db` using SQL. Results set `score` to `null`.
- **Full-text body search** (`--grep`/`-G` flag): scans note bodies for a regex/literal pattern. `--grep-case` enables case-sensitive matching. Results set `score` to `null`. Can be combined with metadata filters (e.g. `vault-search --grep "pattern" -f Patterns`).
- **Interactive TUI** (`--interactive`/`-i`): curses-based interface with real-time search results, keyboard navigation, and editor integration. Results update as you type.

Noninteractive modes produce the same JSON output structure when JSON output is selected. The `vault-explorer` agent uses metadata mode as its Tier 2 search step (after semantic, before grep fallback).

**Output formats** (all modes):

| Flag | Short | Description |
|------|-------|-------------|
| `--json` | `-j` | JSON array output (default) |
| `--text` | `-t` | Human-readable one-line-per-note output |
| `--rich` | `-r` | Rich-colorized one-line-per-note (score green/yellow/red, folder cyan, tags dim) |

**Full-text search flags:**

| Flag | Short | Description |
|------|-------|-------------|
| `--grep PATTERN` | `-G` | Search note bodies for a regex/literal pattern (case-insensitive by default) |
| `--grep-case` | — | Make `--grep` matching case-sensitive |

**Metadata filter flags:**

| Flag | Short | Description |
|------|-------|-------------|
| `--tag TAG` | `-T` | Filter by exact tag token (comma-sep list match) |
| `--folder FOLDER` | `-f` | Filter by exact folder name |
| `--type TYPE` | `-k` | Filter by `note_type` field |
| `--project PROJECT` | `-p` | Filter by `project` field |
| `--recent-days N` | `-d` | Notes modified within N days |
| `--changed-since DATE` | `-c` | Notes modified on/after `YYYY-MM-DD` (file mtime) |
| `--as-of DATE` | `-A` | Point-in-time view: notes whose frontmatter `date` is on/before `YYYY-MM-DD` |
| `--limit N` | `-l` | Max results for metadata mode (default: 50) |

**Semantic-mode flags:**

| Flag | Short | Description |
|------|-------|-------------|
| `--top N` | `-n` | Max results (default: `embeddings.top_k` in config) |
| `--min-score F` | `-s` | Minimum cosine similarity threshold |
| `--model ID` | `-m` | fastembed model ID |
| `--backend` | `-B` | Backend override: `auto` (default), `parsight`, `embeddings`, or `none` |

**Global flags:**

| Flag | Short | Description |
|------|-------|-------------|
| `--vault PATH\|NAME` | `-V` | Target a specific vault (path or name from `vaults.yaml`) |
| `--include-superseded` | — | Include retired notes (`status: superseded`) in semantic and metadata results, for explicit history queries |

**Environment variables** (`VAULT_SEARCH_*` prefix; precedence: CLI flag > env var > config.yaml > default):

| Variable | Description |
|---|---|
| `VAULT_SEARCH_FORMAT` | Default output format: `json`, `text`, or `rich` |
| `VAULT_SEARCH_MIN_SCORE` | Minimum cosine similarity threshold |
| `VAULT_SEARCH_TOP` | Max semantic results |
| `VAULT_SEARCH_LIMIT` | Max metadata results |
| `VAULT_SEARCH_MODEL` | fastembed model ID |

**Graceful degradation:** metadata queries fall back to a file walk when the index is unavailable, and semantic search returns `[]` when neither retrieval backend is available.

**Optional parsight backend:** when the external parsight code-memory daemon is installed and the vault is indexed, `search.backend: auto` (default) routes semantic-mode queries to parsight's hybrid BM25+vector+graph retrieval instead of this local cosine-similarity path, with silent fallback to embeddings on any failure. See [docs/PARSIGHT.md](PARSIGHT.md) for configuration, score semantics, and the degradation matrix. _(parsight itself is not yet publicly available — coming soon; the local embeddings path is the always-on default until it ships.)_

**Global CLI:** installed via `uv tool install --editable ".[tools]"` from the repo root, or `uv run install.py --install-tools`. Places `vault-search` in `~/.local/bin/` (Linux/macOS) or `%APPDATA%\Python\Scripts` (Windows).

### Vault Links Library

**Location:** `skills/parsidion/scripts/parsidion/core/vault_links.py`

A shared stdlib-only module that encapsulates all backlink operations. Refactored out of `summarize_sessions.py` so the same logic is available to `parsidion-mcp` without code duplication.

**Key functions:**

| Function | Purpose |
|----------|---------|
| `find_related_by_tags(new_note_path, new_tags, max_links=5, vault_notes=None, vault=None)` | Returns candidate `[[wikilinks]]` by tag overlap with the new note's tags; pass `vault_notes` to avoid a redundant vault walk (ARC-010) |
| `find_related_by_semantic(new_note_path, vault_root=None, max_links=5, tag_strs=None, vault=None)` | Returns candidate wikilinks via a `vault-search` subprocess; falls back gracefully when `vault_search.py` or `embeddings.db` is absent. `vault_root` is a deprecated alias for `vault` |
| `inject_related_links(note_path, new_links)` | Adds `[[wikilinks]]` to the `related` frontmatter field of `note_path`, skipping duplicates; atomic write |
| `add_backlinks_to_existing(new_note_path, related_notes, vault_notes=None, vault=None)` | For each `[[stem]]` in `related_notes`, locates the corresponding note file and injects a back-reference to `new_note_path` via `inject_related_links()`. Pass `vault_notes` to avoid a per-call vault walk (ARC-010) |

**Design:** stdlib-only for maximum portability. Falls back gracefully when `vault-search` is not installed or `embeddings.db` is absent.

### CLI Utilities

#### vault-new

**Location:** `skills/parsidion/scripts/parsidion/vault_new.py` · Global command: `vault-new` (after `--install-tools`)

Scaffolds a new vault note with pre-populated frontmatter, a title, and a placeholder body.

**CLI flags:**

| Flag | Description |
|------|-------------|
| `--type TYPE` | Note type: `pattern`, `debugging`, `research`, `tool`, `language`, `framework`, `project`, `knowledge`, `rule`, `fork` |
| `--title TITLE` | Note title (used as H1 heading and to derive the kebab-case filename) |
| `--project PROJECT` | Optional project tag |
| `--tags TAGS` | Comma-separated tag list |
| `--open` | Open the new note in `$EDITOR` after creation |

**Behavior:** Derives the filename with `_build_slug()`, resolves the target folder from the vault’s taxonomy, writes the note, and optionally opens it.

#### vault-stats

**Location:** `skills/parsidion/scripts/parsidion/vault_stats.py` · Global command: `vault-stats` (after `--install-tools`)

Analytics CLI for vault health and activity. All modes output to stdout; Rich formatting is used when available.

**CLI modes:**

| Flag | Description |
|------|-------------|
| `--health` | Composite vault health score (the default mode when no flag is given; ENH-007). Eight scored dimensions (index freshness, queue health, graph connectivity, metadata quality, embedding coverage, tag hygiene, file hygiene, hook latency — ENH-019) with a weighted overall grade. Each unhealthy dimension carries a concrete next-action command. `--json` emits machine-readable output (consumed by the MCP server and the visualizer); `--fast` skips the metadata-quality scan so the report renders in <1s on a 7k-note vault. |
| `--summary` | Note counts, most active folders, top tags, growth trend |
| `--stale` | Notes with no incoming wikilinks that are older than 30 days |
| `--top-linked` | Most-referenced notes (by incoming wikilink count) |
| `--by-project` | Note count per project tag |
| `--growth` | Notes added per week (rolling 8-week window) |
| `--tags` | Tag frequency cloud |
| `--dashboard` | All modes combined into a full report |
| `--pending` | Pending queue status (count, source breakdown, estimated token cost) |
| `--graph` | Knowledge graph metrics (average degree, hub notes, isolated clusters, orphans) |
| `--hooks N` | Last N hook events from `hook_events.log` (default: 20); pair with `--hooks-window DAYS` for a per-hook latency table (count/p50/p95/max/timeouts) over N days plus a SessionStart budget warning |
| `--weekly` | Generate weekly rollup note from daily notes for the current ISO week (preview with `--dry-run`) |
| `--monthly` | Generate monthly rollup note from daily notes for the current month (preview with `--dry-run`) |
| `--timeline N` | Activity bar chart of notes created per day for last N days (default: 30) |
| `--summarizer-progress` | Live feedback from a running `summarize_sessions.py` |

The health-score module lives at `skills/parsidion/scripts/parsidion/core/vault_health.py` (stdlib-only; the former `vault_health.py` re-export shim was retired to a raising stub in ARC-200 step 2). Frontmatter and wikilink validity reuses `vault_doctor.scan_notes_readonly` — the same `check_note` path the repair pipeline uses — so there is exactly one validator.

#### vault-export

**Location:** `skills/parsidion/scripts/parsidion/vault_export.py` · Global command: `vault-export` (after `--install-tools`)

Exports vault notes to different formats. Uses the `note_index` DB when available; falls back to a file walk.

**CLI modes (mutually exclusive; default is `--list`):**

| Flag | Description |
|------|-------------|
| `--html [OUTPUT_DIR]` | Export notes as static HTML files |
| `--zip [OUTPUT_FILE]` | Zip export of `.md` files |
| `--list` | List what would be exported (default) |

**Filter flags (all modes):**

| Flag | Description |
|------|-------------|
| `--project PROJECT` | Only export notes for this project |
| `--folder FOLDER` | Only export notes from this folder |
| `--tag TAG` | Only export notes with this tag |

#### vault-merge

**Location:** `skills/parsidion/scripts/parsidion/vault_merge.py` · Global command: `vault-merge` (after `--install-tools`)

Merges two vault notes into one. Accepts either absolute paths or stem names (case-insensitive search across the vault).

**Merge usage:** `vault-merge NOTE_A NOTE_B [--output OUTPUT] [--dry-run] [--execute]`

Without `--execute`, prints the proposed merged content and exits. With `--execute`, writes the merged note, moves `NOTE_B` to `.trash/`, and updates all wikilinks across the vault. The merged note's `provenance` frontmatter field is set to the source notes' `provenance` (or `inferred` when unset) so the merge is traceable; `provenance` is one of `explicit | inferred | corrected | observed | imported`.

**Scan usage:** `vault-merge --scan [--threshold SCORE] [--top N]`

Scans all vault notes for near-duplicate pairs using embedding similarity. Reports candidate pairs above `--threshold` (default `0.92`), limited to `--top` pairs (default `50`).

#### vault-conflicts

**Location:** `skills/parsidion/scripts/parsidion/vault_conflicts.py` · Global command: `vault-conflicts` (after `--install-tools`)

The contradiction-detection companion to `vault-merge` (which merges near-duplicates). Clusters notes by embedding similarity, then asks the configured prompt AI backend whether any pair within a cluster makes mutually-exclusive claims, and persists the findings to `conflicts/report.json`. <!-- doc-path: example -->

**Usage:** `vault-conflicts [--threshold SCORE] [--top N] [--vault PATH] [--scan-only] [--json] [--no-ai] [--execute]`

Every run scans and writes `conflicts/report.json`. When the scan finds contradictions, the interactive terminal UI opens unless `--scan-only` or `--json` is set; `--json` also prints the report to stdout. `--no-ai` runs clustering only without calling the AI backend. Review actions preview changes by default; pass `--execute` to apply keep-A or keep-B choices through supersession. The detector considers up to eight notes from each cluster.

Pairwise similarity uses `sqlite-vec` when available and falls back to Python cosine similarity. Without embeddings there are no candidate clusters.

#### vault-review

**Location:** `skills/parsidion/scripts/parsidion/vault_review.py` · Global command: `vault-review` (after `--install-tools`)

Curses TUI for reviewing entries in `pending_summaries.jsonl` before they are processed by the summarizer.

**CLI modes:**

| Flag | Description |
|------|-------------|
| (none) | Launch interactive curses TUI |
| `--list` | Print pending sessions without TUI |
| `--clear` | Remove all entries from queue (with confirmation) |

**TUI key bindings:**

| Key | Action |
|-----|--------|
| `j` / Down | Move selection down |
| `k` / Up | Move selection up |
| `d` | Dump transcript excerpt (first 20 lines) |
| `y` | Approve entry (adds `"status": "approved"`) |
| `n` | Reject entry (removes from queue) |
| `s` | Skip entry (no change) |
| `q` | Quit |

#### vault-supersede

**Location:** `skills/parsidion/scripts/parsidion/vault_supersede.py` · Global command: `vault-supersede` (after `--install-tools`)

Retires or restores a note via the supersession contract. Retiring writes `status: superseded` and `superseded_by: ["[[replacement]]"]` into the note's frontmatter and appends a quotable body line (`> Superseded by [[X]] on YYYY-MM-DD: <reason>`) for human readers. Retired notes stay on disk for audit and keep their wikilinks, but are excluded from every retrieval surface (`note_index` queries, walks, semantic search, session-start and prompt-submit recall, backlink suggestions, analytics); `vault-search --include-superseded` reads them back for explicit history queries.

**Usage:** `vault-supersede NOTE REPLACEMENT --reason "why" [--execute]` to retire, or `vault-supersede NOTE --revert [--execute]` to restore.

| Flag | Description |
|------|-------------|
| `--reason TEXT` | Why the note is retired; recorded in the body line |
| `--revert` | Un-retire: remove `status`/`superseded_by` and the body line |
| `--execute` | Apply the change (without it the run is a preview) |
| `--vault PATH\|NAME` / `-V` | Target a specific vault |

Dry-run is the default. After `--execute`, the vault is committed (`git.auto_commit` aware) and the `note_index` is rebuilt so the retirement is live everywhere at once. Frontmatter is re-serialized canonically: YAML comments inside the frontmatter block are not preserved, but every field value is.

### Trigger Evaluation

**Location:** `skills/parsidion/scripts/run_trigger_eval.py`, `skills/parsidion/scripts/run_trigger_eval.sh` (macOS/Linux), `skills/parsidion/scripts/run_trigger_eval.bat` (Windows)

A standalone eval harness that measures how accurately Claude invokes the skill based on its SKILL.md description. Uses a "skill-selection simulation" approach: presents Claude with the skill description alongside distractor skills and asks whether it would invoke `parsidion` for each test query.

**How it works:**
1. Parses the `name` and `description` from SKILL.md frontmatter
2. Presents 20 test queries (10 should-trigger, 10 should-not-trigger) to Claude via `claude -p`
3. Each query runs 3 times for statistical reliability (60 total API calls)
4. Uses 6 parallel workers via `ProcessPoolExecutor`
5. Computes precision, recall, accuracy, and per-query pass rates
6. Writes results to `~/.claude/skills/parsidion/eval_results.json`

**Important:** Must be run from a **separate terminal** (not inside Claude Code) because `claude -p` cannot be nested inside an active session. The shell wrappers `run_trigger_eval.sh` (macOS/Linux) and `run_trigger_eval.bat` (Windows) handle unsetting the `CLAUDECODE` environment variable.

**Distractor skills** (5 real skills from the user's setup) are included in the prompt to simulate realistic skill selection. Without distractors, results would be unrealistically optimistic.

### Context Preview Script

**Location:** `scripts/show-context`

A shell script that previews what vault context would be injected at session start for a given project directory. Useful for debugging the SessionStart hook without launching a full Claude Code session.

**Usage:**
```bash
# Preview context for the current directory
./scripts/show-context

# Preview context for a specific project
./scripts/show-context /path/to/project
```

Requires `jq` to be installed. The script invokes `session_start_hook.py` with a synthetic JSON input and extracts the `additionalContext` field from the hook output.

### Vault Visualizer

**Location:** `visualizer/` (Next.js app) · `skills/parsidion/scripts/build_graph.py` (graph data builder)

An interactive browser-based interface for reading and navigating vault notes through dual-mode viewing. Documented in detail in [VISUALIZER.md](VISUALIZER.md).

**Key features:**
- **Read mode:** Markdown rendering with multi-tab browsing and persistent state
- **Graph mode:** Force-directed visualization powered by pre-computed semantic embeddings and explicit wikilinks
- **Unified search** (⌘K) across titles, tags, and folders
- **File Explorer sidebar** with hierarchical folder navigation; clicking a file in sidebar opens it in Read mode and flies to its node in Graph mode

**Build pipeline:**

```bash
# 1. Build embeddings (if not already built)
uv run --no-project ~/.claude/skills/parsidion/scripts/build_embeddings.py

# 2. Build graph.json from embeddings.db
uv run --no-project ~/.claude/skills/parsidion/scripts/build_graph.py

# 3. Run the dev server
cd visualizer && bun dev
```

`skills/parsidion/scripts/build_graph.py` is a PEP 723 script (depends on `numpy`). It reads `embeddings.db`, computes pairwise cosine similarity between note vectors, extracts wikilink edges from `related` frontmatter fields, and writes `graph.json` into the vault root (e.g. `~/ParsidionVault/graph.json`). Each vault owns its own `graph.json`; the file is gitignored in the vault (rebuilt locally, not synced). The visualizer serves it via the `GET /api/graph?vault=` API route.

The `update_index.py` indexer and `summarize_sessions.py` summarizer both accept a `--rebuild-graph` flag to rebuild `graph.json` after each vault write. The nightly scheduler can also be configured with `--rebuild-graph` to keep the graph current automatically.

### parsidion-mcp

**Location:** `parsidion-mcp/` · Python package

A [FastMCP](https://github.com/jlowin/fastmcp)-based MCP server that exposes vault read, write, search, and maintenance operations to Claude Desktop and any MCP-capable client. Documented in detail in [MCP.md](MCP.md).

**Purpose:** Claude Desktop has no native mechanism to access the vault. `parsidion-mcp` bridges this gap by running as a local stdio MCP server, wrapping `parsidion.core` and the vault CLIs behind eight MCP tools.

**Eight tools exposed:**

| Tool | Description |
|------|-------------|
| `vault_search` | Semantic vector search and structured metadata filtering |
| `vault_read` | Read a note by stem or absolute path (path-containment enforced) |
| `vault_write` | Write or update a vault note with frontmatter validation |
| `vault_context` | Session-start-style context injection (compact index or full summaries) |
| `rebuild_index` | Trigger `update_index.py` from within a conversation |
| `vault_doctor` | Run vault health scan and automated repair |
| `vault_health` | Composite 0–100 vault-health score across eight dimensions (ENH-007); subprocess wrapper around `vault-stats --health --json` |
| `code_search` | Hybrid BM25+vector+graph code search via the parsight backend |

**Installation:**

```bash
cd parsidion-mcp
uv tool install --editable .
# Then add to Claude Desktop's MCP config: parsidion-mcp
```

### Obsidian Integration

The default vault at `~/ParsidionVault/` (or legacy `~/ClaudeVault/` when upgrading) is plain markdown — no Obsidian required. If you open it in [Obsidian](https://obsidian.md/), you get graph view, search, and wikilink navigation, but all core functionality (hooks, search, summarizer) works without it.

**Templates:** The `Templates/` directory is a symlink to the skill's `templates/` folder, making 11 note templates and the reference `config.yaml` available:

| Template | Note Type |
|----------|-----------|
| `daily.md` | Session summaries |
| `project.md` | Per-project context |
| `language.md` | Language-specific knowledge |
| `framework.md` | Framework knowledge |
| `pattern.md` | Design patterns |
| `debugging.md` | Error patterns and fixes |
| `tool.md` | CLI tools and packages |
| `knowledge.md` | General knowledge and reference material |
| `research.md` | Deep-dive research |
| `rule.md` | Behavioral directives injected when a `triggers` entry matches |
| `fork.md` | Improvement-fork build ideas surfaced at session start |
| `config.yaml` | Reference config with all defaults |

## Configuration

All hooks and the summarizer support a centralized configuration file at `~/ParsidionVault/config.yaml`. A reference template with all options documented is shipped at `templates/config.yaml`; copy it into the vault to get started (`cp ~/.claude/skills/parsidion/templates/config.yaml ~/ParsidionVault/config.yaml`). The installer does **not** copy the template automatically — it only writes individual keys into an existing `config.yaml` (for `--enable-ai`, `--enable-embeddings`, `--vault-username`, etc.). A missing `config.yaml` is a normal state: every option has a built-in default, and the file is created on first use of those flags. An optional `config.local.yaml` overlay (same vault directory, always gitignored by the installer) is deep-merged over `config.yaml` section-by-section, so secrets or machine-specific overrides can live in the local-only file while a secret-free `config.yaml` is git-synced (or vice versa). The pi adapter extension may inspect `anthropic_env` for `/parsidion` status display, but it does not apply runtime overrides itself; Python remains the runtime authority.

**Precedence:** script defaults → `config.yaml` → `config.local.yaml` → CLI arguments.

**Sections:** (generated from `core/vault_schema.py` by `scripts/gen_config_docs.py` — `make config-docs`; do not hand-edit the block below)

<!-- config-reference:start -->
```yaml
# Prompt backend selection. Chooses which prompt backend the hooks and the
# summarizer use for AI calls. Default ``auto`` picks the first available
# backend: claude-cli on a Claude Code machine, codex-cli where ``codex`` is
# on PATH; ``PARSIDION_RUNTIME=grok`` hints grok-cli. ``none`` disables AI
# features entirely.
ai:
  backend: auto  # auto | claude-cli | codex-cli | grok-cli | none

# Per-backend model configuration. Each backend has a ``small`` and ``large``
# tier: hooks use ``small`` (haiku-equivalent) for fast classification; the
# summarizer uses ``large`` (sonnet-equivalent) for note generation. Values
# are passed verbatim to the backend CLI.
ai_models:
  # {small, large} model ids for the claude-cli backend
  claude:
    small: claude-haiku-4-5-20251001
    large: claude-sonnet-4-6
  # {small, large} model ids for the codex-cli backend
  codex:
    small: gpt-5.6-luna
    large: gpt-5.6-terra
  # {small, large} model ids for the grok-cli backend
  grok:
    small: grok-4.6
    large: grok-4.6

# ``claude -p`` invocation (ai_backend.py). Only used when ``ai.backend`` is
# ``claude-cli`` (or ``auto`` resolves to it). ``minimal_context`` (default
# true) passes ``--system-prompt`` and runs from a clean scratch cwd so
# ``claude -p`` does not ingest the project's CLAUDE.md chain — parsidion
# prompts are self-contained text transforms.
claude_cli:
  minimal_context: true  # Replace the system prompt, run from a clean scratch cwd, and point CLAUDE_CONFIG_DIR at a scratch dir so neither the project's CLAUDE.md chain nor the user's global CLAUDE.md/skills/agents/MCP servers load — measured ~73k fewer input tokens per call
  system_prompt: null  # Override the minimal system prompt text
  timeout: null  # Per-prompt timeout in seconds

# ``codex exec`` invocation (ai_backend.py). Only used when ``ai.backend``
# resolves to ``codex-cli``. ``sandbox`` mirrors codex's own ``--sandbox``
# flag and is passed verbatim; ``danger-full-access`` requires an explicit
# opt-in (SEC-117). The three boolean defaults below are shown at their code
# defaults — copying the template with them set to false would silently flip
# parsidion's internal codex invocations to persistent, repo-checking,
# notifying runs.
codex_cli:
  command: codex  # PATH lookup or absolute path to the codex CLI
  timeout: 60  # Per-prompt timeout in seconds
  sandbox: read-only  # read-only | workspace-write | danger-full-access (latter needs allow_danger_full_access)
  ephemeral: true  # Start each prompt with no session state
  skip_git_repo_check: true  # Skip the git-repo check for internal calls
  minimal_context: true  # Run from a scratch CODEX_HOME (auth-only) and clean cwd so codex loads no MCP servers, AGENTS.md instructions, skills, or execpolicy rules — measured ~27k fewer input tokens per call
  suppress_notify: true  # Suppress user turn-complete notifications for internal calls
  allow_danger_full_access: null  # SEC-117 opt-in required for sandbox: danger-full-access

# ``grok`` CLI invocation (ai_backend.py). Only used when ``ai.backend`` is
# ``grok-cli``. Auth uses the CLI's own OAuth login. Tools, subagents, and web
# search are always disabled (SEC-202) and every prompt runs from a clean
# scratch cwd; ``allow_tools`` is the explicit double opt-in that re-arms
# them. ``minimal_context`` (default true) overrides the system prompt and
# uses an auth-only scratch ``GROK_HOME`` when available to keep state writes
# out of the real home. It disables Claude compatibility surfaces through
# subprocess environment variables supported by Grok 1.0.70; older versions
# may still load that context.
grok_cli:
  command: grok  # PATH lookup or absolute path to the grok CLI
  timeout: 120  # Per-prompt timeout in seconds (grok-4.6 headless runs 17-40 s)
  minimal_context: true  # Override the system prompt (tools stay disabled; see allow_tools)
  system_prompt: null  # Override the minimal system prompt text
  allow_tools: null  # SEC-202 explicit opt-in to run grok with tools/subagents/web search enabled

# Session start hook (session_start_hook.py).
session_start_hook:
  ai_model: null  # Model for AI note selection (null = disabled)
  ai_cooldown_seconds: 30  # Skip nested claude -p if AI SessionStart ran recently for this vault
  ai_single_flight: true  # Allow only one nested AI SessionStart selector per vault at a time
  ai_candidates_max: 48  # Cap on the AI selector's ranked candidate pool (0 = unlimited, unset = seed_selection's default of 48)
  max_chars: 4000  # Max context injection characters
  ai_timeout: 25  # AI call timeout in seconds (clamped to at most 50% of the registered SessionStart hook timeout)
  recent_days: 3  # Days to look back for recent notes
  debug: false  # Append injected context + metadata to a debug log in $TMPDIR
  verbose_mode: false  # Inject full note summaries instead of the compact one-line-per-note index
  use_embeddings: true  # Blend semantic matches into context; graceful fallback if db absent
  track_delta: true  # Prepend a 'Since last session' delta of new/updated notes per project
  show_dead_letter_notice: false  # Include the dead-letter queue warning in SessionStart context
  graph_expand: true  # Tier 1: splice in 1-hop wikilink neighbours of selected notes
  graph_expand_max: 8  # Max neighbour notes added per session (best-connected first)
  graph_rerank: true  # Tier 2: re-rank by seed-cluster tag overlap + hubness

# Session stop hook (session_stop_hook.py; the same pipeline runs for every
# runtime via parsidion.agent_adapter.run_session_end).
session_stop_hook:
  ai_model: null  # Model for AI classification (null = disabled)
  ai_timeout: 25  # AI call timeout in seconds
  auto_summarize: true  # Auto-launch summarizer when pending entries exist
  auto_summarize_after: 1  # Queue threshold to trigger the auto-summarizer (0 = always)
  transcript_tail_lines: 200  # Default transcript tail lines to parse
  pi_transcript_tail_lines: 1000  # Deeper fallback tail for pi transcripts when no assistant text is found
  transcript_tail_bytes: 1500000  # Byte ceiling on the raw tail; bounds huge-line transcripts

# Subagent stop hook (subagent_stop_hook.py).
subagent_stop_hook:
  enabled: true  # Set false to disable subagent transcript capture entirely
  min_messages: null  # Minimum assistant turns before queuing (pi defaults to 1 when unset)
  excluded_agents: vault-explorer,research-agent  # Comma-separated agent-type skip list (config parser limitation: a string, not a list)
  transcript_tail_bytes: 1500000  # Byte ceiling on the subagent transcript tail; bounds huge-line rollouts

# User prompt submit hook (user_prompt_submit_hook.py).
user_prompt_submit_hook:
  enabled: true  # Set false to disable per-prompt vault recall injection
  top_k: 3  # Notes to retrieve per prompt
  max_chars: 1500  # Total additionalContext character budget
  per_note_chars: 350  # Per-note excerpt character budget
  min_term_matches: 2  # Relevance gate — distinct tokens shared between prompt and note title/tags/stem, 0 disables
  min_prompt_chars: 9  # Prompts shorter than this skip retrieval (9 keeps short goads like 'continue' quiet)
  probe_cache_seconds: 300  # Negative-cache freshness for the parsight availability probe
  recall_timeout_s: 7.0  # Per-prompt parsight search budget; must stay below the 10s UserPromptSubmit host timeout including the 1s kill grace
  debug: false  # Append injected context + metadata to a debug log in $TMPDIR

# PreToolUse hook (pre_tool_use_hook.py) — file-scoped vault recall.
pre_tool_use_hook:
  enabled: true  # Set false to disable per-file vault recall injection on Read/Edit
  top_k: 3  # Notes to retrieve per file
  max_chars: 1500  # Total additionalContext character budget
  per_note_chars: 350  # Per-note excerpt character budget
  min_term_matches: 2  # Relevance gate — distinct tokens shared between the file and note title/tags/stem, 0 disables
  cache_seconds: 300  # Per-file result cache freshness (positive and negative) and parsight probe negative-cache window
  parsight: true  # Also run the parsight semantic search leg when the daemon is available (local note_index scan always runs)
  recall_timeout_s: 4.0  # Per-file parsight search budget; must stay below the 10s PreToolUse host timeout including the 1s kill grace
  debug: false  # Print per-stage timing to stderr

# Pre-compact hook (pre_compact_hook.py).
pre_compact_hook:
  lines: 200  # Transcript lines to analyse
  transcript_tail_bytes: 1500000  # Byte ceiling on the transcript tail read

# Session summarizer (summarize_sessions.py).
summarizer:
  model: null  # Large model for final note generation (null = ai_models.<backend>.large)
  max_parallel: 5  # Concurrent summarization tasks
  transcript_tail_lines: 400  # Transcript tail lines to parse
  transcript_tail_bytes: 262144  # Byte ceiling on the raw tail; bounds huge-line transcripts (e.g. codex subagent rollouts)
  max_cleaned_chars: 12000  # Cleaned-transcript char budget; longer transcripts are chunk-summarized first
  ai_timeout: null  # Per-summarizer-prompt timeout in seconds (null = default 180s fallback window)
  cluster_model: null  # Small model for hierarchical chunk summarization (null = ai_models.<backend>.small)
  dedup_threshold: 0.8  # Cosine similarity above which a near-duplicate note is detected and skipped (1.0 disables)
  dead_letter_retention_days: 7  # Prune dead_letters.jsonl entries older than N days each run (<=0 disables)
  doctor_timeout: 1800  # Ceiling in seconds for --run-doctor sub-run (default 1800 = 30m; full --fix-all observed ~13m on a 12k-note vault)
  rebuild_graph: false  # Rebuild visualizer graph.json after indexing (same as --rebuild-graph)
  graph_include_daily: false  # Include Daily notes in graph rebuild (same as --graph-include-daily)
  graph_incremental: true  # ENH-010: reuse the previous graph and recompute only changed notes; automatic full-rebuild fallback
  persist: null  # Legacy no-op

# Embeddings / semantic search (build_embeddings.py, vault_search.py). When
# parsight is installed and healthy, vault semantic search is served by
# parsight's hybrid retrieval; the local embeddings pipeline remains the
# always-on silent fallback.
embeddings:
  enabled: true  # Set false to disable embedding builds and the auto-rebuild after update_index.py; note_index metadata writes stay unconditional
  model: BAAI/bge-small-en-v1.5  # ~67 MB ONNX model, cached after first run
  min_score: 0.45  # Minimum cosine similarity for search results (embeddings backend; parsight gates by rank/top_k)
  top_k: 10  # Default result count for vault_search.py
  decay_enabled: true  # Apply temporal decay so newer notes score higher
  decay_half_life_days: 90.0  # Days for score to decay halfway to decay_min_factor
  decay_min_factor: 0.5  # Floor multiplier for very old notes (0.0-1.0); prevents scores from vanishing
  service_enabled: true  # ENH-003/ENH-020: persistent embedding service (vault_embed_serve.py), auto-spawned single-flight on the first enabled client; set false to force cold in-process loads; never used while parsight serves retrieval
  service_idle_exit: 600  # Seconds the embedding service stays alive idle before exiting

# parsight code-memory backend (optional external CLI + always-on daemon;
# parsight_backend.py, vault_search.py — see docs/PARSIGHT.md). A legacy
# ``par_mem:`` section is honored as an alias; this canonical section wins per
# key when both are present.
parsight:
  enabled: true  # Probe for parsight when available; false = never probe
  binary: parsight  # PATH lookup or absolute path to the parsight CLI (falls back to the legacy par-mem name)
  timeout_s: 10  # Per-query subprocess timeout in seconds

# Vault search backend selection (vault_search.py).
search:
  backend: auto  # auto | parsight | embeddings | none (legacy 'par-mem' accepted as an alias for parsight)
  use_note_index: true  # ENH-004: read note metadata from the note_index DB; false forces filesystem walks (index builders always walk)
  max_index_age_seconds: null  # Max note_index age in seconds before falling back to filesystem walk (null disables staleness fallback)
  incremental_note_index: true  # ENH-067: update_index.py updates note_index from changed notes only; false forces the full rebuild (--incremental / --full override per run)

# Anthropic-compatible transport/env settings. Keys mirror real env var names
# so values can be copied directly from env-based configs. Precedence: real
# environment variable > this section. SECURITY: a real API key or auth token
# here means this file must NOT be committed to the vault git repo — prefer
# config.local.yaml (always gitignored) for secret keys. null means the API's
# own default for that tier; set ANTHROPIC_BASE_URL to route through a trusted
# gateway.
anthropic_env:
  ANTHROPIC_API_KEY: null  # API key forwarded to claude -p (prefer config.local.yaml for secrets)
  ANTHROPIC_AUTH_TOKEN: null  # Auth token forwarded to claude -p (prefer config.local.yaml for secrets)
  ANTHROPIC_BASE_URL: null  # null = the real Anthropic endpoint; set to route through a gateway
  ANTHROPIC_CUSTOM_HEADERS: null  # Extra headers forwarded to claude -p
  ANTHROPIC_DEFAULT_HAIKU_MODEL: claude-haiku-4-5-20251001  # null = the API's own haiku-tier default
  ANTHROPIC_DEFAULT_SONNET_MODEL: claude-sonnet-4-6  # null = the API's own sonnet-tier default
  ANTHROPIC_DEFAULT_OPUS_MODEL: null  # null = the API's own opus-tier default
  API_TIMEOUT_MS: 3000000  # Request timeout in milliseconds forwarded to claude -p
  HTTPS_PROXY: null  # HTTPS proxy forwarded to claude -p
  HTTP_PROXY: null  # HTTP proxy forwarded to claude -p

# Git integration. When ``auto_commit`` is false, ``git_commit_vault()``
# returns immediately without staging or committing — disabling all automatic
# vault git commits across hooks and the summarizer.
git:
  auto_commit: true  # Auto-commit vault changes after writes

# Legacy centralized model IDs. Only ``haiku_model`` is read — a fallback for
# scripts that have not migrated to tiers; per-tier overrides for any backend
# live in ``ai_models.<backend>`` (``sonnet_model`` is no longer read).
defaults:
  haiku_model: claude-haiku-4-5-20251001  # Legacy haiku-tier fallback used by session hooks and vault_doctor repair

# Hook event log (all hooks — structured JSON events via
# ``parsidion.vault_hooks.write_hook_event``).
event_log:
  enabled: true  # Write structured JSON events to hook_events.log
  max_lines: 10000  # Rotate (keep the second half) when the log exceeds this many lines
  path: null  # Absolute path override (null = <vault>/hook_events.log)

# OTLP usage telemetry from the hook layer and vault CLIs
# (``core/otlp_metrics.py``). Off by default. Short-lived hook/CLI processes
# cannot keep OTLP counter state, so each event exports one gauge datapoint
# (``parsidion_hook_events``, ``parsidion_cli_invocations``) and dashboards
# count events with ``count_over_time``.
otlp:
  enabled: false  # Push OTLP usage datapoints from hooks and CLIs (requires endpoint)
  endpoint: ""  # OTLP/HTTP metrics URL including /v1/metrics (e.g. https://obs-ingest.example.net/v1/metrics)
  headers: ""  # Extra HTTP headers in OTEL_EXPORTER_OTLP_HEADERS syntax (comma-separated key=value, URL-encoded values); keep secrets in config.local.yaml
  timeout_s: 2.0  # Per-push HTTP timeout in seconds
  wait_s: 0.5  # Max seconds a hook/CLI waits for the push thread before continuing (datapoint dropped on lapse)
  service_name: parsidion  # service.name resource attribute on emitted datapoints

# Adaptive context tracking — derank notes never referenced by the agent
# (session_start_hook.py, vault_adaptive.py).
adaptive_context:
  enabled: false  # Track per-note usefulness; derank unreferenced notes over time
  decay_days: 30  # ENH-016: half-life (days) of usefulness scores — unused notes derank over time; 0 disables decay

# Vault identity — used for per-user daily note filenames (team vault
# sharing).
vault:
  username: ""  # Username suffix for daily notes (DD-{username}.md); defaults to $USER if blank

# Unified transcript tail settings (ENH-018). One byte-bounded reader
# (``core/transcript_reader.read_tail``) serves every runtime; the per-hook
# ``transcript_tail_*`` keys still override these for one release but are
# deprecated — ``validate_config`` warns when they are set. Set per-hook keys
# to ``null`` to fall back to these values.
transcripts:
  tail_lines: 200  # Default transcript tail lines across hooks
  tail_bytes: 1500000  # Byte ceiling on every transcript tail read; bounds huge-line transcripts
  max_line_bytes: 262144  # A JSONL line longer than this is kept with its long string fields truncated (256 KiB default)

# Agent adapters (agent_adapter.py, ENH-006). External adapter loading is opt-
# in because loading arbitrary Python is code execution: each file is refused
# if group/world-writable and every load is logged.
adapters:
  load_external: false  # Opt-in: load ~/.config/parsidion/adapters/*.py drop-in AgentAdapter descriptors (permission-checked, logged)

# Per-vault folder taxonomy (``resolve_taxonomy``). Values are scalar- encoded
# because the config parser has no list support. In addition to the fields
# below, ``type_folder.<type>: <Folder>`` dotted keys map a note type to a
# folder; they are open-ended (one per note type), are not schema fields, and
# are accepted by ``validate_config``. An unset section keeps the built-in
# taxonomy.
taxonomy:
  folders: ""  # Comma-separated folder list replacing the built-in taxonomy, e.g. 'Home, Family, Daily'; empty keeps the built-ins (type_folder.* and default_folder are ignored without it)
  default_folder: ""  # Folder for note types with no mapping; must appear in folders, else the first folder is used; empty keeps the built-in default
```
<!-- config-reference:end -->

**Model defaults:** Model selection is tier-based: hooks use `ai_models.<backend>.small` and the summarizer uses `ai_models.<backend>.large` when `summarizer.model` is null and `ai_models.<backend>.small` when `summarizer.cluster_model` is null. The `defaults` section keeps only the legacy `haiku_model` (a fallback for scripts that have not migrated to tiers; `sonnet_model` is no longer read). Hook scripts (`session_start_hook.py`, `session_stop_hook.py`) use the backend small tier when AI mode is enabled unless `ai_model` is explicitly set. Anthropic-compatible transport settings (API key, base URL, proxy, timeouts) can be defined in `anthropic_env` using their real env var names, with precedence **environment > `anthropic_env` > default behavior**.

**`git.auto_commit`:** When `false`, `git_commit_vault()` returns immediately without staging or committing. This disables all automatic vault git commits across hooks and the summarizer.

## Data Flow

### Session Lifecycle

```mermaid
sequenceDiagram
    participant CC as Claude Code
    participant SSH as SessionStart Hook
    participant V as Vault (~/ParsidionVault/)
    participant STH as SessionEnd Hook
    participant ASH as SubagentStop Hook
    participant PCH as PreCompact Hook
    participant POCH as PostCompact Hook

    CC->>SSH: SessionStart (cwd, session info)
    SSH->>V: Read project notes + recent notes
    V-->>SSH: Note summaries
    SSH-->>CC: additionalContext (vault context)

    Note over CC: Session in progress...

    CC->>PCH: PreCompact (transcript path)
    PCH->>V: Read last 200 transcript lines
    PCH->>V: Write snapshot to Daily/
    CC->>POCH: PostCompact
    POCH->>V: Read today's daily note
    POCH->>V: Log whether a snapshot was found
    POCH-->>CC: {}
    CC->>SSH: SessionStart (source: compact)
    SSH->>V: Read latest pre-compact snapshot
    SSH-->>CC: additionalContext (vault context and snapshot)

    Note over CC: Context compacted, session resumes with restored context...

    CC->>STH: SessionEnd (transcript path)
    STH->>V: Read last 200 transcript lines
    STH->>V: Append session summary to Daily/
    STH->>V: Queue to pending_summaries.jsonl (if significant learnings detected)
    STH->>V: git commit vault changes
    Note over STH: Auto-launches summarize_sessions.py<br/>in background if queue is non-empty

    Note over CC: Subagents run during session...

    CC->>ASH: SubagentStop (agent_transcript_path, agent_type)
    Note over ASH: async: true — runs in background
    ASH->>V: Read subagent transcript (byte-bounded tail)
    ASH->>V: Queue to pending_summaries.jsonl (if significant, not excluded)
```

### Research Flow

```mermaid
sequenceDiagram
    participant U as User
    participant CC as Claude Code
    participant RA as Research Agent
    participant VE as vault-explorer agent
    participant WS as Web Sources
    participant V as Vault
    participant IDX as update_index.py

    U->>CC: Research request
    CC->>RA: Delegate to research agent
    RA->>VE: Dispatch with topic query
    VE->>V: Search existing vault notes
    V-->>VE: Ranked matches
    VE-->>RA: Answer + Sources (or "no notes found")
    RA->>WS: Brave Search (optional alternative tool on rate limits)
    RA->>WS: agentchrome fetch (curl or Web Fetch fallback)
    WS-->>RA: Source content
    RA->>V: Always save vault note with frontmatter
    RA->>IDX: Rebuild vault index
    IDX->>V: Write updated CLAUDE.md + TAGS.md
    Note over RA: If project doc requested,<br/>also save there (no frontmatter)
    RA-->>CC: Summary report
```

### Project Exploration Flow

```mermaid
sequenceDiagram
    participant U as User
    participant CC as Claude Code
    participant PE as project-explorer agent
    participant VE as vault-explorer agent
    participant P as Project Source
    participant V as Vault
    participant IDX as update_index.py

    U->>CC: "explore this project and save it to the vault"
    CC->>PE: Delegate to project-explorer agent
    PE->>VE: Dispatch with "project {name} architecture features"
    VE->>V: Search existing vault notes
    V-->>VE: Ranked matches (or "no notes found")
    VE-->>PE: Answer + Sources
    PE->>P: Read README, pyproject.toml, Makefile, key modules
    P-->>PE: Project metadata + source structure
    PE->>V: Write Projects/{slug}/{slug}.md (root note)
    PE->>V: Write Projects/{slug}/{feature-slug}.md (min 3)
    PE->>IDX: Rebuild vault index
    IDX->>V: Write updated CLAUDE.md + TAGS.md + MANIFEST.md files
    PE-->>CC: Summary report (notes created, skipped features)
```

## File Layout

### Source Repository (parsidion)

```text
parsidion/
├── README.md
├── install.py                       # Installer entry point: re-exports the installer/ package
├── installer/                       # Installer package (ARC-005-style split of install.py)
│   ├── cli.py                       # Argument parser, install()/connect() driver (install.py is a shim)
│   ├── plan.py                      # InstallPlan matrix, interactive prompts, ordered StepList builder
│   ├── colors.py                    # ANSI colour helpers (NO_COLOR-aware)
│   ├── ui.py                        # Interactive print/prompt helpers
│   ├── paths.py                     # Path constants, VAULT_DIRS, runtime predicates
│   ├── hooks.py                     # Hook merge/remove for Claude, Codex, Antigravity
│   ├── schedule.py                  # launchd/cron nightly-summarizer scheduler
│   ├── vault.py                     # Vault dir creation, git setup, config.yaml, vaults.yaml
│   ├── skill.py                     # Skill/agent/script install, AI mode, legacy cleanup
│   ├── steps.py                     # Multi-step installer orchestration
│   └── uninstall.py                 # Uninstall logic
├── PARSIDION-VAULT.md                  # Always-on vault-first guidance (installed to ~/.claude/)
├── pyproject.toml
├── Makefile
├── extensions/
│   └── pi/parsidion/                # pi agent adapter extension (parsidion.ts, parsidion.md, lib/parsidion-status.ts, lib/scriptRunner.ts, lib/transcript.ts, lib/promptRecall.ts, lib/compactRestore.ts, plus tests)
├── scripts/
│   ├── check_wheel_imports.py       # CI wheel-install import smoke, mirrored locally (run via stdin from repo root)
│   ├── show-context                 # CLI: preview session start context for any project
│   ├── install-pi-extension        # Install parsidion pi extension into ~/.pi/agent/extensions
│   ├── gen_config_docs.py           # Renders config docs from core/vault_schema.py (CLAUDE.md table, ARCHITECTURE block, template; `make config-docs`)
│   └── gen_parity_fixtures.py       # ENH-005 parity-fixture generator (consumed by `make parity-fixtures`)
├── visualizer/                      # Next.js vault visualizer (bun dev)
│   ├── app/                         # Next.js App Router pages and API routes
│   ├── components/                  # ReadingPane, ReadingPanePanel, GraphCanvas, GraphPanel, FileExplorer, SidebarPanel, UnifiedSearch, TabBar, Toolbar, ViewToggle, HUDPanel, FrontmatterEditor, NewNoteDialog, ConfirmDialog, TemperatureBar, DiffViewer, CommitList, HistoryView, ConflictDialog, VaultSelector, VaultStats, reading-pane/
│   ├── lib/                         # Shared hooks, utilities, graph helpers, and Sigma color mapping
│   └── public/                      # Static assets (graph.json lives in each vault root, served via GET /api/graph?vault=)
├── parsidion-mcp/                   # FastMCP server: vault access for Claude Desktop
│   ├── src/parsidion_mcp/           # MCP tool implementations
│   └── pyproject.toml
├── docs/
│   ├── ARCHITECTURE.md              # This document
│   ├── DOCUMENTATION_STYLE_GUIDE.md
│   ├── VISUALIZER.md                # Vault Visualizer architecture and features
│   ├── MCP.md                       # parsidion-mcp tools reference
│   ├── OBSERVABILITY.md             # OTLP usage telemetry: MCP SDK counters, hook/CLI gauge-per-event pushes, config-gated `otlp` section
│   ├── EMBEDDINGS.md                # Embedding system: build pipeline and search
│   ├── EMBEDDINGS_EVAL.md           # Embedding search quality evaluation
│   ├── AGENTCHROME.md               # AgentChrome browser CLI integration
│   ├── AGENT-ADAPTERS.md            # Agent adapter registry contract
│   ├── PROMPTS.md                   # Versioned prompt templates: format, variable contract, eval harness
│   ├── PARSIGHT.md                  # parsight code-memory backend: config, score semantics, degradation matrix
│   ├── USAGE.md                     # Vault CLI reference and environment variables
│   ├── MULTI_VAULT.md               # Multi-vault setup with vaults.yaml and --vault
│   ├── PI_EXTENSION.md              # pi and omp extension install and troubleshooting
│   ├── VAULT_SYNC.md                # Multi-machine vault sync guide
│   ├── README.md                    # Documentation index
│   ├── CLAUDE.md                    # Doc-folder AI guidance
│   ├── parsidion-architecture.png   # Architecture diagram embedded by the root README
│   ├── *-slideshow.html             # Self-contained walkthroughs (5) published to GitHub Pages
│   ├── api/                         # Generated API reference (pdoc + typedoc; gitignored, CI artifact + Pages `/api/`)
│   ├── generated/                   # Generated config reference (config-reference.md, config-table.md)
│   ├── archive/                     # Legacy docs kept for history (MCPL.md, CHANGELOG-0.11-and-older.md)
│   └── superpowers/                 # Superpowers skill documentation
├── agents/
│   ├── research-agent.md
│   ├── vault-explorer.md                # Read-only vault search agent (Haiku)
│   ├── project-explorer.md              # Project analysis + vault pattern capture (Opus)
│   └── vault-deduplicator.md            # Near-duplicate note scanner and merger (Haiku)
├── tests/                          # Pytest suite (100+ test modules; run `ls tests/` for the full inventory)
│   ├── conftest.py                 # Shared fixtures (vault factory, fake parsight)
│   ├── fake_parsight.py            # Stub parsight CLI used by backend/search tests
│   ├── fixtures/                   # Graph-schema + vault-resolution parity fixtures (ENH-005/ENH-009)
│   └── test_*.py                   # Per-component suites; notable gates: test_stdlib_only (ARC-004 stdlib
│                                   # gate), test_config_schema(_coverage) (schema/docs drift), parity checks
│                                   # (test_graph_schema, test_vault_resolver_parity), test_packaging_manifest
├── tools/                          # Standalone CLIs and eval harnesses (not installed into ~/.claude/)
│   ├── migrate_memory.py           # One-time legacy memory migration
│   ├── migrate_research.py         # One-time legacy research migration
│   ├── _migrate_common.py          # Shared helpers for the legacy migration scripts
│   ├── bench/                      # ENH-023 hook-latency bench (bench_session_start.py + gen_bench_vault.py)
│   └── eval/                       # Embedding + prompt eval harness (ENH-007/ENH-008)
│       ├── embed_eval.py           # Evaluates embedding search quality
│       ├── embed_eval_common.py    # Shared eval utilities
│       ├── embed_eval_generate.py  # Generate eval test data
│       ├── embed_eval_report.py    # Generate eval reports
│       ├── embed_eval_run.py       # Run embedding evaluations
│       ├── prompt_eval_run.py      # Run prompt-template eval against golden transcripts
│       └── evaluators/             # Pluggable evaluator strategies (select_notes, summarizer_*, merge_notes, detect_conflicts, repair_frontmatter)
└── skills/parsidion/
    ├── SKILL.md                     # Skill definition
    ├── scripts/
    │   ├── parsidion/               # Importable Python package
    │   │   ├── core/                # Standard-library implementations
    │   │   │   ├── vault_config.py      # Config loading, YAML parsing, validation
    │   │   │   ├── vault_schema.py      # Typed config schema — single source of truth for defaults (ARC-007)
    │   │   │   ├── vault_constants.py   # Shared constants
    │   │   │   ├── vault_path.py        # Path resolution, vault constants, secure logging
    │   │   │   ├── vault_fs.py          # File locking, pending queue, git, daily notes
    │   │   │   ├── vault_index.py       # Frontmatter parsing, note search, context building
    │   │   │   ├── vault_hooks.py       # Hook event logging, env helpers, transcript analysis
    │   │   │   ├── vault_adaptive.py    # Per-note usefulness tracking, last-seen state
    │   │   │   ├── vault_links.py       # Shared backlink operations
    │   │   │   ├── vault_metrics.py     # Stdlib-only data layer for vault analytics
    │   │   │   ├── vault_health.py      # Composite vault health-score data layer (ENH-007)
    │   │   │   ├── subproc_util.py      # Shared subprocess helpers
    │   │   │   ├── yaml_lite.py         # Shared YAML-subset tokenizer (ENH-024: config, frontmatter, vaults.yaml)
    │   │   │   ├── frontmatter.py     # Note frontmatter parser and serializer
    │   │   │   ├── note_index.py      # SQLite note metadata and incremental updates
    │   │   │   ├── note_docs.py       # Render index documents from stored metadata
    │   │   │   ├── ai_backend.py        # Backend-neutral prompt AI helpers (ARC-006 moved under the stdlib gate)
    │   │   │   ├── parsight_backend.py  # Optional parsight code-memory bridge (ARC-006)
    │   │   │   ├── transcript_reader.py # Unified byte-bounded transcript tail reader (ENH-018)
    │   │   │   ├── otlp_metrics.py      # OTLP usage telemetry from hooks and vault CLIs (config `otlp` section)
    │   │   │   └── rule_triggers.py     # type: rule trigger loading/matching (UserPromptSubmit + PreToolUse hooks)
    │   │   ├── session_start/           # ARC-006 focused submodules extracted from session_start_hook.py
    │   │   │   ├── ai_selector.py       # AI note selection (candidate pool, backend prompt, fallback)
    │   │   │   ├── context.py           # Context assembly (compact one-line index / verbose summaries)
    │   │   │   ├── graph_retrieval.py   # Tier 1 neighbour expansion + Tier 2 graph-aware rerank
    │   │   │   └── seed_selection.py    # Project + recent seed note gathering
    │   │   ├── doctor/                  # ARC-008 vault_doctor implementation (17 focused submodules)
    │   │   │   ├── _state.py            # Constants, data model, shared state
    │   │   │   ├── check.py             # Per-note issue scanner
    │   │   │   ├── cli.py               # Argparse CLI entry point
    │   │   │   ├── daily.py             # Daily-note migration
    │   │   │   ├── frontmatter.py       # Frontmatter repair
    │   │   │   ├── graph.py             # Reindex + stale-commit hooks
    │   │   │   ├── headings.py          # Heading/self-ref auto-fix
    │   │   │   ├── links.py             # Broken-wikilink repair + semantic candidates
    │   │   │   ├── orchestrator.py      # Scan-and-repair driver
    │   │   │   ├── permissions.py       # File mode/secret-file hardening
    │   │   │   ├── prefixes.py          # Redundant-prefix stripper
    │   │   │   ├── protocol.py          # Fixer / FixMode protocol
    │   │   │   ├── scan.py              # Read-only vault scan (vault_health + vault-conflicts reuse)
    │   │   │   ├── subfolder.py         # Prefix-cluster migration
    │   │   │   ├── tags.py              # Tag/session dedup
    │   │   │   ├── trash.py             # .trash pruning (--prune-trash) + TRASH_SIZE finding
    │   │   │   └── worker.py            # Per-note repair worker
    │   │   ├── summarizer/              # ARC-009 summarize_sessions helpers (11 modules: _state_const, dead_letter, dedup, failure, lock, notes, pipeline, progress, prompt, queue, transcript)
    │   │   ├── cli/                     # ARC-005 decomposed CLI implementations (one subpackage per God-file CLI)
    │   │   │   ├── index/               # update_index.py split (parse, build, render, db, graph, models, cli, _common)
    │   │   │   ├── merge/               # vault_merge.py split (scan, lookup, preview, frontmatter, ai_helpers, display, index)
    │   │   │   ├── search/              # vault_search.py split (embeddings, metadata, format, _common)
    │   │   │   └── stats/               # vault_stats.py split (health, rollups, dashboard, operations, graph, overview, summary, cli, _common)
    │   │   ├── vault_common.py          # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.{vault_config,vault_path,vault_fs,vault_index,vault_hooks,vault_adaptive}
    │   │   ├── vault_config.py          # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_config
    │   │   ├── vault_path.py            # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_path
    │   │   ├── vault_fs.py              # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_fs
    │   │   ├── vault_index.py           # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_index
    │   │   ├── vault_hooks.py           # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_hooks
    │   │   ├── vault_adaptive.py        # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_adaptive
    │   │   ├── vault_links.py           # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_links
    │   │   ├── vault_constants.py       # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_constants
    │   │   ├── vault_metrics.py         # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_metrics
    │   │   ├── vault_health.py          # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.vault_health (ENH-007)
    │   │   ├── subproc_util.py          # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.subproc_util
    │   │   ├── transcript_reader.py     # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.transcript_reader (ENH-018)
    │   │   ├── vault_search.py          # Unified search CLI: semantic (QUERY), metadata (--tag/--folder/...), or body search (--grep); implementation split into cli/search/
    │   │   ├── vault_tui.py             # Interactive curses TUI (extracted from vault_search.py)
    │   │   ├── vault_new.py             # CLI to scaffold vault notes from templates (vault-new)
    │   │   ├── vault_stats.py           # Analytics CLI for vault health and activity (vault-stats); implementation split into cli/stats/
    │   │   ├── vault_export.py          # CLI to export notes as HTML or zip (vault-export)
    │   │   ├── vault_merge.py           # CLI to merge two vault notes (vault-merge); implementation split into cli/merge/
    │   │   ├── vault_conflicts.py       # CLI to detect contradictory notes (vault-conflicts)
    │   │   ├── vault_review.py          # Curses TUI to review pending_summaries.jsonl (vault-review)
    │   │   ├── vault_supersede.py       # CLI to retire/restore notes via the supersession contract (vault-supersede)
    │   │   ├── ai_backend.py            # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.ai_backend (claude-cli, codex-cli, grok-cli)
    │   │   ├── parsight_backend.py      # RETIRED (ARC-200 step 2): raising stub → import parsidion.core.parsight_backend (availability probe + subprocess transport)
    │   │   ├── agent_adapter.py         # Adapter registry driving hooks + connect/disconnect for claude/codex/antigravity/pi/omp + opt-in external drop-ins (ARC-020, ENH-006)
    │   │   ├── agent_pipeline.py    # Shared session-end persistence and summarizer launch
    │   │   ├── note_schema.py           # Single source of truth for note types, folders, required fields (ENH-008)
    │   │   ├── prompt_templates.py      # Strict-variable loader for versioned prompt templates under templates/prompts/
    │   │   └── vault_embed_serve.py     # Persistent embedding service (AF_UNIX socket, controlled by embeddings.service_enabled)
    │   ├── vault_resolve.py         # ENH-009 canonical vault-resolver CLI for non-Python callers (visualizer delegates here)
    │   ├── html-to-md.py            # HTML → clean markdown (PEP 723; used by research agent)
    │   ├── session_start_hook.py    # SessionStart hook
    │   ├── session_stop_wrapper.sh  # SessionEnd hook wrapper (immediate ack + nohup detach)
    │   ├── session_stop_hook.py     # SessionEnd hook (queues to pending_summaries.jsonl)
    │   ├── codex_session_start_hook.py # Codex SessionStart wrapper
    │   ├── codex_stop_hook.py       # Codex Stop wrapper
    │   ├── codex_subagent_stop_hook.py # Codex SubagentStop wrapper (mirrors codex_stop_hook.py)
    │   ├── antigravity_session_start_hook.py # Antigravity SessionStart wrapper (accepts legacy PreInvocation payloads)
    │   ├── antigravity_session_end_hook.py # Antigravity Stop wrapper
    │   ├── subagent_stop_hook.py    # SubagentStop hook (async, captures subagent learnings)
    │   ├── pre_compact_hook.py      # PreCompact hook
    │   ├── post_compact_hook.py     # PostCompact hook (logs snapshot_found to hook_events.log; stdout not injected)
    │   ├── user_prompt_submit_hook.py # UserPromptSubmit hook (per-prompt parsight vault recall + rule notes)
    │   ├── pre_tool_use_hook.py     # PreToolUse hook (file-scoped vault recall on Read/Edit + rule notes)
    │   ├── summarize_sessions.py    # On-demand AI summarizer (PEP 723; semantic dedup via vault_search)
    │   ├── update_index.py          # Index generator + note_index DB upsert; implementation split into cli/index/
    │   ├── vault_doctor.py          # Thin re-export shim over doctor/ (ARC-008); issue scanner and repair tool
    │   ├── check_graph_coverage.py  # Graph color group coverage audit
    │   ├── run_trigger_eval.py      # Trigger accuracy eval
    │   ├── run_trigger_eval.sh      # Shell wrapper for eval (macOS/Linux)
    │   ├── run_trigger_eval.bat     # Batch wrapper for eval (Windows)
    │   ├── build_embeddings.py      # Builds fastembed vectors into embeddings.db
    │   └── build_graph.py           # Builds graph.json from embeddings.db for the visualizer (PEP 723; numpy)
    └── templates/
        ├── config.yaml              # Reference config with all defaults (generated — `make config-docs`)
        ├── config.header.yaml       # Header prepended when regenerating config.yaml
        ├── prompts/                 # Reusable prompt fragments
        ├── daily.md
        ├── project.md
        ├── language.md
        ├── framework.md
        ├── pattern.md
        ├── debugging.md
        ├── tool.md
        ├── knowledge.md
        ├── research.md
        ├── rule.md
        └── fork.md
```

### Installed Locations

```text
~/.claude/
├── CLAUDE.md                        # Global instructions (@imports PARSIDION-VAULT.md)
├── PARSIDION-VAULT.md                  # Always-on vault-first guidance
├── settings.json                    # Hook registrations
├── agents/
│   ├── research-agent.md
│   ├── vault-explorer.md                # Read-only vault search agent (Haiku)
│   ├── project-explorer.md              # Project analysis + vault pattern capture (Opus)
│   └── vault-deduplicator.md            # Near-duplicate note scanner and merger (Haiku)
└── skills/parsidion/
    ├── SKILL.md
    ├── eval_results.json            # Trigger eval results
    ├── scripts/
    └── templates/

~/ParsidionVault/                       # Markdown vault (open in Obsidian for graph view — optional)
├── .obsidian/
│   └── graph.json                   # Graph view color config
├── config.yaml                      # User config (copy templates/config.yaml here to override defaults; installer writes only individual keys, not the file)
├── CLAUDE.md                        # Auto-generated lean index (stats, conventions, recent activity, folder pointers)
├── TAGS.md                          # Auto-generated full tag cloud + tag list (for summarizer tag reuse)
├── embeddings.db                    # SQLite: note_embeddings (vectors) + note_index (metadata)
├── Daily/
│   ├── MANIFEST.md                  # Auto-generated folder index (rebuilt by update_index.py)
│   └── YYYY-MM/DD-{username}.md    # e.g. 2026-03/23-probello.md
├── Projects/
│   └── MANIFEST.md
├── Languages/
│   └── MANIFEST.md
├── Frameworks/
│   └── MANIFEST.md
├── Patterns/
│   └── MANIFEST.md
├── Debugging/
│   └── MANIFEST.md
├── Tools/
│   └── MANIFEST.md
├── Research/
│   └── MANIFEST.md
├── Knowledge/
│   └── MANIFEST.md
├── Rules/
│   └── MANIFEST.md
├── Forks/
│   └── MANIFEST.md
├── History/
│   └── MANIFEST.md
└── Templates/ -> ~/.claude/skills/parsidion/templates/
```

## Vault Note Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Detected: SessionEnd hook detects learning
    [*] --> Manual: User/agent creates note
    Detected --> Queued: Append to pending_summaries.jsonl
    Queued --> Created: Summarizer writes a new note
    Manual --> Created: Write with frontmatter
    Created --> Indexed: update_index.py
    Indexed --> Loaded: SessionStart hook
    Loaded --> Referenced: Used in session
    Referenced --> Updated: New info added
    Updated --> Indexed: Reindex
    Updated --> Superseded: Retired (vault-supersede)
    Superseded --> Indexed: --revert restores retrieval

    note right of Created
        Must have:
        - YAML frontmatter
        - Kebab-case filename
        - At least one wikilink
    end note

    note right of Loaded
        Context budget: ~4000 chars
        Default: compact one-line index
        Verbose: full summaries (opt-in)
        Priority: project notes first,
        then recent notes
    end note
```

### Incremental Index Path (ENH-067)

Index rebuilds triggered by the summarizer or the vault’s `post-merge` hook use the same incremental path as a direct `update_index.py` run. `update_index.py` defaults to incremental mode: an `index_state` table in `embeddings.db` records each note's mtime and content sha, and a run re-parses only notes whose mtime changed and whose sha differs. Added, changed, and removed notes are applied, and incoming-link counts and `incoming_stems` of their link targets are updated in the same SQLite transaction (reverse-link propagation). Fallback triggers (missing or corrupt `index_state`, schema marker mismatch, `EXCLUDE_DIRS` change) self-heal by running the full rebuild and log an `IndexFallback` event to `hook_events.log`. `--full` forces the full rebuild and `search.incremental_note_index: false` makes it the default. The vault walk and reverse-link re-inversion still scale with vault size. After updating the database, incremental mode renders `CLAUDE.md`, `TAGS.md`, and the `MANIFEST.md` files from the indexed rows without reparsing unchanged notes; if those rows cannot be read, the indexer falls back to parse-based rendering. Known divergence from `--full`: untouched notes keep their stored `is_stale` value until a full rebuild or a neighbor edit.

## Obsidian Graph View

> **Optional:** The graph view requires [Obsidian](https://obsidian.md/). It is not needed for any core functionality.

The graph view uses domain-based color groups configured in `.obsidian/graph.json`. Since Obsidian applies **first-match-wins** coloring and roughly two-thirds of vault notes carry multiple tags, colors represent semantic categories rather than individual tags.

### Color Groups (Priority Order)

Each group's query matches many tags; the samples below are representative, and `.obsidian/graph.json` holds the full tag lists.

| Priority | Category | Color | Hex | Sample tags |
|----------|----------|-------|-----|------|
| 1 | Projects | Cyan | `#00BCD4` | synknot, parvitar, parsistant, termflix, parvault, parsidion-cc, cctmux, par-ai-core, pkm, vault |
| 2 | Debugging | Red/Orange | `#FF5722` | debugging, error-handling, error-fix, lock-contention, circuit-breaker |
| 3 | Patterns | Green | `#4CAF50` | memory, migration, sync, architecture, pattern, automation, pipeline, config |
| 4 | Research | Purple | `#9C27B0` | research, qdrant, vector-database, fastembed, knowledge-graph, graph, bm25, clustering |
| 5 | Tools & SDKs | Blue | `#2196F3` | claude-code, claude, claude-sdk, rich, mcp, ollama, maturin, redis, sentry, mermaid-cli, api, encryption |
| 6 | Languages | Amber | `#FFC107` | rust, python, swift, swift-ui, typescript, next-js, react, macos, macos-26, rust-packages |
| 7 | Terminal | Teal | `#009688` | terminal, tmux, par-term, par-term-emu-core-rust, tui, vte, pty |
| 8 | Graphics / 3D | Pink | `#E91E63` | wgpu, sdf, sdf-terrain, voxel, fractal, mandel, vrm, avatar, face-tracking, gaussian-splatting |
| 9 | Daily | Orange | `#FF8000` | daily |

Nodes with no matching tags remain the default gray. The priority order means a debugging note tagged with a project name appears as Cyan (project), since project membership is the highest-priority grouping. RGB colors are stored as decimal integers in `graph.json` (e.g., `int("FF5722", 16)` → `16733986`).

## Related Documentation

- [README.md](../README.md) - Project overview and quick reference
- [USAGE.md](USAGE.md) - Complete vault CLI reference and environment variables
- [MULTI_VAULT.md](MULTI_VAULT.md) - Multi-vault setup with `vaults.yaml` and the `--vault` flag
- [PI_EXTENSION.md](PI_EXTENSION.md) - pi and omp extension install, smoke tests, and troubleshooting
- [VISUALIZER.md](VISUALIZER.md) - Vault Visualizer: architecture, features, and running instructions
- [MCP.md](MCP.md) - parsidion-mcp: MCP server tools reference and installation
- [OBSERVABILITY.md](OBSERVABILITY.md) - OTLP usage telemetry: MCP server counters and hook/CLI gauge-per-event pushes via the `otlp` config section
- [AGENT-ADAPTERS.md](AGENT-ADAPTERS.md) - Agent adapter registry contract: how to add a runtime (claude/codex/antigravity/pi + external drop-ins)
- [PROMPTS.md](PROMPTS.md) - Versioned prompt templates: format, variable contract, and eval harness
- [AGENTCHROME.md](AGENTCHROME.md) - AgentChrome browser CLI: installation and integration with the research agent
- [EMBEDDINGS.md](EMBEDDINGS.md) - Embedding system: build pipeline, search, and evaluation
- [EMBEDDINGS_EVAL.md](EMBEDDINGS_EVAL.md) - Embedding search quality evaluation results
- [archive/MCPL.md](archive/MCPL.md) - Legacy MCP Launchpad reference (not installed; kept for history)
- [PARSIGHT.md](PARSIGHT.md) - parsight code-memory backend: configuration, score semantics, and degradation matrix
- [VAULT_SYNC.md](VAULT_SYNC.md) - Multi-machine vault sync: git-based setup and conflict handling
- [DOCUMENTATION_STYLE_GUIDE.md](DOCUMENTATION_STYLE_GUIDE.md) - Documentation formatting standards
- [SKILL.md](../skills/parsidion/SKILL.md) - Vault philosophy, conventions, and anti-patterns
