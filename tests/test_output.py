"""What reaches the terminal, slow input, OS errors, the home directory. All data here is invented."""

import contextlib
import errno
import io
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import SRC, WINDOWS, ProjectCase
from tests.test_isolation import Isolated

from planmap import display, doctor, importer, store
from planmap.cli import main

ESC = "\x1b"
EVIL_BODY = f"Сделать {ESC}[2J{ESC}]0;owned\x07 дело\n"
EVIL_TASK = f"---\nid: A\ntitle: Задача\nstatus: approved\n---\n{EVIL_BODY}"
EVIL_FRONT = f"---\nid: B\ntitle: Другая\nstatus: approved\nkey{ESC}[31m: x{ESC}[0m\n---\n"
EVIL_IMPORT = f"- [ ] Новая\nстрока {ESC}[31m красная\x07 и \x9b\n"
FORBIDDEN = (b"\x1b", b"\x9b", b"\x07")


def run_main(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(arguments))
    return code, out.getvalue(), err.getvalue()


class SafeTest(unittest.TestCase):
    def test_replaced(self):
        self.assertEqual(display.safe("a\x1b[2Jb\x07\x7f\x9b\u202e\u2069"), "a\\x1b[2Jb\\x07\\x7f\\x9b\\u202e\\u2069")

    def test_kept(self):
        text = "Задача\n\tсо \\ слэшем и ёлкой \U0001f384 \u202f\u2065"
        self.assertEqual(display.safe(text), text)


class Terminal(Isolated):
    """Nothing in the files of a project makes the terminal obey it."""

    def setUp(self):
        super().setUp()
        self.project = self.folder("work/alpha")
        (self.project / ".git").mkdir()
        self.assertEqual(self.cli(self.project, "init").returncode, 0)
        (self.project / ".planmap/tasks/A.md").write_text(EVIL_TASK, encoding="utf-8")
        (self.project / ".planmap/tasks/B.md").write_text(EVIL_FRONT, encoding="utf-8")
        try:
            (self.project / f".planmap/tasks/b{ESC}[2J.md").write_text("x", encoding="utf-8")
        except OSError:
            pass  # a file system that refuses such names
        (self.project / ".mcp.json").write_text(
            '{"mcpServers": {"planmap": {"command": "pl\\u001b[2Jan\\u0007map", "args": ["mcp"]}}}', encoding="utf-8")
        (self.project / "plan.md").write_text(EVIL_IMPORT, encoding="utf-8")

    def raw(self, *arguments):
        return subprocess.run([sys.executable, "-m", "planmap", *arguments], cwd=self.project, env=self.environment(),
                              capture_output=True, timeout=30)

    def test_no_control_bytes(self):
        calls = [("next",), ("search",), ("search", "Задача"), ("get", "A"), ("overview",), ("validate",),
                 ("doctor",), ("import", "plan.md"), ("import", "plan.md", "--write"), ("get", f"A{ESC}[2J"),
                 ("get", "A", "--bogus" + ESC)]
        seen = ""
        for call in calls:
            run = self.raw(*call)
            for stream in (run.stdout, run.stderr):
                for byte in FORBIDDEN:
                    self.assertNotIn(byte, stream, f"{call}: {stream!r}")
            seen += run.stdout.decode("utf-8") + run.stderr.decode("utf-8")
        self.assertIn("\\x1b[2J", seen)
        self.assertIn("красная", seen)
        self.assertIn("Сделать", seen)


class Slow(Isolated):
    def setUp(self):
        super().setUp()
        self.project = self.folder("work/alpha")
        (self.project / ".git").mkdir()
        self.assertEqual(self.cli(self.project, "init").returncode, 0)

    def timed(self, text):
        (self.project / ".codex").mkdir(exist_ok=True)
        (self.project / ".codex/config.toml").write_text(text, encoding="utf-8")
        start = time.monotonic()
        run = self.cli(self.project, "doctor")
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertNotIn("Traceback", run.stderr)

    def test_codex_many_spaces(self):
        self.timed("[" + " " * 999_000)

    def test_codex_many_brackets(self):
        self.timed("[" * 999_000)

    def test_codex_blank_lines(self):
        self.timed("\n" * 40_000)

    def test_codex_long_lines(self):
        self.timed("[mcp_servers.planmap]\ncommand = " + '"' + "a" * 500_000 + "\nargs = [" + ' "x"' * 100_000 + "\n")

    def test_codex_blank_inside_section(self):
        self.timed("[mcp_servers.planmap]\n" + " \n" * 40_000 + "command = 'planmap'\nargs = [ " + " " * 400_000)

    def test_mcp_json_deep(self):
        (self.project / ".mcp.json").write_text("[" * 100_000, encoding="utf-8")
        run = self.cli(self.project, "doctor")
        self.assertNotIn("Traceback", run.stderr)
        self.assertIn(".mcp.json", run.stdout)


class WriteFailure(ProjectCase):
    TEXT = "- [ ] Первая\n- [ ] Вторая\n- [ ] Третья\n- [ ] Четвёртая\n- [ ] Пятая\n"

    def failing(self, nth):
        real = store.Project.create_file
        calls = []

        def create(project, path, text):
            calls.append(path)
            if len(calls) == nth:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path))
            return real(project, path, text)

        return mock.patch.object(store.Project, "create_file", create)

    def test_third_write_fails(self):
        (self.root / "plan.md").write_text(self.TEXT, encoding="utf-8")
        with self.failing(3):
            code, out, err = run_main("import", str(self.root / "plan.md"), "--write", "--root", str(self.root))
        self.assertEqual(code, 1, err)
        self.assertNotIn("Traceback", err)
        self.assertIn(os.strerror(errno.ENOSPC), out + err)
        written = sorted(p.stem for p in (self.root / ".planmap/tasks").glob("*.md"))
        self.assertEqual(len(written), 2)
        self.assertIn("Not written (3)", out)
        self.assertIn("Written (2)", out)
        for task_id in written:
            self.assertIn(task_id, out)
        code, out, err = run_main("import", str(self.root / "plan.md"), "--write", "--root", str(self.root))
        self.assertEqual(code, 0, out + err)
        # a second run adds what was not written; the first two are new files too, since their ids were random
        self.assertGreaterEqual(len(list((self.root / ".planmap/tasks").glob("*.md"))), 5)


class OsErrors(ProjectCase):
    def test_init_validate_import(self):
        error = PermissionError(errno.EACCES, "Permission denied", "/some/where")
        for argv, patched in (
            (["init", "--root", str(self.root)], "planmap.store.init_project"),
            (["validate", "--root", str(self.root)], "planmap.validate.report"),
        ):
            with mock.patch(patched, side_effect=error):
                code, out, err = run_main(*argv)
            self.assertEqual(code, 2)
            self.assertIn("Permission denied", err)
            self.assertIn("/some/where", err)
            self.assertNotIn("Traceback", err)
        (self.root / "plan.md").write_text("- [ ] Первая\n", encoding="utf-8")
        with mock.patch("planmap.importer.run", side_effect=error):
            code, out, err = run_main("import", str(self.root / "plan.md"), "--root", str(self.root))
        self.assertEqual((code, err.startswith("error: ")), (2, True))


@unittest.skipIf(WINDOWS, "the account database is POSIX")
class Home(Isolated):
    def setUp(self):
        super().setUp()
        import pwd

        self.real_home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()

    def test_empty_or_foreign_home(self):
        for value in ("", str(self.folder("elsewhere"))):
            with mock.patch.dict(os.environ, {"HOME": value}):
                self.assertTrue(store._cannot_be_project(self.real_home))
                self.assertTrue(store._cannot_be_project(self.real_home.parent))

    def test_no_account_record(self):
        with mock.patch("pwd.getpwuid", side_effect=KeyError("no such user")):
            self.assertFalse(store._cannot_be_project(self.folder("work/alpha").resolve()))
            self.assertTrue(store._cannot_be_project(self.home.resolve()))
