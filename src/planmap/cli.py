"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, importer, server, store, validate
from .errors import PlanmapError
from .model import STATUSES


def cmd_init(args) -> int:
    print(store.init_project(Path(args.root)))
    return 0


def cmd_mcp(args) -> int:
    server.serve(Path(args.root))
    return 0


def cmd_import(args) -> int:
    text, has_invalid = importer.run(
        store.Project.discover(Path(args.root)), args.file, source=args.source, write_files=args.write,
        skip_invalid=args.skip_invalid, status=args.status, id_pattern=args.id_pattern,
    )
    print(text)
    return 1 if has_invalid else 0


def cmd_validate(args) -> int:
    text, failed = validate.report(store.Project.discover(Path(args.root)))
    print(text)
    return 1 if failed else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="planmap",
                                     description="A development plan kept in files of the repository.")
    parser.add_argument("--version", action="version", version=f"planmap {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="create .planmap/ in a project")
    init.add_argument("--root", default=".", help="project root (default: current directory)")
    init.set_defaults(run=cmd_init)

    imp = commands.add_parser("import", help="import from markdown (preview only by default)")
    imp.add_argument("file", help="file in the intermediate format or with tables and lists")
    imp.add_argument("--write", action="store_true", help="write to .planmap/")
    imp.add_argument("--skip-invalid", action="store_true",
                     help="write the valid records, skipping the ones with errors")
    imp.add_argument("--status", choices=STATUSES, default="idea", help="status for records that state none")
    imp.add_argument("--source", help="original plan to reconcile with")
    imp.add_argument("--id-pattern", default=importer.DEFAULT_ID_PATTERN,
                     help="regular expression of ids in the original plan")
    imp.add_argument("--root", default=".", help="where to look for the project")
    imp.set_defaults(run=cmd_import)

    check = commands.add_parser("validate", help="check the files in .planmap/")
    check.add_argument("--root", default=".", help="where to look for the project")
    check.set_defaults(run=cmd_validate)

    serve = commands.add_parser("mcp", help="run the MCP server (stdio)")
    serve.add_argument("--root", default=".", help="where to look for the project (default: current directory); "
                       "served only if the current directory is inside that project")
    serve.set_defaults(run=cmd_mcp)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except PlanmapError as error:
        print(f"planmap: {error}", file=sys.stderr)
        return 2
