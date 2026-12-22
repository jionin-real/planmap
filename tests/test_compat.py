"""This version works with the plans of every released one, so that an upgrade never loses a plan.

The plans in tests/old_plans/ were written by the code of the release tags, see
tests/old_plans/make.py; all their data is invented.
"""

import difflib
import os
import shutil
import unittest
from pathlib import Path

from tests.helpers import git
from tests.test_isolation import Isolated, tree

from planmap import model

OLD = Path(__file__).resolve().parent / "old_plans"
VERSIONS = ("v0.1.0", "v0.2.0", "v0.3.0", "v0.4.2")
IDS = ("A-DONE", "B-READY", "C-TAKEN", "D-IDEA", "E-LATER", "F-NO", "G-WORK", "GRP", "IMP-1",
       "DEC-IMP", "DEC-ZONE")
UNKNOWN = "# kept by hand\nowner-note: ask the lighthouse\ntags:\n  - sea\n"


class OldPlan(Isolated):
    def project(self, version):
        """A copy of one old plan in a new git repository, its claims where they belong."""
        root = self.folder(f"work/{version}")
        git(root, "init", "-q")
        shutil.copytree(OLD / version / "project", root, dirs_exist_ok=True)
        shutil.copytree(OLD / version / "claims", root / ".planmap/claims")
        return root

    def ran(self, root, *arguments, code=0):
        done = self.cli(root, *arguments)
        self.assertEqual(done.returncode, code, f"{arguments}: {done.stdout}{done.stderr}")
        return done.stdout + done.stderr

    def ids(self, version):
        return IDS if version == "v0.1.0" else (*IDS, "W-ASK")

    def changed(self, before, after):
        """Paths that differ, the lock apart. The journal only grows."""
        paths = {path for path in {*before, *after} if before.get(path, "") != after.get(path, "")}
        paths.discard(".planmap/.lock")
        for path in [path for path in paths if path.startswith(".planmap/journal/")]:
            self.assertTrue(after[path].startswith(before.get(path) or b""), path)
            paths.discard(path)
        return paths

    def test_everything_is_read(self):
        for version in VERSIONS:
            with self.subTest(version):
                root = self.project(version)
                found = self.ran(root, "search", "--limit", "50")
                for record in self.ids(version):
                    self.assertIn(record, found)
                    self.ran(root, "get", record)
                self.assertIn(f"Tasks: {len(self.ids(version)) - 2}, decisions: 2, errors: 0, warnings: 0",
                              self.ran(root, "validate"))
                due = self.ran(root, "next")
                self.assertIn("B-READY #1 2026-01-15 overdue", due)
                self.assertIn("C-TAKEN blocked(B-READY) @otto", due)
                got = self.ran(root, "get", "B-READY")
                self.assertIn("#3 2026-02-02 failed: Print the curve", got)
                self.assertIn("одна на станцию", got)
                self.assertEqual("waits: the station sends its new datum" in got, version != "v0.1.0")
                self.assertIn("owner-note: ask the lighthouse", self.ran(root, "get", "D-IDEA"))
                self.assertIn("claim: otto until 2099-01-01", self.ran(root, "get", "C-TAKEN"))
                self.assertIn("basis: assumed", self.ran(root, "get", "IMP-1"))
                self.assertIn("A-DONE", self.ran(root, "overview", "--section", "changes", "--limit", "50"))

    def test_every_file_would_be_written_as_it_is(self):
        for version in VERSIONS:
            for folder, read, write in (("tasks", model.parse_task, model.serialize_task),
                                        ("decisions", model.parse_decision, model.serialize_decision)):
                for path in sorted((OLD / version / "project/.planmap" / folder).glob("*.md")):
                    with self.subTest(f"{version} {path.name}"):
                        text = path.read_bytes().decode()
                        self.assertEqual(write(read(text)), text)

    def test_reading_changes_not_a_byte(self):
        for version in VERSIONS:
            with self.subTest(version):
                root = self.project(version)
                before = tree(self.base)
                for arguments in (("next",), ("next", "--section", "waiting"), ("search",),
                                  ("search", "tide"), ("overview",), ("overview", "--section", "progress"),
                                  ("overview", "--section", "changes"), ("validate",), ("doctor",)):
                    self.ran(root, *arguments)
                for record in self.ids(version):
                    self.ran(root, "get", record, "--history")
                self.assertEqual(tree(self.base), before)

    def test_setup_leaves_the_plan_alone(self):
        for version in VERSIONS:
            with self.subTest(version):
                root = self.project(version)
                before = tree(root / ".planmap")
                out = self.ran(root, "setup", "--client", "claude", "codex", "cli", "--write")
                self.assertNotIn("Created .planmap/", out)
                self.assertEqual(tree(root / ".planmap"), before)
                self.assertTrue((root / ".mcp.json").exists())

    def test_an_update_changes_its_own_record_only(self):
        for version in VERSIONS:
            with self.subTest(version):
                root = self.project(version)
                before = tree(root)

                self.ran(root, "update", "B-READY", "--value", "4")
                after = tree(root)
                self.assertEqual(self.changed(before, after) - set(self.shared(after)),
                                 {".planmap/tasks/B-READY.md"})
                lines = difflib.ndiff(before[".planmap/tasks/B-READY.md"].decode().splitlines(),
                                      after[".planmap/tasks/B-READY.md"].decode().splitlines())
                self.assertEqual([line for line in lines if line[0] in "+-"], ["- value: 5", "+ value: 4"])

                before = after
                self.environment_actor("pia")
                self.ran(root, "update", "D-IDEA", "--status", "in_progress", "--title", "Warn of spring tides")
                after = tree(root)
                self.assertEqual(self.changed(before, after) - set(self.shared(after)),
                                 {".planmap/tasks/D-IDEA.md", ".planmap/claims/D-IDEA"})
                self.assertIn(UNKNOWN, after[".planmap/tasks/D-IDEA.md"].decode())

    def test_another_holder_keeps_the_claim(self):
        for version in VERSIONS:
            with self.subTest(version):
                root = self.project(version)
                self.environment_actor("pia")
                before = tree(root / ".planmap")
                self.assertIn("claimed by otto", self.ran(root, "update", "C-TAKEN", "--status", "approved", code=2))
                self.assertEqual({k: v for k, v in tree(root / ".planmap").items() if k != ".lock"}, before)
                out = self.ran(root, "update", "C-TAKEN", "--append", "A note from pia.")
                self.assertIn("claimed by otto", out)
                self.assertEqual((root / ".planmap/claims/C-TAKEN").read_bytes(),
                                 (OLD / version / "claims/C-TAKEN").read_bytes())

    @staticmethod
    def shared(found):
        """The records for other working copies, in the git directory."""
        return [path for path in found if path.startswith(".git/planmap")]

    def environment_actor(self, name):
        os.environ["PLANMAP_ACTOR"] = name  # Isolated restores the environment


if __name__ == "__main__":
    unittest.main()
