"""Projects on one computer do not reach each other. All data here is invented."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import SRC, WINDOWS, directory_link, home_environment, ignores_case, modern

from planmap import server, store
from planmap.cli import main
from planmap.errors import PlanmapError

CALLS = {
    "next": {}, "search": {}, "get": {"id": "A"}, "overview": {},
    "add": {"title": "Новая задача", "id": "B"}, "update": {"id": "A", "status": "in_progress"},
}
NAMES = ["next", "search", "get", "add", "update", "overview"]
INITIALIZE = ("initialize", {"protocolVersion": "2025-11-25", "clientInfo": {"name": "tester"}})


def tree(base):
    """Every entry below `base` with its contents."""
    found = {}
    for directory, folders, files in os.walk(base):
        for name in folders + files:
            path = Path(directory) / name
            if path.is_symlink():
                content = os.readlink(path)
            else:
                content = path.read_bytes() if path.is_file() else None
            found[path.relative_to(base).as_posix()] = content
    return found


class Isolated(unittest.TestCase):
    """A temporary world: base/above/home is HOME, everything else is made on demand."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.folder("above/home")
        environment = mock.patch.dict(os.environ, home_environment(self.home))
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("PLANMAP_ACTOR", None)

    def folder(self, name):
        path = self.base / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def environment(self):
        return {**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"}

    def cli(self, cwd, *arguments):
        return subprocess.run([sys.executable, "-m", "planmap", *arguments], cwd=cwd, env=self.environment(),
                              capture_output=True, text=True, encoding="utf-8", timeout=30)

    def plant(self, root, task="A", title="Задача"):
        """A .planmap/ made by hand, also where init refuses."""
        tasks = root / ".planmap/tasks"
        tasks.mkdir(parents=True)
        (tasks / f"{task}.md").write_text(
            f"---\nid: {task}\ntitle: {title}\nstatus: approved\n---\n", encoding="utf-8")
        return root

    def serve(self, cwd, *arguments):
        return Process(self, cwd, arguments)


class Process:
    def __init__(self, case, cwd, arguments):
        self.case = case
        self.pipe = subprocess.Popen([sys.executable, "-m", "planmap", "mcp", *arguments], cwd=cwd,
                                     env=case.environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        case.addCleanup(self.close)

    def request(self, method, params=None):
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        self.pipe.stdin.write(json.dumps(message).encode() + b"\n")
        self.pipe.stdin.flush()
        return self.pipe.stdout.readline()

    def result(self, method, params=None):
        return json.loads(self.request(method, params))["result"]

    def tools(self):
        return [tool["name"] for tool in self.result("tools/list")["tools"]]

    def call(self, name, ok=True, **arguments):
        result = self.result("tools/call", {"name": name, "arguments": arguments})
        text = result["content"][0]["text"]
        self.case.assertIs(result["isError"], not ok, text)
        return text

    def assert_outside(self):
        """Nothing is announced and every tool refuses."""
        self.case.assertNotIn("instructions", self.result(*INITIALIZE))
        self.case.assertEqual(self.tools(), [])
        self.case.assertEqual(sorted(CALLS), sorted(NAMES))
        refusals = [self.call(name, ok=False, **arguments) for name, arguments in CALLS.items()]
        self.assert_outside_modern(refusals)
        return refusals

    def assert_outside_modern(self, refusals):
        """The same in revision 2026-07-28, refusal for refusal."""
        self.case.assertNotIn("instructions", self.result("server/discover", modern()))
        self.case.assertEqual(self.result("tools/list", modern())["tools"], [])
        for (name, arguments), refusal in zip(CALLS.items(), refusals):
            result = self.result("tools/call", modern(name=name, arguments=arguments))
            self.case.assertEqual((result["isError"], result["content"][0]["text"]), (True, refusal))

    def close(self):
        self.pipe.stdin.close()
        self.pipe.wait(30)
        self.pipe.stdout.close()


class ForbiddenPlaceTest(Isolated):
    def assert_init_refused(self, root):
        before = tree(self.base)
        with self.assertRaisesRegex(PlanmapError, "cannot be a project"):
            store.init_project(Path(root))
        with self.assertRaisesRegex(PlanmapError, "cannot be a project"):
            store.init(Path(root))
        run = self.cli(self.base, "init", "--root", str(root))
        self.assertEqual(run.returncode, 2, run.stdout)
        self.assertIn("cannot be a project", run.stderr)
        self.assertEqual(tree(self.base), before)

    def test_init_refuses_home_above_it_and_the_file_system_root(self):
        had = os.path.lexists("/.planmap")
        for root in (self.home, self.home.parent, self.base, "/"):
            with self.subTest(root=str(root)):
                self.assert_init_refused(root)
        self.assertEqual(os.path.lexists("/.planmap"), had)

    def test_links_are_resolved_before_comparing(self):
        link = self.base / "link-to-home"
        directory_link(self, link, self.home)
        self.assert_init_refused(link)
        os.environ.update(home_environment(link))
        self.assert_init_refused(self.home)
        self.assert_init_refused(self.home.parent)

    def test_home_comes_from_the_environment(self):
        other = self.folder("elsewhere")
        os.environ.update(home_environment(other))
        self.assert_init_refused(other)
        store.init_project(self.home)
        self.assertTrue((self.home / ".planmap").is_dir())

    @unittest.skipUnless(WINDOWS, "USERPROFILE names the home directory only on Windows")
    def test_the_windows_home_is_the_user_profile(self):
        os.environ["HOME"] = str(self.folder("elsewhere"))
        self.assert_init_refused(self.home)

    def test_home_named_in_another_case(self):
        if not ignores_case(self.base):
            self.skipTest("case-sensitive file system")
        for root in (self.base / "above/HOME", self.base / "ABOVE/Home", self.base / "ABOVE"):
            with self.subTest(root=str(root)):
                self.assert_init_refused(root)
        self.plant(self.home)
        before = tree(self.base)
        self.serve(self.base / "above/HOME").assert_outside()
        os.environ.update(home_environment(self.base / "ABOVE/HOME"))
        self.serve(self.home).assert_outside()
        self.assertEqual(tree(self.base), before)

    def check_ignored(self, owner):
        self.plant(owner)
        inside = self.folder("above/home/notes/deep")
        before = tree(self.base)
        self.assertIsNone(store.find_root(inside))
        for cwd in (inside, owner):
            for arguments in (["validate"], ["import", str(owner / ".planmap/tasks/A.md"), "--write"]):
                with self.subTest(cwd=cwd.name, command=arguments[0]):
                    run = self.cli(cwd, *arguments)
                    self.assertEqual(run.returncode, 2, run.stdout)
                    self.assertIn(f"{owner / '.planmap'} is ignored", run.stderr)
                    self.assertIn("cannot be a project", run.stderr)
            with self.subTest(cwd=cwd.name, command="mcp"):
                for text in self.serve(cwd).assert_outside():
                    self.assertIn("is ignored", text)
        self.assertEqual(tree(self.base), before)

    def test_plan_in_home_is_ignored(self):
        self.check_ignored(self.home)

    def test_plan_above_home_is_ignored(self):
        self.check_ignored(self.home.parent)

    def test_project_inside_home_works(self):
        self.plant(self.home, "OUTER")
        project = self.folder("above/home/work/app")
        before = tree(self.home / ".planmap")
        run = self.cli(project, "init")
        self.assertEqual(run.returncode, 0, run.stderr)
        deep = self.folder("above/home/work/app/src")
        process = self.serve(deep)
        self.assertEqual(process.tools(), NAMES)
        process.call("add", title="Задача внутри", id="IN")
        self.assertNotIn("OUTER", process.call("search"))
        self.assertEqual(self.cli(deep, "validate").returncode, 0)
        self.assertEqual(tree(self.home / ".planmap"), before)


class OutsideTest(Isolated):
    def test_server_outside_a_project_offers_nothing(self):
        empty = self.folder("empty")
        before = tree(self.base)
        process = self.serve(empty)
        reply = process.result(*INITIALIZE)
        self.assertEqual(sorted(reply), ["capabilities", "protocolVersion", "serverInfo"])
        for text in process.assert_outside():
            self.assertIn("planmap init", text)
        self.assertEqual(tree(self.base), before)

    def test_revision_2026_07_28_alone_outside_a_project(self):
        empty = self.folder("empty")
        self.plant(self.folder("neighbour"), "OTHER")
        before = tree(self.base)
        process = self.serve(empty)
        reply = process.result("server/discover", modern())
        self.assertNotIn("instructions", reply)
        self.assertEqual(process.result("tools/list", modern())["tools"], [])
        for name, arguments in CALLS.items():
            result = process.result("tools/call", modern(name=name, arguments=arguments))
            self.assertTrue(result["isError"], result)
            self.assertIn("planmap init", result["content"][0]["text"])
        self.assertEqual(tree(self.base), before)

    def test_one_project_across_both_revisions(self):
        outer = self.plant(self.folder("outer"), "OUT")
        inner = self.plant(self.folder("outer/inner"), "A", "Внутренняя")
        process = self.serve(inner)
        self.assertEqual(process.result("tools/list", modern())["tools"], server.TOOLS)
        os.rename(inner / ".planmap", inner / "kept")
        before = tree(outer)
        for text in process.assert_outside():
            self.assertIn("does not switch projects", text)
        self.assertEqual(tree(outer), before)

    def test_init_is_picked_up_without_restart(self):
        project = self.folder("app")
        process = self.serve(project)
        process.assert_outside()
        self.assertEqual(self.cli(project, "init").returncode, 0)
        self.assertEqual(process.tools(), NAMES)
        self.assertEqual(process.result(*INITIALIZE)["instructions"], server.INSTRUCTIONS)
        self.assertIn("created B", process.call("add", **CALLS["add"]))

    def test_root_and_subfolder_answer_the_same(self):
        project = self.plant(self.folder("app"))
        deep = self.folder("app/src/deep")
        answers = []
        for cwd in (project, deep):
            process = self.serve(cwd)
            answers.append((process.request(*INITIALIZE), process.request("tools/list")))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(json.loads(answers[0][0])["result"]["instructions"], server.INSTRUCTIONS)
        self.assertEqual(json.loads(answers[0][1])["result"]["tools"], server.TOOLS)

    def test_damaged_or_newer_project_is_still_a_project(self):
        newer = self.plant(self.folder("newer"))
        (newer / ".planmap/format").write_text("2\n", encoding="utf-8")
        damaged = self.folder("damaged")
        (damaged / ".planmap").write_text("not a directory", encoding="utf-8")
        for project, reason in ((newer, "upgrade planmap"), (damaged, "must be a real directory")):
            with self.subTest(project=project.name):
                before = tree(project)
                process = self.serve(project)
                self.assertIn("instructions", process.result(*INITIALIZE))
                self.assertEqual(process.tools(), NAMES)
                for name, arguments in CALLS.items():
                    self.assertIn(reason, process.call(name, ok=False, **arguments))
                self.assertEqual(tree(project), before)

    def test_removed_working_directory(self):
        gone = self.folder("gone")
        process = self.serve(gone)
        process.result(*INITIALIZE)
        if WINDOWS:  # the system keeps the folder, so the server cannot lose it
            with self.assertRaises(OSError):
                gone.rmdir()
        else:
            gone.rmdir()
        process.assert_outside()


class OneProjectTest(Isolated):
    def test_server_does_not_move_to_the_outer_project(self):
        outer = self.plant(self.folder("outer"), "OUT")
        inner = self.plant(self.folder("outer/inner"), "A", "Внутренняя")
        for first in (INITIALIZE, ("tools/list",), ("tools/call", {"name": "next", "arguments": {}})):
            with self.subTest(first=first[0]):
                process = self.serve(inner)
                process.result(*first)
                os.rename(inner / ".planmap", inner / "kept")
                before = tree(outer)
                for text in process.assert_outside():
                    self.assertIn("does not switch projects", text)
                    self.assertNotIn("OUT", text)
                self.assertEqual(tree(outer), before)
                os.rename(inner / "kept", inner / ".planmap")
                self.assertEqual(process.tools(), NAMES)
                self.assertIn("A approved", process.call("search"))

    def test_server_does_not_move_to_a_new_nested_project(self):
        self.plant(self.folder("outer"), "OUT")
        inner = self.folder("outer/inner")
        process = self.serve(inner)
        self.assertEqual(process.tools(), NAMES)
        self.plant(inner)
        before = tree(self.base)
        process.assert_outside()
        self.assertEqual(tree(self.base), before)

    def test_neighbours_see_only_their_own(self):
        first = self.plant(self.folder("first"), "ONE", "Альфа первого проекта")
        second = self.plant(self.folder("second"), "TWO", "Бета второго проекта")
        for mine, other, own, foreign in ((first, second, "ONE", "TWO"), (second, first, "TWO", "ONE")):
            with self.subTest(project=mine.name):
                before = tree(other)
                process = self.serve(mine)
                shown = "".join([process.call("next"), process.call("search"), process.call("overview"),
                                 process.call("get", id=own), process.call("get", ok=False, id=foreign),
                                 process.call("update", ok=False, id=foreign, status="done")])
                self.assertIn(own, shown)
                self.assertNotIn("Альфа" if foreign == "ONE" else "Бета", shown)
                process.call("add", title=f"Новое в {mine.name}", id="NEW" + own)
                process.call("update", id=own, status="done")
                self.assertEqual(tree(other), before)


class RootOptionTest(Isolated):
    def test_served_from_inside_the_project(self):
        project = self.plant(self.folder("app"))
        link = self.base / "link"
        directory_link(self, link, self.folder("app/src"))
        for cwd, root in ((project, project), (self.base / "app/src", project), (link, project),
                          (project, self.base / "app/src")):
            with self.subTest(cwd=str(cwd), root=str(root)):
                process = self.serve(cwd, "--root", str(root))
                self.assertEqual(process.tools(), NAMES)
                self.assertIn("A approved", process.call("search"))

    def test_root_named_in_another_case(self):
        if not ignores_case(self.base):
            self.skipTest("case-sensitive file system")
        project = self.plant(self.folder("app"))
        process = self.serve(project, "--root", str(self.base / "APP"))
        self.assertIn("A approved", process.call("search"))

    def test_nothing_from_outside_the_project(self):
        project = self.plant(self.folder("app"))
        neighbour = self.plant(self.folder("application"), "OTHER")
        leaving = self.folder("app") / "leaving"
        directory_link(self, leaving, self.folder("empty"))
        before = tree(self.base)
        for cwd in (self.base, self.folder("empty"), neighbour, leaving):
            with self.subTest(cwd=cwd.name):
                process = self.serve(cwd, "--root", str(project))
                for text in process.assert_outside():
                    self.assertIn("outside the project", text)
        self.assertEqual(tree(self.base), before)

    def test_other_commands_accept_root_from_anywhere(self):
        project = self.folder("app")
        empty = self.folder("empty")
        plan = empty / "plan.md"
        plan.write_text("- пункт\n", encoding="utf-8")
        for arguments in (["init"], ["validate"], ["import", str(plan), "--write"]):
            run = self.cli(empty, *arguments, "--root", str(project))
            self.assertEqual(run.returncode, 0, run.stderr)


class NothingElsewhereTest(Isolated):
    def test_writes_stay_inside_planmap(self):
        project = self.folder("app")
        deep = self.folder("app/src")
        plan = project / "plan.md"
        plan.write_text("- Первый пункт\n", encoding="utf-8")
        original = project / "original.md"  # the imported file cannot be its own source
        original.write_text("- Первый пункт\n", encoding="utf-8")
        os.environ.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(self.folder("tmp"))))
        for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
            os.environ.pop(name, None)
        before = tree(self.base)
        for arguments in (["init"], ["init"], ["import", str(plan), "--source", str(original)],
                          ["import", str(plan), "--write"], ["validate"], ["--version"]):
            run = self.cli(project, *arguments)
            self.assertEqual(run.returncode, 0, run.stderr)
        process = self.serve(deep)
        process.result(*INITIALIZE)
        process.tools()
        process.call("add", title="Задача", id="A", status="in_progress")
        process.call("add", kind="decision", title="Решение", description="Причина")
        process.call("update", id="A", status="done")
        for name in ("next", "search", "overview"):
            process.call(name)
        process.call("get", id="A")
        self.serve(self.home).assert_outside()
        after = {name: value for name, value in tree(self.base).items()
                 if not (name + "/").startswith("app/.planmap/")}
        self.assertEqual(after, before)
        self.assertEqual(os.listdir(self.home), [])


class ReadmeTest(unittest.TestCase):
    def test_user_scope_appears_only_in_removal(self):
        text = (SRC.parent / "README.md").read_text(encoding="utf-8")
        lines = [line for line in text.splitlines() if "--scope user" in line]
        self.assertTrue(lines)
        for line in lines:
            self.assertIn("claude mcp remove", line)


if __name__ == "__main__":
    unittest.main()
