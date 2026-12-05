"""Acceptance: on 500 tasks, tool definitions plus next and search fit 3000 tokens."""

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
        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory() as other:
            measure.build(Path(temp), 500)
            self.assertEqual(validate(Project(Path(temp)))[1], [])
            typical = measure.measure(Path(temp))
            extreme = typical[:2] + measure.worst_case(Path(other))
        for rows in (typical, extreme):
            self.assertLessEqual(sum(measure.estimate(text)[1] for _, text in rows), measure.BUDGET)

    def test_measurement_is_repeatable(self):
        script = Path(measure.__file__)
        with tempfile.TemporaryDirectory() as temp:
            outputs = []
            for name in ("first", "second"):
                root, dump = Path(temp) / name, Path(temp) / f"{name}.txt"
                root.mkdir()
                run = subprocess.run([sys.executable, str(script), "--keep", str(root), "--dump", str(dump)],
                                     capture_output=True, timeout=120)
                self.assertEqual(run.returncode, 0, run.stderr)
                files = {p.relative_to(root).as_posix(): p.read_bytes()
                         for p in root.rglob("*") if p.is_file()}
                outputs.append((run.stdout, dump.read_bytes(), files))
        self.assertEqual(outputs[0], outputs[1])


if __name__ == "__main__":
    unittest.main()
