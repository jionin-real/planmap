"""Consistency check of everything in .planmap/."""

from __future__ import annotations

from . import journal, model, osfiles
from .graph import Graph
from .model import OPEN_STATUSES
from .store import CLAIMS, DIR_NAME, FORMAT_NAME, KINDS, Project, Snapshot


def validate(project: Project) -> tuple[Snapshot, list[str], list[str]]:
    """Return (snapshot, errors, warnings)."""
    snapshot = project.load()
    errors = [f"{p.path}: {p.message}" for p in snapshot.problems]
    warnings: list[str] = []
    graph = Graph(snapshot)

    for key, task in sorted(snapshot.tasks.items()):
        refs = [("depends_on", item) for item in task.depends_on]
        if task.parent:
            refs.append(("parent", task.parent))
        for role, item in refs:
            if item.casefold() not in snapshot.tasks:
                where = "unreadable file" if item.casefold() in snapshot.names else "no such task"
                errors.append(f"{task.id}: {role} {item}: {where}")
            elif role == "depends_on" and task.status in OPEN_STATUSES:
                if snapshot.tasks[item.casefold()].status == "rejected":
                    warnings.append(f"{task.id}: waits for rejected {item}, it will never become ready")
        if len({d.casefold() for d in task.depends_on}) != len(task.depends_on):
            warnings.append(f"{task.id}: a dependency is listed twice")
        if task.closed and task.status in OPEN_STATUSES:
            warnings.append(f"{task.id}: has a closed date but status is {task.status}")
        if task.status == "done":
            if graph.has_blockers(task):
                warnings.append(f"{task.id}: done, but waits for {', '.join(graph.blockers(task))}")
            if graph.has_open_children(task):
                warnings.append(f"{task.id}: done, but has unfinished child tasks")

    for key, decision in sorted(snapshot.decisions.items()):
        for role, item in [("replaces", item) for item in decision.replaces] + [
                ("amends", item) for item in decision.amends]:
            name = item.casefold()
            what = ("the decision itself" if name == key else None if name in snapshot.decisions
                    else "a task, not a decision" if name in snapshot.tasks
                    else "unreadable file" if name in snapshot.names else "no such decision")
            if what:
                warnings.append(f"{decision.id}: {role} {item}: {what}")

    errors.extend(f"cycle: {' -> '.join(cycle)}" for cycle in graph.cycles())
    for record in (*(snapshot.tasks[k] for k in sorted(snapshot.tasks)),
                   *(snapshot.decisions[k] for k in sorted(snapshot.decisions))):
        warnings.extend(
            f"{record.id}: {name} has the forbidden character U+{ord(char):04X} at an edge, it is read "
            "without it; remove it from the file" for name, char in record.trimmed)
        warnings.extend(f"{record.id}: '{item.key}' cannot be used and is kept as written: {item.reason}"
                        for item in record.misread)
        warnings.extend(f"{record.id}: 'place' of check #{number} cannot be used and is kept as written: {check.misread}"
                        for number, check in enumerate(getattr(record, "checks", ()), 1) if check.misread)
        if record.dropped_end:
            warnings.append(
                f"{record.id}: description ends with the forbidden character U+{ord(record.dropped_end):04X}, "
                "it is read without it and the next write of the file removes it")
    warnings.extend(
        f"{p.path}: unreadable claim, counts as free: {p.message}" for p in snapshot.claim_problems)
    for name in sorted(snapshot.claims):
        task = snapshot.task(name)
        if task is None or task.id != name:
            warnings.append(f"{DIR_NAME}/{CLAIMS}/{name}: claim of a task that does not exist")
        elif task.status != "in_progress" and snapshot.claims[name].expires > model.utc_now():
            warnings.append(f"{DIR_NAME}/{CLAIMS}/{name}: claim of a task that is not in progress")

    expected = {".gitignore", ".lock", FORMAT_NAME, CLAIMS, journal.FOLDER, *KINDS.values()}
    for path in sorted(project.base.iterdir()):
        if path.name not in expected:
            warnings.append(f"{DIR_NAME}/{path.name}: unexpected entry, planmap ignores it")
    claims = project.base / CLAIMS
    if claims.is_dir() and not osfiles.is_link(claims):
        for path in sorted(claims.iterdir(), key=lambda item: item.name):
            if path.name.endswith(".tmp"):
                warnings.append(
                    f"{project.relative(path)}: temporary file of an interrupted write, "
                    "planmap ignores it; delete it by hand")
    for sub in KINDS.values():
        directory = project.base / sub
        if directory.is_dir() and not osfiles.is_link(directory):
            for path in sorted(directory.iterdir()):
                if path.suffix != ".md" and path.name != ".gitkeep":
                    warnings.append(f"{project.relative(path)}: unexpected file, planmap ignores it")
    reading = journal.read(project)
    warnings.extend(f"{note}" for note in reading.notes())
    warnings.extend(f"{name}: unexpected file, planmap ignores it" for name in reading.unexpected)
    return snapshot, errors, warnings


def report(project: Project) -> tuple[str, bool]:
    """The text of `planmap validate` and whether errors were found."""
    snapshot, errors, warnings = validate(project)
    lines = [f"error: {text}" for text in errors] + [f"warning: {text}" for text in warnings]
    lines.append(f"Tasks: {len(snapshot.tasks)}, decisions: {len(snapshot.decisions)}, "
                 f"errors: {len(errors)}, warnings: {len(warnings)}")
    return "\n".join(lines), bool(errors)
