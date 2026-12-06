"""Acceptance: on 500 tasks, tool definitions plus next and search fit 3000 tokens, overview 1500."""

import os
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
    def test_pessimistic_estimate_fits(self):
        with tempfile.TemporaryDirectory() as temp:
            measure.build(Path(temp), 500)
            self.assertEqual(validate(Project(Path(temp)))[1], [])
            typical = measure.measure(Path(temp))
            overview = measure.measure_overview(Path(temp))
        self.assertLessEqual(sum(measure.estimate(text)[1] for _, text in typical), measure.BUDGET)
        variants = measure.worst_totals(typical[:2])
        self.assertEqual(len(variants), 4)
        for name, total in variants.items():
            with self.subTest(worst_case=name):
                self.assertLessEqual(total, measure.BUDGET)
        self.assertLessEqual(measure.estimate(overview[1])[1], measure.OVERVIEW_BUDGET)
        overviews = measure.worst_overviews()
        self.assertEqual(len(overviews), 4)
        for name, total in overviews.items():
            with self.subTest(worst_overview=name):
                self.assertLessEqual(total, measure.OVERVIEW_BUDGET)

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


if __name__ == "__main__":
    unittest.main()
