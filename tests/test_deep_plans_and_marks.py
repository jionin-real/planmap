"""Deep and looped plans, the mark `(elsewhere)`, `search` in `waits`, two faults of `import`.
All data is invented."""

import contextlib
import io
import re
import unittest

from tests.helpers import ProjectCase, git, store
from tests.test_shared import Copies
from tests.test_stray_characters import Project

from planmap import query, server
from planmap.cli import main
from planmap.graph import Graph
from planmap.model import Task

LIMIT_DIGITS = 5000


def mcp(case, root, name, **arguments):
    reply = server.Server(root).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                        "params": {"name": name, "arguments": arguments}})
    case.assertFalse(reply["result"]["isError"], reply)
    return reply["result"]["content"][0]["text"]


def graph(*tasks):
    snapshot = store.Snapshot(tasks={task.id.casefold(): task for task in tasks})
    return Graph(snapshot), snapshot.tasks


def task(task_id, status="approved", **fields):
    return Task(id=task_id, title=f"Invented {task_id}", status=status, **fields)


class ParentsTest(unittest.TestCase):
    def test_blockers_keep_their_order_and_count(self):
        view, tasks = graph(task("A", depends_on=["X", "Y"]), task("B", parent="A", depends_on=["Z", "x"]),
                            task("X", "idea"), task("Y", "done"), task("Z", "idea"))
        self.assertEqual(view.blockers(tasks["b"]), ["Z", "x"])
        self.assertEqual(view.blocker_summary(tasks["b"]), (2, ["Z", "x"]))
        self.assertEqual(view.unblocks(tasks["x"]), 2)
        self.assertEqual(view.unblocks(tasks["z"]), 1)

    def test_a_loop_of_parents_with_a_tail(self):
        view, tasks = graph(task("A", parent="B", depends_on=["GA"]), task("B", "deferred", parent="C"),
                            task("C", parent="A", depends_on=["GC", "GA"]), task("D", parent="C"))
        self.assertEqual(view.blockers(tasks["a"]), ["GA", "GC"])
        self.assertEqual(view.blockers(tasks["c"]), ["GC", "GA"])
        self.assertEqual(view.blockers(tasks["d"]), ["GC", "GA"])
        self.assertEqual(view.parked_by(tasks["a"]).id, "B")
        self.assertIsNone(view.parked_by(tasks["b"]))  # only itself is deferred
        self.assertEqual(view.topmost(tasks["a"]).id, "C")
        self.assertEqual(view.topmost(tasks["d"]).id, "B")

    def test_a_task_that_is_its_own_parent(self):
        view, tasks = graph(task("A", "rejected", parent="a", depends_on=["G"]))
        self.assertEqual(view.blockers(tasks["a"]), ["G"])
        self.assertIsNone(view.parked_by(tasks["a"]))
        self.assertIs(view.topmost(tasks["a"]), tasks["a"])
        self.assertEqual(view.cycles(), [["A", "A"]])

    def test_ten_thousand_levels_and_a_loop_that_long(self):
        count = 10000
        nested = [task("N0", "deferred", depends_on=["G"])]
        nested += [task(f"N{i}", parent=f"N{i - 1}") for i in range(1, count)]
        view, tasks = graph(*nested)
        deepest = tasks[f"n{count - 1}"]
        self.assertEqual(view.blockers(deepest), ["G"])
        self.assertEqual(view.parked_by(deepest).id, "N0")
        self.assertEqual(view.topmost(deepest).id, "N0")
        self.assertEqual(view.cycles(), [])
        ring = [task(f"R{i}", depends_on=[f"R{(i + 1) % count}"]) for i in range(count)]
        view, _ = graph(*ring)
        [cycle] = view.cycles()
        self.assertEqual(len(cycle), count + 1)
        loop = [task(f"P{i}", parent=f"P{(i + 1) % count}") for i in range(count)]
        view, _ = graph(*loop)
        self.assertEqual(len(view.cycles()), 1)

    def test_separate_cycles_of_one_tangle_are_still_both_shown(self):
        view, _ = graph(task("A", depends_on=["B"]), task("B", depends_on=["A", "C"]),
                        task("C", depends_on=["D", "B"]), task("D", depends_on=["C"]))
        self.assertEqual(view.cycles(), [["A", "B", "A"], ["C", "D", "C"]])


class WaitsSearchTest(ProjectCase):
    def test_command_line_and_mcp(self):
        self.put("A", title="Invented export", waits="after the quarterly freeze")
        self.put("B", title="Invented freeze", status="approved")
        expected = "B approved Invented freeze\nA idea Invented export\n(1-2 of 2)"  # a title match comes first
        self.assertEqual(mcp(self, self.root, "search", query="freeze"), expected)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["search", "quarterly", "--root", str(self.root)]), 0)
        self.assertEqual(out.getvalue(), "A idea Invented export\n(1-1 of 1)\n")


class ElsewhereMarkTest(Copies):
    TASKS = ("T-1", "T-2", "T-3", "T-4")

    def plan(self, root, tasks=None):
        super().plan(root)
        project = store.Project(root)
        found = project.load()
        changes = {"t-1": {"waits": "an invented event"}, "t-2": {"status": "done", "closed": "2026-01-02"},
                   "t-3": {"depends_on": ["T-1"]}, "t-4": {"status": "in_progress"}}
        for key, fields in changes.items():
            record = found.tasks[key]
            for name, value in fields.items():
                setattr(record, name, value)
            project.save(record)

    def setUp(self):
        super().setUp()
        self.take(self.a, "T-1")
        self.take(self.a, "T-4", "agent-a", "--force")
        # Done in this copy as well, but claimed in the other one.
        self.take(self.a, "T-2", "agent-a", "--force")

    def test_search_marks_and_next_does_not(self):
        expected = "T-1 approved (elsewhere) Invented work T-1"
        for answer in (self.ok(self.b, "search", "T-1"), mcp(self, self.b, "search", query="T-1")):
            self.assertEqual(answer.strip(), f"{expected}\n(1-1 of 1)")
        self.assertNotIn("(elsewhere)", self.ok(self.b, "next"))
        # The copy that holds the task sees its own mark only.
        self.assertNotIn("(elsewhere)", self.ok(self.a, "search", "T-1", actor="agent-a"))

    def test_overview_marks_every_line_of_the_task(self):
        for answer in (self.ok(self.b, "overview", actor="agent-b"), mcp(self, self.b, "overview")):
            lines = answer.split("\n")
            self.assertIn("(elsewhere) Invented work T-4", "\n".join(lines[1:3]))
            self.assertIn("T-1 approved blocks1 (elsewhere) Invented work T-1", lines)
            self.assertIn("T-1 approved (elsewhere) Invented work T-1 — an invented event", lines)
            self.assertIn("T-1 approved (elsewhere) Invented work T-1", lines)
            self.assertIn("T-2 2026-01-02 (elsewhere) Invented work T-2", lines)
            self.assertIn("T-3 approved blocked(T-1) Invented work T-3", lines)
        for section in ("waiting", "open", "done"):
            self.assertIn("(elsewhere)", mcp(self, self.b, "overview", section=section))

    def test_progress_marks_stuck_tasks(self):
        for answer in (self.ok(self.b, "overview", "--section", "progress"),
                       mcp(self, self.b, "overview", section="progress")):
            self.assertRegex(answer, r"(?m)^T-4 \d+ days \(elsewhere\) Invented work T-4$")

    def test_a_rejected_task(self):
        self.ok(self.b, "update", "T-3", "--status", "rejected")
        self.take(self.a, "T-3", "agent-a", "--force")  # a claim counts whatever the status here
        self.assertIn("T-3 (elsewhere) Invented work T-3", self.ok(self.b, "overview", "--section", "rejected"))

    def test_the_mark_takes_its_room_from_the_title(self):
        title = "Invented " + "very long title " * 8
        for root in (self.a, self.b):
            self.ok(root, "update", "T-3", "--title", title)
        plain = self.ok(self.b, "search", "T-3").split("\n")[0]
        self.take(self.a, "T-3", "agent-a", "--force")
        marked = self.ok(self.b, "search", "T-3").split("\n")[0]
        self.assertIn("(elsewhere)", marked)
        self.assertEqual(len(marked.replace(" approved", "")), len(plain.replace(" approved", "")))

    def test_a_title_that_starts_like_the_mark(self):
        for root in (self.a, self.b):
            project = store.Project(root)  # by file: the journal of an update would end "stuck"
            for key, title in (("t-3", "(elsewhere) invented"), ("t-4", "(elsewhere) stuck")):
                record = project.load().tasks[key]
                record.title = title
                project.save(record)
        self.assertIn('blocked(T-1) "(elsewhere) invented"', self.ok(self.b, "search", "T-3"))
        self.assertIn('days (elsewhere) "(elsewhere) stuck"', self.ok(self.b, "overview", "--section", "progress"))
        self.assertIn('days "(elsewhere) stuck"', self.ok(self.a, "overview", "--section", "progress"))

    def test_a_damaged_record_is_told(self):
        self.record_path(self.a, "T-1").write_text("broken\n", encoding="utf-8")
        for arguments in (("search", "T-1"), ("overview",), ("overview", "--section", "progress")):
            self.assertIn("WARNING: damaged record of another working copy skipped", self.ok(self.b, *arguments))


class ElsewhereMarkInRepliesTest(Project):
    def setUp(self):
        super().setUp()
        self.ran("add", "Draw the harbour map", "--id", "A", "--status", "approved")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "plan")
        self.other = self.base / "work/other"
        git(self.root, "worktree", "add", "-q", str(self.other), "-b", "other")
        done = self.cli(self.other, "update", "A", "--status", "in_progress")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_reply_of_update(self):
        out = self.ran("update", "A", "--value", "3")
        self.assertRegex(out, r"(?m)^updated A approved v3/\? \(elsewhere\) Draw the harbour map$")

    def test_similar_titles(self):
        out = self.ran("add", "Draw the harbour map", code=1)
        self.assertRegex(out, r"(?m)^A approved \(elsewhere\) Draw the harbour map$")

    def test_no_mark_without_another_copy(self):
        self.ran("update", "A", "--status", "in_progress", "--force")
        self.assertIsNone(re.search(r"\(elsewhere\) Draw", self.ran("update", "A", "--value", "2")))


class OutsideGitMarkTest(ProjectCase):
    def test_a_title_cannot_pretend(self):
        self.put("A", title="(elsewhere) invented")
        self.assertEqual(mcp(self, self.root, "search", query="invented"), 'A idea "(elsewhere) invented"\n(1-1 of 1)')


class ImportCase(ProjectCase):
    def run_import(self, text, *more):
        (self.root / "in.md").write_bytes(("<!-- planmap-import v1 -->\n\n" + text).encode("utf-8"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["import", str(self.root / "in.md"), "--root", str(self.root), *more])
        return code, out.getvalue()


# Every one-line field of the intermediate format: `{}` is where the forbidden character goes.
FIELDS = {
    "id": "## task: X-1{} | Invented\n",
    "new": "## task: new{} | Invented\n",
    "alias": "## task: @one{} | Invented\n",
    "title": "## task: X-1 | Invented{}\n",
    "status": "## task: X-1 | Invented\nstatus: done{}\n",
    "parent": "## task: X-1 | Invented\nparent: P-1{}\n",
    "depends_on": "## task: X-1 | Invented\ndepends_on: P-1{}\n",
    "depends_on, empty item": "## task: X-1 | Invented\ndepends_on: P-1, {}\n",
    "value": "## task: X-1 | Invented\nvalue: 3{}\n",
    "value, leading": "## task: X-1 | Invented\nvalue: {}3\n",
    "effort": "## task: X-1 | Invented\neffort: S{}\n",
    "roi_reason": "## task: X-1 | Invented\nroi_reason: because{}\n",
    "created": "## task: X-1 | Invented\ncreated: 2026-01-01{}\n",
    "closed": "## task: X-1 | Invented\nstatus: done\nclosed: 2026-01-01{}\n",
    "commit": "## task: X-1 | Invented\ncommit: abc1234{}\n",
    "waits": "## task: X-1 | Invented\nwaits: later{}\n",
    "waits, alone": "## task: X-1 | Invented\nwaits: {}\n",
    "check date": "## task: X-1 | Invented\ncheck: 2026-01-01{} | look | ok | passed\n",
    "check do": "## task: X-1 | Invented\ncheck: 2026-01-01 | look{} | ok | passed\n",
    "check expect": "## task: X-1 | Invented\ncheck: 2026-01-01 | look | ok{} | passed\n",
    "check status": "## task: X-1 | Invented\ncheck: 2026-01-01 | look | ok | passed{}\n",
    "source lines": "## task: X-1 | Invented\nsource: plan.txt:1{}\n",
    "source quoted": "## task: X-1 | Invented\nsource: \"plan.txt:1{}\"\n",
    "source after quote": "## task: X-1 | Invented\nsource: \"plan.txt:1\"{}\n",
    "source commit": "## task: X-1 | Invented\nsource: commit:1234{}\n",
    "source, alone": "## task: X-1 | Invented\nsource: {}\n",
    "decision date": "## decision: X-1 | Invented\ndate: 2026-01-01{}\n\nBecause.\n",
}
FORBIDDEN = "\x0b\x0c\x1c\x1d\x1e\x1f\x85"  # str.strip() takes all of them for spaces
SPACES = "\t \u00a0\u1680\u2000\u200a\u2028\u2029\u202f\u205f\u3000"


class ImportTrailingControlTest(ImportCase):
    def test_every_field_refuses_its_record(self):
        self.put("P-1")
        for name, text in FIELDS.items():
            for char in FORBIDDEN:
                with self.subTest(field=name, char=f"U+{ord(char):04X}"):
                    code, out = self.run_import(text.format(char), "--write")
                    self.assertEqual(code, 1, out)
                    self.assertIn("  with errors: 1\n", out)
                    self.assertIn("With errors, not written (1):" if "Nothing written" not in out
                                  else "With errors, will not be written (1):", out)
                    self.assertIn("\n  line 3: ", out)
                    self.assertIn("Nothing written", out)
        self.assertEqual(self.project.load().names, {"p-1"})

    def test_the_message_is_that_of_the_same_character_in_the_middle(self):
        for field in ("roi_reason", "waits", "commit", "value"):
            with self.subTest(field=field):
                _, middle = self.run_import(f"## task: X-1 | Invented\n{field}: 3\x1f4\n")
                _, end = self.run_import(f"## task: X-1 | Invented\n{field}: 34\x1f\n")
                message = (f"line 3: X-1 Invented: {field} contains the forbidden character "
                           "U+001F (control character)")
                self.assertIn(message, middle)
                self.assertIn(message, end)

    def test_spaces_are_still_trimmed(self):
        text = (f"## task: {SPACES}X-1{SPACES} | {SPACES}Invented{SPACES}\n"
                f"status: done{SPACES}\nvalue: {SPACES}3{SPACES}\nwaits: {SPACES}later{SPACES}\n"
                f"check: 2026-01-01{SPACES}|{SPACES}look{SPACES}| ok |{SPACES}passed{SPACES}\n")
        code, out = self.run_import(text, "--write")
        self.assertEqual(code, 0, out)
        record = self.project.load().task("X-1")
        self.assertEqual((record.title, record.status, record.value, record.waits), ("Invented", "done", 3, "later"))
        self.assertEqual((record.checks[0].do, record.checks[0].status), ("look", "passed"))


class ImportHugeLineNumberTest(ImportCase):
    def source(self, written):
        (self.root / "plan.txt").write_text("one\ntwo\n", encoding="utf-8")
        return self.run_import(f"## task: X-1 | Invented\nsource: {written}\n",
                               "--source", str(self.root / "plan.txt"))

    def test_thousands_of_digits_fail_their_record(self):
        huge = "1" * LIMIT_DIGITS
        for written in (f"plan.txt:{huge}", f"plan.txt:1-{huge}", huge, f"plan.txt:{'1' * 10}"):
            with self.subTest(written=written[:20]):
                code, out = self.source(written)
                self.assertEqual(code, 1, out[-500:])
                self.assertIn("line 4: source: a line number of ", out)
                self.assertNotIn("Traceback", out)
                self.assertLess(len(out), 2000)

    def test_leading_zeros_and_nine_digits_are_read_as_before(self):
        code, out = self.source(f"plan.txt:{'0' * LIMIT_DIGITS}2")
        self.assertEqual(code, 0, out)
        self.assertIn("Tasks to be marked assumed: 0", out)
        code, out = self.source("plan.txt:999999999")
        self.assertEqual(code, 0, out)
        self.assertIn("plan.txt:999999999: no such lines, the file has 2", out)


if __name__ == "__main__":
    unittest.main()
