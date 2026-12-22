"""Command line entry point."""

from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

from . import __version__, connect, display, doctor, importer, ops, query, server, store, validate
from .errors import PlanmapError
from .model import STATUSES

STDIN = "-"
STDIN_KEYS = ("description", "append", "log")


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


def cmd_doctor(args) -> int:
    text, failed = doctor.report(Path(args.root))
    print(text)
    return 1 if failed else 0


def cmd_setup(args) -> int:
    text, code = connect.run(Path(args.root), args.client, args.write)
    print(text)
    return code


def cmd_tool(args) -> int:
    """next, search, get, add, update, overview: the call the MCP server makes, printed as is."""
    try:
        project = store.Project.discover(Path(args.root))
        text = server.call_tool(project, args.command, tool_arguments(args), ops.env_actor(), cli=True)
    except PlanmapError as error:
        print(query.render_error(error), file=sys.stderr)
        return 2
    except Exception as error:  # no traceback; worded as the server words it
        print(query.render_failure(error), file=sys.stderr)
        return 2
    print(text)
    return 1 if isinstance(text, ops.NotCreated) else 0


def tool_arguments(args) -> dict:
    """The keys given on the command line, in the shape of the tool's arguments. Values are not judged."""
    values = {name: value for name, value in vars(args).items() if name not in ("command", "root", "run")}
    piped = [name for name in STDIN_KEYS if values.get(name) == STDIN]
    if len(piped) > 1:
        raise PlanmapError(f"only one of {', '.join('--' + name for name in STDIN_KEYS)} can be read from stdin")
    for name in piped:
        try:
            values[name] = sys.stdin.buffer.read().decode("utf-8")
        except UnicodeDecodeError:
            raise PlanmapError("stdin is not valid UTF-8") from None
    for name in ("checks", "add_checks"):
        if name in values:  # --checks-at and --add-checks-at give the place first
            values[name] = [dict(zip(("place", "due", "do", "expect")[-len(item):], item)) for item in values[name]]
    given = [("status", values.pop("check", None)), ("place", values.pop("check_place", None))]
    given = [(name, *pair) for name, pair in given if pair]
    if given:
        if len({number for _, number, _ in given}) > 1:
            raise PlanmapError("--check and --check-place name different checks; one check per command")
        values["check"] = {"n": _integer(given[0][1]), **{name: value for name, _, value in given}}
    return values


def _integer(text: str) -> int | str:
    """Text that is not a number stays text: the tool's own argument check refuses it."""
    try:
        return int(text)
    except ValueError:
        return text


class _Once(argparse.Action):
    """Refuse a repeated key where a second value would silently replace the first."""

    def __call__(self, parser, namespace, values, option_string=None):
        if hasattr(namespace, self.dest):
            parser.error(f"{option_string} can be given only once")
        setattr(namespace, self.dest, values)


def _add_tool_commands(commands) -> None:
    """One command per MCP tool, one key per parameter. Absent keys are not passed on."""
    def command(name: str, summary: str):
        parser = commands.add_parser(name, help=summary, description=summary, allow_abbrev=False,
                                     argument_default=argparse.SUPPRESS)
        parser.add_argument("--root", default=None, help="where to look for the project")
        parser.set_defaults(run=cmd_tool)
        return parser

    def paging(parser):
        parser.add_argument("--limit", type=_integer, help=f"default {query.DEFAULT_LIMIT}, max {query.MAX_LIMIT}")
        parser.add_argument("--offset", type=_integer)

    def task_fields(parser):
        parser.add_argument("--status")
        parser.add_argument("--parent", help="id of the containing task")
        parser.add_argument("--value", type=_integer, help="user or app benefit, 1-5")
        parser.add_argument("--effort", help="S, M or L")
        parser.add_argument("--roi-reason", help="one line")
        parser.add_argument("--waits", help="event or decision it waits for; not ready while set")
        parser.add_argument("--place", help="where it is done, one label: windows, phone, user")
        parser.add_argument("--origin", help="who proposed it: user or agent")
        parser.add_argument("--force", action="store_true")

    def checks(parser, key: str):
        parser.add_argument(key, nargs=3, action="append", metavar=("DUE", "DO", "EXPECT"),
                            help="to verify after deploy; DUE is YYYY-MM-DD, EXPECT may be \"\"; repeatable")
        parser.add_argument(f"{key}-at", nargs=4, action="append", dest=key[2:].replace("-", "_"),
                            metavar=("PLACE", "DUE", "DO", "EXPECT"), help=f"as {key}, made at PLACE; repeatable")

    nxt = command("next", "what to do now")
    nxt.add_argument("--section", help="checks, in_progress, elsewhere, waiting, ready or ideas")
    nxt.add_argument("--place", help="only this place, with its future checks")
    paging(nxt)

    search = command("search", "find tasks and decisions")
    search.add_argument("query", nargs="?", help="words or id")
    search.add_argument("--status", help="a status, open or blocked")
    search.add_argument("--parent")
    paging(search)

    get = command("get", "one task or decision in full")
    get.add_argument("id")
    get.add_argument("--body-offset", type=_integer)
    get.add_argument("--log-offset", type=_integer, help="show entries of the work log older than the N newest")
    get.add_argument("--history", action="store_true", help="add its last 3 changes")

    add = command("add", "create a task or record a decision (exit code 1: similar titles, nothing created)")
    add.add_argument("title")
    add.add_argument("--kind", help="task (default) or decision")
    add.add_argument("--description", help="markdown, for a decision: why; - reads stdin")
    add.add_argument("--id", help="omit to generate")
    task_fields(add)
    add.add_argument("--depends-on", action="append", help="id needed first; repeatable")
    checks(add, "--checks")
    add.add_argument("--replaces", action="append", help="for a decision: the one it replaces; repeatable")
    add.add_argument("--amends", action="append", help="for a decision: the one it changes in part; repeatable")

    update = command("update", "change a task; only the given keys change")
    update.add_argument("id")
    update.add_argument("--title")
    update.add_argument("--append", help="add to the description; - reads stdin")
    update.add_argument("--log", help="add a report to the work log, up to 4000 characters; - reads stdin")
    update.add_argument("--description", help="replace the description, needs --rev; - reads stdin")
    update.add_argument("--rev", help="from get; refused if stale")
    task_fields(update)
    update.add_argument("--depends-add", action="append", help="repeatable")
    update.add_argument("--depends-remove", action="append", help="repeatable")
    update.add_argument("--commit", help="hash that finished it")
    checks(update, "--add-checks")
    update.add_argument("--check", nargs=2, action=_Once, metavar=("N", "STATUS"),
                        help="set the status of check number N")
    update.add_argument("--check-place", nargs=2, action=_Once, metavar=("N", "PLACE"),
                        help="set where check number N is made")
    update.add_argument("--claim", type=_integer, help="minutes to hold; 0 frees")
    update.add_argument("--confirm", action="store_true", help="clear 'assumed'")

    overview = command("overview", "counts, in progress, open, done, deferred, rejected, decisions; --section changes: the journal")
    overview.add_argument("--section", help="waiting, open, done, deferred, rejected, decisions, failed_checks, changes or progress")
    overview.add_argument("--since", help="with changes: YYYY-MM-DD or a time from the journal")
    paging(overview)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="planmap",
                                     description="A development plan kept in files of the repository.")
    parser.add_argument("--version", action="version", version=f"planmap {__version__}")
    parser.add_argument("--root", dest="top_root", default=None, metavar="DIR",
                        help="where to look for the project, for any command (default: current directory)")
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="create .planmap/ in a project")
    init.add_argument("--root", default=None, help="project root (default: current directory)")
    init.set_defaults(run=cmd_init)

    setup = commands.add_parser("setup", help="connect a project to its clients (preview only by default)",
                                allow_abbrev=False)
    setup.add_argument("--client", nargs="+", action="extend", choices=connect.CLIENTS,
                       help="default: claude and codex if they are on PATH")
    setup.add_argument("--write", action="store_true", help="make the changes")
    setup.add_argument("--root", default=None, help="project root (default: current directory)")
    setup.set_defaults(run=cmd_setup)

    imp = commands.add_parser("import", help="import from markdown (preview only by default)")
    imp.add_argument("file", help="file in the intermediate format or with tables and lists")
    imp.add_argument("--write", action="store_true", help="write to .planmap/")
    imp.add_argument("--skip-invalid", action="store_true",
                     help="write the valid records, skipping the ones with errors")
    imp.add_argument("--status", choices=STATUSES, default="idea", help="status for records that state none")
    imp.add_argument("--source", action="append",
                     help="original plan: verifies 'source' references and is reconciled with; repeatable")
    imp.add_argument("--id-pattern", help="regular expression of ids in the sources; every match counts")
    imp.add_argument("--root", default=None, help="where to look for the project")
    imp.set_defaults(run=cmd_import)

    check = commands.add_parser("validate", help="check the files in .planmap/")
    check.add_argument("--root", default=None, help="where to look for the project")
    check.set_defaults(run=cmd_validate)

    diagnose = commands.add_parser("doctor", help="check the installation and the project's connection files (read-only)")
    diagnose.add_argument("--root", default=None, help="where to look for the project")
    diagnose.set_defaults(run=cmd_doctor)

    _add_tool_commands(commands)

    serve = commands.add_parser("mcp", help="run the MCP server (stdio)")
    serve.add_argument("--root", default=None, help="where to look for the project (default: current directory); "
                       "served only if the current directory is inside that project")
    serve.set_defaults(run=cmd_mcp)
    for each in commands.choices.values():
        each.set_defaults(command_parser=each)
    return parser


def _one_root(parser: argparse.ArgumentParser, args):
    """`planmap --root DIR next` is `planmap next --root DIR`; two different folders are an error."""
    top, own = args.top_root, getattr(args, "root", None)
    del args.top_root
    if top is not None and own is not None and Path(top).resolve() != Path(own).resolve():
        parser.error(f"--root is given twice with different folders: {top!r} before the command, {own!r} after it")
    args.root = own if own is not None else top if top is not None else "."
    return args


def _as_option(parser: argparse.ArgumentParser, word: str) -> str | None:
    """`status=done`, the form of a tool call, as this command takes it. None for other words."""
    name, equals, value = word.partition("=")
    name = name.lstrip("-").replace("-", "_")
    for action in parser._actions:
        flag = "--" + name.replace("_", "-")
        if not equals or name in ("", "help") or name not in (action.dest, *(
                option[2:].replace("-", "_") for option in action.option_strings)):
            continue
        if not action.option_strings:
            return f"{shlex.quote(value)} without '{name}='" if value else f"the {name} without '{name}='"
        if action.nargs == 0:
            return flag
        if isinstance(action.metavar, tuple):
            return " ".join([flag, *action.metavar])
        return f"{flag} {shlex.quote(value)}"
    return None


def _refuse_tool_words(args, unknown: list[str]) -> None:
    """Say how `name=value` is written here, also where it was taken for the id, the title or the query."""
    own = args.command_parser
    del args.command_parser
    taken = []
    for action in own._actions:
        word = getattr(args, action.dest, None)
        if action.dest not in ("id", "title", "query") or not isinstance(word, str) or not _as_option(own, word):
            continue
        # A title and a query are free text: refused only as one word, or if they name themselves.
        if action.dest == "id" or word.startswith(f"{action.dest}=") or len(word.split()) == 1:
            taken.append(word)
    said = [*taken, *unknown]
    if said:
        hints = [hint for hint in (_as_option(own, word) for word in said) if hint]
        meant = f"; did you mean {', '.join(hints)}?" if hints else ""
        own.error(f"unrecognized arguments: {' '.join(said)}{meant}")


def _utf8_output() -> None:
    """Task texts are in any language; the encoding of the environment must not make output fail.

    Lines end with LF everywhere, so the text is the one the MCP server sends.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")


OPERATIONS = {"init": "creating", "import": "writing", "validate": "reading", "doctor": "reading", "setup": "writing"}


def main(argv: list[str] | None = None) -> int:
    _utf8_output()
    real = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = display.Stream(real[0]), display.Stream(real[1])  # every line passes display.safe
    try:
        parser = build_parser()
        args, unknown = parser.parse_known_args(argv)
        _refuse_tool_words(args, unknown)
        args = _one_root(parser, args)
        try:
            return args.run(args)
        except PlanmapError as error:
            print(f"planmap: {error}", file=sys.stderr)
            return 2
        except OSError as error:
            where = f" {error.filename}" if error.filename else ""
            print(f"error: {OPERATIONS.get(args.command, 'accessing')}{where}: {error.strerror or error}",
                  file=sys.stderr)
            return 2
    finally:
        sys.stdout, sys.stderr = real
