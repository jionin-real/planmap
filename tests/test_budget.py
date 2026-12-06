"""Acceptance (decision 33): on 500 tasks the tools cost a small share of reading the whole plan as text.

No hard number of tokens: descriptions, `next`, `search` and the default `overview` together
must stay within RATIO_LIMIT of the text of all task and decision files, by the pessimistic estimate.
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import tests.helpers  # noqa: F401  (puts src/ on the path)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import measure  # noqa: E402
from planmap.store import Project  # noqa: E402
from planmap.validate import validate  # noqa: E402


class BudgetTest(unittest.TestCase):
    def test_tools_cost_a_small_share_of_the_plan_text(self):
        with tempfile.TemporaryDirectory() as temp:
            measure.build(Path(temp), 500)
            self.assertEqual(validate(Project(Path(temp)))[1], [])
            rows = measure.tool_rows(Path(temp))
            plan = measure.plan_text(Path(temp))
        self.assertEqual(len(rows), 5)
        self.assertEqual(measure.RATIO_LIMIT, 0.20)
        _, pessimistic = measure.ratio(rows, plan)
        self.assertLessEqual(pessimistic, measure.RATIO_LIMIT)
        self.assertGreater(measure.estimate(plan)[1], 100_000)  # the plan really is long

    def test_default_overview_has_every_list_and_no_task_twice(self):
        with tempfile.TemporaryDirectory() as temp:
            measure.build(Path(temp), 500)
            answer = dict(measure.tool_rows(Path(temp)))["overview (default, limit=10)"]
            snapshot = Project(Path(temp)).load()
        for heading in ("## in progress", "## open", "## done, latest first", "## deferred",
                        "## rejected, latest first", "## decisions, latest first"):
            self.assertIn(heading, answer)
        self.assertIn("(+", answer)  # a cut list names the call that shows the rest
        in_progress = [t.id for t in snapshot.tasks.values() if t.status == "in_progress"]
        self.assertTrue(in_progress)
        listed = [line.split()[0] for line in answer.splitlines() if re.match(r"T-\w+ ", line)]
        self.assertEqual(len(listed), len(set(listed)))  # no task on two lines
        self.assertIn(f"## in progress ({len(in_progress)})", answer)
        self.assertEqual(sum(task_id in listed for task_id in in_progress), 10)  # the block is cut at limit

    def test_measurement_is_repeatable(self):
        script = Path(measure.__file__)
        with tempfile.TemporaryDirectory() as temp:
            outputs = []
            for name in ("first", "second"):
                root, dump = Path(temp) / name, Path(temp) / f"{name}.txt"
                root.mkdir()
                run = subprocess.run([sys.executable, str(script), "--keep", str(root), "--dump", str(dump)],
                                     capture_output=True, timeout=120,
                                     env={**os.environ, "PYTHONIOENCODING": "cp1252"})  # a Windows pipe
                self.assertEqual(run.returncode, 0, run.stderr)
                files = {p.relative_to(root).as_posix(): p.read_bytes()
                         for p in root.rglob("*") if p.is_file()}
                outputs.append((run.stdout, dump.read_bytes(), files))
        self.assertEqual(outputs[0], outputs[1])
        self.assertIn(b"Ratio to the plan text", outputs[0][0])


if __name__ == "__main__":
    unittest.main()
