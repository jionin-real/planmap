"""The field `waits`: what a task waits for when there is no date. All task data here is invented."""

import contextlib
import io
import os
import unittest
from unittest import mock

from tests.helpers import ProjectCase

from planmap import cli, journal, model, ops, query, server
from planmap.errors import ParseError, PlanmapError
from planmap.model import Check, Task

TODAY = ops.today()


class WaitsCase(ProjectCase):
    def call(self, name, **arguments):
        return server.call_tool(self.project, name, arguments)

    def file(self, task_id):
        return (self.root / ".planmap" / "tasks" / f"{task_id}.md").read_bytes()

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        environment = {k: v for k, v in os.environ.items() if k != ops.ACTOR_VARIABLE}
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.dict(os.environ, environment, clear=True):
            code = cli.main([*argv, "--root", str(self.root)])
        return code, out.getvalue(), err.getvalue()


class FieldTest(WaitsCase):
    def test_written_only_when_not_empty(self):
        self.put("API-1")
        before = self.file("API-1")
        self.assertNotIn(b"waits", before)
        self.call("update", id="API-1", waits="")
        self.assertEqual(self.file("API-1"), before)
        self.call("update", id="API-1", waits="  a   decision on tiers ")
        self.assertIn(b"\nwaits: a decision on tiers\n", self.file("API-1"))
        self.call("update", id="API-1", waits="")
        self.assertEqual(self.file("API-1"), before)

    def test_round_trip_of_awkward_text(self):
        text = 'after: the "deploy" #2, [maybe]'
        self.call("add", title="Rate limiting", id="API-1", waits=text)
        self.assertEqual(self.project.load().task("API-1").waits, text)
        self.assertIn(f"waits: {text}", self.call("get", id="API-1").splitlines())

    def test_status_changes_leave_it_alone(self):
        self.put("API-1", waits="the deploy")
        for status in ("approved", "in_progress", "deferred", "rejected", "done", "idea"):
            self.call("update", id="API-1", status=status)
            self.assertEqual(self.project.load().task("API-1").waits, "the deploy")

    def test_forbidden_characters_and_line_breaks(self):
        self.put("API-1")
        before = self.file("API-1")
        for name, arguments in (("update", {"id": "API-1"}), ("add", {"title": "Export", "id": "API-2"})):
            with self.assertRaisesRegex(PlanmapError, "waits contains the forbidden character U\\+001B"):
                self.call(name, waits="a\x1bb", **arguments)
        self.assertEqual(self.file("API-1"), before)
        self.assertIsNone(self.project.load().task("API-2"))
        self.call("update", id="API-1", waits="one\ntwo")  # as other one-line fields: one space
        self.assertEqual(self.project.load().task("API-1").waits, "one two")
        text = model.serialize_task(Task(id="API-3", title="x", waits="y"))
        for bad in ('"a\\u001bb"', '"a\\nb"', '"a\\u202eb"'):
            with self.assertRaises(ParseError):
                model.parse_task(text.replace("waits: y", f"waits: {bad}"))

    def test_control_characters_never_reach_the_terminal(self):
        self.put("API-1", waits="x")
        path = self.root / ".planmap" / "tasks" / "API-1.md"
        path.write_bytes(path.read_bytes().replace(b"waits: x", b"waits: a\x1b[2Jb\x07"))
        for argv in (["next"], ["overview"], ["get", "API-1"], ["validate"]):
            _, out, err = self.run_cli(*argv)
            self.assertNotIn("\x1b", out + err, argv)
            self.assertNotIn("\x07", out + err, argv)

    def test_decisions_take_no_waits(self):
        with self.assertRaisesRegex(PlanmapError, "a decision takes only"):
            self.call("add", title="No services", kind="decision", description="why", waits="x")


class ReadyAndListsTest(WaitsCase):
    def test_not_ready_until_cleared(self):
        self.put("API-1", status="approved", waits="the deploy", title="Rate limiting")
        answer = self.call("next")
        self.assertNotIn("ready (", answer)
        self.assertIn("waiting (1):\nAPI-1 approved Rate limiting — the deploy\n", answer)
        self.assertIn("no ready tasks (approved but waiting: 1, ideas not approved: 0)", answer)
        self.assertEqual(self.call("next", section="waiting"),
                         "waiting (1):\nAPI-1 approved Rate limiting — the deploy\n(1-1 of 1)")
        self.call("update", id="API-1", waits="")
        answer = self.call("next")
        self.assertEqual(answer, "ready (1):\nAPI-1 Rate limiting")

    def test_children_and_dependants_are_not_affected(self):
        self.put("API-1", status="done", waits="the deploy")
        self.put("API-2", status="approved", depends_on=["API-1"])
        self.put("API-3", status="idea", waits="a decision")
        self.put("API-4", status="approved", parent="API-3")
        ready = self.call("next", section="ready")
        self.assertIn("API-2", ready)
        self.assertIn("API-4", ready)

    def test_which_statuses_are_listed_and_in_what_order(self):
        for task_id, status in (("A-1", "done"), ("A-2", "idea"), ("A-3", "approved"), ("A-4", "in_progress"),
                                ("A-5", "rejected"), ("A-6", "deferred"), ("A-0", "approved")):
            self.put(task_id, status=status, waits="an event")
        for answer in (self.call("next", section="waiting"), self.call("overview", section="waiting")):
            self.assertEqual([line.split()[0] for line in answer.splitlines()[1:-1]],
                             ["A-4", "A-0", "A-3", "A-2", "A-1"])

    def test_line_marks_quotes_and_clipping(self):
        self.put("A-1", status="approved", basis="assumed", title="assumed things " + "x" * 60, waits="y" * 90)
        self.put("A-2", status="idea", title="@dana review", waits="z")
        lines = self.call("next", section="waiting").splitlines()
        title = '"' + ("assumed things " + "x" * 60)[:query.NOTE_CHARS - len("assumed") - 4] + '…"'
        self.assertEqual(lines[1], f"A-1 approved assumed {title} — {'y' * (query.NOTE_CHARS - 1)}…")
        self.assertEqual(lines[2], 'A-2 idea "@dana review" — z')

    def test_overview_section_only_when_not_empty(self):
        self.put("A-1", status="approved")
        self.assertNotIn("## waiting", self.call("overview"))
        self.assertEqual(self.call("overview", section="waiting"), "waiting:\n(empty)")
        for n in range(2, 5):
            self.put(f"A-{n}", status="done", waits="the deploy")
        answer = self.call("overview", limit=2)
        self.assertIn("## waiting (3)\n", answer)
        self.assertIn("(+1: overview section=waiting offset=2)", answer)
        _, out, _ = self.run_cli("overview", "--limit", "2")
        self.assertIn("(+1: `planmap overview --section waiting --offset 2`)", out)

    def test_a_backlog_pushes_no_section_out(self):
        for n in range(30):
            self.put(f"C-{n:02}", status="done", checks=[Check(due="2026-01-01", do="Look")])
            self.put(f"P-{n:02}", status="in_progress")
            self.put(f"W-{n:02}", status="idea", waits="the deploy")
            self.put(f"R-{n:02}", status="approved")
        answer = self.call("next")
        for heading in ("checks due (30):", "in progress (30):", "waiting (30):", "ready (30):"):
            self.assertIn(heading, answer)
        shown = [line[0] for line in answer.splitlines() if line[:2] in ("C-", "P-", "W-", "R-")]
        self.assertEqual({name: shown.count(name) for name in "CPWR"}, {"C": 3, "P": 3, "W": 3, "R": 1})
        self.assertIn("(+27: next section=waiting offset=3)", answer)
        smallest = self.call("next", limit=1)
        self.assertIn("R-00", smallest)
        self.assertIn("(+30: next section=waiting offset=0)", smallest)
        self.assertNotIn("waiting (", self.call("next", offset=10))  # a later page holds ready tasks only


class WarningTest(WaitsCase):
    def test_done_with_waits_warns(self):
        self.put("A-1", status="in_progress", waits="the deploy")
        self.assertIn("warning: still waits: the deploy", self.call("update", id="A-1", status="done"))

    def test_done_that_sets_or_clears_does_not_warn(self):
        self.put("A-1", status="approved", waits="the deploy")
        self.put("A-2", status="approved")
        for answer in (self.call("update", id="A-1", status="done", waits=""),
                       self.call("update", id="A-2", status="done", waits="the deploy"),
                       self.call("update", id="A-1", status="done")):
            self.assertNotIn("still waits", answer)

    def test_replaced_without_rev(self):
        self.put("A-1")
        self.assertNotIn("warning", self.call("update", id="A-1", waits="first"))
        self.assertNotIn("warning", self.call("update", id="A-1", waits="first"))
        self.assertIn('warning: no rev given, replaced waits "first"', self.call("update", id="A-1", waits="second"))
        self.assertIn('warning: no rev given, replaced waits "second"', self.call("update", id="A-1", waits=""))
        self.call("update", id="A-1", waits="third")
        rev = self.project.load().task("A-1").rev
        self.assertNotIn("warning", self.call("update", id="A-1", waits="", rev=rev))


class CliAndJournalTest(WaitsCase):
    def test_command_line_sets_and_clears(self):
        self.assertEqual(self.run_cli("add", "Rate limiting", "--id", "A-1", "--waits", "the deploy")[0], 0)
        self.assertIn("A-1 idea Rate limiting — the deploy", self.run_cli("next", "--section", "waiting")[1])
        self.assertEqual(self.run_cli("update", "A-1", "--waits", "")[0], 0)
        self.assertIsNone(self.project.load().task("A-1").waits)

    def test_journal_records_before_and_after(self):
        self.call("add", title="Rate limiting", id="A-1", waits="the deploy")
        self.call("update", id="A-1", waits="x" * 200)
        self.call("update", id="A-1", waits="")
        changes = [event.changes["waits"] for event in journal.read(self.project).events]
        long = "x" * (journal.VALUE_CHARS - 1) + "…"
        self.assertEqual(changes, [[None, "the deploy"], ["the deploy", long], [long, None]])


class ImportTest(WaitsCase):
    def run_import(self, body):
        (self.root / "converted.md").write_text("<!-- planmap-import v1 -->\n\n" + body, encoding="utf-8")
        return self.run_cli("import", str(self.root / "converted.md"), "--write", "--skip-invalid")

    def test_written_and_a_repeated_line_is_an_error_of_the_record(self):
        code, out, _ = self.run_import(
            "## task: A-1 | Rate limiting\nstatus: done\nwaits: check after the deploy\n\n"
            "## task: A-2 | Export\nwaits: one\nwaits: two\n\n"
            "## task: A-3 | Theme\nwaits: a\x1bb\n")
        self.assertEqual(code, 1)
        self.assertIn("'waits' given twice", out)
        self.assertIn("waits contains the forbidden character U+001B", out)
        self.assertNotIn("\x1b", out)
        snapshot = self.project.load()
        self.assertEqual(snapshot.task("A-1").waits, "check after the deploy")
        self.assertEqual(sorted(snapshot.tasks), ["a-1"])

    def test_a_decision_does_not_take_it(self):
        _, out, _ = self.run_import("## decision: D-1 | No services\ndate: 2026-01-05\nwaits: x\n\nWhy.\n")
        self.assertIn("not a known field, kept in the description: waits: x", out)
        self.assertNotIn(b"\nwaits:", (self.root / ".planmap" / "decisions" / "D-1.md").read_bytes().split(b"\n---")[0])

    def test_tables_are_read_as_before(self):
        (self.root / "plan.md").write_text("| title | waits |\n|---|---|\n| Export | a decision |\n", encoding="utf-8")
        self.assertEqual(self.run_cli("import", str(self.root / "plan.md"), "--write")[0], 0)
        (task,) = self.project.load().tasks.values()
        self.assertIsNone(task.waits)
        self.assertIn("waits: a decision", task.body)


if __name__ == "__main__":
    unittest.main()
