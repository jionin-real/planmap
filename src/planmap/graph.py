"""Computed state: blockers, readiness, cycles and ordering.

Rules:
* a dependency is satisfied only when the task it points to is done;
* a child inherits the dependencies of all its parents;
* a parent is finished after its children;
* a task that waits for something (`waits`) is not ready; its children and dependants are not touched;
* an assumed task, or one claimed by someone else, is not ready;
* a task that another working copy holds or has closed (see shared.counts) is not ready.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from . import model, shared
from .model import OPEN_STATUSES, Check, Claim, Task
from .store import Snapshot

START, END = 0, 1
WAITING_ORDER = ("in_progress", "approved", "idea", "done")  # deferred and rejected are not listed


class Graph:
    def __init__(self, snapshot: Snapshot, me: str | None = None):
        """`me` is whoever asks: its own claims do not hide tasks from it."""
        self.tasks = snapshot.tasks
        self.me = me
        now = model.utc_now()
        # A claim is in force while its task is in progress: one left by a process killed
        # between the claim and the task file does not hold the task.
        self.claims = {name: claim for name, claim in snapshot.claims.items() if claim.expires > now
                       and getattr(snapshot.task(name), "status", None) == "in_progress"}
        self.away = {key: record for key, record in snapshot.elsewhere.items()
                     if shared.counts(record, self.tasks.get(key), now)}
        self.children: dict[str, list[str]] = {}
        for key, task in self.tasks.items():
            if task.parent:
                self.children.setdefault(task.parent.casefold(), []).append(key)
        self._unblocks: dict[str, int] | None = None

    # relations

    def ancestors(self, task: Task) -> list[Task]:
        """Parents, nearest first. Safe on a broken (cyclic) chain."""
        found: list[Task] = []
        seen = {task.id.casefold()}
        current = task
        while current.parent:
            key = current.parent.casefold()
            if key in seen or key not in self.tasks:
                break
            seen.add(key)
            current = self.tasks[key]
            found.append(current)
        return found

    def required(self, task: Task) -> list[str]:
        """Ids this task waits for, its own first, then inherited ones."""
        result: dict[str, str] = {}
        for owner in (task, *self.ancestors(task)):
            for item in owner.depends_on:
                result.setdefault(item.casefold(), item)
        return list(result.values())

    def blockers(self, task: Task) -> list[str]:
        """Unsatisfied requirements, including ones that point nowhere."""
        waiting = []
        for item in self.required(task):
            other = self.tasks.get(item.casefold())
            if other is None or other.status != "done":
                waiting.append(item)
        return waiting

    def is_blocked(self, task: Task) -> bool:
        return task.status in OPEN_STATUSES and bool(self.blockers(task))

    def has_open_children(self, task: Task) -> bool:
        return any(
            self.tasks[key].status in OPEN_STATUSES for key in self.children.get(task.id.casefold(), ())
        )

    def parked_by(self, task: Task) -> Task | None:
        """A deferred or rejected parent that puts this task on hold."""
        return next((a for a in self.ancestors(task) if a.status in ("deferred", "rejected")), None)

    def claim(self, task: Task) -> Claim | None:
        """The claim in force on the task."""
        return self.claims.get(task.id)

    def foreign_claim(self, task: Task) -> Claim | None:
        claim = self.claim(task)
        return claim if claim and claim.holder != self.me else None

    def elsewhere(self, task: Task) -> shared.Record | None:
        """What another working copy says about the task, if that counts."""
        return self.away.get(task.id.casefold())

    def is_ready(self, task: Task) -> bool:
        return (
            task.status == "approved"
            and task.basis is None
            and not task.waits
            and self.foreign_claim(task) is None
            and self.elsewhere(task) is None
            and not self.blockers(task)
            and not self.has_open_children(task)
            and self.parked_by(task) is None
        )

    def unblocks(self, task: Task) -> int:
        """How many open tasks list this one among their requirements."""
        if self._unblocks is None:
            counts: dict[str, int] = {}
            for other in self.tasks.values():
                if other.status in OPEN_STATUSES:
                    for item in self.required(other):
                        counts[item.casefold()] = counts.get(item.casefold(), 0) + 1
            self._unblocks = counts
        return self._unblocks.get(task.id.casefold(), 0)

    # ordering

    def priority(self, task: Task):
        """Sort key: best ROI first, unrated last, then what unblocks the most."""
        roi = task.roi
        return (roi is None, -(roi or 0), -self.unblocks(task), task.created or "", task.id)

    def ready(self) -> list[Task]:
        return sorted((t for t in self.tasks.values() if self.is_ready(t)), key=self.priority)

    def in_progress(self) -> list[Task]:
        return sorted((t for t in self.tasks.values() if t.status == "in_progress"), key=self.priority)

    def waiting(self) -> list[Task]:
        """Tasks with `waits`, done ones too, so that nothing awaited is forgotten."""
        return sorted((t for t in self.tasks.values() if t.waits and t.status in WAITING_ORDER),
                      key=lambda t: (WAITING_ORDER.index(t.status), t.id.casefold()))

    # cycles
    #
    # Every task has two events, start and end. An edge points from an event to
    # one that must happen before it. A loop means nothing in it can ever happen.

    def _before(self, node: tuple[str, int]) -> list[tuple[str, int]]:
        key, event = node
        task = self.tasks[key]
        if event == END:
            return [(key, START)] + [(child, END) for child in self.children.get(key, ())]
        result = [(item.casefold(), END) for item in task.depends_on if item.casefold() in self.tasks]
        if task.parent and task.parent.casefold() in self.tasks:
            result.append((task.parent.casefold(), START))
        return result

    def cycle_through(self, task_id: str) -> list[str] | None:
        """Ids along a cycle that passes through the task, or None."""
        key = task_id.casefold()
        if key not in self.tasks:
            return None
        for origin in ((key, START), (key, END)):
            path = self._path(origin, origin)
            if path:
                return self._ids(path)
        return None

    def cycles(self) -> list[list[str]]:
        """One example cycle per tangle in the whole graph."""
        found: list[list[str]] = []
        covered: set[str] = set()
        for key in sorted(self.tasks):
            if key in covered:
                continue
            cycle = self.cycle_through(key)
            if cycle:
                members = {item.casefold() for item in cycle}
                if not members & covered:
                    found.append(cycle)
                covered |= members
        return found

    def _path(self, origin, target):
        """Breadth-first search for a non-empty path origin -> target."""
        came_from: dict = {}
        queue = [origin]
        for node in queue:
            for following in self._before(node):
                if following == target:
                    path = [node]
                    while path[-1] != origin:
                        path.append(came_from[path[-1]])
                    return path[::-1] + [target]
                if following not in came_from and following != origin:
                    came_from[following] = node
                    queue.append(following)
        return None

    def _ids(self, path) -> list[str]:
        ids: list[str] = []
        for key, _ in path:
            name = self.tasks[key].id
            if not ids or ids[-1] != name:
                ids.append(name)
        if len(ids) == 1 or ids[0] != ids[-1]:
            ids.append(ids[0])
        return ids


@dataclass
class DueCheck:
    task: Task
    number: int  # 1-based position in the task
    check: Check


def due_checks(snapshot: Snapshot, today: dt.date) -> list[DueCheck]:
    """Pending checks whose date has come, oldest first."""
    limit = today.isoformat()
    found = [
        DueCheck(task, number, check)
        for task in snapshot.tasks.values()
        if task.status != "rejected"
        for number, check in enumerate(task.checks, 1)
        if check.status == "pending" and check.due <= limit
    ]
    return sorted(found, key=lambda item: (item.check.due, item.task.id, item.number))
