"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, importer, mcp, store
from .errors import PlanmapError
from .model import STATUSES
from .validate import validate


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


def cmd_mcp(args) -> int:
    mcp.serve(Path(args.root))
    return 0


def _read_input(name: str) -> str:
    try:
        return Path(name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise PlanmapError(f"cannot read {name}: {error}") from None


def cmd_import(args) -> int:
    project = store.Project.discover(Path(args.root))
    parsed = importer.parse(_read_input(args.file), args.status)
    original = _read_input(args.source) if args.source else None
    before = project.load()
    if args.write:
        result = importer.write(project, parsed, args.skip_invalid)
        written = bool(not result.invalid or args.skip_invalid)
    else:
        result, written = importer.plan(parsed, before), False
    recon = None
    if original is not None:
        recon = importer.reconcile(result, before, original, args.id_pattern)
    print(importer.report(result, written, recon))
    print()
    if written:
        print(f"Записано файлов: {len(result.ready)}. Проверьте: planmap validate")
    elif args.write:
        print("Ничего не записано: есть записи с ошибками. Исправьте их или добавьте --skip-invalid.")
    else:
        print("Это предпросмотр, ничего не записано. Для записи добавьте --write.")
    return 1 if result.invalid else 0


def cmd_validate(args) -> int:
    snapshot, errors, warnings = validate(store.Project.discover(Path(args.root)))
    for text in errors:
        print(f"ошибка: {text}")
    for text in warnings:
        print(f"внимание: {text}")
    print(f"Задач: {len(snapshot.tasks)}, решений: {len(snapshot.decisions)}, "
          f"ошибок: {len(errors)}, предупреждений: {len(warnings)}")
    return 1 if errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="planmap", description="План разработки в файлах репозитория.")
    parser.add_argument("--version", action="version", version=f"planmap {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="создать .planmap/ в проекте")
    init.add_argument("--root", default=".", help="корень проекта (по умолчанию текущая папка)")
    init.set_defaults(run=cmd_init)

    imp = commands.add_parser("import", help="импорт из markdown (по умолчанию только предпросмотр)")
    imp.add_argument("file", help="файл в промежуточном формате или с таблицами и списками")
    imp.add_argument("--write", action="store_true", help="записать в .planmap/")
    imp.add_argument("--skip-invalid", action="store_true", help="записать верные записи, пропустив ошибочные")
    imp.add_argument("--status", choices=STATUSES, default="idea", help="статус, если он не указан")
    imp.add_argument("--source", help="исходный план для сверки")
    imp.add_argument("--id-pattern", default=importer.DEFAULT_ID_PATTERN,
                     help="регулярное выражение id в исходном плане")
    imp.add_argument("--root", default=".", help="откуда искать проект")
    imp.set_defaults(run=cmd_import)

    check = commands.add_parser("validate", help="проверить файлы .planmap/")
    check.add_argument("--root", default=".", help="откуда искать проект")
    check.set_defaults(run=cmd_validate)

    server = commands.add_parser("mcp", help="запустить MCP-сервер (stdio)")
    server.add_argument("--root", default=".", help="откуда искать проект (по умолчанию текущая папка)")
    server.set_defaults(run=cmd_mcp)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except PlanmapError as error:
        print(f"planmap: {error}", file=sys.stderr)
        return 2
