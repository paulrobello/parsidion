#!/usr/bin/env python3
"""Claude Code PreCompact hook that snapshots working state before compaction.

Reads JSON from stdin with session info, analyzes the last N lines of the
transcript to identify the current task and files being worked on, then
writes a pre-compact snapshot section to today's daily note.
"""

import argparse
import json
import os
import re
import sys
import traceback
from datetime import datetime
from pathlib import Path

from parsidion.core.vault_config import get_config, load_typed_config
from parsidion.core.vault_fs import (
    ensure_vault_dirs,
    git_commit_vault,
    today_daily_path,
)
from parsidion.core.vault_hooks import (
    get_project_name,
    is_allowed_transcript_path,
    log_hook_error,
)
from parsidion.core.vault_path import resolve_vault

# Tool names and the input fields that contain file paths.
# Keys are lowercase to support both Claude Code (Read/Write/Edit) and
# pi tool names (read/write/edit/grep/find/ls).
_FILE_TOOLS: dict[str, list[str]] = {
    "read": ["file_path", "path"],
    "write": ["file_path", "path"],
    "edit": ["file_path", "path"],
    "notebookedit": ["notebook_path", "path"],
    "grep": ["path"],
    "find": ["path"],
    "ls": ["path"],
}


# Synthetic XML wrapper blocks injected into user-role transcript entries by
# Claude Code / agent harnesses that should never be reported as the user's task.
_SYNTHETIC_XML_BLOCK_RE = re.compile(
    r"<(?P<tag>system-reminder|command-name|command-message|command-args|"
    r"local-command-stdout|local-command-stderr|local-command-caveat|"
    r"task-notification|EPHEMERAL_MESSAGE)\b[^>]*>.*?</(?P=tag)>",
    re.DOTALL | re.IGNORECASE,
)
_SYNTHETIC_XML_TAG_RE = re.compile(
    r"^</?(?:system-reminder|command-name|command-message|command-args|"
    r"local-command-stdout|local-command-stderr|local-command-caveat|"
    r"task-notification|EPHEMERAL_MESSAGE)\b[^>]*>",
    re.IGNORECASE,
)


def _extract_meaningful_user_line(raw_text: str) -> str | None:
    """Return the first meaningful non-synthetic line when cleaned text >10 chars."""
    cleaned = _SYNTHETIC_XML_BLOCK_RE.sub("", raw_text)
    meaningful_lines = [
        line.strip()
        for line in cleaned.splitlines()
        if line.strip() and not _SYNTHETIC_XML_TAG_RE.match(line.strip())
    ]
    if not meaningful_lines:
        return None
    if len("\n".join(meaningful_lines)) <= 10:
        return None
    return meaningful_lines[0][:200].strip()


def extract_user_task(lines: list[str]) -> str:
    """Extract the current task from the most recent user text message.

    Scans lines in reverse to find the latest ``type: "user"`` entry that
    contains a plain text block (not a tool_result or synthetic XML wrapper
    such as ``<system-reminder>`` or ``<command-name>``). In active sessions
    the tail of a transcript is dominated by tool_result/tool_use pairs; the
    actual typed user message is further back.

    Args:
        lines: Raw JSONL lines from the transcript.

    Returns:
        First meaningful line of the most recent user text message (max 200 chars),
        or ``"Unknown task"`` if none is found.
    """
    for raw_line in reversed(lines):
        line = raw_line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue

        message = entry.get("message")
        content: object = None
        role: str | None = None

        if isinstance(message, dict):
            role_raw = message.get("role")
            if isinstance(role_raw, str):
                role = role_raw
            content = message.get("content")

        if role is None:
            msg_type = entry.get("type")
            if isinstance(msg_type, str) and msg_type in {"user", "assistant"}:
                role = msg_type
                content = entry.get("content")

        if role != "user":
            continue

        # Plain string content
        if isinstance(content, str):
            found = _extract_meaningful_user_line(content)
            if found is not None:
                return found
            continue

        # List of content blocks — look for text blocks, skip tool_result
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    text = block.get("text", "")
                    if isinstance(text, str):
                        found = _extract_meaningful_user_line(text)
                        if found is not None:
                            return found

    return "Unknown task"


def _entry_role_content(entry: dict) -> tuple[str | None, object]:
    """Role/content of a transcript entry (message dict or top-level form)."""
    message = entry.get("message")
    content: object = None
    role: str | None = None

    if isinstance(message, dict):
        role_raw = message.get("role")
        if isinstance(role_raw, str):
            role = role_raw
        content = message.get("content")

    if role is None:
        msg_type = entry.get("type")
        if isinstance(msg_type, str) and msg_type in {"user", "assistant"}:
            role = msg_type
            top_level_content = entry.get("content")
            if top_level_content is not None:
                content = top_level_content

    return role, content


def _tool_block_parts(block: dict) -> tuple[str, object] | None:
    """(lowercased tool name, input carrier) of a tool_use/toolCall block.

    Returns ``None`` when the block is neither a Claude Code ``tool_use``
    nor a pi ``toolCall``.
    """
    block_type = block.get("type")
    if block_type == "tool_use":
        input_key = "input"
    elif block_type == "toolCall":
        input_key = "arguments"
    else:
        return None
    name_raw = block.get("name", "")
    tool_name = name_raw if isinstance(name_raw, str) else ""
    return tool_name.lower(), block.get(input_key, {})


def _resolve_tool_path(path_val: object, cwd: str | None) -> str | None:
    """Strip a tool-input path and resolve it against *cwd*; None if unusable."""
    if not isinstance(path_val, str) or not path_val.strip():
        return None
    normalized = path_val.strip()
    if not os.path.isabs(normalized):
        if not cwd:
            return None
        return str((Path(cwd) / normalized).resolve())
    return normalized


def _collect_tool_path(
    input_data: dict, tool_name: str, cwd: str | None, seen: set[str], paths: list[str]
) -> bool:
    """Collect the file fields of one tool block; True when the cap is hit."""
    for field in _FILE_TOOLS.get(tool_name, []):
        path_val = input_data.get(field, "")
        normalized = _resolve_tool_path(path_val, cwd)
        if normalized is None:
            continue
        if normalized not in seen:
            seen.add(normalized)
            paths.append(normalized)
            if len(paths) >= 15:
                return True
    return False


def extract_file_paths(lines: list[str], cwd: str | None = None) -> list[str]:
    """Extract file paths from assistant tool call blocks.

    Supports both Claude Code ``tool_use`` blocks and pi ``toolCall`` blocks.

    Args:
        lines: Raw JSONL lines from the transcript.
        cwd: Optional working directory used to resolve relative paths.

    Returns:
        A deduplicated list of file paths found (max 15).
    """
    seen: set[str] = set()
    paths: list[str] = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue

        role, content = _entry_role_content(entry)
        if role != "assistant" or not isinstance(content, list):
            continue

        for block in content:
            if not isinstance(block, dict):
                continue
            parts = _tool_block_parts(block)
            if parts is None:
                continue
            tool_name, input_data = parts
            if not isinstance(input_data, dict):
                continue
            if _collect_tool_path(input_data, tool_name, cwd, seen, paths):
                return paths

    return paths


def get_git_context(cwd: str) -> tuple[str | None, list[str]]:
    """Get current git branch and list of uncommitted files.

    Args:
        cwd: The working directory to check.

    Returns:
        Tuple of (branch_name, uncommitted_file_list). Both may be empty/None
        when not in a git repo or git is unavailable.
    """
    import subprocess as _sp

    branch: str | None = None
    uncommitted: list[str] = []

    if not cwd:
        return branch, uncommitted

    try:
        result = _sp.run(
            ["git", "branch", "--show-current"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            branch = result.stdout.strip() or None
    except (OSError, _sp.TimeoutExpired):
        pass

    try:
        result = _sp.run(
            ["git", "status", "--short"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                stripped = line.strip()
                if stripped:
                    uncommitted.append(stripped[:80])
    except (OSError, _sp.TimeoutExpired):
        pass

    return branch, uncommitted


def append_snapshot_to_daily(
    project: str,
    task_summary: str,
    recent_files: list[str],
    cwd: str = "",
    vault_path: Path | None = None,
) -> None:
    """Append a pre-compact snapshot section to today's daily note.

    Args:
        project: The project name.
        task_summary: Brief description of the current task.
        recent_files: List of file paths being worked on.
        cwd: Working directory for git context extraction.
        vault_path: The vault root path.
    """
    if vault_path is None:
        vault_path = resolve_vault(cwd=cwd)

    daily_path = today_daily_path(vault=vault_path)
    # Ensure the daily note exists with valid YAML frontmatter so pre-compact
    # never creates a frontmatter-less Daily note when firing first in a day.
    if not daily_path.exists():
        ensure_vault_dirs(vault=vault_path)
        from datetime import date as _date

        today_obj = _date.today()
        _month = f"{today_obj.year:04d}-{today_obj.month:02d}"
        daily_dir = vault_path / "Daily" / _month
        daily_dir.mkdir(parents=True, exist_ok=True)
        today_iso = today_obj.isoformat()
        daily_path.write_text(
            f"---\ndate: {today_iso}\ntype: daily\ntags: [daily]\n"
            f"sources: []\nrelated: []\n---\n\n# {today_iso}\n",
            encoding="utf-8",
        )

    now_time = datetime.now().strftime("%H:%M")

    files_str = ", ".join(recent_files[:10]) if recent_files else "None detected"

    # Git context (#2)
    branch, uncommitted = get_git_context(cwd)
    branch_line = f"- **Branch**: {branch}\n" if branch else ""
    if uncommitted:
        uncommitted_str = ", ".join(uncommitted[:10])
        uncommitted_line = f"- **Uncommitted files**: {uncommitted_str}\n"
    else:
        uncommitted_line = ""

    section = (
        f"\n## Pre-Compact Snapshot ({now_time})\n"
        f"- **Project**: {project}\n"
        f"{branch_line}"
        f"- **Working on**: {task_summary}\n"
        f"{uncommitted_line}"
        f"- **Recent files**: {files_str}\n"
    )

    try:
        existing = daily_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        existing = ""

    updated = existing + section
    daily_path.write_text(updated, encoding="utf-8")


_DEFAULT_LINES = 200
# SEC-111: byte ceiling mirroring session_stop_hook / subagent_stop_hook.


def main() -> None:
    """Entry point: read session JSON from stdin, snapshot state to daily note."""
    if os.environ.get("PARSIDION_INTERNAL"):
        sys.stdout.write("{}")
        return

    parser = argparse.ArgumentParser(
        description="Claude Code PreCompact hook — snapshots working state to daily note.",
    )
    parser.add_argument(
        "--lines",
        type=int,
        default=None,
        metavar="N",
        help=f"Number of transcript lines to analyse (default: {_DEFAULT_LINES})",
    )
    args = parser.parse_args()

    try:
        input_data: dict = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, ValueError):
        sys.stdout.write("{}")
        return

    try:
        cwd: str = input_data.get("cwd", "")
        transcript_path_str: str = input_data.get("transcript_path", "")

        # Resolve vault path from cwd (supports multi-vault)
        vault_path: Path = resolve_vault(cwd=cwd)

        # Ensure vault directories exist
        ensure_vault_dirs(vault=vault_path)

        project: str = get_project_name(cwd) if cwd else "unknown"

        # Resolve options: defaults → config → CLI args
        lines: int = (
            args.lines
            if args.lines is not None
            else get_config(
                "pre_compact_hook", "lines", _DEFAULT_LINES, vault=vault_path
            )
        )

        task_summary: str = "Unknown task"
        recent_files: list[str] = []

        if transcript_path_str:
            transcript_path = Path(transcript_path_str)
            # SEC-121: use the shared allowlist guard like the other four
            # transcript readers (session_stop, subagent_stop, etc.) instead
            # of a bare ``is_file()`` so a tampered payload cannot point us
            # at an arbitrary file outside the allowed transcript roots.
            if is_allowed_transcript_path(transcript_path, cwd=cwd):
                # SEC-111: bound the tail by bytes as well as lines so a
                # single newline-free multi-MB line cannot drag the whole
                # file into memory through ``deque(maxlen=n)``.
                tail_bytes: int = int(
                    get_config(
                        "pre_compact_hook",
                        "transcript_tail_bytes",
                        load_typed_config(vault=vault_path).transcripts.tail_bytes,
                        vault=vault_path,
                    )
                )
                # ENH-018: unified byte-bounded reader (huge-line safe).
                from parsidion.core.transcript_reader import read_tail

                raw_lines: list[str] = read_tail(
                    transcript_path,
                    tail_lines=lines,
                    max_bytes=tail_bytes,
                    max_line_bytes=int(load_typed_config().transcripts.max_line_bytes),
                ).lines
                task_summary = extract_user_task(raw_lines)
                recent_files = extract_file_paths(raw_lines, cwd=cwd)

        append_snapshot_to_daily(
            project, task_summary, recent_files, cwd=cwd, vault_path=vault_path
        )
        # SEC-002: sanitize project name to prevent embedded newlines in commit messages
        safe_project = project.replace("\n", " ").replace("\r", "").strip()
        git_commit_vault(
            f"chore(vault): pre-compact snapshot [{safe_project}]",
            vault=vault_path,
        )

        sys.stdout.write("{}")

    except Exception:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        # Log unexpected programming errors to a persistent file so regressions
        # are visible without requiring manual stderr inspection.
        log_hook_error("pre_compact_hook")
        # On any error, output empty JSON and exit cleanly
        sys.stdout.write("{}")


if __name__ == "__main__":
    main()
