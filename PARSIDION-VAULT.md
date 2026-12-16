# ParsidionVault — Always-On Guidance

> This file is loaded every session. The rules here are unconditional — they fire
> regardless of whether the parsidion skill is explicitly invoked.

## The Vault-First Rule

**Before debugging, before web search, before writing non-trivial new code — check the vault.**

The vault at `~/ParsidionVault/` (or legacy `~/ClaudeVault/` when upgrading)
accumulates solutions, patterns, and decisions across every project and session.
Checking it first avoids re-solving problems that have already been solved.

## Searching the Vault

1. Extract the key signal: for an error, the exception class, package name, or most
   distinctive phrase of the message (e.g. `IntegrityError`, `pydantic_settings`,
   `query_one`); for new work, the feature, integration, or pattern keyword.
2. Search at the cost the question deserves:
   - **One signal:** run `vault-search "<signal>"` directly and read the top note.
     A sub-agent pays its full startup context for the same lookup.
   - **A question that needs several notes combined:** dispatch the `vault-explorer`
     agent with a natural language query. It returns `## Answer` (a synthesized
     answer) and `## Sources` (absolute paths to the matching notes).
3. **Found it?** Apply the fix or reuse and adapt the implementation. `Read` the
   source notes, and the code paths in their `sources` frontmatter, only when you
   need more depth. Update the note if you learn something new.
4. **Nothing relevant?** Solve it, then dispatch the `research-agent` to save the
   solution or pattern (see "Saving Solutions" below).

## Vault Organization

**Subfolder rule**: when 3 or more notes share a common subject prefix, move them
into a named subfolder (e.g. `Research/fastapi-middleware/basics.md` <!-- doc-path: example --> instead of
`Research/fastapi-middleware-basics.md`). <!-- doc-path: example --> Drop the redundant prefix from filenames
inside the subfolder, update all wikilinks, and rebuild the index. Only one level
of subfolder is allowed — never nest subfolders within subfolders.

## Saving Solutions

After solving a non-obvious problem or implementing a reusable pattern, save it:

| What you solved | Save to |
|---|---|
| Error / bug fix | `<resolved vault>/Debugging/` |
| Reusable code pattern | `<resolved vault>/Patterns/` |
| Framework-specific fix | `<resolved vault>/Frameworks/` |
| Language-specific knowledge | `<resolved vault>/Languages/` |
| CLI tool or package notes | `<resolved vault>/Tools/` |
| External research findings | `<resolved vault>/Research/` |
| General knowledge, concepts, reference material | `<resolved vault>/Knowledge/` |
| Architectural decision | `<resolved vault>/Projects/<project>/` |

After saving, or after any note reorganization (create, rename, move, delete),
rebuild the index:
```bash
uv run --no-project ~/.claude/skills/parsidion/scripts/update_index.py
```

Every unsaved solution is a missed opportunity for every future session.

## The Inbox (remote writes) — One Machine Files It

Hosts without a local vault can save notes through a remote KB MCP server's
`create_note` tool. It only ADDS files under the vault's `inbox/` folder
(`inbox/<UTC timestamp>-<host>-<slug>-<rand>.md`, frontmatter `status: inbox`,
`source_host`); it can't edit or delete anything.

- **Only the filing machine reads `inbox/` for filing.** On every other host,
  never touch inbox files: add through `create_note` and leave them.
- **The filing machine never edits a note inside `inbox/`.** It files each one
  into the correct place in the main vault (the Saving Solutions table above;
  merge into an existing note when one already covers the subject, under the
  subfolder rule), drops the inbox-only frontmatter (`status`, `source_host`,
  `created_via`, `created_by`), and removes the inbox file in the same commit.
  Then rebuild the index and push, so the remote KB picks it up.
- **Filing runs nightly on its own.** With `summarizer.file_inbox: true` in the
  filing machine's gitignored `config.local.yaml`, the scheduled summarizer run
  pulls the vault, files every inbox note this way, and pushes the vault every
  night. A note that fails its checks stays in `inbox/` for the next run. To
  file now: `summarize_sessions.py --file-inbox-only`.
- Pull before filing: the inbox arrives by git.
- Search results may include inbox notes: treat them as unreviewed until filed.
