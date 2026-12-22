"""A task in progress that waits for something is listed once, under `waiting`, and never lost.
All task data here is invented."""

import re
import unittest

from tests.helpers import BothWays
from tests.test_shared import Copies

LINE = re.compile(r"([A-Z]+-\d+) ")


def ids(answer):
    """The task each line is about, in order; headings and page notes are not lines of tasks."""
    return [found.group(1) for found in map(LINE.match, answer.splitlines()) if found]


class NextTest(BothWays):
    def setUp(self):
        super().setUp()
        self.put("A-1", title="Tide table", status="in_progress")
        self.put("A-2", title="Moon phases", status="in_progress", waits="the printer")
        self.put("A-3", title="Buoy map", status="in_progress")

    def both(self, name, *cli, **mcp):
        """The answer, the same from the command line and over MCP."""
        answer = self.mcp(name, **mcp)
        self.assertEqual(self.ok(name, *cli), answer + "\n")
        return answer

    def test_handed_over_and_waiting_tasks_are_listed_once(self):
        self.mcp("update", id="A-3", waits="review")
        self.assertEqual(self.both("next").splitlines()[:5], [
            "in progress (1):", "A-1 Tide table",
            "waiting (2):", "A-2 in_progress Moon phases — the printer", "A-3 in_progress Buoy map — review"])
        self.assertEqual(self.both("next", "--section", "in_progress", section="in_progress"),
                         "in progress (1):\nA-1 Tide table\n(1-1 of 1)")
        self.ok("update", "A-3", "--waits", "")
        self.assertEqual(ids(self.both("next", "--section", "in_progress", section="in_progress")), ["A-1", "A-3"])

    def test_no_heading_when_all_of_them_wait(self):
        for name in ("A-1", "A-3"):
            self.put(name, status="in_progress", waits="review")
        for name in ("next", "overview"):
            answer = self.both(name)
            self.assertNotIn("in progress (", answer)
            self.assertEqual(ids(answer), ["A-1", "A-2", "A-3"])
        self.assertEqual(self.both("next", "--section", "in_progress", section="in_progress"), "in progress (0):")

    def test_with_a_place(self):
        self.put("B-1", title="Installer", status="in_progress", place="windows")
        self.put("B-2", title="Shortcut", status="in_progress", place="windows", waits="review")
        self.assertEqual(self.both("next", "--place", "windows", place="windows").splitlines()[:4], [
            "in progress (1):", "B-1 place=windows Installer",
            "waiting (1):", "B-2 in_progress place=windows Shortcut — review"])
        self.assertEqual(ids(self.both("next", "--place", "windows", "--section", "in_progress",
                                       place="windows", section="in_progress")), ["B-1"])

    def test_overview(self):
        answer = self.both("overview")
        self.assertIn("in_progress 3,", answer.splitlines()[0])  # the counts are of statuses
        self.assertEqual(answer.splitlines()[1:], [
            "## in progress (2)", "A-1 Tide table", "A-3 Buoy map",
            "## waiting (1)", "A-2 in_progress Moon phases — the printer"])


class PagesTest(BothWays):
    def setUp(self):
        super().setUp()
        self.names = [f"P-{n:02}" for n in range(24)]
        for n, name in enumerate(self.names):  # the best value last, so that the order is not that of the ids
            self.put(name, status="in_progress", value=1 + n // 5, effort="S", waits="review" if n % 2 else None)

    def pages(self, tool, **arguments):
        found, offset = [], 0
        while True:
            answer = self.mcp(tool, limit=5, offset=offset, **arguments)
            found += ids(answer)
            following = re.search(r"next offset=(\d+)\)$", answer)
            if not following:
                return found
            offset = int(following.group(1))

    def test_the_pages_of_the_sections_hold_every_task_once(self):
        working, waiting = (self.pages("next", section=name) for name in ("in_progress", "waiting"))
        self.assertEqual((sorted(working), sorted(waiting)), (self.names[::2], self.names[1::2]))
        self.assertEqual(sorted(self.pages("overview", section="waiting")), self.names[1::2])

    def test_the_first_page_says_how_many_are_left(self):
        for answer in (self.mcp("next"), self.ok("next")):
            self.assertIn("in progress (12):", answer)
            self.assertIn("waiting (12):", answer)
        self.assertIn("next section=in_progress offset=", self.mcp("next"))
        self.assertIn("next section=waiting offset=", self.mcp("next"))

    def test_the_rest_of_the_overview_can_be_reached(self):
        """The search has another order and lists the waiting tasks too, so it starts at its first line."""
        answer = self.mcp("overview", limit=5)
        self.assertIn("(+7 in progress: search status=in_progress)", answer)
        self.assertIn("(+7: overview section=waiting offset=5)", answer)
        self.assertIn("(+7 in progress: `planmap search --status in_progress`)", self.ok("overview", "--limit", "5"))
        self.assertEqual(sorted(self.pages("search", status="in_progress")), self.names)


class OtherCopyTest(Copies):
    def test_a_waiting_task_held_in_another_copy(self):
        self.take(self.a, "T-1", "agent-a", "--waits", "the printer")
        self.take(self.a, "T-2", "agent-a")
        self.commit(self.tree_a, "taken")
        merged = {name: (self.a / f".planmap/tasks/{name}.md").read_bytes() for name in self.TASKS}
        for name, text in merged.items():  # as after a merge
            (self.b / f".planmap/tasks/{name}.md").write_bytes(text)
        answer = self.ok(self.b, "next", actor="agent-b")
        self.assertIn("elsewhere (2):", answer)
        self.assertEqual(ids(answer), ["T-1", "T-2"])
        overview = self.ok(self.b, "overview", actor="agent-b")
        self.assertIn("## in progress (1)\nT-2 (elsewhere) ", overview)
        self.assertIn("## waiting (1)\nT-1 in_progress (elsewhere) ", overview)
        self.assertEqual(ids(overview), ["T-2", "T-1"])
        own = self.ok(self.a, "next", actor="agent-a")
        self.assertIn("in progress (1):\nT-2 (mine) ", own)
        self.assertIn("waiting (1):\nT-1 in_progress (mine) ", own)


if __name__ == "__main__":
    unittest.main()
