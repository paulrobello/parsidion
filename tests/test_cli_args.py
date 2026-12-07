"""QA-305: the shared ``--vault`` argparse helper."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "parsidion" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from parsidion.cli._args import DEFAULT_VAULT_HELP, add_vault_arg  # noqa: E402


def _parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(prog="t")


def test_defaults_to_none_and_accepts_both_spellings() -> None:
    parser = _parser()
    add_vault_arg(parser)
    assert parser.parse_args([]).vault is None
    assert parser.parse_args(["--vault", "a"]).vault == "a"
    assert parser.parse_args(["-V", "b"]).vault == "b"


def test_default_help_and_metavar() -> None:
    parser = _parser()
    action = add_vault_arg(parser)
    assert action.help == DEFAULT_VAULT_HELP
    assert action.metavar == "PATH|NAME"


def test_type_and_help_overrides() -> None:
    parser = _parser()
    action = add_vault_arg(parser, metavar="PATH", type=Path, help="custom")
    assert action.help == "custom"
    assert action.metavar == "PATH"
    assert parser.parse_args(["-V", "x"]).vault == Path("x")


def test_every_cli_still_exposes_vault_flag() -> None:
    from parsidion.cli.stats.cli import _build_parser as stats_parser
    from parsidion.doctor.cli import _build_parser as doctor_parser

    for build in (stats_parser, doctor_parser):
        ns = build().parse_args(["-V", "v"])
        assert str(ns.vault) == "v"
