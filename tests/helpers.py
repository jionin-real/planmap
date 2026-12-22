"""Shared test fixtures. All task data here is invented."""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from planmap import store  # noqa: E402
from planmap.model import Task  # noqa: E402

WINDOWS = sys.platform == "win32"
ROOT_USER = getattr(os, "geteuid", lambda: None)() == 0


MODERN = "2026-07-28"


def modern(client="tester", version=MODERN, **params):
    """Request parameters as revision 2026-07-28 shapes them; client=None leaves the name out."""
    meta = {"io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientCapabilities": {}}
    if client is not None:
        meta["io.modelcontextprotocol/clientInfo"] = {"name": client, "version": "1"}
    return {"_meta": meta, **params}


def home_environment(path):
    """The variables that name the home directory: HOME, and USERPROFILE on Windows."""
    return {"HOME": str(path), "USERPROFILE": str(path)}


def symlink(case, link, target):
    """A symbolic link; Windows lets only some accounts create one."""
    try:
        Path(link).symlink_to(target, target_is_directory=Path(target).is_dir())
    except OSError as error:
        if not WINDOWS:
            raise
        case.skipTest(f"this account cannot create symbolic links: {error.strerror}")


def junction(link, target):
    import _winapi  # Windows only; creating a junction needs no privilege

    _winapi.CreateJunction(str(target), str(link))


def directory_link(case, link, target):
    """The kind of directory link anyone can make here: a junction on Windows."""
    if WINDOWS:
        junction(link, target)
    else:
        symlink(case, link, target)


def directory_link_kinds():
    """(name, maker) of every kind of directory link of this system."""
    kinds = [("symbolic link", symlink)]
    if WINDOWS:
        kinds.append(("junction", lambda case, link, target: junction(link, target)))
    return kinds


def ignores_case(directory):
    probe = Path(directory) / "case-probe"
    probe.mkdir()
    try:
        return (Path(directory) / "CASE-PROBE").exists()
    finally:
        probe.rmdir()


class ProjectCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        store.init(self.root)
        self.project = store.Project(self.root)

    def put(self, task_id, **fields):
        """Write a task file directly, bypassing the checks done by operations."""
        fields.setdefault("title", f"Задача {task_id}")
        fields.setdefault("created", "2026-01-01")
        task = Task(id=task_id, **fields)
        self.project.save(task)
        return task


class BothWays(ProjectCase):
    """The same project through the command line and through the MCP server."""

    def cli(self, *arguments, actor=None, stdin=None):
        """(exit code, stdout, stderr) of one command."""
        from planmap.cli import main

        out, err = io.StringIO(), io.StringIO()
        environment = {k: v for k, v in os.environ.items() if k != "PLANMAP_ACTOR"}
        if actor:
            environment["PLANMAP_ACTOR"] = actor
        piped = mock.patch("sys.stdin", io.TextIOWrapper(io.BytesIO((stdin or "").encode()), encoding="utf-8"))
        with mock.patch.dict(os.environ, environment, clear=True), piped, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(["--root", str(self.root), *arguments])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def ok(self, *arguments, actor=None, stdin=None):
        code, out, err = self.cli(*arguments, actor=actor, stdin=stdin)
        self.assertEqual((code, err), (0, ""), out)
        return out

    def refused(self, *arguments, actor=None, stdin=None):
        code, out, err = self.cli(*arguments, actor=actor, stdin=stdin)
        self.assertEqual((code, out), (2, ""), err)
        return err

    def mcp(self, name, actor="agent-a", failed=False, **arguments):
        """The text of one tool call."""
        from planmap import server

        with mock.patch.dict(os.environ, {"PLANMAP_ACTOR": actor}):
            reply = server.Server(self.root).handle(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": modern(name=name, arguments=arguments)})
        text = reply["result"]["content"][0]["text"]
        self.assertEqual(reply["result"]["isError"], failed, text)
        return text

    def path(self, record_id, folder="tasks"):
        return self.root / ".planmap" / folder / f"{record_id}.md"

    def text(self, record_id, folder="tasks"):
        return self.path(record_id, folder).read_bytes().decode()

    def task(self, task_id):
        return self.project.load().task(task_id)

    def add_lines(self, record_id, lines, folder="tasks"):
        """Write lines by hand at the end of the frontmatter."""
        path = self.path(record_id, folder)
        head, fence, body = path.read_bytes().decode().partition("\n---\n")
        path.write_bytes((head + "\n" + lines.rstrip("\n") + fence + body).encode())


def git(cwd, *args, check=True):
    command = ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
               "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args]
    return subprocess.run(command, cwd=cwd, check=check, capture_output=True, text=True, encoding="utf-8")
