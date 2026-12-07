"""The time of the answers grows with the plan, not with its square, on long dependency
chains and deep nesting. Plans are invented and held in memory.

The test compares a plan with one four times larger on the same machine, so it does not
depend on how fast that machine is. Linear work takes about 4 times longer, quadratic 16.
"""

import datetime as dt
import gc
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import store

from planmap import journal, query, validate
from planmap.model import Task

SMALL, LARGE = 1000, 4000
LIMIT = 8
RUNS = 5
TODAY = dt.date(2026, 6, 1)
STATUSES = ("idea", "approved", "approved", "in_progress", "done", "done", "deferred", "rejected")


def plan(shape, count):
    tasks = {}
    for index in range(count):
        task = Task(id=f"G-{index:05d}", title=f"Invented step {index}", status=STATUSES[index % len(STATUSES)],
                    value=1 + index % 5, effort="SML"[index % 3], created="2026-01-01")
        if index and shape == "chain":
            task.depends_on = [f"G-{index - 1:05d}"]
        elif index and shape == "nested":
            task.parent = f"G-{index - 1:05d}"
        elif shape == "nested":
            task.depends_on = ["OPEN"]  # inherited by every level
        tasks[task.id.casefold()] = task
    if shape == "nested":
        tasks["open"] = Task(id="OPEN", title="Invented outer work", status="approved", created="2026-01-01")
    return store.Snapshot(tasks=tasks, names=set(tasks))


class Held(store.Project):
    """A project whose plan is already read: `validate` then touches only empty folders."""

    snapshot = None

    def load(self):
        return self.snapshot


def commands(project, count):
    snapshot = project.snapshot
    return {
        "next": lambda: query.render_next(snapshot, TODAY),
        "search": lambda: query.render_search(snapshot, "step"),
        "search blocked": lambda: query.render_search(snapshot, status="blocked"),
        "overview": lambda: query.render_overview(snapshot, TODAY),
        "progress": lambda: query.render_progress(snapshot, TODAY, journal.Reading()),
        "get": lambda: query.render_get(snapshot, f"G-{count - 1:05d}"),
        "validate": lambda: validate.report(project),
    }


def best(action):
    times = []
    gc.collect()
    gc.disable()  # a collection in the middle of one size only would distort the ratio
    try:
        while len(times) < RUNS and (not times or min(times) < 1):  # no repeats of a run that is slow anyway
            start = time.perf_counter()
            action()
            times.append(time.perf_counter() - start)
    finally:
        gc.enable()
    return min(times)


class GrowthTest(unittest.TestCase):
    def check(self, shape):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            store.init(root)
            times = {}
            for count in (SMALL, LARGE):
                project = Held(root)
                project.snapshot = plan(shape, count)
                for name, action in commands(project, count).items():
                    times.setdefault(name, []).append(best(action))
        for name, (small, large) in times.items():
            with self.subTest(command=name):
                self.assertLess(large, LIMIT * small,
                                f"{name}: {small:.4f} s for {SMALL} tasks, {large:.4f} s for {LARGE}")

    def test_dependency_chain(self):
        self.check("chain")

    def test_nesting(self):
        self.check("nested")


if __name__ == "__main__":
    unittest.main()
