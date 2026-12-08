"""`planmap doctor`: a read-only look at the installation and at the project's connection files.

It reads the project and two files in the project root, `.mcp.json` and `.codex/config.toml`.
It never runs a program named in them and never reads user-level client settings.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from . import __version__, osfiles, store, validate
from .errors import PlanmapError
from .server import TOOLS, Server

OK, WARN, FAIL = "ok", "warn", "fail"
SERVER_NAME = "planmap"
MAX_CONFIG_BYTES = 1_000_000
CLIENT_COMMANDS = ("claude mcp list", "codex mcp list")


@dataclass
class Check:
    level: str
    name: str
    message: str
    step: str = ""


def report(start: Path, quote: bool = True) -> tuple[str, bool]:
    """The text of `planmap doctor` and whether a check failed.

    With `quote` off, no command or argument found in a connection file is repeated.
    """
    checks = [Check(OK, "install", f"planmap {__version__}, Python {sys.version.split()[0]}"), _on_path()]
    root = _find_project(start, checks)
    if root is not None:
        _check_project(root, checks)
        checks.append(_config_check(".mcp.json", root, _read_mcp_json, quote))
        checks.append(_config_check(".codex/config.toml", root, _read_codex_toml, quote))
    return _render(checks, root is not None), any(check.level == FAIL for check in checks)


def _render(checks: list[Check], in_project: bool) -> str:
    lines = []
    for check in checks:
        lines.append(f"{check.level:<5} {check.name}: {check.message}")
        if check.step:
            lines.append(f"      next: {check.step}")
    counts = {level: sum(check.level == level for check in checks) for level in (OK, WARN, FAIL)}
    lines.append(f"{counts[OK]} ok, {counts[WARN]} warn, {counts[FAIL]} fail")
    if in_project:
        lines.append("User-level connections are not checked here. Run these yourself: "
                     + "; ".join(CLIENT_COMMANDS))
    return "\n".join(lines)


def _on_path() -> Check:
    found = shutil.which("planmap")  # looks for the file only; nothing is started
    if found:
        return Check(OK, "path", f"planmap is on PATH: {found}")
    return Check(WARN, "path", "planmap is not on PATH",
                 "run 'uv tool update-shell' and open a new terminal; clients that start 'planmap' need it")


def _find_project(start: Path, checks: list[Check]) -> Path | None:
    try:
        root = store.find_root(start)
    except (OSError, RuntimeError) as error:
        checks.append(Check(FAIL, "project", f"cannot look for a project: {error}",
                            "run 'planmap doctor' from the project folder"))
        return None
    if root is None:
        checks.append(Check(FAIL, "project", "no project found from the current folder up to the repository root "
                            "(a .planmap/ in the home directory or above is not accepted)",
                            "run 'planmap init' in the project root"))
        return None
    checks.append(Check(OK, "project", f"root is {root}"))
    return root


def _check_project(root: Path, checks: list[Check]) -> None:
    try:
        project = store.Project(root)
    except PlanmapError as error:
        checks.append(Check(FAIL, "format", str(error), "fix or restore .planmap/, or upgrade planmap"))
        return
    marker = os.path.lexists(project.base / store.FORMAT_NAME)
    checks.append(Check(OK, "format", f"format {store.FORMAT}" + ("" if marker else " (no marker file)")))
    checks.append(_validate(project))
    checks.append(_links(project))
    checks.append(_server(root))


def _validate(project: store.Project) -> Check:
    try:
        snapshot, errors, warnings = validate.validate(project)
    except Exception as error:  # a damaged plan must give a message, never a traceback
        return Check(FAIL, "validate", f"could not read the plan: {error}", "run 'planmap validate'")
    summary = (f"{len(snapshot.tasks)} tasks, {len(snapshot.decisions)} decisions, "
               f"{len(errors)} errors, {len(warnings)} warnings")
    if errors:
        return Check(FAIL, "validate", f"{summary}; first: {errors[0]}", "run 'planmap validate' and fix the errors")
    if warnings:
        return Check(WARN, "validate", f"{summary}; first: {warnings[0]}", "run 'planmap validate' for the list")
    return Check(OK, "validate", summary)


def _links(project: store.Project) -> Check:
    """Links and reparse points inside .planmap/ are refused; on Windows, cloud sync makes some."""
    found: list[str] = []
    pending = [project.base]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    if osfiles.is_link(path):
                        found.append(project.base.name + "/" + path.relative_to(project.base).as_posix())
                    elif entry.is_dir(follow_symlinks=False):
                        pending.append(path)
        except OSError as error:
            return Check(WARN, "links", f"could not list {project.base.name}/: {error.strerror}")
    if not found:
        return Check(OK, "links", f"no links or reparse points inside {project.base.name}/")
    shown = ", ".join(sorted(found)[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else "")
    step = "replace each link with the real file or folder"
    if osfiles.WINDOWS:
        step += ("; folders of cloud sync (OneDrive and the like) can turn files into reparse points, "
                 "so keep the project outside such a folder")
    return Check(FAIL, "links", f"{shown}: planmap does not follow them, so the plan cannot be read", step)


def _server(root: Path) -> Check:
    """Ask the server in this process, as a client would at startup."""
    try:
        server = Server(root)
        hello = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "planmap-doctor"}}})
        listed = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [tool["name"] for tool in listed["result"]["tools"]]
        hello["result"]["serverInfo"]  # raises if the answer is not a result
    except Exception as error:
        return Check(FAIL, "server", f"the server did not answer: {error!r}", "report this as a bug")
    expected = [tool["name"] for tool in TOOLS]
    if names != expected:
        return Check(FAIL, "server", f"initialize answered, but tools/list gave {len(names)} tools, "
                     f"not {len(expected)}", "check the project with 'planmap validate'")
    return Check(OK, "server", f"initialize and tools/list answered: {len(names)} tools")


# connection files


def _config_check(name: str, root: Path, read, quote: bool) -> Check:
    path = root.joinpath(*name.split("/"))
    label = name
    if path.parent != root and osfiles.is_link(path.parent):
        return Check(WARN, label, "its folder is a link, not read", "replace it with a real folder")
    if not os.path.lexists(path):
        return _absent(label)
    try:
        text = _read(path)
        entry = read(text)
    except _Unreadable as error:
        return Check(FAIL, label, f"cannot read: {error}", f"fix or remove {name}")
    if entry is None:
        return Check(OK, label, "no planmap server in it; for the CLI no connection is needed",
                     "connect only if an agent should use the MCP tools (see INSTALL.md)")
    return _judge(label, root, entry, quote)


def _absent(label: str) -> Check:
    return Check(OK, label, "not present; for the CLI no connection is needed",
                 "connect only if an agent should use the MCP tools (see INSTALL.md)")


class _Unreadable(Exception):
    pass


def _read(path: Path) -> str:
    try:
        handle = osfiles.open_read(path)
    except osfiles.IsLink:
        raise _Unreadable("the file is a link, planmap does not follow it") from None
    except OSError as error:
        raise _Unreadable(error.strerror or str(error)) from None
    with os.fdopen(handle, "rb") as stream:
        data = stream.read(MAX_CONFIG_BYTES + 1)
    if len(data) > MAX_CONFIG_BYTES:
        raise _Unreadable("the file is larger than 1 MB")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _Unreadable("not valid UTF-8") from None


def _read_mcp_json(text: str):
    """(command, args) of the planmap server, or None if the file has none."""
    try:
        data = json.loads(text)
    except ValueError as error:
        raise _Unreadable(f"invalid JSON ({error})") from None
    except RecursionError:
        raise _Unreadable("invalid JSON (nested too deeply)") from None
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict) or SERVER_NAME not in servers:
        return None
    entry = servers[SERVER_NAME]
    if not isinstance(entry, dict):
        raise _Unreadable("the planmap entry is not an object")
    command, args = entry.get("command"), entry.get("args", [])
    if not isinstance(command, str) or not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise _Unreadable("the planmap entry needs a string 'command' and a list of strings 'args'")
    return command, args


def _table_name(line: str) -> str | None:
    """The name in a table header line, '' for an array of tables, None for any other line."""
    line = line.strip(" \t")
    if not line.startswith("["):
        return None
    if line.startswith("[["):
        return ""
    close = line.find("]")
    name = line[1:close] if close > 0 else ""
    rest = line[close + 1:].strip(" \t") if close > 0 else "x"
    if "[" in name or (rest and not rest.startswith("#")):
        return ""
    return re.sub(r"[\s\"']", "", name)


def _string_at(text: str, start: int):
    """(the quoted text, where it ends) of the string starting at `start`, or None. One pass."""
    quote, index, size = text[start], start + 1, len(text)
    while index < size:
        char = text[index]
        if char == "\n":
            return None
        if char == quote:
            return text[start:index + 1], index + 1
        index += 2 if char == "\\" and quote == '"' else 1
    return None


def _strings(text: str) -> list[str]:
    found, index = [], 0
    while True:
        index = min((i for i in (text.find('"', index), text.find("'", index)) if i >= 0), default=-1)
        if index < 0:
            return found
        scanned = _string_at(text, index)
        if scanned is None:
            return found
        found.append(scanned[0])
        index = scanned[1]


def _value_after(line: str, key: str) -> str | None:
    """What follows `key =` in a line that starts with it (blanks and tabs aside), else None."""
    line = line.lstrip(" \t")
    if not line.startswith(key):
        return None
    rest = line[len(key):].lstrip(" \t")
    return rest[1:].lstrip(" \t") if rest.startswith("=") else None


def _read_codex_toml(text: str):
    """(command, args) of [mcp_servers.planmap], found by line; this is not a TOML parser. Linear in the text."""
    found, inside, body = False, False, []
    for line in text.splitlines():
        name = _table_name(line)
        if name is not None:
            inside = name == f"mcp_servers.{SERVER_NAME}"
            found = found or inside
        elif inside:
            body.append(line)
    if not found:
        return None
    command, args, collecting = None, None, None
    for line in body:
        if collecting is not None:
            collecting.append(line)
            if "]" in line:
                break
            continue
        value = _value_after(line, "command")
        if value and command is None and value[0] in "\"'":
            scanned = _string_at(value, 0)
            command = scanned[0] if scanned else None
        value = _value_after(line, "args")
        if value is not None and args is None and value.startswith("["):
            args = collecting = [value[1:]]
            if "]" in value:
                break
    if command is None:
        raise _Unreadable("the [mcp_servers.planmap] section has no string 'command'")
    joined = "\n".join(args or [])
    items = _strings(joined[:joined.find("]")]) if "]" in joined else []  # an array never closed counts as none
    return _unquote(command), [_unquote(item) for item in items]


def _unquote(text: str) -> str:
    if text.startswith('"'):
        try:
            return json.loads(text)
        except ValueError:
            pass
    return text[1:-1]


def _judge(label: str, root: Path, entry, quote: bool) -> Check:
    command, args = entry
    shown = " ".join([command, *args])
    if len(shown) > 80:
        shown = shown[:77] + "..."
    if not quote and (command, args) != (SERVER_NAME, ["mcp"]):
        shown = "a command of its own"
    elsewhere = _other_root(root, args)
    if elsewhere:
        return Check(FAIL, label, f"the planmap server is started {elsewhere}",
                     "remove --root or point it at this project, then restart the client")
    name = re.split(r"[\\/]", command)[-1].lower()
    if name.endswith(".exe"):
        name = name[:-4]
    if name != SERVER_NAME:
        return Check(WARN, label, f"the planmap server starts '{shown}', not 'planmap'; doctor does not run it",
                     "use command 'planmap' with args ['mcp'] unless you chose this on purpose")
    if args[:1] != ["mcp"]:
        return Check(WARN, label, f"the planmap server starts '{shown}', without the 'mcp' argument",
                     "use args ['mcp']")
    return Check(OK, label, f"planmap is connected ('{shown}'); a client may still ask you to approve it",
                 "restart the client if it was open before 'planmap init'")


def _other_root(root: Path, args: list[str]) -> str:
    """Why a --root among the arguments leads away from this project, or ''. Compared as text only."""
    value = None
    for index, arg in enumerate(args):
        if arg == "--root":
            value = args[index + 1] if index + 1 < len(args) else ""
        elif arg.startswith("--root="):
            value = arg[len("--root="):]
    if value is None:
        return ""
    target = os.path.normcase(os.path.normpath(os.path.join(root, value)))
    base = os.path.normcase(os.path.normpath(root))
    try:
        inside = os.path.commonpath([target, base]) == base
    except ValueError:  # another drive
        inside = False
    return "" if inside else "with a --root outside this project, so it would work with another plan"
