import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import WINDOWS, ProjectCase, directory_link_kinds, ignores_case, junction, symlink

from planmap import model, store
from planmap.cli import main
from planmap.errors import ParseError, PlanmapError
from planmap.model import Check, Decision, Task
from planmap.validate import report

try:
    import yaml
except ImportError:  # optional: only used to cross-check our output
    yaml = None

NASTY_TITLES = [
    "Простое название",
    "Fix bug #12: crash",
    "[WIP] черновик",
    "- начинается с дефиса",
    "'в кавычках'",
    '"двойные" и \\ обратная черта',
    "true",
    "123",
    "ends with colon:",
    "emoji 🚀 and — dash",
]


class FormatTest(unittest.TestCase):
    def test_round_trip_keeps_every_field(self):
        for title in NASTY_TITLES:
            task = Task(
                id="T-7K3Q", title=title, status="approved", parent="JS-LIBS",
                depends_on=["T-104", "T-2M9P"], value=4, effort="S", roi_reason=title,
                created="2026-12-06", commit="1234567",
                checks=[Check(due="2026-12-20", do=title, expect="ok: yes")],
                body="Строка\n\n---\nпосле разделителя",
            )
            parsed = model.parse_task(model.serialize_task(task))
            self.assertEqual(parsed, task, title)

    @unittest.skipIf(yaml is None, "PyYAML not installed")
    def test_output_is_real_yaml(self):
        for title in NASTY_TITLES + ["line\u2028sep"]:
            task = Task(id="T-1", title=title, roi_reason=title,
                        checks=[Check(due="2026-01-02", do=title)])
            header = model.serialize_task(task).split("\n---")[0].removeprefix("---\n")
            data = yaml.safe_load(header)
            self.assertEqual(data["title"], title)
            self.assertEqual(data["checks"][0]["do"], title)

    def test_unknown_keys_and_comments_survive(self):
        text = (
            "---\nid: T-1\ntitle: x\nstatus: idea\n# заметка человека\n"
            "owner: someone\nnotes:\n  - a\n  - b\ndepends_on:\n  - T-2\n---\nbody\n"
        )
        task = model.parse_task(text)
        task.status = "approved"
        rewritten = model.serialize_task(task)
        for fragment in ("# заметка человека", "owner: someone", "notes:\n  - a\n  - b"):
            self.assertIn(fragment, rewritten)
        self.assertEqual(model.parse_task(rewritten).depends_on, ["T-2"])

    def test_comments_inside_blocks_do_not_move_data(self):
        text = (
            "---\nid: T-1\ntitle: x\nstatus: idea\ndepends_on:\n# у края\n  - T-2\n"
            "  # с отступом\n  - T-3\nchecks:\n# про проверку\n  - due: 2026-01-01\n"
            "    # внутри\n    do: открыть\n---\n"
        )
        task = model.parse_task(text)
        self.assertEqual(task.depends_on, ["T-2", "T-3"])
        self.assertEqual(task.checks[0].do, "открыть")
        rewritten = model.serialize_task(task)
        for comment in ("# у края", "# с отступом", "# про проверку", "# внутри"):
            self.assertIn(comment, rewritten)
        again = model.parse_task(rewritten)
        self.assertEqual((again.depends_on, again.checks), (task.depends_on, task.checks))
        if yaml:
            data = yaml.safe_load(rewritten.split("\n---")[0].removeprefix("---\n"))
            self.assertEqual(data["depends_on"], ["T-2", "T-3"])

    def test_hash_in_plain_value_is_not_dropped(self):
        task = model.parse_task("---\nid: T-1\ntitle: issue #5 broken\nstatus: idea\n---\n")
        self.assertEqual(task.title, "issue #5 broken")

    def test_broken_files_are_refused(self):
        bad = [
            "no frontmatter",
            "---\nid: T-1\ntitle: x\n",
            "---\nid: T-1\ntitle: x\nstatus: someday\n---\n",
            "---\nid: T-1\ntitle: x\nstatus: idea\nstatus: done\n---\n",
            "---\nid: T-1\ntitle: x\nstatus: idea\nvalue: 9\n---\n",
            "---\nid: ../x\ntitle: x\nstatus: idea\n---\n",
            "---\nid: T-1\n<<<<<<< HEAD\ntitle: a\n=======\ntitle: b\n>>>>>>> other\nstatus: idea\n---\n",
            "---\nid: T-1\ntitle: |\n  long\nstatus: idea\n---\n",
        ]
        for text in bad:
            with self.assertRaises(ParseError, msg=text):
                model.parse_task(text)

    def test_crlf_and_bom(self):
        task = model.parse_task("\ufeff---\r\nid: T-1\r\ntitle: x\r\nstatus: idea\r\n---\r\nbody\r\n")
        self.assertEqual((task.title, task.body), ("x", "body"))


class StoreTest(ProjectCase):
    def test_save_and_load(self):
        self.put("T-104", body="описание")
        self.project.save(Decision(id="D-AB12", title="SQLite не нужен", date="2026-01-05"))
        snapshot = self.project.load()
        self.assertEqual(snapshot.task("t-104").body, "описание")
        self.assertIn("d-ab12", snapshot.decisions)
        self.assertEqual(snapshot.problems, [])

    def test_one_broken_file_does_not_hide_others(self):
        self.put("T-1")
        (self.root / ".planmap/tasks/T-2.md").write_text("garbage", encoding="utf-8")
        snapshot = self.project.load()
        self.assertEqual(list(snapshot.tasks), ["t-1"])
        self.assertEqual([p.path for p in snapshot.problems], [".planmap/tasks/T-2.md"])
        self.assertIn("t-2", snapshot.taken_ids())

    def test_id_must_match_file_name(self):
        self.put("T-1")
        os.rename(self.root / ".planmap/tasks/T-1.md", self.root / ".planmap/tasks/T-9.md")
        self.assertIn("does not match", self.project.load().problems[0].message)

    def test_names_differing_only_in_case_are_one_id(self):
        """Where the file system cannot hold both files, the listing is made up."""
        self.put("JS-LIBS")
        path = self.root / ".planmap/tasks/JS-LIBS.md"

        def both(directory, pattern):
            return [path, path.with_name("js-libs.md")] if directory.name == "tasks" else []

        with mock.patch.object(Path, "glob", both):
            self.assertIn("also used", self.project.load().problems[0].message)

    def test_case_insensitive_duplicate(self):
        self.put("JS-LIBS")
        self.put("js-libs")
        if len(list((self.root / ".planmap/tasks").glob("*.md"))) < 2:
            self.skipTest("case-insensitive file system")
        self.assertEqual(len(self.project.load().problems), 1)

    def test_create_never_overwrites(self):
        self.put("T-1", title="original")
        with self.assertRaises(PlanmapError):
            self.project.save(Task(id="T-1", title="intruder"), create=True)
        self.assertEqual(self.project.load().task("T-1").title, "original")
        self.assertEqual(list((self.root / ".planmap/tasks").glob("*.tmp")), [])

    def test_ids_cannot_escape_the_directory(self):
        for bad in ("../x", "a/b", "..", ".hidden", "", "a..b", "x" * 65, "-x", "a\\b"):
            with self.assertRaises(PlanmapError, msg=bad):
                self.project.path_for("task", bad)

    def test_symlinked_file_is_not_read(self):
        outside = tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False)
        outside.write("---\nid: T-9\ntitle: secret\nstatus: idea\n---\n")
        outside.close()
        self.addCleanup(os.unlink, outside.name)
        symlink(self, self.root / ".planmap/tasks/T-9.md", outside.name)
        snapshot = self.project.load()
        self.assertEqual(snapshot.tasks, {})
        self.assertIn("symbolic", snapshot.problems[0].message)

    def test_linked_directories_are_refused(self):
        for kind, link in directory_link_kinds():
            for place in ("tasks", "decisions"):
                with self.subTest(kind=kind, place=place), tempfile.TemporaryDirectory() as temp, \
                        tempfile.TemporaryDirectory() as elsewhere:
                    root = Path(temp).resolve()
                    store.init(root)
                    project = store.Project(root)
                    outside = Path(elsewhere) / "SECRET.md"
                    outside.write_text("---\nid: SECRET\ntitle: x\nstatus: idea\n---\n", encoding="utf-8")
                    os.rmdir(root / ".planmap" / place)
                    link(self, root / ".planmap" / place, elsewhere)
                    record = (Task(id="T-1", title="x") if place == "tasks"
                              else Decision(id="D-1", title="x", date="2026-01-01"))
                    for create in (True, False):
                        with self.assertRaises(PlanmapError):
                            project.save(record, create=create)
                    with self.assertRaises(PlanmapError):
                        store.init(root)
                    snapshot = project.load()
                    self.assertEqual((snapshot.tasks, snapshot.decisions), ({}, {}))
                    self.assertIn("real directory", snapshot.problems[0].message)
                    self.assertNotIn("SECRET", report(project)[0])
                    self.assertEqual(os.listdir(elsewhere), ["SECRET.md"])

    def test_a_linked_planmap_is_refused(self):
        for kind, link in directory_link_kinds():
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as elsewhere:
                other = self.root / kind.replace(" ", "-")
                other.mkdir()
                link(self, other / ".planmap", elsewhere)
                for action in (store.Project, store.init):
                    with self.assertRaisesRegex(PlanmapError, "real directory"):
                        action(other)
                self.assertEqual(os.listdir(elsewhere), [])

    def test_a_linked_lock_file_is_not_opened(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            target = Path(elsewhere) / "target"
            symlink(self, self.root / ".planmap/.lock", target)
            with self.assertRaisesRegex(PlanmapError, "cannot open lock file"):
                with self.project.lock():
                    pass
            self.assertEqual(os.listdir(elsewhere), [])

    @unittest.skipUnless(WINDOWS, "junctions exist only on Windows")
    def test_a_junction_in_place_of_a_file_is_not_opened(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            for name in ("tasks/T-9.md", ".lock"):
                junction(self.root / ".planmap" / name, elsewhere)
            self.assertIn("junctions are not followed", self.project.load().problems[0].message)
            with self.assertRaisesRegex(PlanmapError, "cannot open lock file"):
                with self.project.lock():
                    pass
            self.assertEqual(os.listdir(elsewhere), [])

    def test_discovery_stops_at_repository_boundary(self):
        nested = self.root / "src" / "deep"
        nested.mkdir(parents=True)
        self.assertEqual(store.find_root(nested), self.root)
        inner = self.root / "vendor"
        (inner / ".git").mkdir(parents=True)
        self.assertIsNone(store.find_root(inner))

    def test_init_command_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(main(["init", "--root", temp]), 0)
            self.assertEqual(main(["init", "--root", temp]), 0)
            self.assertTrue((Path(temp) / ".planmap/.gitignore").is_file())


if __name__ == "__main__":
    unittest.main()
