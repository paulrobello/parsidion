"""Note parsing, frontmatter validation, and the note writer.

Extracted from ``summarize_sessions.py`` (ARC-009).

None of these functions are test-monkeypatched (tests call them directly to
verify behaviour), so they extract cleanly to a leaf submodule.  The entry
shim re-exports every symbol so ``summarize_sessions.write_note`` etc. still
resolve.
"""

from __future__ import annotations

import re
import sys
from datetime import date, datetime
from pathlib import Path

from parsidion.core.vault_config import resolve_taxonomy
from parsidion.core.vault_fs import atomic_write_text, backup_note
from parsidion.core.vault_hooks import is_ephemeral_agent_id
from parsidion.core.vault_index import parse_frontmatter, slugify
from parsidion.core.vault_path import is_path_inside_vault

from parsidion.summarizer._state_const import (
    _FRONTMATTER_KEY_LINE_RE,
    _RELATED_LINE_RE,
    _RELATED_STEM_RE,
    _REQUIRED_FRONTMATTER_FIELDS,
    _VALID_NOTE_TYPES,
    _VALID_PROVENANCE_VALUES,
)


def parse_note_type(note_content: str) -> str:
    """Extract the type field from note YAML frontmatter.

    Args:
        note_content: Full markdown note content.

    Returns:
        The type value, or 'research' as fallback.
    """
    match = re.search(r"^type:\s*(\S+)", note_content, re.MULTILINE)
    if match:
        return match.group(1).strip()
    return "research"


def parse_note_title_slug(note_content: str) -> str:
    """Extract the first ## heading from note content and slugify it.

    Args:
        note_content: Full markdown note content.

    Returns:
        Kebab-case slug, or 'session-note' as fallback.
    """
    # Prefer H1 (#) first; fall back to first H2 (##) for legacy notes
    match = re.search(r"^#(?!#)\s+(.+)$", note_content, re.MULTILINE)
    if not match:
        match = re.search(r"^##\s+(.+)$", note_content, re.MULTILINE)
    if match:
        heading = match.group(1).strip()
        slug = slugify(heading)
        if slug:
            return slug
    return "session-note"


def inject_project_tag(note_content: str, project: str) -> str:
    """Ensure the project name appears in the tags frontmatter field.

    Parses the YAML tags block (list or inline) and appends the project tag
    if not already present. Leaves the note unchanged if no tags field exists
    or the project tag is already there.

    Args:
        note_content: Full markdown note content.
        project: Project name to inject as a tag.

    Returns:
        Updated note content with project tag present.
    """
    if not project or project == "unknown" or is_ephemeral_agent_id(project):
        return note_content

    # Match YAML list tags block:  tags:\n  - a\n  - b
    list_match = re.search(r"^(tags:\n(?:  - .+\n)+)", note_content, re.MULTILINE)
    if list_match:
        block = list_match.group(1)
        if f"  - {project}\n" not in block:
            new_block = block.rstrip("\n") + f"\n  - {project}\n"
            return note_content.replace(block, new_block, 1)
        return note_content

    # Match inline tags:  tags: [a, b, c]
    inline_match = re.search(r"^(tags:\s*\[)([^\]]*?)(\])", note_content, re.MULTILINE)
    if inline_match:
        existing = inline_match.group(2)
        existing_tags = [t.strip() for t in existing.split(",") if t.strip()]
        if project not in existing_tags:
            existing_tags.append(project)
            new_tags = ", ".join(existing_tags)
            new_line = f"{inline_match.group(1)}{new_tags}{inline_match.group(3)}"
            return (
                note_content[: inline_match.start()]
                + new_line
                + note_content[inline_match.end() :]
            )
        return note_content

    return note_content


# Patterns indicating the backend emitted a refusal, permission prompt, or raw
# write-gate decision JSON rather than a real markdown note body.
_REFUSAL_OR_JSON_BODY_RE = re.compile(
    r'^\s*(?:\(?\s*\{\s*"decision"\s*:|'
    r"No chart is needed|"
    r"Please approve the write|"
    r"The write was blocked by permissions|"
    r"The edit was blocked by permissions|"
    r"The specific file .+ doesn't exist in the codebase)",
    re.IGNORECASE,
)

# Trailing write-gate JSON trailer occasionally leaked at the bottom of an
# otherwise valid note body (either a fenced ```json ... ``` block or a bare
# JSON/escaped-JSON line).
_TRAILING_DECISION_JSON_RE = re.compile(
    r"(?:\n+---\s*)?\n+(?:"
    r'```(?:json)?[ \t]*\n\s*\{\s*"decision"\s*:\s*"(?:save|skip|merge)"[^\n]*\}\s*\n```'
    r"|"
    r'\\?\(?\s*\{\s*"decision"\s*:\s*"(?:save|skip|merge)"[^\n]*\}\\?\)?'
    r")\s*$",
    re.IGNORECASE,
)


def _looks_like_refusal_or_json(text: str) -> bool:
    """Return True if *text* looks like raw decision JSON or an LLM refusal."""
    stripped = text.strip()
    if not stripped:
        return True
    return bool(_REFUSAL_OR_JSON_BODY_RE.match(stripped))


def _sanitize_generated_note(note_content: str) -> str:
    """Clean common LLM formatting artifacts from frontmatter and body.

    - Strips trailing whitespace from frontmatter lines and ``---`` delimiters.
    - Drops ephemeral ``agent-<hex>`` / ``wf-<hex>`` project fields.
    - Strips stray leading tokens (``}``, ``-->``, ``--``) immediately after
      closing ``---``.
    - Unwraps a code fence wrapping the entire note body (when balanced).
    - Strips leaked trailing ``{"decision": ...}`` JSON trailers.
    """
    m = re.match(
        r"^(---[ \t]*\r?\n)(.*?)(\r?\n---[ \t]*(?:\r?\n|$))(.*)$",
        note_content,
        re.DOTALL,
    )
    if not m:
        return note_content
    _, fm_inner, _, body = m.groups()

    # Clean frontmatter lines: strip trailing whitespace and drop ephemeral agent project
    clean_fm_lines: list[str] = []
    for line in fm_inner.splitlines():
        line_clean = line.rstrip(" \t")
        pm = re.match(r"^project:\s*(.+)$", line_clean)
        if pm and is_ephemeral_agent_id(pm.group(1).strip().strip("\"'")):
            continue
        clean_fm_lines.append(line_clean)

    # Clean body: strip stray leading tokens right after frontmatter
    body_l = body.lstrip("\r\n")
    while body_l:
        lines = body_l.splitlines()
        if lines and lines[0].strip() in ("}", "-->", "--"):
            body_l = "\n".join(lines[1:]).lstrip("\r\n")
        else:
            break

    # Strip trailing leaked {"decision": ...} JSON trailer before checking
    # whether the body ends with a matching outer closing code fence.
    body_l = _TRAILING_DECISION_JSON_RE.sub("", body_l).rstrip()

    # Unwrap outer code fence wrapping the note body (after frontmatter)
    bm = re.match(
        r"^```(?:markdown|md)?[ \t]*\r?\n((?:\s*\r?\n)*#+\s+.*)$",
        body_l,
        re.DOTALL,
    )
    if bm:
        inner = bm.group(1).rstrip()
        if inner.endswith("\n```"):
            candidate = inner[:-4].rstrip()
            fence_lines = [
                ln for ln in candidate.splitlines() if re.match(r"^\s*```", ln)
            ]
            if len(fence_lines) % 2 == 0:
                body_l = candidate.lstrip("\r\n")
        else:
            fence_lines = [ln for ln in inner.splitlines() if re.match(r"^\s*```", ln)]
            if len(fence_lines) % 2 == 0:
                body_l = inner.lstrip("\r\n")

    fm_clean = "---\n" + "\n".join(clean_fm_lines) + "\n---\n"
    if body_l:
        return fm_clean + "\n" + body_l + "\n"
    return fm_clean


def _validate_frontmatter(note_content: str) -> str | None:
    """Validate that AI-generated note content has required YAML frontmatter fields.

    SEC-004: Ensures adversarial transcript content cannot produce a note that
    bypasses the expected schema (e.g. a note with no frontmatter at all, or a
    malformed type that routes the note to an unexpected folder).

    Args:
        note_content: Full markdown note content to validate.

    Returns:
        None when the note is valid, or an error string describing the violation.
    """
    fm = parse_frontmatter(note_content)
    if not fm:
        return "Note has no YAML frontmatter block"

    for field in _REQUIRED_FRONTMATTER_FIELDS:
        if field not in fm or fm[field] is None:
            return f"Frontmatter missing required field: '{field}'"

    note_type = str(fm.get("type", ""))
    if note_type not in _VALID_NOTE_TYPES:
        return f"Frontmatter 'type' has invalid value: {note_type!r}"
    # SEC-301: rule notes are human-authored persistent directives.
    if note_type == "rule":
        return "AI-generated notes may not use type 'rule' (rules are human-authored)"
    if "triggers" in fm:
        return "AI-generated notes may not set 'triggers' (rule-only field)"

    tags = fm.get("tags")
    if not isinstance(tags, list) or len(tags) == 0:
        return "Frontmatter 'tags' must be a non-empty list"

    provenance = fm.get("provenance")
    if provenance is not None and provenance not in _VALID_PROVENANCE_VALUES:
        return f"Frontmatter 'provenance' has invalid value: {provenance!r}"

    body = _note_body(note_content)
    if _looks_like_refusal_or_json(body):
        return "Note body is empty, raw decision JSON, or an LLM refusal"

    return None


def _ensure_closing_frontmatter_delimiter(note_content: str) -> str:
    """Insert a missing closing ``---`` delimiter in AI-generated frontmatter.

    The note generator sometimes emits the opening ``---`` and every frontmatter
    field but forgets the closing ``---``. ``parse_frontmatter`` (used by the
    write-gate) requires both delimiters, so without repair the note is rejected
    as "Note has no YAML frontmatter block" even though the frontmatter is
    otherwise complete. This salvages that common failure mode by inserting the
    closing delimiter at the boundary between the frontmatter fields and the
    note body (first blank line, heading, or non-frontmatter line).

    No-op when the content has no opening ``---`` or already has a well-formed
    frontmatter block.
    """
    if not note_content.lstrip().startswith("---"):
        return note_content
    if parse_frontmatter(note_content):
        return note_content

    lines = note_content.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.strip() == "---"), None)
    if start is None:
        return note_content

    insert_at: int | None = None
    for i in range(start + 1, len(lines)):
        line = lines[i]
        is_frontmatter_line = bool(
            _FRONTMATTER_KEY_LINE_RE.match(line) or line[:1] in (" ", "\t")
        )
        if (
            line.strip() == ""
            or line.lstrip().startswith("#")
            or not is_frontmatter_line
        ):
            insert_at = i
            break

    # No body boundary found, or frontmatter is empty (boundary right after the
    # opening delimiter) — leave unchanged and let validation report it.
    if insert_at is None or insert_at <= start + 1:
        return note_content

    return "".join(lines[:insert_at] + ["---\n"] + lines[insert_at:])


def _strip_leading_preamble(note_content: str) -> str:
    """Strip prose preamble the model emits before the opening ``---``.

    A third salvage defense for AI-generated notes, complementing the
    code-fence unwrap and the missing-closing-delimiter repair. The note
    prompt asks for "ONLY the raw markdown note … no preamble", but large
    models on the hierarchical summarization path sometimes preface the note
    with a line like "Here is the note:". Because ``parse_frontmatter``
    requires the content to start with ``---``, such otherwise-valid notes
    are rejected as "Note has no YAML frontmatter block" — and the other two
    salvages are no-ops because they also assume a leading ``---``.

    Drops everything before the first line that is exactly ``---``, but only
    when the remainder actually parses as frontmatter (after the standard
    closing-delimiter repair), so a body horizontal rule is never mistaken
    for a frontmatter delimiter. No-op when the content already starts with
    ``---`` or has no salvageable frontmatter at all.
    """
    if note_content.lstrip().startswith("---"):
        return note_content
    lines = note_content.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.strip() != "---":
            continue
        candidate = "".join(lines[i:])
        if parse_frontmatter(_ensure_closing_frontmatter_delimiter(candidate)):
            return candidate
    return note_content


def _synthesize_frontmatter_if_missing(
    note_content: str, prompt_version: str = ""
) -> str:
    """Prepend a default frontmatter block when the note has none at all.

    Fourth salvage, for a different failure family than the three above: the
    code-fence unwrap, preamble strip, and closing-delimiter repair all assume
    the model emitted *some* frontmatter and only malformed it. Backends
    summarizing codex-subagent transcripts (and GLM via grok) intermittently
    emit a bare markdown note with no ``---`` block whatsoever — every other
    salvage is a no-op on that shape and the note is refused at validation as
    ``Note has no YAML frontmatter block``, a NON-RETRYABLE dead letter under
    ARC-030, so the summary is lost even though the content was fine.

    Synthesizes only safe defaults (today's date, ``type: research``, empty
    tags for the downstream backfill to derive from type/project/categories).
    SEC-004 invariant preserved: no model-controlled value reaches the
    frontmatter, so folder routing stays deterministic — a crafted transcript
    cannot aim the note at an unexpected folder any more than it could before.

    No-op when the content already parses as frontmatter, is empty/whitespace
    (empty output must stay refused, not become a header-only note), or starts
    with ``---`` but fails to parse (the delimiter-repair salvages own that
    shape; prepending a second header would leave the dead pair as body junk —
    an empty ``---\\n---`` block must stay refused, not double-wrapped).
    """
    stripped = note_content.strip()
    if not stripped:
        return note_content
    if parse_frontmatter(note_content):
        return note_content
    if note_content.lstrip().startswith("---"):
        return note_content
    # Never wrap raw decision JSON, refusals, or tiny fragments without a heading
    # in synthesized frontmatter — let validation refuse them instead of creating
    # garbage Research/session-note.md files.
    if _looks_like_refusal_or_json(stripped):
        return note_content
    has_heading = bool(re.search(r"^#{1,2}\s+\S", stripped, re.MULTILINE))
    if not has_heading and len(stripped) < 200:
        return note_content
    today = date.today().isoformat()
    header = f"---\ndate: {today}\ntype: research\ntags: []\n"
    if prompt_version:
        # The ENH-008 pre-write stamp is a no-op on frontmatter-less content;
        # synthesized notes carry the version here so eval slicing keeps
        # covering the salvage path.
        header += f"prompt_version: {prompt_version}\n"
    header += "---\n"
    return header + note_content.lstrip()


def _strip_unparseable_frontmatter(note_content: str) -> str:
    """Cut a leading frontmatter block whose YAML cannot parse, keeping the body.

    Fifth salvage, for the residual shape after the first four: the model
    emitted ``---``, fields, and a closing ``---`` but the YAML between them
    fails :func:`parse_frontmatter` (the exact failing shape of the two
    2026-11-21 rogue-xr refusals is unconfirmed — the raw output was not
    captured — but unparseable YAML and the empty ``---\n---`` pair are the
    only ``---``-leading shapes all four earlier salvages decline), or
    the block is the empty pair. The delimiter-repair salvage (fourth) can't
    help — the block already has both delimiters — and the synthesizer
    deliberately declines ``---``-leading content, so the note refused as
    "Note has no YAML frontmatter block" and died as a NON-RETRYABLE
    note_validation dead letter even though the body was fine.
    has both delimiters — and the synthesizer deliberately declines
    ``---``-leading content, so the note refused as "Note has no YAML
    frontmatter block" and died as a NON-RETRYABLE note_validation dead letter
    even though the body was fine.

    Strips only when a closing ``---`` delimiter line exists — the same
    contract as the delimiter-repair salvage (no closing delimiter → the
    repair salvage owns the shape) — then the synthesizer wraps the
    remainder. No-op when the block parses, when there is no opening ``---``
    at all, or when nothing follows the block (an all-delimiters note stays
    refused; there is no body to salvage).
    """
    stripped = note_content.lstrip()
    if not stripped.startswith("---"):
        return note_content
    if parse_frontmatter(note_content):
        return note_content
    lines = stripped.splitlines(keepends=True)
    closer = next(
        (i for i, line in enumerate(lines) if line.strip() == "---" and i > 0),
        None,
    )
    if closer is None:
        return note_content
    remainder = "".join(lines[closer + 1 :])
    if not remainder.strip():
        return note_content
    return remainder


def _capture_refused_note(note_content: str, error: str) -> None:
    """Persist refused note output to a sidecar for post-mortem diagnosis.

    The note_validation dead-letter record carries only the refusal reason,
    so when the salvage chain declines a backend output the RAW shape is
    lost — the operator sees "Note has no YAML frontmatter block" with no
    way to reconstruct what the backend actually returned (the 2026-11-21
    rogue-xr occurrences left no specimen). Writes the post-salvage content
    (what actually refused) to ``~/.claude/logs/parsidion-refused-note-<ts>.md``
    and is best-effort: any failure is swallowed so diagnostics never break
    the write path.
    """
    try:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        log_dir = Path.home() / ".claude" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        target = log_dir / f"parsidion-refused-note-{stamp}.md"
        # Diagnostics header as an HTML comment; the payload below is the
        # post-salvage content exactly as the validator refused it.
        target.write_text(
            f"<!-- refused: {error} -->\n{note_content}",
            encoding="utf-8",
            errors="replace",
        )
        print(f"  Captured refused note to {target}", file=sys.stderr)
    except OSError:
        pass


def _stamp_prompt_version(note_content: str, prompt_version: str) -> str:
    """Inject ``prompt_version: <value>`` into a note's frontmatter.

    ENH-008 Step 3: stamps the ``<id>@<semver>`` of the prompt that produced
    the note so evaluation can slice note quality by prompt version. Inserted
    right after the ``session_id`` line when present (the two travel together
    — both are provenance for an AI-generated note), otherwise appended to the
    frontmatter block. No-op when the note has no frontmatter or already
    carries a ``prompt_version`` field.

    Additive: older code and older notes ignore the field, so stamping never
    invalidates existing frontmatter.
    """
    if not prompt_version:
        return note_content
    fm = parse_frontmatter(note_content)
    if not fm:
        return note_content  # no frontmatter — let validation handle it
    if "prompt_version" in fm:
        return note_content  # already stamped (e.g. the model emitted it)
    lines = note_content.splitlines(keepends=True)
    # Locate the closing frontmatter delimiter (second bare '---').
    delim_indices = [i for i, ln in enumerate(lines) if ln.strip() == "---"]
    if len(delim_indices) < 2:
        return note_content
    closer = delim_indices[1]
    stamp_line = f"prompt_version: {prompt_version}\n"
    # Prefer to insert right after a session_id line so the two provenance
    # fields sit together; otherwise insert just before the closer.
    insert_at = closer
    for i in range(delim_indices[0] + 1, closer):
        if _FRONTMATTER_KEY_LINE_RE.match(lines[i]) and lines[i].startswith(
            "session_id"
        ):
            insert_at = i + 1
            break
    lines.insert(insert_at, stamp_line)
    return "".join(lines)


def _note_body(note_content: str) -> str:
    """Return the markdown body of a note — everything after the YAML frontmatter.

    Used when merging a new note into an existing one on a slug collision: the
    existing note keeps its frontmatter and only the new note's body is appended.
    """
    text = note_content.lstrip()
    if not text.startswith("---"):
        return note_content.strip()
    lines = text.splitlines()
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[i + 1 :]).strip()
    return note_content.strip()


def _normalize_related_field(note_content: str) -> str:
    """Normalize the ``related:`` frontmatter field to a clean inline array of
    ``[[wikilinks]]``.

    Repairs common AI malformations — ``[stem]`` (single bracket), ``[["stem"]]``
    (quoted inside double brackets), ``"[[stem]]"`` (quoted wikilink) — by
    extracting every ``[[...]]`` span (de-aliasing, de-quoting) and rebuilding a
    single-line ``related: ["[[a]]", "[[b]]"]``. Tokens that aren't real
    ``[[wikilinks]]`` are dropped rather than echoed verbatim (which previously
    left malformed entries in written notes).
    """
    m = _RELATED_LINE_RE.search(note_content)
    if not m:
        return note_content
    stems: list[str] = []
    seen: set[str] = set()
    for sm in _RELATED_STEM_RE.finditer(m.group(1)):
        stem = sm.group(1)
        if stem.lower() not in seen:
            seen.add(stem.lower())
            stems.append(stem)
    new_line = (
        "related: [" + ", ".join(f'"[[{s}]]"' for s in stems) + "]"
        if stems
        else "related: []"
    )
    return note_content[: m.start()] + new_line + note_content[m.end() :]


def _clean_tag(value: object) -> str:
    """Normalize a raw tag candidate to vault form.

    Lowercases, strips leading dots (``.claude`` -> ``claude``), converts
    underscores to hyphens (the vault bans underscores in tags), and keeps
    only ``[a-z0-9-]``.
    """
    s = str(value).strip().lower().lstrip(".")
    s = s.replace("_", "-")
    s = re.sub(r"[^a-z0-9-]+", "", s)
    cleaned = s.strip("-")
    if is_ephemeral_agent_id(cleaned):
        return ""
    return cleaned


def _backfill_tags_if_empty(
    note_content: str, project: str, categories: list[str]
) -> str:
    """Backfill the ``tags`` field when the model left it empty or absent.

    A recurring model failure mode on long, dense transcripts (notably
    read-only audit/review subagents) is valid frontmatter with ``tags: []``
    or no ``tags`` line at all. ``inject_project_tag`` only repairs the
    inline ``tags: []`` case when a usable project is known; this catches
    the rest by deriving tags from the note ``type`` (always present), the
    session ``project``, and ``categories``. Without it the note is refused
    at validation, re-queued, and eventually dead-lettered — even though
    the content was fine.

    No-op when ``tags`` is already a non-empty list (never clobbers valid
    tags). Mirrors the other pre-validation salvage functions.
    """
    fm = parse_frontmatter(note_content)
    existing = fm.get("tags") if fm else None
    if isinstance(existing, list) and existing:
        return note_content

    candidates: list[str] = []
    if fm:
        note_type = fm.get("type")
        if isinstance(note_type, str) and note_type.strip():
            candidates.append(note_type)
    if project:
        candidates.append(project)
    candidates.extend(categories)

    tags: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        tag = _clean_tag(raw)
        if tag and tag != "unknown" and tag not in seen:
            seen.add(tag)
            tags.append(tag)
    if not tags:
        tags = ["general"]  # last resort — field must be non-empty to validate

    new_line = "tags: [" + ", ".join(tags) + "]"

    # Replace an existing tags construct (inline list, YAML-list block, or
    # bare scalar) if present; otherwise insert after the opening '---'.
    inline = re.search(r"^tags:\s*\[[^\]]*\]", note_content, re.MULTILINE)
    if inline:
        return note_content[: inline.start()] + new_line + note_content[inline.end() :]
    block = re.search(r"^tags:\n(?:[ \t]+-.+\n)*", note_content, re.MULTILINE)
    if block:
        return (
            note_content[: block.start()]
            + new_line
            + "\n"
            + note_content[block.end() :]
        )
    bare = re.search(r"^tags:.*$", note_content, re.MULTILINE)
    if bare:
        return note_content[: bare.start()] + new_line + note_content[bare.end() :]
    first_nl = note_content.find("\n")
    if first_nl != -1 and note_content[:first_nl].strip() == "---":
        return (
            note_content[: first_nl + 1]
            + new_line
            + "\n"
            + note_content[first_nl + 1 :]
        )
    return note_content


def write_note(
    note_content: str,
    dry_run: bool,
    vault: Path,
    project: str = "",
    categories: list[str] | None = None,
) -> Path | None:
    """Write a generated vault note to the appropriate folder.

    Args:
        note_content: Full markdown note content.
        dry_run: If True, print without writing.
        vault: Path to the vault directory.

    Returns:
        Path where the note was written, or None on dry-run/error.
    """
    path, _ = write_note_with_reason(
        note_content, dry_run, vault, project=project, categories=categories
    )
    return path


def write_note_with_reason(
    note_content: str,
    dry_run: bool,
    vault: Path,
    project: str = "",
    categories: list[str] | None = None,
    prompt_version: str = "",
) -> tuple[Path | None, str]:
    """Write a generated vault note, also reporting why a write was refused.

    Args:
        note_content: Full markdown note content.
        dry_run: If True, print without writing.
        vault: Path to the vault directory.
        prompt_version: ENH-008 prompt stamp for the synthesized-header path
            (the pre-write ``_stamp_prompt_version`` call is a no-op on
            frontmatter-less content, so the synthesis carries it instead).

    Returns:
        (path, reason) — the path where the note was written (or None on
        dry-run/error) and the specific refusal reason when the write was
        refused ("" on success and dry-run). The pipeline records the reason
        in the note_validation dead-letter entry so a dead-lettered session
        is diagnosable without the summarizer's stderr.
    """
    # Strip outer code fence if the model wrapped the entire note.
    # Only strip when the content after the opening fence starts with "---"
    # (YAML frontmatter), so inner ```python fences are left untouched.
    stripped = note_content.strip()
    if stripped.startswith("```"):
        first_newline = stripped.index("\n")
        inner = stripped[first_newline + 1 :]
        if inner.lstrip().startswith("---"):
            if inner.rstrip().endswith("```"):
                inner = inner.rstrip()[:-3].rstrip()
            note_content = inner

    # Salvage AI notes where the model prefaced the note with prose ("Here is
    # the note:") before the opening '---' — a third model failure mode. The
    # fence unwrap above and the closing-delimiter repair below both assume a
    # leading '---', so without this the note is rejected as having no
    # frontmatter at all.
    note_content = _strip_leading_preamble(note_content)

    # Salvage AI notes where the model emitted the opening '---' and all
    # frontmatter fields but omitted the closing '---' delimiter — a common
    # model failure mode. parse_frontmatter (used by the write-gate) requires
    # both delimiters, so without this otherwise-valid frontmatter is rejected.
    note_content = _ensure_closing_frontmatter_delimiter(note_content)
    # Fifth salvage: cut a leading FM block whose YAML cannot parse (GLM
    # truncation-style YAML, empty ---\n--- pair) so the synthesizer can wrap
    # the body instead of the note dying as a non-retryable dead letter.
    note_content = _strip_unparseable_frontmatter(note_content)
    # Normalize 'related' to clean [[wikilinks]] — repairs AI malformations
    # ([stem], [["stem"]], quoted wikilinks) before the note is written.
    note_content = _normalize_related_field(note_content)

    # Salvage notes whose model emitted no frontmatter at all (codex-subagent
    # / GLM output shape) — synthesize safe defaults so the note validates
    # instead of dead-lettering as non-retryable NOTE_VALIDATION. Runs before
    # the tags backfill so the synthesized empty tags are derived too.
    note_content = _synthesize_frontmatter_if_missing(note_content, prompt_version)

    # Salvage notes whose model omitted an empty/absent tags field (common on
    # dense audit/review transcripts) — derive one from type/project/categories
    # so the note passes validation instead of being refused and dead-lettered.
    note_content = _backfill_tags_if_empty(note_content, project, categories or [])

    # Clean trailing frontmatter whitespace, body-level outer code fences,
    # stray leading tokens (}, -->, --), ephemeral project IDs, and trailing
    # decision JSON trailers before validation and writing.
    note_content = _sanitize_generated_note(note_content)

    # SEC-004: Validate YAML frontmatter conformance before writing.  Rejects notes
    # that lack required fields or have an invalid type — guards against adversarial
    # transcript content producing malformed notes that bypass folder routing.
    fm_error = _validate_frontmatter(note_content)
    if fm_error:
        _capture_refused_note(note_content, fm_error)
        print(f"  Refusing to write note: {fm_error}", file=sys.stderr)
        return None, fm_error

    note_type = parse_note_type(note_content)
    taxonomy = resolve_taxonomy(vault)
    folder_name = taxonomy.type_folders.get(note_type, taxonomy.default_folder)
    slug = parse_note_title_slug(note_content)

    # Never write to Daily/ for today — the stop hook manages today's daily note
    if folder_name == "Daily":
        today = date.today().isoformat()
        fm = re.search(r"^date:\s*(\S+)", note_content, re.MULTILINE)
        note_date = fm.group(1).strip() if fm else ""
        if note_date == today:
            print(
                f"  Skipping Daily note for today ({today}) — still being built.",
                file=sys.stderr,
            )
            return None, f"daily note for today ({today}) is still being built"

    # SEC-001: Guard against empty slug and path traversal outside vault root.
    if not slug:
        slug = "session-note"
    target_dir = vault / folder_name
    resolved = (target_dir / f"{slug}.md").resolve()
    # SEC-130: route through parsidion.core.vault_path.is_path_inside_vault so this check
    # cannot drift from the other three containment sites.
    if not is_path_inside_vault(resolved, vault):
        raise ValueError(f"Refusing to write outside vault: {resolved}")
    # SEC-125: assign target_path := resolved so the validated path is the one
    # written. The previous code kept the un-resolved ``target_dir / f"{slug}.md"``
    # and validated ``resolved``, leaving a TOCTOU window between the check and
    # the write (a symlink or .. component inserted at write time escaped containment).
    target_path = resolved

    if dry_run:
        print(f"[dry-run] Would write: {target_path}")
        print("---")
        print(note_content[:500])
        print("...")
        return None, ""

    target_dir.mkdir(parents=True, exist_ok=True)

    if target_path.exists():
        # A note with this slug already exists. Previously this stamped a -HHMM
        # suffix and wrote a sibling file, which accumulated hundreds of
        # near-duplicate timestamped notes. Merge the new note's body into the
        # existing note instead so no duplicate file is ever created.
        # SEC-204: this merge mutates an existing note, so it takes the same
        # SEC-107 pre-mutation backup _apply_merge_decision takes — a failed
        # merge must never destroy the only copy. Abort (return None) when the
        # backup fails rather than mutating unprotected.
        try:
            backup_note(target_path, vault)
        except OSError as backup_err:
            print(
                f"  Warning: slug-collision backup failed for "
                f"{target_path}: {backup_err}",
                file=sys.stderr,
            )
            return None, (
                f"slug-collision backup failed for {target_path}: {backup_err}"
            )
        try:
            existing = target_path.read_text(encoding="utf-8")
        except OSError:
            existing = ""
        new_body = _note_body(note_content)
        existing_body = _note_body(existing)
        # Skip redundant slug-collision appends when the new body heavily
        # overlaps the existing note (or when a note has already accumulated
        # many session-update appends and exceeds 16 KB).
        existing_words = set(re.findall(r"[a-z0-9]{3,}", existing_body.lower()))
        new_words = set(re.findall(r"[a-z0-9]{3,}", new_body.lower()))
        overlap = len(existing_words & new_words) / len(new_words) if new_words else 1.0
        update_count = len(re.findall(r"^## Session update ", existing, re.MULTILINE))
        if (len(new_words) >= 20 and overlap >= 0.80) or (
            len(existing) >= 16_384 and update_count >= 3
        ):
            print(
                f"  [dedup] Slug collision skipped redundant append for "
                f"{target_path.name} (overlap={overlap:.2f}, updates={update_count})",
                file=sys.stderr,
            )
            return target_path, ""
        merged = (
            existing.rstrip()
            + f"\n\n## Session update {date.today().isoformat()}\n\n"
            + new_body
            + "\n"
        )
        # SEC-127: route through parsidion.core.vault_fs.atomic_write_text so the rewrite is
        # crash-atomic and preserves the existing file's mode.
        try:
            atomic_write_text(target_path, merged)
            print(
                f"  [dedup] Slug collision: merged into existing "
                f"{target_path.name} (no duplicate created)",
                file=sys.stderr,
            )
            return target_path, ""
        except OSError as e:
            print(f"Error merging {target_path}: {e}", file=sys.stderr)
            return None, f"merge of existing {target_path.name} failed: {e}"

    # SEC-127: route through parsidion.core.vault_fs.atomic_write_text (the create path was a
    # bare write_text; the merge path now uses the same primitive).
    try:
        atomic_write_text(target_path, note_content)
        return target_path, ""
    except OSError as e:
        print(f"Error writing {target_path}: {e}", file=sys.stderr)
        return None, f"write failed for {target_path.name}: {e}"
