"""Ideas that wait for the user, what a closed task unblocks, and the progress of parents.
All task data here is invented."""

import unittest

from tests.helpers import BothWays

from planmap import journal, model
from planmap.model import Check


def block(answer, heading):
    """The lines of one section of `next`."""
    lines = answer.splitlines()
    start = next((n for n, line in enumerate(lines) if line.startswith(f"{heading} (")), None)
    if start is None:
        return []
    found = []
    for line in lines[start + 1:]:
        if line.endswith("):") or line.startswith(("(", "no ready")):
            break
        found.append(line)
    return found


class OriginTest(BothWays):
    def test_set_shown_and_cleared(self):
        self.ok("add", "Invented tide alarm", "--id", "A-1", "--origin", "user")
        self.mcp("add", title="Another moon phase", id="A-2", origin="agent")
        self.assertIn("\ncreated: ", self.text("A-1"))
        self.assertIn("\norigin: user\nclosed:", self.text("A-1"))
        self.assertIn("origin: user", self.mcp("get", id="A-1").splitlines())
        self.assertIn("origin: agent", self.ok("get", "A-2").splitlines())
        self.mcp("update", id="A-1", origin="")
        self.ok("update", "A-2", "--origin", "")
        for name in ("A-1", "A-2"):
            self.assertNotIn("origin", self.text(name))

    def test_other_values_are_refused(self):
        self.put("A-1")
        before = self.path("A-1").read_bytes()
        self.assertIn("origin must be one of user, agent", self.mcp("update", id="A-1", origin="boss", failed=True))
        self.assertIn("origin must be one of user, agent", self.refused("update", "A-1", "--origin", "boss"))
        self.assertIn("a decision takes only", self.refused(
            "add", "No fax", "--kind", "decision", "--description", "why", "--origin", "user"))
        self.assertEqual(self.path("A-1").read_bytes(), before)

    def test_journal_and_replacement_warning(self):
        self.put("A-1", origin="agent")
        answer = self.mcp("update", id="A-1", origin="user")
        self.assertIn('warning: no rev given, replaced origin "agent"', answer)
        self.assertEqual(journal.read(self.project).events[-1].changes, {"origin": ["agent", "user"]})
        self.assertIn("origin agent→user", self.ok("overview", "--section", "changes"))

    def test_a_value_written_by_hand_of_another_kind(self):
        for lines in ("origin: boss", "origin:\n  - user\n  - agent", "origin: user\norigin: agent",
                      "origin: [user]", 'origin: "us'):
            with self.subTest(lines):
                self.put("A-1", title="Kept")
                self.add_lines("A-1", lines)
                self.assertIn(lines, self.ok("get", "A-1"))
                out = self.ok("validate")
                self.assertIn("warning: A-1: 'origin' cannot be used and is kept as written: ", out)
                self.assertIn("errors: 0", out)
                self.mcp("update", id="A-1", value=3)
                self.assertIn(f"\n{lines}\n---\n", self.text("A-1"))
                answer = self.mcp("update", id="A-1", origin="user")  # a value takes the place of the lines
                self.assertIn("warning: no rev given, replaced origin ", answer)
                text = self.text("A-1")
                self.assertEqual(text.count("origin:"), 1)
                self.assertEqual(self.task("A-1").origin, "user")
                self.assertIn("warnings: 0", self.ok("validate"))
                self.path("A-1").unlink()

    def test_other_unknown_lines_stay_when_the_value_is_replaced(self):
        self.put("A-1")
        self.add_lines("A-1", "note: one\norigin: boss\n# a remark\ntags:\n  - sea")
        self.mcp("update", id="A-1", origin="")
        self.assertIn("\nnote: one\n# a remark\ntags:\n  - sea\n---\n", self.text("A-1"))


class IdeasTest(BothWays):
    def ids(self, answer):
        return [line.split()[0] for line in block(answer, "ideas to decide")]

    def test_which_ideas_and_in_what_order(self):
        self.put("LOW", value=3, effort="S")
        self.put("GOOD", value=4, effort="M")
        self.put("BEST", value=5, effort="S")
        self.put("ASKED", origin="user")
        self.put("ASKED-2", origin="user", value=2, effort="S")
        self.put("AGENT", origin="agent", value=1)
        self.put("OPEN", status="approved")
        self.put("BLOCKED", origin="user", depends_on=["OPEN"])
        self.put("WAITS", origin="user", waits="a decision")
        self.put("LATER", status="deferred")
        self.put("PARKED", origin="user", parent="LATER")
        self.put("GUESS", origin="user", basis="assumed")
        self.put("DONE", origin="user", status="done")
        for answer in (self.mcp("next", section="ideas"), self.ok("next", "--section", "ideas")):
            self.assertEqual(self.ids(answer), ["ASKED-2", "ASKED", "BEST", "GOOD"])
            self.assertTrue(answer.startswith("ideas to decide (4):\n"))

    def test_the_line(self):
        self.put("A-1", title="Tide alarm", origin="user", value=4, effort="S", parent="P-1")
        self.put("A-2", title="Asked by user, they say", value=5, created=None)
        self.put("A-3", title="asked by user already", value=5)
        self.put("P-1", title="children 7/7 of a club")
        self.assertEqual(block(self.mcp("next"), "ideas to decide"), [
            "A-1 v4/S 2026-01-01 asked by user Tide alarm [P-1]",
            "A-2 v5/? Asked by user, they say",
            'A-3 v5/? 2026-01-01 "asked by user already"'])
        self.assertIn('P-1 idea "children 7/7 of a club"', self.ok("search", "club"))

    def test_ready_tasks_are_not_pushed_out(self):
        for n in range(20):
            self.put(f"I-{n:02}", origin="user")
        for n in range(9):
            self.put(f"R-{n:02}", status="approved")
        answer = self.mcp("next")
        self.assertEqual(len(block(answer, "ready")), 9)
        self.assertEqual(self.ids(answer), ["I-00"])
        self.assertIn("(+19: next section=ideas offset=1)", answer)
        self.assertIn("(+19: next `planmap next --section ideas --offset 1`)", self.ok("next"))
        self.assertNotIn("ideas to decide", self.mcp("next", offset=2))
        for n in range(9):
            self.path(f"R-{n:02}").unlink()
        answer = self.mcp("next")
        self.assertEqual(self.ids(answer), ["I-00", "I-01", "I-02"])  # as large as the other sections
        self.assertIn("no ready tasks (approved but waiting: 0, ideas not approved: 20)", answer)

    def test_a_backlog_of_every_kind_still_shows_all(self):
        for n in range(5):
            self.put(f"C-{n}", status="done", checks=[Check(due="2026-01-01", do="Look")])
            self.put(f"P-{n}", status="in_progress")
            self.put(f"W-{n}", status="approved", waits="the deploy")
            self.put(f"R-{n}", status="approved")
            self.put(f"I-{n}", origin="user")
        answer = self.mcp("next")
        for heading in ("checks due", "in progress", "waiting", "ready", "ideas to decide"):
            self.assertTrue(block(answer, heading), heading)
        self.assertEqual(sum(len(block(answer, h)) for h in (
            "checks due", "in progress", "waiting", "ready", "ideas to decide")), 10)


class UnblockedTest(BothWays):
    def test_an_idea_and_a_task(self):
        self.put("A-1", status="in_progress")
        self.put("B-1", status="idea", depends_on=["A-1"])
        self.put("B-2", status="approved", depends_on=["A-1"], value=5, effort="S")
        self.put("B-3", status="approved", depends_on=["A-1", "B-2"])  # one blocker is left
        self.put("B-4", status="done", depends_on=["A-1"])
        self.put("B-5", status="deferred", depends_on=["A-1"])
        answer = self.mcp("update", id="A-1", status="done")
        self.assertIn("unblocked: B-2, B-1 (idea)", answer.splitlines())
        self.mcp("update", id="A-1", status="approved")
        self.assertIn("unblocked: B-2, B-1 (idea)", self.ok("update", "A-1", "--status", "done").splitlines())
        self.assertNotIn("unblocked", self.ok("update", "A-1", "--status", "done"))  # nothing changed

    def test_inherited_from_a_parent_and_cut_at_five(self):
        self.put("A-1", status="in_progress")
        self.put("P-1", status="approved", depends_on=["A-1"])
        for n in range(7):
            self.put(f"K-{n}", status="approved", parent="P-1", value=5, effort="S")
        self.assertIn("unblocked: K-0, K-1, K-2, K-3, K-4 +3", self.mcp("update", id="A-1", status="done").splitlines())

    def test_only_done_unblocks(self):
        self.put("A-1", status="in_progress")
        self.put("B-1", depends_on=["A-1"])
        for status in ("rejected", "deferred", "approved"):
            self.assertNotIn("unblocked", self.mcp("update", id="A-1", status=status))


class StillIdeaTest(BothWays):
    MCP = "still an idea: if the user approved it, set status=approved"
    CLI = "still an idea: if the user approved it, run `planmap update A-1 --status approved`"

    def test_append_to_an_idea(self):
        self.put("A-1")
        self.assertIn(self.MCP, self.mcp("update", id="A-1", append="Agreed on two tones.").splitlines())
        self.assertIn(self.CLI, self.ok("update", "A-1", "--append", "And a pause.").splitlines())

    def test_not_otherwise(self):
        self.put("A-1")
        self.put("A-2", status="approved")
        self.assertNotIn("still an idea", self.mcp("update", id="A-1", value=3))
        self.assertNotIn("still an idea", self.mcp("update", id="A-2", append="Text."))
        self.assertNotIn("still an idea", self.mcp("update", id="A-1", append="Yes.", status="approved"))


class ParentTest(BothWays):
    def family(self, status="idea"):
        self.put("P-1", title="Almanac", status=status, value=1)
        self.put("K-1", status="done", parent="P-1")
        self.put("K-2", status="rejected", parent="P-1")
        self.put("K-3", status="approved", parent="P-1")

    def test_the_last_open_child(self):
        self.family()
        self.assertNotIn("P-1", block(self.mcp("next"), "ideas to decide"))
        answer = self.mcp("update", id="K-3", status="done")
        self.assertIn("all 3 children of P-1 are closed, it is still idea", answer.splitlines())
        self.assertEqual(block(self.mcp("next"), "ideas to decide"), ["P-1 v1/? 2026-01-01 children 3/3 Almanac"])
        self.assertNotIn("all 3 children", self.ok("update", "K-3", "--status", "rejected"))  # was closed already
        self.ok("update", "K-3", "--status", "approved")
        self.assertIn("all 3 children of P-1 are closed", self.ok("update", "K-3", "--status", "rejected"))

    def test_an_only_child(self):
        self.put("P-1", title="Almanac")
        self.put("K-1", status="approved", parent="P-1")
        text = "the only child of P-1 is closed, it is still idea"
        self.assertIn(text, self.mcp("update", id="K-1", status="done").splitlines())
        self.mcp("update", id="K-1", status="approved")
        self.assertIn(text, self.ok("update", "K-1", "--status", "rejected").splitlines())

    def test_a_closed_parent_or_another_open_child(self):
        self.family("done")
        self.assertNotIn("children of P-1", self.mcp("update", id="K-3", status="done"))
        self.put("P-1", status="approved")
        self.put("K-3", status="approved", parent="P-1")
        self.put("K-4", status="deferred", parent="P-1")
        self.assertNotIn("children of P-1", self.mcp("update", id="K-3", status="done"))

    def test_progress_in_get_and_next(self):
        self.family("approved")
        for answer in (self.mcp("get", id="P-1"), self.ok("get", "P-1")):
            self.assertIn("children 2/3: K-1(done), K-2(rejected), K-3(approved)", answer.splitlines())
        self.mcp("update", id="K-3", status="done")
        self.assertEqual(block(self.ok("next"), "ready"), ["P-1 v1/? children 3/3 Almanac"])
        self.mcp("update", id="P-1", status="in_progress")
        self.assertEqual(block(self.mcp("next"), "in progress"), ["P-1 v1/? children 3/3 (mine) Almanac"])
        self.mcp("update", id="P-1", waits="the printer", claim=0)
        self.assertIn("P-1 in_progress children 3/3 Almanac — the printer", self.mcp("next", section="waiting"))

    def test_a_long_title_gives_room(self):
        self.put("P-1", title="z" * 200, status="approved")
        self.put("K-1", status="done", parent="P-1")
        line = block(self.mcp("next"), "ready")[0]
        self.assertEqual(len(line), len("P-1 ") + 70)


class WrittenOnlyWhenSetTest(BothWays):
    def test_a_file_without_the_key_is_not_changed(self):
        task = self.put("A-1", body="Text")
        self.assertNotIn("origin", model.serialize_task(task))
        before = self.path("A-1").read_bytes()
        self.mcp("update", id="A-1", origin="")
        self.assertEqual(self.path("A-1").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
