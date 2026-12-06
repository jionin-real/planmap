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
