"""Places of tasks and checks, handing a task over for review, and when a replaced value is
worth a warning. All task data here is invented."""

import datetime as dt
import unittest
from unittest import mock

from tests.helpers import BothWays
from tests.test_shared import Copies

from planmap import journal, ops
from planmap.model import Check

SOON = (ops.today() + dt.timedelta(days=30)).isoformat()
PAST = (ops.today() - dt.timedelta(days=30)).isoformat()


class PlaceFieldTest(BothWays):
    def test_of_a_task(self):
        self.ok("add", "Invented installer", "--id", "A-1", "--place", "Windows")
        self.mcp("add", title="Another page", id="A-2", place="my phone")
        self.assertIn("\nplace: Windows\n", self.text("A-1"))
        self.assertIn("place: Windows", self.mcp("get", id="A-1").splitlines())
        self.assertIn("place: my phone", self.ok("get", "A-2").splitlines())
        self.mcp("update", id="A-1", status="approved")
        self.mcp("update", id="A-2", status="approved")
        answer = self.mcp("next")
        self.assertIn("A-1 place=Windows Invented installer", answer)
        self.assertIn('A-2 place="my phone" Another page', answer)
        self.mcp("update", id="A-1", place="")
        self.ok("update", "A-2", "--place", "")
        for name in ("A-1", "A-2"):
            self.assertNotIn("place", self.text(name))

    def test_of_checks(self):
        self.mcp("add", title="Invented page", id="A-1", checks=[
            {"due": PAST, "do": "Open it", "place": "phone"}, {"due": PAST, "do": "Count"}])
        self.ok("add", "Other thing", "--id", "A-2", "--checks", PAST, "Count", "", "--checks-at", "phone", PAST,
                "Open it", "It opens", "--checks", PAST, "Close it", "")
        self.assertEqual([c.place for c in self.task("A-1").checks], ["phone", None])
        self.assertEqual([(c.do, c.expect, c.place) for c in self.task("A-2").checks],
                         [("Count", None, None), ("Open it", "It opens", "phone"), ("Close it", None, None)])
        self.assertIn("    status: pending\n    place: phone\n", self.text("A-2"))
        self.mcp("update", id="A-1", add_checks=[{"due": SOON, "do": "Print", "place": "user"}])
        self.ok("update", "A-2", "--add-checks-at", "user", SOON, "Print", "")
        for answer, number in ((self.ok("get", "A-1"), 3), (self.mcp("get", id="A-2"), 4)):
            self.assertIn(f"  #{number} {SOON} pending place=user: Print", answer.splitlines())
        self.assertIn(f"A-1 #1 {PAST} overdue place=phone: Open it", self.mcp("next"))

    def test_of_an_existing_check(self):
        self.put("A-1", checks=[Check(due=PAST, do="Open"), Check(due=PAST, do="Print")])
        self.mcp("update", id="A-1", check={"n": 1, "place": "windows"})
        self.ok("update", "A-1", "--check-place", "2", "phone")
        self.assertEqual([(c.place, c.status) for c in self.task("A-1").checks],
                         [("windows", "pending"), ("phone", "pending")])
        self.mcp("update", id="A-1", check={"n": 1, "place": "", "status": "passed"})
        self.ok("update", "A-1", "--check", "2", "failed", "--check-place", "2", "user")
        self.assertEqual([(c.place, c.status) for c in self.task("A-1").checks],
                         [(None, "passed"), ("user", "failed")])
        shown = [event.changes["checks"][1] for event in journal.read(self.project).events]
        self.assertEqual(shown, ["#1 place -→windows", "#2 place -→phone", "#1 pending→passed, #1 place windows→-",
                                 "#2 pending→failed, #2 place phone→user"])

    def test_refusals(self):
        self.put("A-1", checks=[Check(due=PAST, do="Open")])
        before = self.path("A-1").read_bytes()
        self.assertIn("check needs a status or a place", self.mcp("update", id="A-1", check={"n": 1}, failed=True))
        self.assertIn("up to 40 characters", self.mcp("update", id="A-1", place="x" * 41, failed=True))
        self.assertIn("up to 40 characters", self.refused("update", "A-1", "--check-place", "1", "x" * 41))
        self.assertIn("there is no #2", self.refused("update", "A-1", "--check-place", "2", "phone"))
        self.assertIn("one check per command", self.refused(
            "update", "A-1", "--check", "1", "passed", "--check-place", "2", "phone"))
        self.assertIn("place contains the forbidden character", self.mcp("update", id="A-1", place="a\x1bb", failed=True))
        self.assertIn("place must name a place", self.mcp("next", place=" ", failed=True))
        self.assertIn("place must name a place", self.refused("next", "--place", ""))
        self.assertEqual(self.path("A-1").read_bytes(), before)

    def test_a_value_written_by_hand_of_another_kind(self):
        for line in ("place: [windows, phone]", "place: " + "x" * 41, "place:\n  - windows", "place: a\nplace: b"):
            with self.subTest(line):
                self.put("A-1")
                self.add_lines("A-1", line)
                self.assertIn("warning: A-1: 'place' cannot be used and is kept as written", self.ok("validate"))
                self.mcp("update", id="A-1", value=2)
                self.assertIn(f"\n{line}\n---\n", self.text("A-1"))
                self.path("A-1").unlink()

    def test_the_same_in_a_check(self):
        self.put("A-1", checks=[Check(due=PAST, do="Open", extra=[("place", "[windows, phone]"), ("by", "x")])])
        self.assertIn("warning: A-1: 'place' of check #1 cannot be used and is kept as written: "
                      "place must be one short label, not a list", self.ok("validate"))
        self.mcp("update", id="A-1", value=2)
        self.assertIn("\n    place: [windows, phone]\n    by: x\n", self.text("A-1"))
        self.mcp("update", id="A-1", check={"n": 1, "place": "phone"})
        self.assertIn("\n    place: phone\n    by: x\n", self.text("A-1"))
        self.assertIn("warnings: 0", self.ok("validate"))

    def test_a_title_like_the_note(self):
        self.put("A-1", title="place=windows is a word", status="approved")
        self.assertIn('A-1 "place=windows is a word"', self.mcp("next"))


class PlaceFilterTest(BothWays):
    def setUp(self):
        super().setUp()
        self.put("W-1", title="Installer", status="done", place="windows", checks=[
            Check(due=SOON, do="Update it"), Check(due=PAST, do="Install it"),
            Check(due=PAST, do="On a phone", place="phone"), Check(due=PAST, do="Done", status="passed")])
        self.put("N-1", title="Page", status="done", checks=[
            Check(due=SOON, do="Open", place="Windows"), Check(due=PAST, do="Elsewhere")])
        self.put("R-1", title="Ready there", status="approved", place="WINDOWS")
        self.put("R-2", title="Ready here", status="approved")
        self.put("I-1", title="Idea there", place="windows", origin="user")
        self.put("P-1", title="Going on", status="in_progress", place="windows")
        self.put("A-1", title="Awaited", status="approved", place="windows", waits="a signature")

    def test_every_section(self):
        expected = ["checks to do (3):",
                    f"W-1 #2 {PAST} overdue place=windows: Install it",
                    f"N-1 #1 {SOON} later place=Windows: Open",
                    f"W-1 #1 {SOON} later place=windows: Update it",
                    "in progress (1):", "P-1 place=windows Going on",
                    "waiting (1):", "A-1 approved place=windows Awaited — a signature",
                    "ready (1):", "R-1 place=WINDOWS Ready there",
                    "ideas to decide (1):", "I-1 2026-01-01 asked by user place=windows Idea there"]
        self.assertEqual(self.mcp("next", place="Windows").splitlines(), expected)
        self.assertEqual(self.ok("next", "--place", "windows").splitlines(), expected)

    def test_a_check_with_its_own_place(self):
        self.assertEqual(self.mcp("next", place="phone", section="checks").splitlines(),
                         ["checks to do (1):", f"W-1 #3 {PAST} overdue place=phone: On a phone", "(1-1 of 1)"])

    def test_paging_keeps_the_place(self):
        answer = self.mcp("next", place="windows", section="checks", limit=1, offset=1)
        self.assertEqual(answer.splitlines()[1:], [f"N-1 #1 {SOON} later place=Windows: Open", "(2-2 of 3, next offset=2)"])
        self.assertIn("next `planmap next --section checks --place windows --offset 2`)", self.ok(
            "next", "--place", "windows", "--section", "checks", "--limit", "1", "--offset", "1"))
        self.assertIn("(+3: next section=checks place=windows offset=0)", self.mcp("next", place="windows", limit=1))

    def test_nothing_there(self):
        self.assertEqual(self.ok("next", "--place", "roof"),
                         "no ready tasks place=roof (approved but waiting: 0, ideas not approved: 0)\n")

    def test_without_the_filter_only_due_checks(self):
        answer = self.mcp("next", section="checks")
        self.assertNotIn("later", answer)
        self.assertIn("checks due (3):", answer)

    def test_search_looks_into_checks(self):
        self.put("S-1", title="Quiet", checks=[Check(due=SOON, do="Weigh the anchor", expect="Eleven kilograms")])
        self.assertIn("S-1", self.mcp("search", query="anchor"))
        self.assertIn("S-1", self.ok("search", "eleven kilograms"))


class ReviewTest(BothWays):
    def claimed(self, task_id="T-1"):
        return (self.root / ".planmap" / "claims" / task_id).exists()

    def take(self, actor="agent-a"):
        self.put("T-1", title="Export", status="approved")
        self.ok("update", "T-1", "--status", "in_progress", actor=actor)
        self.assertTrue(self.claimed())

    def test_the_holder_hands_over(self):
        for word in ("review", " Review"):
            self.take()
            answer = self.mcp("update", id="T-1", waits=word)
            self.assertIn("handed over for review: your claim is released", answer.splitlines())
            self.assertNotIn("warning", answer)
            self.assertFalse(self.claimed())
        self.take()
        self.assertIn("handed over for review", self.ok("update", "T-1", "--waits", "REVIEW", actor="agent-a"))
        self.assertFalse(self.claimed())

    def test_another_ones_claim_stays(self):
        self.take()
        answer = self.mcp("update", actor="agent-b", id="T-1", waits="review")
        self.assertIn("warning: T-1 is claimed by agent-a", answer)
        self.assertNotIn("handed over", answer)
        self.assertTrue(self.claimed())

    def test_a_named_claim_counts_more(self):
        self.take()
        answer = self.ok("update", "T-1", "--waits", "review", "--claim", "30", actor="agent-a")
        self.assertIn("claim: yours until", answer)
        self.assertTrue(self.claimed())

    def test_no_claim_is_taken_with_it(self):
        self.put("T-1", status="approved")
        self.mcp("update", id="T-1", status="in_progress", waits="review")
        self.assertFalse(self.claimed())
        self.mcp("add", title="Taken and finished", id="T-2", status="in_progress", waits="review")
        self.assertFalse(self.claimed("T-2"))

    def test_other_words_do_not_release(self):
        self.take()
        self.mcp("update", id="T-1", waits="review by the harbour office")
        self.assertTrue(self.claimed())

    def test_closing_clears_review_and_nothing_else(self):
        for status in ("done", "rejected"):
            self.put("T-1", status="in_progress", waits="Review")
            self.assertNotIn("warning", self.mcp("update", id="T-1", status=status))
            self.assertIsNone(self.task("T-1").waits)
            self.put("T-1", status="in_progress", waits="the deploy")
            self.ok("update", "T-1", "--status", status)
            self.assertEqual(self.task("T-1").waits, "the deploy")
        self.put("T-1", status="in_progress", waits="review")
        self.mcp("update", id="T-1", status="done", waits="review")  # said in so many words
        self.assertEqual(self.task("T-1").waits, "review")
        self.put("T-1", status="in_progress", waits="review")
        self.mcp("update", id="T-1", status="approved")
        self.assertEqual(self.task("T-1").waits, "review")

    def test_the_older_way_still_works(self):
        self.take()
        self.ok("update", "T-1", "--claim", "0", "--waits", "review", actor="agent-a")
        self.assertFalse(self.claimed())
        out = self.ok("update", "T-1", "--status", "done", "--waits", "", actor="agent-b")
        self.assertNotIn("warning", out)


class ReviewAcrossCopiesTest(Copies):
    def test_closing_what_another_copy_handed_over(self):
        self.take(self.a, actor="agent-a")
        self.ok(self.a, "update", "T-1", "--waits", "review", actor="agent-a")
        record = self.record(self.a)
        self.assertEqual((record.state, record.expires), ("in_progress", None))
        self.assertIn("warning: T-1 is in progress in another working copy",  # not merged here yet
                      self.ok(self.b, "update", "T-1", "--append", "A look.", actor="agent-b"))
        for name in ("T-1.md",):  # as after a merge
            (self.b / ".planmap/tasks" / name).write_bytes((self.a / ".planmap/tasks" / name).read_bytes())
        out = self.ok(self.b, "update", "T-1", "--status", "done", "--commit", "abc1234", actor="agent-b")
        self.assertNotIn("warning", out)


class ReplacedValueTest(BothWays):
    WARNING = 'warning: no rev given, replaced value "2"'

    def test_the_same_actor_is_not_warned(self):
        self.put("A-1")
        self.mcp("update", id="A-1", value=2)
        self.assertNotIn("warning", self.mcp("update", id="A-1", value=3))
        self.assertNotIn("warning", self.ok("update", "A-1", "--value", "4", actor="agent-a"))
        self.mcp("add", title="Added by the same", id="A-2", roi_reason="x" * 200)
        self.assertNotIn("warning", self.mcp("update", id="A-2", roi_reason="short"))  # the journal has it cut

    def test_another_unknown_or_unrecorded_one_is(self):
        self.put("A-1", value=2)
        self.assertIn(self.WARNING, self.mcp("update", id="A-1", value=3))  # no record of who wrote 2
        self.mcp("update", id="A-1", value=2)
        self.assertIn(self.WARNING, self.mcp("update", actor="agent-b", id="A-1", value=3))
        self.mcp("update", id="A-1", value=2)
        self.assertIn(self.WARNING, self.ok("update", "A-1", "--value", "3"))  # who acts is not known
        self.ok("update", "A-1", "--value", "2")
        self.assertIn(self.WARNING, self.ok("update", "A-1", "--value", "3"))
        self.mcp("update", id="A-1", value=2)
        self.mcp("update", actor="agent-b", id="A-1", title="Another field")
        self.assertNotIn(self.WARNING, self.mcp("update", id="A-1", value=3))  # each field has its own last change

    def test_a_value_changed_past_the_journal_is_warned_about(self):
        self.put("A-1")
        self.mcp("update", id="A-1", value=5)
        path = self.path("A-1")
        path.write_bytes(path.read_bytes().replace(b"value: 5", b"value: 2"))
        self.assertIn(self.WARNING, self.mcp("update", id="A-1", value=3))

    def test_a_cleared_wait_is_never_warned_about(self):
        self.put("A-1", waits="the deploy")
        self.assertNotIn("warning", self.mcp("update", actor="agent-b", id="A-1", waits=""))
        self.put("A-1", waits="the deploy")
        self.assertNotIn("warning", self.ok("update", "A-1", "--waits", ""))
        self.put("A-1", waits="the deploy")
        self.assertIn('replaced waits "the deploy"', self.mcp("update", id="A-1", waits="a decision"))

    def test_a_journal_that_cannot_be_read(self):
        self.put("A-1")
        self.mcp("update", id="A-1", value=2)
        (log,) = (self.root / ".planmap/journal").iterdir()
        log.write_bytes(b"\xff broken\n")
        self.assertIn(self.WARNING, self.mcp("update", id="A-1", value=3))

    def test_what_lies_before_an_unread_part_does_not_count(self):
        """A month over the reading limit is read from its end; a change may hide in the rest."""
        self.put("A-1")
        folder = self.project.subdir(journal.FOLDER, create=True)

        def line(value, when, record="A-1"):
            return journal.encode({"kind": "task", "id": record, "op": "update", "by": "agent-a", "body": False,
                                   "changes": {"value": [None, value]}}, when) + b"\n"

        old, new = (dt.datetime(2026, month, 1, tzinfo=dt.timezone.utc) for month in (1, 2))
        (folder / "2026-01.log").write_bytes(line("2", old))
        (folder / "2026-02.log").write_bytes(line("9", new, "B-1") * 3)
        self.assertEqual(journal.last_changes(self.project, "a-1", ["value"])["value"].by, "agent-a")
        with mock.patch.object(journal, "MAX_READ_BYTES", 150):
            self.assertEqual(journal.last_changes(self.project, "A-1", ["value"]), {})


if __name__ == "__main__":
    unittest.main()
