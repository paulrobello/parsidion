#!/usr/bin/env python3
"""vault-rules — review and curate ``type: rule`` notes (ENH-070).

Rule notes are the only vault content injected into agent context without a
relevance gate, so whoever controls them steers every session. SEC-301 makes
summarizer-written rules (a ``session_id`` without ``provenance: explicit``)
inert until a human approves them; this CLI is the review surface.

Subcommands (``list`` is the default):

- ``list [--json]``: every rule note with its status (``active``,
  ``inert-unreviewed``, ``inert-no-triggers``, ``superseded``), origin
  (``human`` or ``ai:<session_id[:8]>``), triggers and mtime.
- ``match PROMPT`` / ``match --path FILE``: which rules would fire, using the
  same discovery and matcher the retrieval hooks call.
- ``show STEM``: frontmatter plus the first 40 body lines.
- ``approve STEM``: record ``provenance: explicit`` so the rule becomes active.
- ``demote STEM --to TYPE``: turn the rule into another note type and move it
  to that type's folder.
- ``retire STEM REPLACEMENT --reason ...``: supersede the rule via
  ``vault-supersede``'s contract.

The mutating subcommands are previews unless ``--execute`` is given. An
applied change is committed to the vault (``git.auto_commit`` aware) and the
note_index rebuilt so the change is live everywhere at once.
"""

from __future__ import annotations

import argparse
import difflib
import getpass
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import parsidion.core.vault_fs as vault_fs
import parsidion.note_schema as note_schema
from parsidion.cli._args import DEFAULT_VAULT_HELP, add_vault_arg
from parsidion.cli.merge.index import _rebuild_index
from parsidion.core.otlp_metrics import emit_usage_metric
from parsidion.core.rule_triggers import load_rule_notes, match_rules, rule_status
from parsidion.core.vault_config import resolve_taxonomy
from parsidion.core.vault_index import (
    all_vault_notes_walk,
    get_body,
    parse_frontmatter,
    serialize_frontmatter,
)
from parsidion.core.vault_path import (
    VaultConfigError,
    is_path_inside_vault,
    resolve_vault,
    resolve_vault_for_write,
)
from parsidion.vault_supersede import _require_resolvable, _supersede

_SHOW_BODY_LINES = 40
_DEMOTE_TYPES = sorted(
    t for t in note_schema.TYPE_FOLDERS if t not in ("rule", "daily")
)


def _origin(fm: dict[str, Any]) -> str:
    """``human`` for hand-written rules, ``ai:<session_id[:8]>`` otherwise."""
    session_id = str(fm.get("session_id") or "").strip()
    return f"ai:{session_id[:8]}" if session_id else "human"


def _read_note(path: Path) -> tuple[str, dict[str, Any]]:
    content = path.read_text(encoding="utf-8")
    return content, parse_frontmatter(content)


def _collect_rules(vault: Path) -> list[dict[str, Any]]:
    """Every ``type: rule`` note in the vault (any status), sorted by stem."""
    rows: list[dict[str, Any]] = []
    for path in all_vault_notes_walk(vault):
        try:
            _, fm = _read_note(path)
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if fm.get("type") != "rule":
            continue
        triggers = note_schema.parse_triggers(fm)
        rows.append(
            {
                "stem": path.stem,
                "path": str(path),
                "status": rule_status(fm),
                "origin": _origin(fm),
                "triggers": triggers,
                "always": any(
                    t.lower() == note_schema.TRIGGER_ALWAYS for t in triggers
                ),
                "mtime": datetime.fromtimestamp(path.stat().st_mtime)
                .astimezone()
                .isoformat(timespec="seconds"),
            }
        )
    return sorted(rows, key=lambda r: r["stem"])


def _cmd_list(vault: Path, args: argparse.Namespace) -> int:
    rows = _collect_rules(vault)
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("No rule notes found.")
        return 0
    width = max(len(r["stem"]) for r in rows)
    for r in rows:
        triggers = ",".join(r["triggers"]) or "-"
        flag = " [ALWAYS-ON]" if r["always"] else ""
        print(
            f"{r['stem']:<{width}}  {r['status']:<17}  {r['origin']:<11}  "
            f"{triggers}{flag}  {r['mtime']}"
        )
    return 0


def _cmd_match(vault: Path, args: argparse.Namespace) -> int:
    if (args.prompt is None) == (args.path is None):
        print("error: give exactly one of PROMPT or --path FILE", file=sys.stderr)
        return 2
    matched = match_rules(load_rule_notes(vault), prompt=args.prompt, path=args.path)
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "stem": r["stem"],
                        "path": r["path"],
                        "title": r["title"],
                        "triggers": r["triggers"],
                        "matched": r["matched"],
                    }
                    for r in matched
                ],
                indent=2,
            )
        )
        return 0
    if not matched:
        print("No active rules would fire.")
        return 0
    for r in matched:
        print(f"{r['stem']}  matched: {', '.join(r['matched'])}")
    return 0


def _resolve_rule(raw: str, vault: Path) -> Path:
    """Resolve *raw* to a ``type: rule`` note; exit 2 otherwise."""
    path = _require_resolvable(raw, vault)
    try:
        _, fm = _read_note(path)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"error: cannot read {path.name}: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    if fm.get("type") != "rule":
        print(
            f"error: {path.name} is type {fm.get('type')!r}, not a rule note",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return path


def _cmd_show(vault: Path, args: argparse.Namespace) -> int:
    path = _resolve_rule(args.stem, vault)
    content = path.read_text(encoding="utf-8")
    body = get_body(content)
    head = content[: len(content) - len(body)]
    print(head.rstrip("\n"))
    lines = body.splitlines()
    print("\n".join(lines[:_SHOW_BODY_LINES]))
    if len(lines) > _SHOW_BODY_LINES:
        print(f"... ({len(lines) - _SHOW_BODY_LINES} more lines)")
    return 0


def _print_diff(path: Path, old: str, new: str) -> None:
    sys.stdout.writelines(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f"a/{path.name}",
            tofile=f"b/{path.name}",
        )
    )


def _finish(vault: Path, message: str, paths: list[Path]) -> None:
    """Commit the applied change and rebuild the index (vault-supersede order)."""
    vault_fs.git_commit_vault(message, vault=vault, paths=paths)
    _rebuild_index(vault)
    print("done.")


def _cmd_approve(vault: Path, args: argparse.Namespace) -> int:
    path = _resolve_rule(args.stem, vault)
    old, fm = _read_note(path)
    status = rule_status(fm)
    if status == "superseded":
        print(f"error: {path.stem} is superseded; revert it first", file=sys.stderr)
        return 2
    if fm.get("provenance") == "explicit" or _origin(fm) == "human":
        print(
            f"{path.stem} needs no approval (status: {status}, origin: {_origin(fm)})."
        )
        return 0
    fm["provenance"] = "explicit"
    user = os.environ.get("USER") or getpass.getuser()
    line = f"> Rule approved by {user} on {datetime.now().strftime('%Y-%m-%d')}."
    new = serialize_frontmatter(fm) + get_body(old).rstrip("\n") + "\n\n" + line + "\n"
    if not args.execute:
        print(f"would approve {path.stem} (provenance: explicit):")
        _print_diff(path, old, new)
        return 0
    vault_fs.atomic_write_text(path, new)
    print(f"approved {path.stem}")
    _finish(vault, f"docs(vault): approve rule {path.stem}", [path])
    return 0


def _cmd_demote(vault: Path, args: argparse.Namespace) -> int:
    path = _resolve_rule(args.stem, vault)
    old, fm = _read_note(path)
    taxonomy = resolve_taxonomy(vault)
    folder = taxonomy.type_folders.get(args.to, taxonomy.default_folder)
    target = vault / folder / path.name
    if not is_path_inside_vault(target.resolve(), vault.resolve()):
        print(f"error: target {target} is outside the vault", file=sys.stderr)
        return 2
    if target.exists():
        print(f"error: {folder}/{path.name} already exists", file=sys.stderr)
        return 2
    fm["type"] = args.to
    fm.pop("triggers", None)
    new = serialize_frontmatter(fm) + get_body(old)
    rel = f"{path.parent.name}/{path.name} -> {folder}/{path.name}"
    if not args.execute:
        print(f"would move {rel} (type: rule -> {args.to}, triggers removed):")
        _print_diff(path, old, new)
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    vault_fs.atomic_write_text(target, new)
    path.unlink()
    print(f"moved {rel}")
    _finish(vault, f"docs(vault): demote rule {path.stem} to {args.to}", [path, target])
    return 0


def _cmd_retire(vault: Path, args: argparse.Namespace) -> int:
    path = _resolve_rule(args.stem, vault)
    replacement = _require_resolvable(args.replacement, vault)
    if replacement == path:
        print("error: a note cannot supersede itself", file=sys.stderr)
        return 2
    _supersede(path, replacement, args.reason, dry_run=not args.execute)
    if args.execute:
        _finish(
            vault,
            f"docs(vault): retire rule {path.stem} by {replacement.stem}",
            [path],
        )
    return 0


_READ_ONLY = {"list": _cmd_list, "match": _cmd_match, "show": _cmd_show}
_MUTATING = {
    "approve": _cmd_approve,
    "demote": _cmd_demote,
    "retire": _cmd_retire,
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vault-rules",
        description="Review and curate rule notes (type: rule). Default: list.",
    )
    add_vault_arg(parser)
    parser.add_argument("--json", action="store_true", help="JSON output (list/match).")

    # Subparser copies use SUPPRESS so a value given before the subcommand is
    # not overwritten by the subparser's own default.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--vault",
        "-V",
        metavar="PATH|NAME",
        default=argparse.SUPPRESS,
        help=DEFAULT_VAULT_HELP,
    )
    common.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="JSON output."
    )
    execute = argparse.ArgumentParser(add_help=False)
    execute.add_argument(
        "--execute",
        action="store_true",
        help="Apply the change (without this flag the run is a preview).",
    )

    sub = parser.add_subparsers(dest="command")
    sub.add_parser("list", parents=[common], help="List rule notes (default).")
    p = sub.add_parser("match", parents=[common], help="Show which rules would fire.")
    p.add_argument("prompt", nargs="?", help="Prompt text to match keyword triggers.")
    p.add_argument("--path", help="File path to match path-pattern triggers.")
    p = sub.add_parser("show", parents=[common], help="Show a rule note.")
    p.add_argument("stem")
    p = sub.add_parser(
        "approve", parents=[common, execute], help="Approve an AI-written rule."
    )
    p.add_argument("stem")
    p = sub.add_parser(
        "demote", parents=[common, execute], help="Turn a rule into another note type."
    )
    p.add_argument("stem")
    p.add_argument("--to", required=True, choices=_DEMOTE_TYPES, metavar="TYPE")
    p = sub.add_parser(
        "retire", parents=[common, execute], help="Supersede a rule by another note."
    )
    p.add_argument("stem")
    p.add_argument("replacement")
    p.add_argument("--reason", default="", help="Why the rule is retired.")
    return parser


def main(argv: list[str] | None = None) -> None:
    """CLI entry: dispatch the subcommand; exit 2 on usage or resolution errors."""
    args = _build_parser().parse_args(argv)
    command = args.command or "list"
    emit_usage_metric("parsidion_cli_invocations", 1.0, {"tool": "vault-rules"})
    for name in ("json", "execute", "path", "prompt"):
        if not hasattr(args, name):
            setattr(args, name, False if name in ("json", "execute") else None)

    try:
        resolver = (
            resolve_vault_for_write
            if command in _MUTATING and args.execute
            else resolve_vault
        )
        vault = resolver(explicit=args.vault, cwd=str(Path.cwd()))
    except VaultConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    handler = _READ_ONLY.get(command) or _MUTATING[command]
    sys.exit(handler(vault, args))


if __name__ == "__main__":
    main()
