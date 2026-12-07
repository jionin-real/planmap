"""`update` with `status` and `check` together; bad characters in imported fields. All data here is invented."""

import contextlib
import io
import os
import unittest
from unittest import mock

from tests.helpers import ProjectCase

from planmap import cli, journal, ops, server
from planmap.errors import PlanmapError
from planmap.model import Check

MARKER = "<!-- planmap-import v1 -->\n\n"
BAD = "\x1b"
REFUSED = "contains the forbidden character U+001B"


class CliCase(ProjectCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        environment = {k: v for k, v in os.environ.items() if k != ops.ACTOR_VARIABLE}
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.dict(os.environ, environment, clear=True):
            code = cli.main([*argv, "--root", str(self.root)])
        return code, out.getvalue(), err.getvalue()


class StatusAndCheckTest(CliCase):
    def checked(self, task_id, **fields):
        return self.put(task_id, checks=[Check(due="2026-12-20", do="Open the page")], **fields)

    def changes(self, task_id):
        """The fields of the journal's last change of the task."""
        events = journal.read(self.project).events
        return [event.changes for event in events if event.id == task_id][-1]

    def test_both_are_written_and_journaled(self):
        self.checked("API-1", status="in_progress")
        code, _, err = self.run_cli("update", "API-1", "--status", "done", "--check", "1", "passed")
        self.assertEqual((code, err), (0, ""))
        task = self.project.load().task("API-1")
        self.assertEqual((task.status, task.checks[0].status), ("done", "passed"))
        self.assertTrue(task.closed)
        changes = self.changes("API-1")
        self.assertEqual(list(changes["status"]), ["in_progress", "done"])
        self.assertEqual(list(changes["checks"]), [None, "#1 pending→passed"])

    def test_every_check_status_with_every_task_status(self):
        for number, status in enumerate(("approved", "in_progress", "deferred", "rejected", "done")):
            for mark in ("passed", "failed", "pending"):
                task_id = f"API-{number}-{mark}"
                self.checked(task_id)
                server.call_tool(self.project, "update",
                                 {"id": task_id, "status": status, "check": {"n": 1, "status": mark}})
                task = self.project.load().task(task_id)
                self.assertEqual((task.status, task.checks[0].status), (status, mark))

    def test_warnings_of_the_new_status(self):
        self.put("DEP-1", status="approved")
        self.checked("API-1", status="approved", depends_on=["DEP-1"], waits="the deploy")
        self.put("API-2", status="approved", parent="API-1")
        _, warnings = ops.update_task(self.project, "API-1", status="done",
                                      check={"n": 1, "status": "passed"})
        self.assertEqual(warnings, ["still blocked by DEP-1", "has unfinished child tasks",
                                    "still waits: the deploy"])

    def test_the_claim_is_taken_and_released(self):
        self.checked("API-1", status="approved")
        ops.update_task(self.project, "API-1", actor="ann", status="in_progress",
                        check={"n": 1, "status": "failed"})
        claim = self.root / ".planmap" / "claims" / "API-1"
        self.assertTrue(claim.exists())
        ops.update_task(self.project, "API-1", actor="ann", status="done", check={"n": 1, "status": "passed"})
        self.assertFalse(claim.exists())

    def test_a_bad_check_status_changes_nothing(self):
        self.checked("API-1", status="approved")
        with self.assertRaisesRegex(PlanmapError, "check status must be one of"):
            ops.update_task(self.project, "API-1", status="done", check={"n": 1, "status": "done"})
        self.assertEqual(self.project.load().task("API-1").status, "approved")


class ImportedLineFieldsTest(CliCase):
    def preview(self, text, *flags):
        path = self.root / "converted.md"
        path.write_text(MARKER + text, encoding="utf-8", newline="\n")
        return self.run_cli("import", str(path), *flags)

    def test_only_the_bad_records_are_refused(self):
        text = (f"## task: A-1 | Rate limiting\nroi_reason: fewer{BAD}errors\n\n"
                f"## task: A-2 | Retry queue\ncommit: abc{BAD}123\n\n"
                "## task: A-3 | Health page\nroi_reason: asked for twice\ncommit: abc1234\n")
        code, out, err = self.preview(text)
        self.assertEqual((code, err), (1, ""))
        self.assertIn("can be written: 1", out)
        self.assertIn("with errors: 2", out)
        self.assertIn(f"line 3: A-1 Rate limiting: roi_reason {REFUSED}", out)
        self.assertIn(f"line 6: A-2 Retry queue: commit {REFUSED}", out)

        code, out, err = self.preview(text, "--skip-invalid", "--write")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("Files written: 1.", out)
        self.assertEqual(list(self.project.load().tasks), ["a-3"])

    def test_every_one_line_value_names_itself(self):
        cases = {
            "title": f"## task: A-1 | Rate{BAD}limiting\n",
            "roi_reason": f"## task: A-1 | One\nroi_reason: a{BAD}b\n",
            "commit": f"## task: A-1 | One\ncommit: a{BAD}b\n",
            "waits": f"## task: A-1 | One\nwaits: a{BAD}b\n",
            "line 4: check do": f"## task: A-1 | One\ncheck: 2026-12-20 | a{BAD}b | shown\n",
            "line 4: check expect": f"## task: A-1 | One\ncheck: 2026-12-20 | Open | a{BAD}b\n",
        }
        for name, record in cases.items():
            with self.subTest(name):
                code, out, err = self.preview(record + "\n## task: B-1 | Other\n")
                self.assertEqual((code, err), (1, ""))
                self.assertIn("with errors: 1", out)
                self.assertIn("can be written: 1", out)
                self.assertIn(f"{name} {REFUSED}", out)

    def test_other_values_fail_their_record_alone(self):
        cases = {
            "line 4: check date": f"## task: A-1 | One\ncheck: 2026{BAD} | Open\n",
            "line 4: check status": f"## task: A-1 | One\ncheck: 2026-12-20 | Open | | pass{BAD}ed\n",
            "line 4: source": f"## task: A-1 | One\nsource: no{BAD}tes.md:1\n",
            "status": f"## task: A-1 | One\nstatus: do{BAD}ne\n",
            "value": f"## task: A-1 | One\nvalue: 3{BAD}4\n",
            "effort": f"## task: A-1 | One\neffort: S{BAD}M\n",
            "created": f"## task: A-1 | One\ncreated: 2026{BAD}\n\nText.\n",
            "closed": f"## task: A-1 | One\nstatus: done\nclosed: 2026{BAD}-01\n",
            "parent": f"## task: A-1 | One\nparent: B{BAD}1\n",
            "depends_on": f"## task: A-1 | One\ndepends_on: B{BAD}1\n",
            "date": f"## decision: D-1 | One\ndate: 2026{BAD}\n\nBecause.\n",
            "description": f"## decision: D-1 | One\ndate: 2026-12-01\n\nBe{BAD}cause.\n",
        }
        for name, record in cases.items():
            with self.subTest(name):
                code, out, err = self.preview(record + "\n## task: B-1 | Other\n")
                self.assertEqual((code, err), (1, ""))
                self.assertIn("with errors: 1", out)
                self.assertIn("can be written: 1", out)
                self.assertIn(name, out.split("With errors")[1])
                self.assertNotIn(BAD, out)

    def test_table_cells(self):
        path = self.root / "table.md"
        path.write_text(f"| ID | Title | roi_reason | commit |\n|---|---|---|---|\n"
                        f"| A-1 | One | a{BAD}b | |\n| A-2 | Two | | a{BAD}b |\n| A-3 | Three | fine | |\n",
                        encoding="utf-8", newline="\n")
        code, out, err = self.run_cli("import", str(path), "--skip-invalid", "--write")
        self.assertEqual((code, err), (1, ""))
        self.assertIn(f"roi_reason {REFUSED}", out)
        self.assertIn(f"commit {REFUSED}", out)
        self.assertEqual(list(self.project.load().tasks), ["a-3"])


if __name__ == "__main__":
    unittest.main()
