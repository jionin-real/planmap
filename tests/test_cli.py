"""The command line does what the six tools do. All task data here is invented."""

import argparse
import datetime as dt
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import ROOT_USER, SRC, WINDOWS, ProjectCase, home_environment, symlink

from planmap import cli, ops, server
from planmap.errors import PlanmapError
from planmap.model import Check, Claim, Decision

ACTOR = "tester#1"
CLAIM_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
JOURNAL_TIME = re.compile(r'"t":"[^"]*"')
POSITIONAL = {("search", "query"), ("get", "id"), ("update", "id"), ("add", "title")}


def tree(base: Path) -> dict:
    return {
        path.relative_to(base).as_posix(): path.read_bytes() if path.is_file() else None
        for path in base.rglob("*")
    }


def subcommands() -> dict:
    parser = cli.build_parser()
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return action.choices


# The place of a check has keys of its own, so that the older ones keep their number of values.
PLACE_KEYS = {"checks": "--checks-at", "add_checks": "--add-checks-at", "check": "--check-place"}


def missing_keys(tools) -> list[str]:
    """Tool parameters that have no key of the expected form in their command."""
    commands, missing = subcommands(), []
    for tool in tools:
        name = tool["name"]
        options = commands[name]._option_string_actions if name in commands else {}
        actions = {a.dest: a for a in commands[name]._actions
                   if not set(a.option_strings) & set(PLACE_KEYS.values())} if name in commands else {}
        for parameter, schema in tool["inputSchema"]["properties"].items():
            action = actions.get(parameter)
            if action is None:
                missing.append(f"{name}.{parameter}")
                continue
            if (name, parameter) in POSITIONAL:
                ok = not action.option_strings
            else:
                ok = action.option_strings == ["--" + parameter.replace("_", "-")]
            kind = schema["type"]
            if kind == "boolean":
                ok = ok and action.nargs == 0
            elif kind == "array":
                ok = ok and isinstance(action, argparse._AppendAction)
                ok = ok and action.nargs == (len(schema["items"]["properties"]) - 1
                                             if schema["items"]["type"] == "object" else None)
            elif kind == "object":
                ok = ok and action.nargs == len(schema["properties"]) - 1
            if parameter in PLACE_KEYS:
                at = options.get(PLACE_KEYS[parameter])
                ok = ok and at is not None and at.nargs == (4 if kind == "array" else 2)
            if not ok:
                missing.append(f"{name}.{parameter}")
    return missing


class CliCase(ProjectCase):
    def run_cli(self, *arguments, root=None, actor=ACTOR, stdin=b"", encoding=None, cwd=None, home=None):
        environment = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"}
        environment.pop("PLANMAP_ACTOR", None)
        environment.pop("PYTHONIOENCODING", None)
        for key, value in (("PLANMAP_ACTOR", actor), ("PYTHONIOENCODING", encoding)):
            if value is not None:
                environment[key] = str(value)
        if home is not None:
            environment.update(home_environment(home))
        done = subprocess.run(
            [sys.executable, "-m", "planmap", *arguments], input=stdin, capture_output=True,
            cwd=cwd or root or self.root, env=environment, timeout=60,
        )
        out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
        self.assertNotIn("Traceback", err)
        return done.returncode, out, err

    def ok(self, *arguments, **options) -> str:
        code, out, err = self.run_cli(*arguments, **options)
        self.assertEqual((code, err), (0, ""), out)
        return out

    def tool(self, root, name, **arguments) -> str:
        with mock.patch.dict(os.environ, {"PLANMAP_ACTOR": ACTOR}):
            reply = server.Server(root).handle(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": name, "arguments": arguments}})
        return reply["result"]["content"][0]["text"]

    def refused(self, *arguments, message="", **options):
        before = tree(self.root)
        code, out, err = self.run_cli(*arguments, **options)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn(message, err)
        after = tree(self.root)
        after.pop(".planmap/.lock", None)
        before.pop(".planmap/.lock", None)
        self.assertEqual(after, before, arguments)
        return err

    def sample(self):
        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        self.put("EPIC", title="Выдуманный раздел")
        self.put("A", title="Экспорт отчётов", status="approved", value=4, effort="S", parent="EPIC",
                 body="Выдуманное описание. " * 600, roi_reason="Быстрее")
        self.put("B", title="Кэш картинок", status="in_progress", depends_on=["A"])
        self.put("C", title="Тёмная тема", status="done", closed="2026-02-01",
                 checks=[Check(due=yesterday, do="Открыть главную", expect="Тема тёмная"),
                         Check(due=yesterday, do="Журнал", status="failed")])
        for n in range(12):
            self.put(f"R{n:02d}", title=f"Готовая задача {n}", status="approved", value=2, effort="M")
        self.put("OLD", title="Отложенное", status="deferred")
        self.put("NO", title="Ненужное", status="rejected")
        self.project.save(Decision(id="D-1A", title="Без внешних сервисов", date="2026-01-05", body="Потому."))
        self.project.save_claim("B", Claim(ACTOR, dt.datetime(2999, 1, 1, tzinfo=dt.timezone.utc)))


class KeysTest(unittest.TestCase):
    def test_every_tool_parameter_has_a_key(self):
        self.assertEqual(missing_keys(server.TOOLS), [])

    def test_a_new_parameter_without_a_key_is_noticed(self):
        tool = {"name": "get", "inputSchema": {"properties": {"brand_new": {"type": "string"}}}}
        self.assertEqual(missing_keys([tool]), ["get.brand_new"])
        self.assertEqual(missing_keys([{"name": "drop", "inputSchema": tool["inputSchema"]}]),
                         ["drop.brand_new"])

    def test_no_keys_beyond_the_parameters(self):
        commands = subcommands()
        for tool in server.TOOLS:
            keys = {a.dest for a in commands[tool["name"]]._actions} - {"help", "root", "check_place"}
            self.assertEqual(keys, set(tool["inputSchema"]["properties"]), tool["name"])


class SameAnswersTest(CliCase):
    def test_reads_print_the_text_of_the_tool(self):
        self.sample()
        cases = [
            (["next"], "next", {}),
            (["next", "--section", "ready", "--limit", "5", "--offset", "5"], "next",
             {"section": "ready", "limit": 5, "offset": 5}),
            (["search"], "search", {}),
            (["search", "готовая задача", "--limit", "3"], "search", {"query": "готовая задача", "limit": 3}),
            (["search", "--status", "blocked"], "search", {"status": "blocked"}),
            (["search", "--parent", "EPIC", "экспорт"], "search", {"parent": "EPIC", "query": "экспорт"}),
            (["get", "A"], "get", {"id": "A"}),
            (["get", "A", "--body-offset", "8000"], "get", {"id": "A", "body_offset": 8000}),
            (["get", "B"], "get", {"id": "B"}),
            (["get", "C"], "get", {"id": "C"}),
            (["get", "D-1A"], "get", {"id": "D-1A"}),
            (["overview"], "overview", {}),
            (["overview", "--section", "failed_checks"], "overview", {"section": "failed_checks"}),
            (["overview", "--limit", "2"], "overview", {"limit": 2}),
        ]
        for arguments, name, values in cases:
            with self.subTest(arguments=arguments):
                expected = self.tool(self.root, name, **values)
                self.assertFalse(expected.startswith("error"), expected)
                self.assertSameButHints(self.ok(*arguments), expected + "\n")

    def assertSameButHints(self, cli, mcp):
        """The two texts are the same, except that a hint is a command in the CLI's words."""
        cli_lines, mcp_lines = cli.split("\n"), mcp.split("\n")
        self.assertEqual(len(cli_lines), len(mcp_lines), (cli, mcp))
        for mine, theirs in zip(cli_lines, mcp_lines):
            if mine != theirs:
                self.assertTrue("planmap " in mine or "--force" in mine, mine)
                self.assertTrue("=" in theirs or "force" in theirs, (mine, theirs))

    def test_changes_give_the_same_reply_and_files(self):
        self.sample()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        other = Path(temp.name).resolve() / "copy"
        shutil.copytree(self.root, other)
        rev = self.project.load().task("A").rev
        checks = [{"due": "2030-01-02", "do": "Проверить выгрузку", "expect": "Файл скачан"},
                  {"due": "2030-02-03", "do": "Журнал", "expect": ""}]
        steps = [
            (["add", "Импорт контактов", "--id", "N1", "--description", "- первый пункт", "--status",
              "approved", "--parent", "EPIC", "--value", "3", "--effort", "M", "--roi-reason", "Нужно",
              "--depends-on", "A", "--depends-on", "C", "--checks", "2030-01-02", "Проверить выгрузку",
              "Файл скачан", "--checks", "2030-02-03", "Журнал", ""],
             "add", {"title": "Импорт контактов", "id": "N1", "description": "- первый пункт",
                     "status": "approved", "parent": "EPIC", "value": 3, "effort": "M",
                     "roi_reason": "Нужно", "depends_on": ["A", "C"], "checks": checks}),
            (["add", "Берём сразу", "--id", "N2", "--status", "in_progress"],
             "add", {"title": "Берём сразу", "id": "N2", "status": "in_progress"}),
            (["add", "Храним в файлах", "--kind", "decision", "--id", "D-2B", "--description", "Так проще"],
             "add", {"title": "Храним в файлах", "kind": "decision", "id": "D-2B",
                     "description": "Так проще"}),
            (["add", "Экспорт отчётов", "--id", "N3"], "add", {"title": "Экспорт отчётов", "id": "N3"}),
            (["add", "Экспорт отчётов", "--id", "N3", "--force"],
             "add", {"title": "Экспорт отчётов", "id": "N3", "force": True}),
            (["update", "A", "--description", "Новое", "--rev", rev, "--title", "Экспорт в CSV"],
             "update", {"id": "A", "description": "Новое", "rev": rev, "title": "Экспорт в CSV"}),
            (["update", "A", "--append", "Ещё", "--parent", "", "--value", "0", "--effort", "",
              "--roi-reason", "", "--commit", ""],
             "update", {"id": "A", "append": "Ещё", "parent": "", "value": 0, "effort": "",
                        "roi_reason": "", "commit": ""}),
            (["update", "N1", "--depends-remove", "A", "--depends-remove", "C", "--depends-add", "B",
              "--add-checks", "2030-03-04", "Ещё раз", "", "--check", "2", "failed"],
             "update", {"id": "N1", "depends_remove": ["A", "C"], "depends_add": ["B"],
                        "add_checks": [{"due": "2030-03-04", "do": "Ещё раз", "expect": ""}],
                        "check": {"n": 2, "status": "failed"}}),
            (["update", "A", "--status", "in_progress", "--claim", "30"],
             "update", {"id": "A", "status": "in_progress", "claim": 30}),
            (["update", "A", "--claim", "0"], "update", {"id": "A", "claim": 0}),
            (["update", "B", "--status", "done", "--commit", "abc1234"],
             "update", {"id": "B", "status": "done", "commit": "abc1234"}),
        ]
        for arguments, name, values in steps:
            with self.subTest(arguments=arguments):
                expected = self.tool(self.root, name, **values)
                self.assertFalse(expected.startswith("error"), expected)
                code, out, err = self.run_cli(*arguments, root=other)
                self.assertEqual(err, "")
                self.assertEqual(code, 1 if expected.startswith("NOT created") else 0)
                self.assertSameButHints(CLAIM_TIME.sub("T", out), CLAIM_TIME.sub("T", expected) + "\n")
                self.assertEqual(self.files(other), self.files(self.root))

    @staticmethod
    def files(root):
        return {name: JOURNAL_TIME.sub('"t":"T"', CLAIM_TIME.sub("T", data.decode("utf-8"))) if data is not None else None
                for name, data in tree(root).items()}

    def test_confirm(self):
        self.put("A", basis="assumed")
        self.assertIn("updated A", self.ok("update", "A", "--confirm"))
        self.assertIsNone(self.project.load().task("A").basis)


class ExitCodesTest(CliCase):
    def test_similar_title_creates_nothing(self):
        self.put("A", title="Экспорт отчётов")
        before = tree(self.root)
        code, out, err = self.run_cli("add", "Экспорт отчётов")
        self.assertEqual((code, err), (1, ""))
        self.assertTrue(out.startswith("NOT created, similar titles exist:\nA "), out)
        before[".planmap/.lock"] = b""
        self.assertEqual(tree(self.root), before)

    def test_bad_values_are_refused(self):
        self.put("A", status="in_progress", body="Старое")
        rev = self.project.load().task("A").rev
        self.ok("update", "A", "--append", "Новое")
        cases = [
            (["add", "Новая", "--status", "later"], "status must be one of"),
            (["update", "A", "--status", ""], "status must be one of"),
            (["add", "Новая", "--value", "6"], "value must be an integer"),
            (["add", "Новая", "--value", "0"], "value must be an integer"),
            (["add", "Новая", "--value", ""], "value must be integer"),
            (["update", "A", "--value", "много"], "value must be integer"),
            (["add", "Новая", "--effort", ""], "effort must be one of"),
            (["add", "Новая", "--effort", "s"], "effort must be one of"),
            (["update", "A", "--effort", "XL"], "effort must be one of"),
            (["update", "A", "--claim", "-1"], "claim must be 0"),
            (["update", "A", "--claim", "10081"], "claim must be 0"),
            (["update", "A", "--claim", "час"], "claim must be integer"),
            (["next", "--limit", "0"], "limit must be >= 1"),
            (["search", "--limit", "x"], "limit must be integer"),
            (["overview", "--offset", "-1"], "offset >= 0"),
            (["next", "--section", ""], "section must be one of"),
            (["overview", "--section", "все"], "section must be one of"),
            (["search", "--status", "x"], "status must be one of"),
            (["get", "A", "--body-offset", "-1"], "body_offset must be >= 0"),
            (["get", "NOPE"], "NOPE not found"),
            (["add", "Новая", "--kind", "note"], "kind must be one of"),
            (["add", "Новая", "--checks", "завтра", "Посмотреть", ""], "check due must be a date"),
            (["update", "A", "--check", "один", "passed"], "n must be integer"),
            (["update", "A", "--check", "1", "ok"], "status must be one of"),
            (["update", "A", "--check", "1", "passed"], "there is no #1"),
            (["update", "A", "--check", "1", "passed", "--check", "2", "passed"], "only once"),
            (["update", "A", "--title", "Другое", "--rev", rev], "stale rev"),
            (["update", "A", "--description", "Другое", "--rev", rev], "needs the current rev"),
            (["update", "A", "--description", "-", "--append", "-"], "only one of"),
            (["update", "A"], "nothing to change"),
            (["update", "A", "--stat", "done"], "unrecognized arguments"),
            (["add", "Новая", "--check", "2030-01-01", "x", "y"], "unrecognized arguments"),
        ]
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                self.refused(*arguments, message=message)

    def test_empty_effort_is_refused_outside_mcp(self):
        with self.assertRaisesRegex(PlanmapError, "effort must be one of"):
            ops.add_task(self.project, "Новая", effort="")
        self.assertEqual(self.project.load().tasks, {})

    def test_input_that_is_not_utf8(self):
        self.refused("add", "Новая", "--description", "-", stdin=b"\xff\xfe", message="not valid UTF-8")

    @unittest.skipUnless(WINDOWS, "elsewhere a read-only file can be replaced; see the test of permissions")
    def test_a_read_only_task_file_is_not_replaced(self):
        self.put("A", status="approved")
        path = self.root / ".planmap/tasks/A.md"
        path.chmod(0o444)
        self.addCleanup(path.chmod, 0o666)
        (self.root / ".planmap" / "claims").mkdir()
        for arguments in (["update", "A", "--title", "Другое"], ["update", "A", "--status", "in_progress"]):
            with self.subTest(arguments=arguments):
                self.assertTrue(self.refused(*arguments).startswith("error: "))
        self.assertEqual(list((self.root / ".planmap" / "claims").glob("*")), [])

    @unittest.skipIf(WINDOWS, "Windows folders ignore permission bits; see the test of a read-only task file")
    @unittest.skipIf(ROOT_USER, "root writes regardless of permissions")
    def test_no_permission_to_write(self):
        self.put("A")
        (self.root / ".planmap" / "claims").mkdir()  # an empty folder may be left by a refused claim
        tasks = self.root / ".planmap" / "tasks"
        tasks.chmod(0o555)
        self.addCleanup(tasks.chmod, 0o755)
        for arguments in (["add", "Новая", "--id", "N"], ["update", "A", "--title", "Другое"],
                          ["add", "Новая", "--id", "N", "--status", "in_progress"]):
            with self.subTest(arguments=arguments):
                err = self.refused(*arguments, message="Permission denied")
                self.assertTrue(err.startswith("error: "), err)
        self.assertEqual(list((self.root / ".planmap" / "claims").glob("*")), [])


class ClaimsTest(CliCase):
    def test_another_holder(self):
        self.put("A", status="in_progress")
        self.ok("update", "A", "--claim", "60", actor="other#2")
        for arguments in (["update", "A", "--status", "approved"], ["update", "A", "--claim", "5"],
                          ["update", "A", "--status", "in_progress"]):
            self.refused(*arguments, message="claimed by other#2")
        out = self.ok("update", "A", "--status", "done", "--force")
        self.assertIn("warning: claim taken from other#2", out)

    def test_without_an_actor_nothing_is_claimed(self):
        self.put("A", status="approved")
        for actor in (None, "!!!"):
            out = self.ok("update", "A", "--status", "in_progress", actor=actor)
            self.assertIn(f"warning: {ops.NO_CLAIM}", out)
        out = self.ok("add", "Новая", "--id", "N", "--status", "in_progress", actor=None)
        self.assertEqual(out, f"created N\nwarning: {ops.NO_CLAIM}\n")
        self.assertIn("PLANMAP_ACTOR", out)
        self.assertEqual(list((self.root / ".planmap").glob("claims/*")), [])
        self.assertEqual(self.ok("add", "Просто идея", "--id", "I", actor=None), "created I\n")
        warnings = [line for line in self.ok("update", "I", "--title", "Идея", actor=None).splitlines()
                    if line.startswith("warning")]
        self.assertEqual(warnings, ['warning: no rev given, replaced title "Просто идея"'])  # and none of a claim
        self.refused("update", "A", "--claim", "5", actor=None, message="set PLANMAP_ACTOR")

    def test_mcp_always_has_a_name(self):
        self.put("A", status="approved")
        with mock.patch.dict(os.environ):
            os.environ.pop("PLANMAP_ACTOR", None)
            reply = server.Server(self.root).handle(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "update", "arguments": {"id": "A", "status": "in_progress"}}})
        self.assertNotIn("warning", reply["result"]["content"][0]["text"])


class TextTest(CliCase):
    def test_cyrillic_with_a_narrow_encoding_and_stdin(self):
        text = "Первая строка — «кавычки» ёЁ 漢字\n\n\tотступ и 🚀"
        for encoding in ("cp1252", "ascii"):
            with self.subTest(encoding=encoding):
                name = f"N-{encoding}"
                self.ok("add", f"Задача {encoding}", "--id", name, "--description", "-", "--force",
                        stdin=text.replace("\n", "\r\n").encode("utf-8"), encoding=encoding)
                self.assertEqual(self.project.load().task(name).body, text)
                self.ok("update", name, "--append", "-", stdin="Дополнение\n".encode("utf-8"),
                        encoding=encoding)
                self.assertEqual(self.project.load().task(name).body, f"{text}\n\nДополнение")
                rev = self.project.load().task(name).rev
                self.ok("update", name, "--description", "-", "--rev", rev, stdin=text.encode("utf-8"),
                        encoding=encoding)
                self.assertEqual(self.project.load().task(name).body, text)
                self.assertIn(text, self.ok("get", name, encoding=encoding))
                self.assertIn(f"Задача {encoding}", self.ok("search", encoding=encoding))
                code, _, err = self.run_cli("get", "нет", encoding=encoding)
                self.assertEqual(code, 2)
                self.assertIn("нет", err)
        plan = self.root.parent / f"{self.root.name}-plan.md"
        plan.write_text("- Выдуманный пункт\n", encoding="utf-8")
        self.addCleanup(plan.unlink)
        self.assertIn("Выдуманный пункт", self.ok("import", str(plan), encoding="cp1252"))

    def test_a_dash_elsewhere_is_just_text(self):
        self.ok("add", "-", "--id", "N", "--roi-reason", "-")
        self.assertEqual(self.project.load().task("N").roi_reason, "-")


class IsolationTest(CliCase):
    COMMANDS = (["next"], ["search"], ["get", "A"], ["overview"], ["add", "Новая"],
                ["update", "A", "--status", "done"])

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        (self.home / "work").mkdir(parents=True)
        (self.base / "outside").mkdir()

    def assert_nothing(self, **options):
        before = tree(self.base)
        for arguments in self.COMMANDS:
            with self.subTest(arguments=arguments, **{k: str(v) for k, v in options.items()}):
                code, out, err = self.run_cli(*arguments, home=self.home, **options)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.startswith("error: "), err)
        self.assertEqual(tree(self.base), before)

    def test_outside_a_project(self):
        self.assert_nothing(cwd=self.base / "outside")

    def test_the_home_directory(self):
        self.assert_nothing(cwd=self.home)
        # A .planmap/ left there is ignored, from below and through --root too.
        (self.home / ".planmap" / "tasks").mkdir(parents=True)
        self.assert_nothing(cwd=self.home)
        self.assert_nothing(cwd=self.home / "work")
        before = tree(self.base)
        code, _, err = self.run_cli("add", "Новая", "--root", str(self.home), home=self.home,
                                    cwd=self.base / "outside")
        self.assertEqual(code, 2)
        self.assertIn("cannot be a project", err)
        self.assertEqual(tree(self.base), before)

    def test_root_as_in_validate(self):
        self.put("A")
        self.assertIn("id: A", self.ok("get", "A", "--root", str(self.root), cwd=self.base / "outside"))
        below = self.root / "deep"
        below.mkdir()
        self.assertIn("id: A", self.ok("get", "A", cwd=below))
        (below / ".git").mkdir()
        self.assertEqual(self.run_cli("get", "A", cwd=below)[0], 2)

    def test_a_loop_of_links_as_root(self):
        loop = self.base / "loop"
        symlink(self, loop, loop)
        code, out, err = self.run_cli("next", "--root", str(loop), cwd=self.base / "outside")
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith("error: "), err)


if __name__ == "__main__":
    unittest.main()
