"""Shared argparse helpers for the vault CLIs (QA-305).

Stdlib-only. Each CLI used to hand-write the same ``--vault``/``-V`` option;
:func:`add_vault_arg` is the single definition, with overrides for the CLIs
whose type or help text differ.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

DEFAULT_VAULT_HELP = (
    "Vault path or named vault (default: ~/ParsidionVault, "
    "or legacy ~/ClaudeVault if it exists)"
)


def add_vault_arg(
    parser: argparse.ArgumentParser,
    *,
    metavar: str = "PATH|NAME",
    help: str = DEFAULT_VAULT_HELP,  # noqa: A002 — mirrors argparse's own keyword
    type: Callable[[str], Any] | None = None,  # noqa: A002 — mirrors argparse
) -> argparse.Action:
    """Add the standard ``--vault`` / ``-V`` option (default ``None``) to *parser*."""
    kwargs: dict[str, Any] = {"metavar": metavar, "default": None, "help": help}
    if type is not None:
        kwargs["type"] = type
    return parser.add_argument("--vault", "-V", **kwargs)
