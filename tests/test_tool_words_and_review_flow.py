"""`name=value` on the command line, and one task from the user's idea to its acceptance.
All data here is invented."""

import unittest

from tests.helpers import BothWays

from planmap import journal


class ToolWordsTest(BothWays):
    def test_what_the_refusal_suggests(self):
        self.put("T-1")
        before = self.text("T-1")
        for arguments, hint in (
                (("update", "T-1", "status=done"), "status=done; did you mean --status done?"),
                (("update", "T-1", "roi_reason=less work"), "did you mean --roi-reason 'less work'?"),
                (("update", "T-1", "roi-reason=x"), "did you mean --roi-reason x?"),
                (("update", "T-1", "depends_add=T-2", "value=3"), "did you mean --depends-add T-2, --value 3?"),
                (("update", "T-1", "waits="), "did you mean --waits ''?"),
                (("update", "T-1", "force=true"), "did you mean --force?"),
                (("update", "T-1", "check=1"), "did you mean --check N STATUS?"),
                (("update", "status=done", "T-1"), "status=done T-1; did you mean --status done?"),
                (("update", "id=T-1", "--value", "3"), "did you mean T-1 without 'id='?"),
                (("get", "T-1", "history=true"), "did you mean --history?"),
                (("next", "section=ideas"), "did you mean --section ideas?"),
                (("search", "status=open"), "did you mean --status open?"),
                (("add", "title=Tide alarm"), "did you mean 'Tide alarm' without 'title='?"),
                (("add", "Tide alarm", "origin=user"), "did you mean --origin user?"),
                (("overview", "section=done"), "did you mean --section done?"),
                (("setup", "client=claude"), "did you mean --client claude?")):
            with self.subTest(arguments):
                error = self.refused(*arguments)
                self.assertIn(f"planmap {arguments[0]}: error: unrecognized arguments: ", error)
                self.assertIn(hint, error)
        self.assertEqual(self.text("T-1"), before)
        self.assertEqual(len(self.project.load().tasks), 1)

    def test_other_words(self):
        self.put("T-1", title="Set a=b")
        self.assertNotIn("did you mean", self.refused("update", "T-1", "colour=red"))
        self.assertNotIn("did you mean", self.refused("update", "T-1", "--status", "done", "again"))
        self.assertIn("T-1", self.ok("search", "a=b"))
        self.assertIn("created", self.ok("add", "status=done is refused as a word"))


class WholeWayTest(BothWays):
    """An idea of the user is seen, unblocked, approved, worked on, handed over and accepted."""

    def walk(self, call):
        call("add", "planner", title="Tide alarm", id="T-1", origin="user", depends_on=["B-1"])
        self.assertNotIn("T-1", call("next", "planner"))  # blocked for now
        self.assertIn("unblocked: T-1 (idea)", call("update", "worker", id="B-1", status="done").splitlines())
        self.assertRegex(call("next", "planner"), r"ideas to decide \(1\):\nT-1 \d{4}-\d\d-\d\d asked by user Tide alarm")
        call("update", "planner", id="T-1", status="approved")
        self.assertIn("ready (1):\nT-1 Tide alarm", call("next", "worker"))
        said = [call("update", "worker", id="T-1", status="in_progress"),
                call("update", "worker", id="T-1", log="Rings at high water. Tests pass."),
                call("update", "worker", id="T-1", waits="review")]
        self.assertIn("T-1 in_progress Tide alarm — review", call("next", "reviewer"))
        said.append(call("update", "reviewer", id="T-1", status="done", commit="abc1234"))
        for answer in said:
            self.assertNotIn("warning", answer)
        task = self.task("T-1")
        self.assertEqual((task.status, task.commit, task.closed_by, task.waits), ("done", "abc1234", "reviewer", None))
        self.assertIn("Rings at high water.", call("get", "planner", id="T-1"))
        self.assertIn("warnings: 0", self.ok("validate"))
        self.assertEqual([e.by for e in journal.read(self.project, "T-1").events],
                         ["planner", "planner", "worker", "worker", "worker", "reviewer"])

    def test_through_mcp(self):
        self.put("B-1", status="approved")
        self.walk(lambda name, actor, **arguments: self.mcp(name, actor=actor, **arguments))

    def test_through_the_command_line(self):
        def call(name, actor, **arguments):
            words = [arguments.pop(key) for key in ("title", "id") if key in arguments and (key == "title" or name != "add")]
            for key, value in arguments.items():
                for item in value if isinstance(value, list) else [value]:
                    words += ["--" + key.replace("_", "-"), item]
            return self.ok(name, *words, actor=actor)

        self.put("B-1", status="approved")
        self.walk(call)


if __name__ == "__main__":
    unittest.main()
