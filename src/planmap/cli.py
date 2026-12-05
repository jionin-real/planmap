"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, store
from .errors import PlanmapError


def cmd_init(args) -> int:
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise PlanmapError(f"{root} is not a directory")
    outer = store.find_root(root)
    if outer is not None and outer != root:
        raise PlanmapError(f"this project already has {outer / store.DIR_NAME}")
    created = store.init(root)
    print(f"{'Создано' if created else 'Уже есть'}: {root / store.DIR_NAME}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="planmap", description="План разработки в файлах репозитория.")
    parser.add_argument("--version", action="version", version=f"planmap {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="создать .planmap/ в проекте")
    init.add_argument("--root", default=".", help="корень проекта (по умолчанию текущая папка)")
    init.set_defaults(run=cmd_init)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except PlanmapError as error:
        print(f"planmap: {error}", file=sys.stderr)
        return 2
