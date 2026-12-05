import multiprocessing
import re
import shutil
import unittest

from tests.helpers import ProjectCase, git, ignores_case

from planmap import store
from planmap.model import Task


class RandomIdTest(unittest.TestCase):
    def test_shape(self):
        for _ in range(500):
            value = store.new_id("T", set())
            self.assertRegex(value, r"^T-[0-9A-HJKMNP-TV-Z]{4}$")
            self.assertIsNone(re.fullmatch(r"T-\d{4}", value))

    def test_taken_ids_are_skipped(self):
        taken = set()
        for _ in range(2000):
            value = store.new_id("T", taken)
            self.assertNotIn(value.casefold(), taken)
            taken.add(value.casefold())


class ReferencedIdTest(ProjectCase):
    def test_referenced_but_missing_id_stays_taken(self):
        self.put("T-2", depends_on=["T-GONE"], parent="P-GONE")
        taken = self.project.load().taken_ids()
        self.assertTrue({"t-gone", "p-gone", "t-2"} <= taken)


def _create_many(root, count):
    project = store.Project(root)
    for _ in range(count):
        with project.lock():
            snapshot = project.load()
            task_id = store.new_id("T", snapshot.taken_ids())
            project.save(Task(id=task_id, title="parallel"), create=True)


class ParallelWritersTest(ProjectCase):
    def test_processes_never_share_an_id(self):
        context = multiprocessing.get_context("spawn")  # the one every system has
        workers = [context.Process(target=_create_many, args=(self.root, 15)) for _ in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(60)
        self.assertEqual([w.exitcode for w in workers], [0] * 4)
        snapshot = self.project.load()
        self.assertEqual(len(snapshot.tasks), 60)
        self.assertEqual(snapshot.problems, [])


@unittest.skipUnless(shutil.which("git"), "git not available")
class GitBranchTest(ProjectCase):
    def setUp(self):
        super().setUp()
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "init")

    def commit_on(self, branch, task):
        git(self.root, "checkout", "-q", "-B", branch, "main")
        self.project.subdir("tasks", create=True)
        self.project.save(task, create=True)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", branch)

    def test_same_name_from_two_branches_conflicts(self):
        self.commit_on("one", Task(id="JS-LIBS", title="вариант один"))
        self.commit_on("two", Task(id="JS-LIBS", title="вариант два"))
        merge = git(self.root, "merge", "one", check=False)
        self.assertNotEqual(merge.returncode, 0)
        problems = self.project.load().problems
        self.assertIn("conflict", problems[0].message)

    def test_names_differing_in_case_are_reported_after_merge(self):
        if ignores_case(self.root):
            self.skipTest("case-insensitive file system: git cannot check out both files")
        self.commit_on("one", Task(id="JS-LIBS", title="один"))
        self.commit_on("two", Task(id="js-libs", title="два"))
        merge = git(self.root, "merge", "--no-edit", "one", check=False)
        self.assertEqual(merge.returncode, 0)
        self.assertIn("also used", self.project.load().problems[0].message)

    def test_different_ids_merge_cleanly(self):
        self.commit_on("one", Task(id="T-AAAA", title="один"))
        self.commit_on("two", Task(id="T-BBBB", title="два"))
        git(self.root, "merge", "--no-edit", "one")
        self.assertEqual(sorted(self.project.load().tasks), ["t-aaaa", "t-bbbb"])


if __name__ == "__main__":
    unittest.main()
