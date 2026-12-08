"""The time of the answers grows with the plan, not with its square, on long dependency
chains and deep nesting. Plans are invented and held in memory.

The test compares a plan with one four times larger on the same machine, so it does not
depend on how fast that machine is. Linear work takes about 4 times longer, quadratic 16.

A shared machine changes speed while the test runs, and the times are milliseconds. So the
runs of the two sizes alternate, one sample of the small plan is four runs and thus lasts
as long as one of the large plan, and a ratio over the limit is measured again, more times,
before it fails: more samples take noise away and leave real growth.
"""

import datetime as dt
import gc
import math
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import store

from planmap import journal, query, validate
from planmap.model import Task

SMALL, LARGE = 1000, 4000
LIMIT = 8
ROUNDS, MOST_ROUNDS = 5, 20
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


def sample(action, calls):
    """Seconds for one call, timed over `calls` of them."""
    start = time.perf_counter()
    for _ in range(calls):
        action()
    return (time.perf_counter() - start) / calls


def best(small, large):
    """The shortest time of each action. They are measured in turns, under the same conditions."""
    least_small = least_large = math.inf
    gc.collect()
    gc.disable()  # a collection in the middle of one size only would distort the ratio
    try:
        for done in range(1, MOST_ROUNDS + 1):
            least_small = min(least_small, sample(small, LARGE // SMALL))
            least_large = min(least_large, sample(large, 1))
            if least_large > 1 or done >= ROUNDS and least_large < LIMIT * least_small:  # no repeats of a slow run
                break
    finally:
        gc.enable()
    return least_small, least_large


class GrowthTest(unittest.TestCase):
    def check(self, shape):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            store.init(root)
            actions = []
            for count in (SMALL, LARGE):
                project = Held(root)
                project.snapshot = plan(shape, count)
                actions.append(commands(project, count))
            for name in actions[0]:
                small, large = best(actions[0][name], actions[1][name])
                with self.subTest(command=name):
                    self.assertLess(large, LIMIT * small,
                                    f"{name}: {small:.4f} s for {SMALL} tasks, {large:.4f} s for {LARGE}")

    def test_dependency_chain(self):
        self.check("chain")

    def test_nesting(self):
        self.check("nested")


if __name__ == "__main__":
    unittest.main()
