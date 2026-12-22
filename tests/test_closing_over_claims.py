"""Closing a task over another holder's claim, the time of the holder's last change, the hint to
release a claim, and `--root` before the command. All data is invented."""

import contextlib
import datetime as dt
import io
import os
from pathlib import Path
from unittest import mock

from tests.helpers import ProjectCase, git, modern
from tests.test_shared import Copies

from planmap import connect, journal, model, ops, query, server
from planmap.cli import main

START = dt.datetime(2026, 6, 1, 12, 9, 30, tzinfo=dt.timezone.utc)


class Clock:
    """One time for claims and for the journal, moved by hand."""

    def __init__(self, case):
        self.now = START
        for target in ((model, "utc_now"), (journal, "now")):
            patcher = mock.patch.object(*target, lambda: self.now)
            patcher.start()
            case.addCleanup(patcher.stop)

    def advance(self, **delta):
        self.now += dt.timedelta(**delta)


class Cli(ProjectCase):
    def setUp(self):
        super().setUp()
        self.clock = Clock(self)

    def cli(self, *arguments, actor=None, root_first=False):
        out, err = io.StringIO(), io.StringIO()
        env = {"PLANMAP_ACTOR": actor} if actor else {}
        where = ["--root", str(self.root)]
        argv = [*where, *arguments] if root_first else [*arguments, *where]
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(argv)
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def ok(self, *arguments, actor=None):
        code, out, err = self.cli(*arguments, actor=actor)
        self.assertEqual(code, 0, out + err)
        return out

    def refused(self, *arguments, actor=None):
        code, out, err = self.cli(*arguments, actor=actor)
        self.assertEqual(code, 2, out + err)
        return err

    def claim_path(self, task_id):
        return self.root / ".planmap" / "claims" / task_id

    def holder(self, task_id):
        path = self.claim_path(task_id)
        return path.read_text(encoding="utf-8").split("\n")[0].split(": ", 1)[1] if path.exists() else None


class ReviewerClosesTest(Cli):
    """The chat that took the task reports; another one, reviewing, closes it."""

    def setUp(self):
        super().setUp()
        self.put("T-1", title="Invented export", status="approved")
        self.ok("update", "T-1", "--status", "in_progress", actor="agent-a")
        self.clock.advance(minutes=20)
        self.ok("update", "T-1", "--append", "Report: done in the branch.", actor="agent-a")
        self.clock.advance(hours=1, minutes=40)

    def test_done_with_commit_passes_without_force(self):
        out = self.ok("update", "T-1", "--status", "done", "--commit", "abc1234", actor="agent-b")
        self.assertIn("updated T-1 done", out)
        self.assertIn("warning: released the claim of agent-a, held until 2026-06-01T16:09:30Z "
                      "(last change by agent-a at 12:29Z, 1 h 40 min ago)", out)
        self.assertFalse(self.claim_path("T-1").exists())
        task = self.project.load().task("T-1")
        self.assertEqual((task.status, task.commit, task.closed_by), ("done", "abc1234", "agent-b"))

    def test_rejected_passes_too(self):
        out = self.ok("update", "T-1", "--status", "rejected", actor="agent-b")
        self.assertIn("warning: released the claim of agent-a", out)
        self.assertFalse(self.claim_path("T-1").exists())

    def test_taking_it_or_other_statuses_still_need_force(self):
        for arguments in (("--status", "in_progress"), ("--status", "approved"), ("--status", "idea"),
                          ("--status", "deferred"), ("--claim", "30"), ("--claim", "0")):
            with self.subTest(arguments):
                error = self.refused("update", "T-1", *arguments, actor="agent-b")
                self.assertEqual(error, "error: T-1 is claimed by agent-a until 2026-06-01T16:09:30Z "
                                        "(last change by agent-a at 12:29Z, 1 h 40 min ago); "
                                        "nothing changed, --force overrides\n")
                self.assertEqual(self.holder("T-1"), "agent-a")
                self.assertEqual(self.project.load().task("T-1").status, "in_progress")

    def test_with_force_as_before(self):
        out = self.ok("update", "T-1", "--status", "done", "--force", actor="agent-b")
        self.assertIn("warning: claim taken from agent-a (last change by agent-a at 12:29Z", out)
        self.assertNotIn("released the claim", out)
        self.assertFalse(self.claim_path("T-1").exists())

    def test_other_changes_warn_with_the_time(self):
        out = self.ok("update", "T-1", "--append", "A note.", actor="agent-b")
        self.assertIn("warning: T-1 is claimed by agent-a until 2026-06-01T16:09:30Z "
                      "(last change by agent-a at 12:29Z, 1 h 40 min ago)", out)

    def test_the_same_through_mcp(self):
        session = server.Server(self.root)

        def call(**arguments):
            reply = session.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": modern(name="update", arguments=arguments)})
            return reply["result"]["isError"], reply["result"]["content"][0]["text"]

        with mock.patch.dict(os.environ, {"PLANMAP_ACTOR": "agent-b"}):
            failed, text = call(id="T-1", status="approved")
            self.assertTrue(failed)
            self.assertEqual(text, "error: T-1 is claimed by agent-a until 2026-06-01T16:09:30Z (last change by "
                                   "agent-a at 12:29Z, 1 h 40 min ago); nothing changed, force=true overrides")
            failed, text = call(id="T-1", status="done", commit="abc1234")
        self.assertFalse(failed, text)
        self.assertIn("warning: released the claim of agent-a, held until 2026-06-01T16:09:30Z "
                      "(last change by agent-a at 12:29Z, 1 h 40 min ago)", text)
        self.assertFalse(self.claim_path("T-1").exists())


class LastChangeTest(Cli):
    def test_no_change_by_the_holder_in_the_journal(self):
        self.put("T-2", status="in_progress")
        self.project.save_claim("T-2", model.Claim("agent-a", START + dt.timedelta(hours=1)))
        error = self.refused("update", "T-2", "--status", "approved", actor="agent-b")
        self.assertIn("(no change by agent-a in the journal)", error)

    def test_only_the_holders_change_of_this_task_counts(self):
        self.put("T-3", status="approved")
        self.put("T-4", status="approved")
        self.ok("update", "T-3", "--status", "in_progress", "--claim", "3000", actor="agent-a")
        self.clock.advance(days=1, hours=3)
        self.ok("update", "T-4", "--append", "Elsewhere.", actor="agent-a")
        self.ok("update", "T-3", "--append", "Someone else.", actor="agent-c")
        self.clock.advance(minutes=5)
        error = self.refused("update", "T-3", "--status", "approved", actor="agent-b")
        self.assertIn("(last change by agent-a at 2026-06-01 12:09Z, 1 d 3 h ago)", error)

    def test_the_newest_month_with_a_change_is_enough(self):
        self.put("T-5", status="approved")
        self.ok("update", "T-5", "--status", "in_progress", "--claim", str(7 * 24 * 60), actor="agent-a")
        self.clock.advance(days=40)
        self.ok("update", "T-5", "--append", "Still on it.", actor="agent-a")
        self.ok("update", "T-5", "--claim", "60", actor="agent-a")
        with mock.patch.object(journal, "_read_file", wraps=journal._read_file) as reading:
            error = self.refused("update", "T-5", "--status", "approved", actor="agent-b")
        self.assertIn("last change by agent-a at 12:09Z, less than a minute ago", error)
        self.assertEqual(reading.call_count, 1)  # the older month is not read

    def test_a_broken_journal_does_not_stop_the_answer(self):
        self.put("T-6", status="approved")
        self.ok("update", "T-6", "--status", "in_progress", actor="agent-a")
        for path in (self.root / ".planmap" / "journal").iterdir():
            path.write_bytes(b"\xff\xfe broken\n")
        error = self.refused("update", "T-6", "--status", "approved", actor="agent-b")
        self.assertIn("(no change by agent-a in the journal)", error)
        with mock.patch.object(journal, "read", side_effect=OSError("denied")):
            out = self.ok("update", "T-6", "--status", "done", actor="agent-b")
        self.assertIn("released the claim of agent-a", out)
        self.assertIn("no change by agent-a in the journal", out)

    def test_ago(self):
        event = journal.Event("2026-06-01T12:00:00.000000Z", "a", "task", "T-1", "update", {}, False)
        for delta, text in ((dt.timedelta(seconds=30), "12:00Z, less than a minute ago"),
                            (dt.timedelta(minutes=59), "12:00Z, 59 min ago"),
                            (dt.timedelta(hours=2), "12:00Z, 2 h ago"),
                            (dt.timedelta(days=2), "2026-06-01 12:00Z, 2 d ago"),
                            (dt.timedelta(seconds=-90), "12:00Z, less than a minute ago")):
            now = dt.datetime(2026, 6, 1, 12, tzinfo=dt.timezone.utc) + delta
            self.assertEqual(query.last_change_text("a", event, now), f"last change by a at {text}")


class ReleaseHintTest(Cli):
    def test_taking_a_task_says_how_to_release_it(self):
        self.put("T-7", status="approved")
        out = self.ok("update", "T-7", "--status", "in_progress", actor="agent-a")
        self.assertIn("claim: yours until 2026-06-01T16:09:30Z; release with `planmap update T-7 --claim 0`", out)
        command = out.split("release with `")[1].split("`")[0].split()[1:]
        self.ok(*command, actor="agent-a")
        self.assertFalse(self.claim_path("T-7").exists())
        out = ops.update_reply(self.project, "T-7", status="in_progress", actor="agent-a")
        self.assertIn("claim: yours until 2026-06-01T16:09:30Z; release with claim=0", out)
        self.assertNotIn("planmap", out)


class RootBeforeTheCommandTest(Cli):
    def test_either_place(self):
        self.put("T-8", title="Invented root work", status="approved")
        for root_first in (True, False):
            code, out, err = self.cli("search", "invented", root_first=root_first)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("T-8", out)
        code, out, err = self.cli("validate", root_first=True)
        self.assertEqual(code, 0, out + err)

    def test_both_the_same_folder(self):
        self.put("T-9", status="approved")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["--root", str(self.root), "next", "--root", str(self.root / ".")])
        self.assertEqual(code, 0)
        self.assertIn("T-9", out.getvalue())

    def test_two_different_folders_are_an_error(self):
        other = self.root / "elsewhere"
        other.mkdir()
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            main(["--root", str(other), "next", "--root", str(self.root)])
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("--root is given twice with different folders", err.getvalue())

    def test_init_with_the_root_first(self):
        target = self.root / "fresh"
        target.mkdir()
        git(target, "init", "-q")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--root", str(target), "init"]), 0)
        self.assertTrue((target / ".planmap").is_dir())


class RulesLineTest(ProjectCase):
    def test_the_lines_in_both_variants_and_the_copies(self):
        for rules, lines in (
                (connect.MCP_RULES, ("release the task: `update claim=0`", 'for review: `update waits="review"`',
                                     "accepts with `update status=done commit=...`", "with `origin=user`",
                                     "ask at once whether to do it", '`update log="..."`', "(`append`)",
                                     "its `place`", "`replaces` or `amends`")),
                (connect.CLI_RULES, ("release the task: `planmap update ID --claim 0`", 'for review: `--waits "review"`',
                                     "accepts with `--status done --commit HASH`", "with `--origin user`",
                                     "ask at once whether to do it", '`planmap update ID --log "..."`', "(`--append`)",
                                     "`--add-checks-at PLACE DUE DO EXPECT`", "`--replaces ID` or `--amends ID`"))):
            for line in lines:
                self.assertEqual(rules.count(line), 1, line)
        here = Path(__file__).resolve().parent.parent
        for name in ("README.md", "INSTALL.md"):
            text = (here / name).read_text(encoding="utf-8")
            self.assertIn(connect.MCP_RULES, text)
            self.assertIn(connect.CLI_RULES, text)


class AnotherCopyTest(Copies):
    """A reviewer in another working copy of the clone closes over the claim of the copy that took it."""

    def test_closing_passes_over_a_claim_in_another_copy(self):
        self.take(self.a, actor="agent-a")
        until = self.record(self.a).expires.strftime(model.CLAIM_TIME)
        for arguments in (("--status", "in_progress"), ("--status", "deferred")):
            self.assertIn("nothing changed", self.refused(self.b, "update", "T-1", *arguments, actor="agent-b"))
        out = self.ok(self.b, "update", "T-1", "--status", "done", "--commit", "abc1234", actor="agent-b")
        self.assertIn(f"warning: overridden: T-1 is claimed in another working copy {self.a} by agent-a "
                      f"until {until}", out)
        record = self.record(self.b)
        self.assertEqual((record.state, record.holder), ("done", "agent-b"))
        # The copy that had taken it now sees it closed elsewhere.
        self.assertIn("T-1 done", self.elsewhere(self.a, "agent-a"))

    def test_a_task_closed_elsewhere_still_needs_force(self):
        self.ok(self.a, "update", "T-1", "--status", "done", actor="agent-a")
        error = self.refused(self.b, "update", "T-1", "--status", "rejected", actor="agent-b")
        self.assertIn("is done in another working copy", error)
