"""Fixes of task P-24. All data is invented."""

import contextlib
import io
import os
from unittest import mock

from tests.helpers import ProjectCase

from planmap import ops, query, server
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
