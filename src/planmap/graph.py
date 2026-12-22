"""Computed state: blockers, readiness, cycles and ordering.

Rules:
* a dependency is satisfied only when the task it points to is done;
* a child inherits the dependencies of all its parents;
* a parent is finished after its children;
* a task that waits for something (`waits`) is not ready; its children and dependants are not touched;
* an assumed task, or one claimed by someone else, is not ready;
* a task that another working copy holds or has closed (see shared.counts) is not ready.

What a task takes from its parents is computed for all tasks at once (`_index`), parents
before children, so that the cost grows with the plan and not with its depth. Nothing here
recurses: a plan may be ten thousand levels deep.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from . import model, shared
from .model import CLOSED_STATUSES, OPEN_STATUSES, Check, Claim, Task
from .store import Snapshot

START, END = 0, 1
WAITING_ORDER = ("in_progress", "approved", "idea", "done")  # deferred and rejected are not listed
PARKED_STATUSES = ("deferred", "rejected")
IDEA_VALUE = 4  # an idea worth this much or more is shown for a decision whoever proposed it
SHOWN_BLOCKERS = 2  # how many `blocker_summary` names


@dataclass
class _Line:
    """What a task has from itself and all its parents. Tasks are named by casefolded id."""

    first: tuple[str, ...] = ()  # the first blockers, as written
    holder: str | None = None  # the nearest one, itself included, with an unfinished dependency of its own
    parked: str | None = None  # the nearest one, itself included, that is deferred or rejected
    top: str = ""  # the last of the parents; itself without parents
    blockers: int = 0  # how many different blockers there are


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
        # Built together on first use; the tasks must not change afterwards.
        self._lines: dict[str, _Line] | None = None
        self._unblocks: dict[str, int] = {}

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

    def _satisfied(self, item: str) -> bool:
        other = self.tasks.get(item.casefold())
        return other is not None and other.status == "done"

    def blockers(self, task: Task) -> list[str]:
        """Unsatisfied requirements, including ones that point nowhere."""
        key = task.id.casefold()
        if self.tasks.get(key) is not task:  # not the record this graph holds
            return [item for item in self.required(task) if not self._satisfied(item)]
        lines = self._index()
        result: dict[str, str] = {}
        seen: set[str] = set()
        holder = lines[key].holder
        while holder is not None and holder not in seen:  # only the parents that add something
            seen.add(holder)
            for item in self.tasks[holder].depends_on:
                if not self._satisfied(item):
                    result.setdefault(item.casefold(), item)
            above = self._parent(holder)
            holder = lines[above].holder if above is not None else None
        return list(result.values())

    def blocker_summary(self, task: Task) -> tuple[int, list[str]]:
        """How many blockers there are and the first of them, without listing all."""
        key = task.id.casefold()
        if self.tasks.get(key) is not task:
            found = self.blockers(task)
            return len(found), found[:SHOWN_BLOCKERS]
        line = self._index()[key]
        return line.blockers, list(line.first)

    def has_blockers(self, task: Task) -> bool:
        return self.blocker_summary(task)[0] > 0

    def is_blocked(self, task: Task) -> bool:
        return task.status in OPEN_STATUSES and self.has_blockers(task)

    def has_open_children(self, task: Task) -> bool:
        return any(
            self.tasks[key].status in OPEN_STATUSES for key in self.children.get(task.id.casefold(), ())
        )

    def children_closed(self, task: Task) -> tuple[int, int]:
        """How many of its children are done or rejected, and how many there are."""
        keys = self.children.get(task.id.casefold(), ())
        return sum(self.tasks[key].status in CLOSED_STATUSES for key in keys), len(keys)

    def all_children_closed(self, task: Task) -> bool:
        closed, total = self.children_closed(task)
        return total > 0 and closed == total

    def parked_by(self, task: Task) -> Task | None:
        """A deferred or rejected parent that puts this task on hold."""
        key = task.id.casefold()
        if self.tasks.get(key) is not task:
            return next((a for a in self.ancestors(task) if a.status in PARKED_STATUSES), None)
        lines = self._index()
        above = self._parent(key)
        found = lines[above].parked if above is not None else None
        return None if found is None or found == key else self.tasks[found]  # itself: a loop of parents

    def topmost(self, task: Task) -> Task:
        """The last of the parents, the task itself without any. For a task of this graph."""
        return self.tasks[self._index()[task.id.casefold()].top]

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
            and not self.has_blockers(task)
            and not self.has_open_children(task)
            and self.parked_by(task) is None
        )

    def is_idea_to_decide(self, task: Task) -> bool:
        """An idea the user should be asked about now: nothing holds it, and the user proposed it,
        it is worth much, or all the work below it is finished."""
        return (
            task.status == "idea"
            and task.basis is None
            and not task.waits
            and (task.origin == "user" or (task.value or 0) >= IDEA_VALUE or self.all_children_closed(task))
            and self.elsewhere(task) is None
            and not self.has_blockers(task)
            and self.parked_by(task) is None
        )

    def unblocks(self, task: Task) -> int:
        """How many open tasks list this one among their requirements."""
        self._index()
        return self._unblocks.get(task.id.casefold(), 0)

    # what comes down from the parents

    def _parent(self, key: str) -> str | None:
        """The parent's key, if there is such a task."""
        name = self.tasks[key].parent
        if not name:
            return None
        name = name.casefold()
        return name if name in self.tasks else None

    def _units(self) -> list[list[str]]:
        """All tasks, parents first. A unit is one task, or all tasks of a loop of parents
        in the order child, parent, and so on."""
        units: list[list[str]] = []
        placed: set[str] = set()
        for start in self.tasks:
            path: dict[str, None] = {}  # upwards from `start`, in order
            key = start
            while key is not None and key not in placed and key not in path:
                path[key] = None
                key = self._parent(key)
            chain = list(path)
            if key in path:
                at = chain.index(key)
                units.append(chain[at:])
                placed.update(chain[at:])
                chain = chain[:at]
            for item in reversed(chain):
                units.append([item])
                placed.add(item)
        return units

    def _index(self) -> dict[str, _Line]:
        if self._lines is not None:
            return self._lines
        units = self._units()
        lines: dict[str, _Line] = {}
        unit_of: dict[str, int] = {}
        below: list[list[int]] = [[] for _ in units]
        roots: list[int] = []
        for number, unit in enumerate(units):
            above = self._parent(unit[-1])
            loop = above == unit[0]
            if loop or above is None:
                roots.append(number)
            else:
                below[unit_of[above]].append(number)
            unit_of.update(dict.fromkeys(unit, number))
            # Twice round a loop: then every member has seen all the others.
            for key in reversed(unit * 2 if loop else unit):
                lines[key] = self._inherit(key, lines.get(self._parent(key)))
            if loop:
                for position, key in enumerate(unit):
                    lines[key].top = unit[position - 1]
        self._count(units, below, roots, lines)
        self._lines = lines
        return lines

    def _inherit(self, key: str, above: _Line | None) -> _Line:
        task = self.tasks[key]
        above = above or _Line(top=key)
        own = [item for item in task.depends_on if not self._satisfied(item)]
        first: dict[str, str] = {}
        for item in (*own, *above.first):
            first.setdefault(item.casefold(), item)
        return _Line(
            first=tuple(first.values())[:SHOWN_BLOCKERS],
            holder=key if own else above.holder,
            parked=key if task.status in PARKED_STATUSES else above.parked,
            top=above.top,
        )

    def _count(self, units, below, roots, lines) -> None:
        """Count each task's blockers, and for each dependency the open tasks that require it.

        A walk down the tree of units that knows which dependencies are already named above:
        an open task requires one if it, or any parent, lists it.
        """
        open_below = [0] * len(units)
        for number in range(len(units) - 1, -1, -1):  # children come after their parents
            open_below[number] = (sum(self.tasks[key].status in OPEN_STATUSES for key in units[number])
                                  + sum(open_below[child] for child in below[number]))
        named: dict[str, int] = {}
        unfinished = 0
        stack = [(number, False) for number in roots]
        while stack:
            number, leaving = stack.pop()
            own = {item.casefold() for key in units[number] for item in self.tasks[key].depends_on}
            if leaving:
                for item in own:
                    named[item] -= 1
                    if not named[item] and not self._satisfied(item):
                        unfinished -= 1
                continue
            for item in own:
                if not named.get(item):
                    self._unblocks[item] = self._unblocks.get(item, 0) + open_below[number]
                    if not self._satisfied(item):
                        unfinished += 1
                named[item] = named.get(item, 0) + 1
            for key in units[number]:
                lines[key].blockers = unfinished
            stack.append((number, True))
            stack.extend((child, False) for child in below[number])

    # ordering

    def priority(self, task: Task):
        """Sort key: best ROI first, unrated last, then what unblocks the most."""
        roi = task.roi
        return (roi is None, -(roi or 0), -self.unblocks(task), task.created or "", task.id)

    def ready(self) -> list[Task]:
        return sorted((t for t in self.tasks.values() if self.is_ready(t)), key=self.priority)

    def ideas(self) -> list[Task]:
        """The ideas to decide on, those of the user first."""
        return sorted((t for t in self.tasks.values() if self.is_idea_to_decide(t)),
                      key=lambda t: (t.origin != "user", self.priority(t)))

    def in_progress(self) -> list[Task]:
        """Tasks under way. One with `waits` stands in `waiting` instead, never in both."""
        return sorted((t for t in self.tasks.values() if t.status == "in_progress" and not t.waits),
                      key=self.priority)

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
        tangles = self._tangles()
        for key in sorted(self.tasks):
            if key in covered:
                continue
            # What `cycle_through` would find, searching only where there is something to find.
            origin = next((node for node in ((key, START), (key, END)) if node in tangles), None)
            if origin:
                cycle = self._ids(self._path(origin, origin, tangles[origin]))
                members = {item.casefold() for item in cycle}
                if not members & covered:
                    found.append(cycle)
                covered |= members
        return found

    def _tangles(self) -> dict:
        """Each event that lies on a cycle, with all events that share cycles with it.

        Tarjan's strongly connected components, with a stack in place of recursion.
        """
        order: dict = {}  # event -> when it was first seen
        low: dict = {}
        open_nodes: list = []  # seen, component not yet known
        is_open: set = set()
        found: dict = {}
        work: list = []

        def enter(node):
            order[node] = low[node] = len(order)
            open_nodes.append(node)
            is_open.add(node)
            work.append((node, iter(self._before(node))))

        for key in self.tasks:
            for root in ((key, START), (key, END)):
                if root in order:
                    continue
                enter(root)
                while work:
                    node, following = work[-1]
                    for other in following:
                        if other not in order:
                            enter(other)
                            break
                        if other in is_open:
                            low[node] = min(low[node], order[other])
                    else:
                        work.pop()
                        if work:
                            caller = work[-1][0]
                            low[caller] = min(low[caller], low[node])
                        if low[node] == order[node]:
                            component = set()
                            while node not in component:
                                member = open_nodes.pop()
                                is_open.discard(member)
                                component.add(member)
                            if len(component) > 1 or node in self._before(node):
                                found.update(dict.fromkeys(component, component))
        return found

    def _path(self, origin, target, within=None):
        """Breadth-first search for a non-empty path origin -> target.

        `within` is the tangle of `origin`: nothing outside it leads back, so leaving
        it out changes no result.
        """
        came_from: dict = {}
        queue = [origin]
        for node in queue:
            for following in self._before(node):
                if following == target:
                    path = [node]
                    while path[-1] != origin:
                        path.append(came_from[path[-1]])
                    return path[::-1] + [target]
                if following not in came_from and following != origin and (within is None or following in within):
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


def due_checks(snapshot: Snapshot, today: dt.date, place: str | None = None) -> list[DueCheck]:
    """Pending checks whose date has come, oldest first. With `place`: all pending ones of that
    place, future ones too; a check without a place of its own has the place of its task."""
    limit = today.isoformat()
    found = [
        DueCheck(task, number, check)
        for task in snapshot.tasks.values()
        if task.status != "rejected"
        for number, check in enumerate(task.checks, 1)
        if check.status == "pending" and (check.due <= limit if place is None else model.same_place(check.place or task.place, place))
    ]
    return sorted(found, key=lambda item: (item.check.due, item.task.id, item.number))
