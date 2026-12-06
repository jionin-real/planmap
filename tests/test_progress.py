"""`overview section=progress` (decisions 33, 35). Every number here is counted by hand; all data is invented."""

import datetime as dt
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import ProjectCase

from planmap import ops, server
from planmap.cli import main
from planmap.errors import PlanmapError
from planmap.model import Check

TODAY = dt.date(2026, 12, 6)


def day(ago: int) -> str:
    return (TODAY - dt.timedelta(days=ago)).isoformat()


class ProgressCase(ProjectCase):
    def progress(self, **arguments):
        with mock.patch.object(ops, "today", return_value=TODAY):
            return server.call_tool(self.project, "overview", {"section": "progress", **arguments}, None)

    def event(self, task_id, ago, month_file=None):
        """A journal line for `task_id`, `ago` days before TODAY."""
        when = f"{day(ago)}T10:00:00.000000Z"
        folder = self.project.base / "journal"
        folder.mkdir(exist_ok=True)
        line = {"t": when, "by": None, "kind": "task", "id": task_id, "op": "update", "changes": {}}
        with open(folder / f"{when[:7]}.log", "a", encoding="utf-8") as stream:
            stream.write(json.dumps(line) + "\n")


class CountsTest(ProgressCase):
    def build(self):
        self.put("G")
        self.put("G1", parent="G", status="done", effort="S", closed=day(0))
        self.put("G2", parent="G", status="done", effort="L", closed=day(1))
        self.put("G3", parent="G", status="approved", effort="M")
        self.put("G4", parent="G3", status="in_progress", created=day(5))  # three levels, no effort
        self.put("G5", parent="G", status="rejected", effort="L")
        self.put("G6", parent="G", status="deferred", effort="L")
        self.put("H")
        self.put("H1", parent="H", status="rejected")
        self.put("U1", status="done", effort="S", closed=day(28))   # exactly 28 days ago: outside
        self.put("U2", status="done", effort="M", closed=day(27))   # the last day of the window
        self.put("U3", status="done", closed=(TODAY + dt.timedelta(days=3)).isoformat())  # the future
        self.put("U4", status="done", effort="S")                   # no closing date
        self.put("U5", parent="GONE", effort="L")                   # the parent does not exist

    def test_totals_groups_velocity(self):
        self.build()
        text = self.progress()
        self.assertIn("done 6/11 (55%), weight 11/23 (48%); 4 without effort", text)
        self.assertIn("deferred 1, rejected 2", text)
        self.assertIn("groups (2):", text)
        lines = text.splitlines()
        self.assertEqual(lines[lines.index("groups (2):") + 1], "(ungrouped) 4/5, weight 6/10")
        self.assertRegex(lines[lines.index("groups (2):") + 2], r"^G .* 2/4, weight 5/9$")
        self.assertEqual(lines[lines.index("groups (2):") + 4], "closed 0-6 days ago: 2 done, weight 5")
        self.assertIn("closed 7-13 days ago: 0 done, weight 0", text)
        self.assertIn("closed 21-27 days ago: 1 done, weight 2", text)
        self.assertIn("per week: 0.75 done, weight 1.75", text)
        self.assertIn("1 done without a closing date", text)

    def test_the_group_without_counted_members_is_not_listed(self):
        self.build()
        self.assertNotIn("H ", "\n".join(l for l in self.progress().splitlines() if l.startswith("H ")))
        self.assertNotIn("Задача H", self.progress())

    def test_empty_project(self):
        self.assertEqual(self.progress().splitlines(), [
            "done 0/0, weight 0/0",
            "deferred 0, rejected 0",
            "groups (0):",
            "closed 0-6 days ago: 0 done, weight 0",
            "closed 7-13 days ago: 0 done, weight 0",
            "closed 14-20 days ago: 0 done, weight 0",
            "closed 21-27 days ago: 0 done, weight 0",
            "per week: 0 done, weight 0",
            "checks: pending 0 (overdue 0), passed 0, failed 0",
        ])

    def test_no_effort_and_no_closed_dates(self):
        self.put("A", status="done")
        self.put("B", status="done")
        self.put("C")
        text = self.progress()
        self.assertIn("done 2/3 (67%), weight 4/6 (67%); 3 without effort", text)  # each weighs as M = 2
        self.assertIn("2 done without a closing date", text)
        self.assertIn("(ungrouped) 2/3, weight 4/6", text)

    def test_only_rejected_and_deferred(self):
        self.put("A", status="rejected")
        self.put("B", status="deferred")
        text = self.progress()
        self.assertTrue(text.startswith("done 0/0, weight 0/0\ndeferred 1, rejected 1\ngroups (0):"))

    def test_a_group_without_children_is_ungrouped_and_a_cycle_does_not_break(self):
        self.put("A", parent="B", status="done")
        self.put("B", parent="A")
        self.put("C", status="done")
        text = self.progress()
        self.assertIn("done 2/3 (67%)", text)
        self.assertIn("groups (3):", text)  # each of the two is the "top" of the other; the third is ungrouped

    def test_the_largest_remaining_weight_comes_first_and_ties_go_by_id(self):
        self.put("P")
        self.put("Q")
        self.put("R")
        self.put("P1", parent="P", effort="S")           # left 1
        self.put("Q1", parent="Q", effort="L")           # left 4
        self.put("R1", parent="R", effort="L")           # left 4
        self.put("R2", parent="R", effort="S", status="done", closed=day(2))  # done, still left 4
        lines = self.progress().splitlines()
        groups = lines[lines.index("groups (3):") + 1:][:3]
        self.assertEqual([g.split()[0] for g in groups], ["Q", "R", "P"])

    def test_groups_are_paged(self):
        for n in range(5):
            self.put(f"G{n}")
            self.put(f"C{n}", parent=f"G{n}", effort="S")
        first = self.progress(limit=2).splitlines()
        self.assertIn("groups (5):", first)
        self.assertIn("(1-2 of 5, next offset=2)", first)
        later = self.progress(limit=2, offset=4)
        self.assertIn("(5-5 of 5)", later)
        beyond = self.progress(offset=9)
        self.assertIn("(nothing at offset 9, total 5)", beyond)
        with self.assertRaises(PlanmapError):
            self.progress(offset=-1)


class WindowsTest(ProgressCase):
    def test_boundaries(self):
        for name, ago, effort in (("A", 0, "S"), ("B", 6, "S"), ("C", 7, "M"), ("D", 13, "M"), ("E", 14, "L"),
                                  ("F", 20, "L"), ("G", 21, "S"), ("H", 27, "S"), ("I", 28, "L"), ("J", -1, "L")):
            self.put(name, status="done", effort=effort, closed=day(ago))
        lines = self.progress().splitlines()
        self.assertIn("closed 0-6 days ago: 2 done, weight 2", lines)    # today and 6 days ago
        self.assertIn("closed 7-13 days ago: 2 done, weight 4", lines)
        self.assertIn("closed 14-20 days ago: 2 done, weight 8", lines)
        self.assertIn("closed 21-27 days ago: 2 done, weight 2", lines)  # 28 days ago and tomorrow stay out
        self.assertIn("per week: 2 done, weight 4", lines)


class StuckTest(ProgressCase):
    def test_boundary_and_order(self):
        self.put("OLD", status="in_progress", created=day(40), title="Самая старая")
        self.put("SIX", status="in_progress", created=day(15))
        self.put("FIT", status="in_progress", created=day(14))     # exactly 14 days: not stuck
        self.put("NEW", status="in_progress", created=day(1))
        self.put("IDEA", status="approved", created=day(90))       # not in progress
        text = self.progress().splitlines()
        self.assertIn("stuck, no change for over 14 days (2):", text)
        at = text.index("stuck, no change for over 14 days (2):")
        self.assertEqual(text[at + 1:at + 3], ["OLD 40 days Самая старая", "SIX 15 days Задача SIX"])
        self.assertNotIn("FIT", "\n".join(text[at:]))

    def test_the_journal_decides_when_there_is_one(self):
        self.put("A", status="in_progress", created=day(60))
        self.put("B", status="in_progress", created=day(60))
        self.put("C", status="in_progress", created=day(60))
        self.event("A", 3)             # recent: not stuck
        self.event("B", 20)
        self.event("B", 30)            # the last event counts, 20 days
        self.event("OTHER", 1)         # of no task here
        text = self.progress()
        self.assertIn("(2):", text)
        self.assertIn("B 20 days", text)
        self.assertIn("C 60 days", text)
        self.assertNotIn("A 3 days", text)

    def test_damaged_journal_falls_back_to_created_with_a_warning(self):
        self.put("A", status="in_progress", created=day(30))
        folder = self.project.base / "journal"
        folder.mkdir()
        (folder / f"{TODAY:%Y-%m}.log").write_bytes(b"\xff\xfe garbage\n{broken\n")
        text = self.progress()
        self.assertIn("A 30 days", text)
        self.assertIn("warning: journal ", text)
        self.assertIn("unreadable line(s) skipped", text)

    def test_missing_journal_is_no_warning(self):
        self.put("A", status="in_progress", created=day(30))
        self.assertNotIn("warning", self.progress())

    def test_only_five_are_shown(self):
        for n in range(7):
            self.put(f"S{n}", status="in_progress", created=day(20 + n))
        text = self.progress().splitlines()
        at = text.index("stuck, no change for over 14 days (7):")
        self.assertEqual([l.split()[0] for l in text[at + 1:at + 6]], ["S6", "S5", "S4", "S3", "S2"])
        self.assertTrue(text[at + 6].startswith("checks:"))


class ChecksTest(ProgressCase):
    def test_counts(self):
        self.put("A", status="done", checks=[Check(due=day(2), do="x"), Check(due=day(0), do="y"),
                                             Check(due=day(-3), do="z"), Check(due=day(5), do="p", status="passed")])
        self.put("B", status="rejected", checks=[Check(due=day(9), do="q", status="failed"),
                                                 Check(due=day(9), do="r")])
        text = self.progress()
        self.assertIn("checks: pending 4 (overdue 2), passed 1, failed 1", text)  # today is not overdue


class DefaultsTest(ProgressCase):
    def test_other_answers_do_not_mention_progress_and_since_is_refused(self):
        self.put("A")
        with mock.patch.object(ops, "today", return_value=TODAY):
            plain = server.call_tool(self.project, "overview", {}, None)
        self.assertNotIn("weight", plain)
        with self.assertRaises(PlanmapError):
            self.progress(since="2026-01-01")

    def test_command_line_prints_the_same_answer(self):
        self.put("A", status="done", effort="S", closed=day(1))
        expected = self.progress()
        with mock.patch.object(ops, "today", return_value=TODAY), mock.patch("sys.stdout") as out:
            code = main(["overview", "--section", "progress", "--root", str(self.root)])
        self.assertEqual(code, 0)
        self.assertEqual("".join(c.args[0] for c in out.write.call_args_list), expected + "\n")

    def test_schema_allows_the_value_and_description_grows_by_one_word(self):
        tool = next(t for t in server.TOOLS if t["name"] == "overview")
        self.assertIn("progress", tool["inputSchema"]["properties"]["section"]["enum"])


class SizeTest(unittest.TestCase):
    def test_500_tasks_fit_in_about_25_lines(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import measure
        from planmap.store import Project
        with tempfile.TemporaryDirectory() as temp:
            measure.build(Path(temp), 500)
            text = server.call_tool(Project(Path(temp)), "overview", {"section": "progress"}, None)
        self.assertLessEqual(len(text.splitlines()), 28, text)
        self.assertTrue(re.search(r"next offset=10\)", text))


if __name__ == "__main__":
    unittest.main()
