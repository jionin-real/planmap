"""What `update` warns about, titles that look like marks, the hints of the command line, claims left without
work in progress. All data is invented."""

import contextlib
import io
import os
import re
import shlex
from unittest import mock

from tests.helpers import ProjectCase

from planmap import ops, query, server, validate
from planmap.cli import main


class UpdateWithoutRev(ProjectCase):
    def update(self, task_id, **fields):
        return ops.update_reply(self.project, task_id, **fields)

    def test_replaced_title_is_warned_about_without_rev(self):
        task = self.put("T-1", title="Old")
        out = self.update("T-1", title="New")
        self.assertIn('warning: no rev given, replaced title "Old"', out)
        self.assertEqual(self.project.load().task("T-1").title, "New")
        self.assertNotIn("no rev given", self.update("T-1", title="Newer", rev=self.project.load().task("T-1").rev))
        self.assertTrue(task)

    def test_clipped_old_value_and_each_field(self):
        self.put("T-2", title="x" * 100, parent=None, value=3, effort="M", roi_reason="why", commit="abc1234")
        self.put("T-3", title="Other")
        out = self.update("T-2", title="y", parent="T-3", value=4, effort="L", roi_reason="else", commit="def5678")
        self.assertIn('replaced title "' + "x" * 59 + '…"', out)
        for name, old in (("parent", None), ("value", "3"), ("effort", "M"), ("roi_reason", "why"), ("commit", "abc1234")):
            if old:
                self.assertIn(f'replaced {name} "{old}"', out)
        self.assertNotIn('replaced parent', out)  # was empty

    def test_equal_or_empty_old_values_do_not_warn(self):
        self.put("T-4", title="Same")
        self.assertNotIn("no rev given", self.update("T-4", title="Same", commit="abc1234"))

    def test_removed_dependencies(self):
        self.put("T-5")
        self.put("T-6", depends_on=["T-5"])
        out = self.update("T-6", depends_remove=["T-5"])
        self.assertIn('no rev given, removed depends_on "T-5"', out)


class LookalikeTitles(ProjectCase):
    def lines(self, text):
        return {line.split()[0]: line for line in text.splitlines() if line.startswith(("R-", "L-"))}

    def test_a_title_that_looks_like_a_mark_differs_from_a_mark(self):
        claim = ops.model.Claim("holder-x", ops.model.utc_now() + ops.dt.timedelta(hours=1))
        for real, fake, title in (("R-1", "L-1", "(mine)"), ("R-2", "L-2", "@holder-x"), ("R-3", "L-3", "assumed")):
            self.put(real, title="Plain work", status="in_progress", value=3, effort="S")
            self.put(fake, title=f"{title} Plain work", status="approved", value=3, effort="S")
        with self.project.claiming("R-1", claim):
            pass
        with self.project.claiming("R-2", ops.model.Claim("other-y", claim.expires)):
            pass
        task = self.project.load().task("R-3")
        task.basis = "assumed"
        self.project.save(task)
        snapshot = self.project.load()
        for render in (lambda: query.render_search(snapshot, "plain", me="holder-x"),
                       lambda: query.render_overview(snapshot, ops.today(), section="open", me="holder-x"),
                       lambda: query.render_next(snapshot, ops.today(), me="holder-x")):
            text = render()
            self.assertIn('"assumed Plain work"', text)
            self.assertIn('"(mine) Plain work"', text)
            self.assertIn('"@holder-x Plain work"', text)
        search = self.lines(query.render_search(snapshot, "plain", me="holder-x"))
        self.assertNotEqual(search["R-1"].split(" ", 2)[2], search["L-1"].split(" ", 2)[2])
        self.assertIn("(mine) Plain work", search["R-1"])
        self.assertIn("@other-y Plain work", search["R-2"])
        self.assertIn("assumed Plain work", search["R-3"])
        self.assertNotIn('"assumed', search["R-3"])

    def test_length_and_plain_titles_are_as_before(self):
        self.assertEqual(query.marked_title(["(mine)"], "Plain"), "(mine) Plain")
        self.assertEqual(query.marked_title([], "Assumedly fine"), "Assumedly fine")
        for title in ("@" + "x" * 100, "assumed " + "y" * 100):
            self.assertEqual(len(query.marked_title(["(mine)"], title)), len(query.marked_title(["(mine)"], "z" * 100)))


class CliHints(ProjectCase):
    HINT = re.compile(r"`(planmap [^`]*)`")

    def cli(self, *arguments, actor="agent-a"):
        out, err = io.StringIO(), io.StringIO()
        env = {"PLANMAP_ACTOR": actor} if actor else {}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*arguments, "--root", str(self.root)])
        return code, out.getvalue() + err.getvalue()

    def test_every_hint_of_the_cli_is_a_runnable_command(self):
        for n in range(1, 16):
            self.put(f"R-{n:02}", title=f"Ready work item {n}", status="approved", value=3, effort="S")
            self.put(f"D-{n:02}", title=f"Finished item {n}", status="done", closed=f"2026-02-{n:02}")
            self.put(f"W-{n:02}", title=f"Started item {n}", status="in_progress")
        self.put("LONG", title="Long text", status="idea", body="x" * 9000)
        ops.update_reply(self.project, "R-01", title="Ready work changed")
        seen, hints = [], []
        calls = [("next",), ("next", "--section", "ready"), ("search", "item"), ("search", "--status", "open"),
                 ("search", "--parent", "NONE"), ("get", "LONG"), ("overview",), ("overview", "--section", "done"),
                 ("overview", "--section", "changes"), ("overview", "--section", "progress", "--limit", "1"),
                 ("overview", "--section", "changes", "--limit", "5"),
                 ("update", "W-01", "--status", "approved"),
                 ("add", "Ready work item 3", "--id", "NEW"), ("overview", "--since", "2026-01-01")]
        for call in calls:
            code, out = self.cli(*call)
            self.assertIn(code, (0, 1, 2), out)
            self.assertNotRegex(out, r"\b(offset|section|since|body_offset|status|parent|force)=\S", (call, out))
            hints += self.HINT.findall(out)
            seen.append((call, out))
        self.assertGreaterEqual(len(hints), 8, seen)
        self.assertTrue(any("--force" in out for _, out in seen))
        for command in hints:
            code, out = self.cli(*shlex.split(command)[1:])
            self.assertIn(code, (0, 1), (command, out))
            self.assertNotIn("unknown", out.lower(), command)
            self.assertNotIn("unrecognized", out.lower(), command)

    def test_mcp_words_stay(self):
        for n in range(1, 14):
            self.put(f"D-{n:02}", title=f"Finished item {n}", status="done", closed="2026-02-01")
        out = server.call_tool(self.project, "overview", {})
        self.assertIn("overview section=done offset=10)", out)
        out = server.call_tool(self.project, "search", {"query": "finished", "limit": 2})
        self.assertIn("(1-2 of 13, next offset=2)", out)

    def test_errors_speak_the_cli_words(self):
        self.put("W-1", title="Started", status="approved")
        self.assertEqual(self.cli("update", "W-1", "--status", "in_progress", actor="agent-a")[0], 0)
        code, out = self.cli("update", "W-1", "--status", "approved", actor="agent-b")
        self.assertEqual(code, 2)
        self.assertIn("--force overrides", out)
        self.assertNotIn("force=true", out)
        code, out = self.cli("overview", "--since", "2026-01-01")
        self.assertIn("--since goes with --section changes", out)
        with self.assertRaisesRegex(Exception, "force=true overrides"):
            ops.update_task(self.project, "W-1", status="approved", actor="agent-b")
        with self.assertRaisesRegex(Exception, "since goes with section=changes"):
            server.call_tool(self.project, "overview", {"since": "2026-01-01"})


class ClaimWithoutProgress(ProjectCase):
    def test_a_claim_left_by_a_killed_process_does_not_block(self):
        self.put("K-1", title="Killed between claim and task", status="approved")
        # the kill: the claim file is written, the task file is still approved
        self.project.save_claim("K-1", ops.model.Claim("dead-actor", ops.model.utc_now() + ops.dt.timedelta(hours=2)))
        self.assertEqual(self.project.load().task("K-1").status, "approved")
        out = ops.update_reply(self.project, "K-1", status="in_progress", actor="agent-b")
        self.assertNotIn("claimed", out)
        self.assertIn("claim: yours", out)
        self.assertEqual(self.project.load().task("K-1").status, "in_progress")

    def test_validate_warns_about_such_a_claim(self):
        self.put("K-2", status="approved")
        self.project.save_claim("K-2", ops.model.Claim("dead-actor", ops.model.utc_now() + ops.dt.timedelta(hours=2)))
        _, errors, warnings = validate.validate(self.project)
        self.assertIn(".planmap/claims/K-2: claim of a task that is not in progress", warnings)
        self.assertEqual(errors, [])

    def test_a_task_in_progress_still_holds_its_claim(self):
        self.put("K-3", status="approved")
        ops.update_reply(self.project, "K-3", status="in_progress", actor="agent-a")
        with self.assertRaisesRegex(Exception, "claimed by agent-a"):
            ops.update_task(self.project, "K-3", status="approved", actor="agent-b")
