"""Changes to the plan. Every change re-reads the files under the project lock."""

from __future__ import annotations

import datetime as dt

from . import model, query, similar, store
from .errors import PlanmapError
from .graph import Graph
from .model import CLOSED_STATUSES, STATUSES, Check, Decision, Task


class SimilarTitles(PlanmapError):
    def __init__(self, matches):
        self.matches = matches
        super().__init__("similar titles exist")


def today() -> dt.date:
    return dt.date.today()


def _title(value) -> str:
    title = model.one_line(value)
    if not title:
        raise PlanmapError("title is required")
    return title


def _existing(snapshot, task_id: str, role: str) -> str:
    """Return the canonical spelling of a referenced task id."""
    model.check_id(task_id)
    task = snapshot.task(task_id)
    if task is None:
        hint = " (its file is unreadable, run 'planmap validate')" if task_id.casefold() in snapshot.names else ""
        raise PlanmapError(f"{role}: task {task_id} not found{hint}")
    return task.id


def _unique(items: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for item in items:
        seen.setdefault(item.casefold(), item)
    return list(seen.values())


def build_check(data: dict) -> Check:
    do = model.one_line(data.get("do"))
    if not do or not data.get("due"):
        raise PlanmapError("a check needs 'due' (YYYY-MM-DD) and 'do'")
    return Check(
        due=model.check_date(data["due"], "check due"),
        do=do,
        expect=model.one_line(data.get("expect")),
        status=model.check_choice(data.get("status") or "pending", model.CHECK_STATUSES, "check status"),
    )


def _apply_simple_fields(task: Task, fields: dict) -> None:
    """Set fields that need no look at other tasks. An empty string clears."""
    if "value" in fields:
        raw = fields["value"]
        task.value = None if raw in (None, "") else model.check_value(raw)
    if "effort" in fields:
        raw = fields["effort"]
        task.effort = None if not raw else model.check_choice(str(raw).upper(), tuple(model.EFFORTS), "effort")
    if "roi_reason" in fields:
        task.roi_reason = model.one_line(fields["roi_reason"])
    if "commit" in fields:
        task.commit = model.one_line(fields["commit"])


def _set_status(task: Task, status: str) -> None:
    model.check_choice(status, STATUSES, "status")
    task.status = status
    if status in CLOSED_STATUSES:
        task.closed = task.closed or today().isoformat()
    else:
        task.closed = None


def _reject_cycle(snapshot, task: Task) -> None:
    cycle = Graph(snapshot).cycle_through(task.id)
    if cycle:
        raise PlanmapError(f"refused, this creates a cycle: {' -> '.join(cycle)}")


def _new_or_given_id(snapshot, given: str | None, prefix: str) -> str:
    if not given:
        return store.new_id(prefix, snapshot.taken_ids())
    model.check_id(given)
    if given.casefold() == "new":
        raise PlanmapError("'new' is reserved")
    if given.casefold() in snapshot.names:
        raise PlanmapError(f"id {given} is already used; ids are never reused")
    return given


def add_task(project: store.Project, title: str, *, task_id: str | None = None, status: str = "idea",
             parent: str | None = None, depends_on: list[str] | None = None, description: str = "",
             checks: list[dict] | None = None, force: bool = False, **fields) -> Task:
    title = _title(title)
    with project.lock():
        snapshot = project.load()
        if not force:
            matches = similar.TitleIndex(snapshot.tasks.values()).find(title)
            if matches:
                raise SimilarTitles(matches)
        task = Task(id=_new_or_given_id(snapshot, task_id, "T"), title=title,
                    created=today().isoformat(), body=model.clean_body(description))
        _set_status(task, status)
        _apply_simple_fields(task, fields)
        if parent:
            task.parent = _existing(snapshot, parent, "parent")
        task.depends_on = _unique([_existing(snapshot, item, "depends_on") for item in depends_on or []])
        task.checks = [build_check(item) for item in checks or []]
        snapshot.tasks[task.id.casefold()] = task
        _reject_cycle(snapshot, task)
        project.save(task, create=True)
    return task


def add_decision(project: store.Project, title: str, why: str, *, decision_id: str | None = None,
                 date: str | None = None, force: bool = False) -> Decision:
    title = _title(title)
    body = model.clean_body(why)
    if not body:
        raise PlanmapError("a decision needs a description: why it was taken")
    with project.lock():
        snapshot = project.load()
        if not force:
            matches = similar.TitleIndex(snapshot.decisions.values()).find(title)
            if matches:
                raise SimilarTitles(matches)
        decision = Decision(
            id=_new_or_given_id(snapshot, decision_id, "D"), title=title, body=body,
            date=model.check_date(date, "date") if date else today().isoformat(),
        )
        project.save(decision, create=True)
    return decision


def update_task(project: store.Project, task_id: str, *, rev: str | None = None,
                **fields) -> tuple[Task, list[str]]:
    """Change the named fields only. Returns the task and warnings."""
    if not fields:
        raise PlanmapError("nothing to change")
    warnings: list[str] = []
    with project.lock():
        snapshot = project.load()
        task = snapshot.task(task_id)
        if task is None:
            if task_id.casefold() in snapshot.decisions:
                raise PlanmapError("decisions are not edited; add a new decision that replaces it")
            _existing(snapshot, task_id, "update")
        before = model.serialize_task(task)

        if "description" in fields:
            if rev != task.rev:
                raise PlanmapError(
                    f"replacing the description needs the current rev: call get {task.id} again "
                    "(someone may have edited it), or use 'append'"
                )
            task.body = model.clean_body(fields["description"])
        if fields.get("append"):
            addition = model.clean_body(fields["append"])
            task.body = f"{task.body}\n\n{addition}" if task.body else addition
        if "title" in fields:
            task.title = _title(fields["title"])
        if fields.get("value") == 0:
            fields["value"] = None  # only an update can clear; add_task rejects 0
        _apply_simple_fields(task, fields)

        structure_changed = False
        if "parent" in fields:
            task.parent = _existing(snapshot, fields["parent"], "parent") if fields["parent"] else None
            structure_changed = True
        if fields.get("depends_remove"):
            drop = {item.casefold() for item in fields["depends_remove"]}
            unknown = drop - {item.casefold() for item in task.depends_on}
            if unknown:
                warnings.append(f"not a dependency: {', '.join(sorted(unknown))}")
            task.depends_on = [item for item in task.depends_on if item.casefold() not in drop]
        if fields.get("depends_add"):
            added = [_existing(snapshot, item, "depends_add") for item in fields["depends_add"]]
            task.depends_on = _unique(task.depends_on + added)
            structure_changed = True
        if structure_changed:
            _reject_cycle(snapshot, task)

        if fields.get("add_checks"):
            task.checks.extend(build_check(item) for item in fields["add_checks"])
        if fields.get("check"):
            number, status = fields["check"].get("n"), fields["check"].get("status")
            if not isinstance(number, int) or not 1 <= number <= len(task.checks):
                raise PlanmapError(f"{task.id} has {len(task.checks)} checks, there is no #{number}")
            task.checks[number - 1].status = model.check_choice(status, model.CHECK_STATUSES, "check status")

        if "status" in fields:
            new = model.check_choice(fields["status"], STATUSES, "status")
            if new == "in_progress" and task.status == "in_progress":
                warnings.append("was already in_progress: another chat may be working on it")
            if new != task.status:
                _set_status(task, new)
                graph = Graph(snapshot)
                if new in ("in_progress", "done") and graph.blockers(task):
                    warnings.append(f"still blocked by {', '.join(graph.blockers(task))}")
                if new == "done" and graph.has_open_children(task):
                    warnings.append("has unfinished child tasks")

        if model.serialize_task(task) != before:
            project.save(task)
    return task, warnings


# changes that answer with text


def add_reply(project: store.Project, title: str, *, kind: str = "task", force: bool = False,
              **fields) -> str:
    """Create a task or a decision from the fields of one request."""
    record_id = fields.pop("id", None)
    try:
        if kind == "decision":
            extra = sorted(set(fields) - {"description"})
            if extra:
                raise PlanmapError(f"a decision takes only title, description, id; got {', '.join(extra)}")
            record = add_decision(
                project, title, fields.get("description", ""), decision_id=record_id, force=force
            )
        else:
            record = add_task(project, title, task_id=record_id, force=force, **fields)
    except SimilarTitles as found:
        return query.render_similar(project.load(), found.matches)
    return query.render_created(record)


def update_reply(project: store.Project, task_id: str, **fields) -> str:
    task, warnings = update_task(project, task_id, **fields)
    return query.render_updated(project.load(), task, warnings)
