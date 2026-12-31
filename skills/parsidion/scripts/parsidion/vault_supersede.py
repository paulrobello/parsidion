#!/usr/bin/env python3
"""vault-supersede — retire or restore a note via the supersession contract.

Marks NOTE as superseded by REPLACEMENT: writes ``status: superseded`` and
``superseded_by: ["[[replacement]]"]`` into the note's frontmatter and appends
a quotable body line ("> Superseded by [[X]] on YYYY-MM-DD: <reason>") for
human readers. Every retrieval surface (note_index queries, walks, semantic
search, session-start and prompt-submit recall, backlink suggestions,
analytics) excludes retired notes by default; ``vault-search
--include-superseded`` reads them back for explicit history queries.
``--revert`` removes both fields and the body line, restoring retrieval —
non-destructive and reversible by construction.

Dry-run is the default; ``--execute`` applies. After applying, the vault is
committed (``git.auto_commit`` aware) and the note_index rebuilt so the
retirement is live everywhere at once.

A fork whose idea shipped has no replacement note, so forks get a
replacement-less retirement: ``vault-supersede NOTE --built --reason
"shipped in <repo> <sha>" --execute`` sets ``status: superseded`` with no
``superseded_by`` (fork notes only; same retrieval exclusion, same
``--revert`` restore path).

Frontmatter is re-serialized canonically (same tradeoff the doctor's
frontmatter repair accepts): YAML comments inside the frontmatter block are
not preserved; every field value is.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import parsidion.core.vault_fs as vault_fs

from parsidion.cli._args import add_vault_arg
from parsidion.core.otlp_metrics import emit_usage_metric
from parsidion.cli.merge.index import _rebuild_index
from parsidion.cli.merge.lookup import _find_note
from parsidion.core.vault_index import (
    get_body,
    parse_frontmatter,
    serialize_frontmatter,
)
from parsidion.note_schema import (
    _superseded_by_entries,
    STATUS_SUPERSEDED,
    validate_status_fields,
)
from parsidion.core.vault_path import VaultConfigError, resolve_vault_for_write

_SUPERSEDED_BY_FIELD = "superseded_by"


def _require_resolvable(raw: str, vault: Path) -> Path:
    """Resolve NOTE/REPLACEMENT to a vault note; exit 2 when unresolvable."""
    try:
        resolved = _find_note(raw, vault)
    except LookupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    if resolved is None:
        got = raw if raw.strip() else "(empty)"
        print(
            f"error: cannot resolve {got!r} to a vault note "
            "(pass a stem or a path inside the vault)",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return resolved


def _supersede(
    note: Path,
    replacement: Path,
    reason: str,
    dry_run: bool,
) -> None:
    """Write the retirement fields + body line into *note*."""
    content = note.read_text(encoding="utf-8")
    fm = parse_frontmatter(content)
    fm["status"] = STATUS_SUPERSEDED
    fm[_SUPERSEDED_BY_FIELD] = [f"[[{replacement.stem}]]"]
    errors = validate_status_fields(fm)
    if errors:
        print(
            "error: refusing to write an inconsistent pair: " + "; ".join(errors),
            file=sys.stderr,
        )
        raise SystemExit(2)

    body_line = (
        f"> Superseded by [[{replacement.stem}]] on "
        f"{datetime.now().strftime('%Y-%m-%d')}: {reason}".rstrip()
    )
    print(
        f"would edit frontmatter of {note.name} (status: superseded, "
        f"superseded_by: [[{replacement.stem}]])"
        if dry_run
        else f"editing frontmatter of {note.name} (status: superseded, "
        f"superseded_by: [[{replacement.stem}]])"
    )
    print(f"would append body line: {body_line}" if dry_run else f"append: {body_line}")
    if dry_run:
        return

    new_content = (
        serialize_frontmatter(fm)
        + _strip_supersede_lines(get_body(content))
        + body_line
        + "\n"
    )
    vault_fs.atomic_write_text(note, new_content)


_BUILT_MARKER = "> Built and shipped on "


def _supersede_built(note: Path, reason: str, dry_run: bool) -> None:
    """Retire a fork whose idea shipped: superseded, no replacement note."""
    content = note.read_text(encoding="utf-8")
    fm = parse_frontmatter(content)
    if fm.get("type") != "fork":
        print(
            "error: --built applies only to fork notes (type: fork)",
            file=sys.stderr,
        )
        raise SystemExit(2)
    if _superseded_by_entries(fm.get("superseded_by")):
        print(
            "error: note already has superseded_by; use plain supersession",
            file=sys.stderr,
        )
        raise SystemExit(2)
    fm["status"] = STATUS_SUPERSEDED
    fm.pop(_SUPERSEDED_BY_FIELD, None)
    errors = validate_status_fields(fm)
    if errors:
        print(
            "error: refusing to write an inconsistent pair: " + "; ".join(errors),
            file=sys.stderr,
        )
        raise SystemExit(2)

    body_line = (
        f"{_BUILT_MARKER}{datetime.now().strftime('%Y-%m-%d')}: {reason}".rstrip()
    )
    print(
        f"would retire {note.name} as built (status: superseded, no replacement)"
        if dry_run
        else f"retiring {note.name} as built (status: superseded, no replacement)"
    )
    print(f"would append body line: {body_line}" if dry_run else f"append: {body_line}")
    if dry_run:
        return

    new_content = (
        serialize_frontmatter(fm)
        + _strip_supersede_lines(get_body(content))
        + body_line
        + "\n"
    )
    vault_fs.atomic_write_text(note, new_content)


def _strip_supersede_lines(body: str) -> str:
    """Drop prior supersession body lines so re-runs do not accumulate them."""
    kept = [
        line
        for line in body.splitlines()
        if not line.startswith("> Superseded by [[")
        and not line.startswith(_BUILT_MARKER)
    ]
    return "\n".join(kept).rstrip("\n") + "\n"


def _revert(note: Path, dry_run: bool) -> None:
    """Remove the retirement fields + body lines from *note*."""
    content = note.read_text(encoding="utf-8")
    fm = parse_frontmatter(content)
    fm.pop("status", None)
    fm.pop(_SUPERSEDED_BY_FIELD, None)
    print(
        f"would remove status/superseded_by from {note.name}"
        if dry_run
        else f"removing status/superseded_by from {note.name}"
    )
    if dry_run:
        return
    body = _strip_supersede_lines(get_body(content))
    new_content = serialize_frontmatter(fm) + body
    vault_fs.atomic_write_text(note, new_content)


def main() -> None:
    """CLI entry: parse args, apply or preview the retirement/restore."""
    parser = argparse.ArgumentParser(
        prog="vault-supersede",
        description=(
            "Retire a note via the supersession contract "
            "(status: superseded + superseded_by), or restore it with --revert."
        ),
    )
    add_vault_arg(
        parser,
        metavar="VAULT",
        help="Vault path (or registered name). Defaults to resolve_vault().",
    )
    parser.add_argument(
        "note",
        help="The note to retire (or restore with --revert); stem or path.",
    )
    parser.add_argument(
        "replacement",
        nargs="?",
        default=None,
        help="The replacement note the retired note points at (required to retire).",
    )
    parser.add_argument(
        "--reason",
        default="",
        help="Why the note is retired; recorded in the body line.",
    )
    parser.add_argument(
        "--built",
        action="store_true",
        help=(
            "Retire a fork note as built: status superseded with no "
            "superseded_by (fork notes only). --revert restores."
        ),
    )
    parser.add_argument(
        "--revert",
        action="store_true",
        help="Un-retire: remove status/superseded_by and the body line.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Apply the change (without this flag the run is a preview).",
    )
    args = parser.parse_args()
    emit_usage_metric("parsidion_cli_invocations", 1.0, {"tool": "vault-supersede"})

    try:
        vault = resolve_vault_for_write(args.vault)
    except VaultConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    note = _require_resolvable(args.note, vault)

    if args.built and args.replacement:
        print("error: --built takes no replacement note", file=sys.stderr)
        raise SystemExit(2)
    if args.revert:
        if args.replacement:
            print(
                "error: --revert does not take a replacement note",
                file=sys.stderr,
            )
            raise SystemExit(2)
        _revert(note, dry_run=not args.execute)
        if not args.execute:
            return
    elif args.built:
        _supersede_built(note, args.reason, dry_run=not args.execute)
        if not args.execute:
            return
    else:
        if not args.replacement:
            print(
                "error: a REPLACEMENT note is required (or pass --revert or --built)",
                file=sys.stderr,
            )
            raise SystemExit(2)
        replacement = _require_resolvable(args.replacement, vault)
        if replacement == note:
            print("error: a note cannot supersede itself", file=sys.stderr)
            raise SystemExit(2)
        _supersede(note, replacement, args.reason, dry_run=not args.execute)
        if not args.execute:
            return

    if args.revert:
        commit_subject = f"docs(vault): revert supersession of {note.stem}"
    elif args.built:
        commit_subject = f"docs(vault): retire {note.stem} as built"
    else:
        commit_subject = f"docs(vault): supersede {note.stem} by {args.replacement}"
    vault_fs.git_commit_vault(commit_subject, vault=vault)
    _rebuild_index(vault)
    print("done.")


if __name__ == "__main__":
    main()
