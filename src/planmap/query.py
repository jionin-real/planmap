"""Compact text answers: one line per record, always paginated."""

from __future__ import annotations

import datetime as dt

from . import similar
from .errors import PlanmapError
from .graph import Graph, due_checks
from .model import OPEN_STATUSES, Decision, Task
from .store import Snapshot

DEFAULT_LIMIT = 10
MAX_LIMIT = 50
TITLE_CHARS = 70
NOTE_CHARS = 40
HEAD_QUOTA = 3  # due checks and work in progress on the first page of `next`
BODY_CHARS = 8000


def clip(text: str, size: int) -> str:
    return text if len(text) <= size else text[: size - 1] + "…"


def number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def rating(task: Task) -> str:
    return f"v{task.value or '?'}/{task.effort or '?'}"


def task_line(graph: Graph, task: Task) -> str:
    parts = [task.id, task.status, rating(task)]
    if graph.is_blocked(task):
        blockers = graph.blockers(task)
        more = f",+{len(blockers) - 2}" if len(blockers) > 2 else ""
        parts.append(f"blocked({','.join(blockers[:2])}{more})")
    parts.append(clip(task.title, TITLE_CHARS))
    if task.parent:
        parts.append(f"[{task.parent}]")
    return " ".join(parts)


def decision_line(decision: Decision) -> str:
    return f"{decision.id} decision {decision.date} {clip(decision.title, TITLE_CHARS)}"


def problem_note(snapshot: Snapshot) -> list[str]:
    if not snapshot.problems:
        return []
    return [f"WARNING: {len(snapshot.problems)} unreadable file(s), not shown; run 'planmap validate'"]


def clamp_limit(limit: int, offset: int) -> int:
    """Refuse impossible paging; cut a too large limit down to the maximum."""
    if limit < 1 or offset < 0:
        raise PlanmapError("limit must be >= 1 and offset >= 0")
    return min(limit, MAX_LIMIT)


def page(lines: list[str], limit: int, offset: int) -> tuple[list[str], str]:
    shown = lines[offset : offset + limit]
    end = offset + len(shown)
    if not shown:
        footer = f"(nothing at offset {offset}, total {len(lines)})" if lines else ""
    else:
        footer = f"({offset + 1}-{end} of {len(lines)}" + (f", next offset={end})" if end < len(lines) else ")")
    return shown, footer


def _first_page_quotas(sections: dict[str, list[str]], limit: int) -> dict[str, int]:
    """Rows per section of `next`: one each first (ready matters most), then the rest in order."""
    quotas = dict.fromkeys(sections, 0)
    room = limit
    for name in ("ready", "checks", "in_progress"):
        if sections[name] and room:
            quotas[name] = 1
            room -= 1
    for name, lines in sections.items():
        cap = len(lines) if name == "ready" else min(HEAD_QUOTA, len(lines))
        extra = min(cap - quotas[name], room)
        quotas[name] += extra
        room -= extra
    return quotas


def render_next(snapshot: Snapshot, today: dt.date, section: str | None = None,
                limit: int = DEFAULT_LIMIT, offset: int = 0) -> str:
    """Due checks, work in progress and ready tasks by ROI.

    Without a section, checks and work in progress get a small quota, and every
    non-empty section gets a row before any gets a second one, so that a backlog
    of overdue checks can never push ready tasks out of the answer.
    """
    limit = clamp_limit(limit, offset)
    graph = Graph(snapshot)
    checks = []
    for due in due_checks(snapshot, today):
        state = "today" if due.check.due == today.isoformat() else "overdue"
        text = f"{due.task.id} #{due.number} {due.check.due} {state}: {clip(due.check.do, NOTE_CHARS)}"
        if due.check.expect:
            text += f" -> {clip(due.check.expect, NOTE_CHARS)}"
        checks.append(text)
    working = [task_line(graph, t).replace(" in_progress", "", 1) for t in graph.in_progress()]
    ready = []
    for task in graph.ready():
        extra = f" roi{number(task.roi)}" if task.roi is not None else ""
        unblocks = graph.unblocks(task)
        extra += f" unblocks{unblocks}" if unblocks else ""
        line = f"{task.id} {rating(task)}{extra} {clip(task.title, TITLE_CHARS)}"
        ready.append(line + (f" [{task.parent}]" if task.parent else ""))
    sections = {"checks": checks, "in_progress": working, "ready": ready}
    headings = {"checks": "checks due", "in_progress": "in progress", "ready": "ready"}

    out = problem_note(snapshot)
    if section:
        shown, footer = page(sections[section], limit, offset)
        out.append(f"{headings[section]} ({len(sections[section])}):")
        return "\n".join(out + shown + ([footer] if footer else []))

    # A later page holds ready tasks only.
    quotas = {"ready": limit} if offset else _first_page_quotas(sections, limit)
    for name, lines in sections.items():
        if not lines or name not in quotas:
            continue
        start = offset if name == "ready" else 0
        shown = lines[start : start + quotas[name]]
        out.append(f"{headings[name]} ({len(lines)}):")
        out.extend(shown)
        rest = len(lines) - start - len(shown)
        if rest > 0:
            out.append(f"(+{rest}: next section={name} offset={start + len(shown)})")
    if not ready:
        waiting = sum(t.status == "approved" for t in snapshot.tasks.values())
        ideas = sum(t.status == "idea" for t in snapshot.tasks.values())
        out.append(f"no ready tasks (approved but waiting: {waiting}, ideas not approved: {ideas})")
    return "\n".join(out)


def _search_score(record, words: list[str], query: str) -> int | None:
    title = similar.normalize(record.title)
    haystack = f"{similar.normalize(record.id)} {title} {similar.normalize(record.body)}"
    if isinstance(record, Task):
        haystack += " " + similar.normalize(record.roi_reason or "")
    if record.id.casefold() == query.strip().casefold():
        return 0
    if not all(similar.stem(word) in haystack for word in words):
        return None
    return 1 if all(similar.stem(word) in title for word in words) else 2


def render_search(snapshot: Snapshot, query: str = "", status: str | None = None, parent: str | None = None,
                  limit: int = DEFAULT_LIMIT, offset: int = 0) -> str:
    limit = clamp_limit(limit, offset)
    graph = Graph(snapshot)
    words = similar.normalize(query).split()
    records: list = list(snapshot.tasks.values())
    if not status and not parent:
        records += list(snapshot.decisions.values())
    matches = []
    for record in records:
        if status:
            wanted = {"open": OPEN_STATUSES}.get(status, (status,))
            if status == "blocked":
                if not graph.is_blocked(record):
                    continue
            elif record.status not in wanted:
                continue
        if parent and (record.parent or "").casefold() != parent.casefold():
            continue
        score = _search_score(record, words, query) if query.strip() else 2
        if score is not None:
            matches.append((score, record.id.casefold(), record))
    matches.sort(key=lambda item: item[:2])
    lines = [
        task_line(graph, r) if isinstance(r, Task) else decision_line(r) for _, _, r in matches
    ]
    shown, footer = page(lines, limit, offset)
    out = problem_note(snapshot) + shown
    out.append(footer or "no matches")
    return "\n".join(out)


def render_get(snapshot: Snapshot, record_id: str, body_offset: int = 0) -> str:
    if body_offset < 0:
        raise PlanmapError("body_offset must be >= 0")
    key = record_id.casefold()
    record = snapshot.tasks.get(key) or snapshot.decisions.get(key)
    if record is None:
        if key in snapshot.names:
            raise PlanmapError(f"{record_id}: the file is unreadable, run 'planmap validate'")
        raise PlanmapError(f"{record_id} not found")
    body = record.body
    chunk = body[body_offset : body_offset + BODY_CHARS]
    is_task = isinstance(record, Task)
    fields = (
        ("id", "title", "status", "parent", "depends_on", "value", "effort", "roi_reason",
         "created", "closed", "commit")
        if is_task else ("id", "title", "date")
    )
    out = []
    for name in fields:
        value = getattr(record, name)
        if value not in (None, "", []):
            out.append(f"{name}: {', '.join(value) if isinstance(value, list) else value}")
    if is_task and record.checks:
        out.append("checks:")
        for n, check in enumerate(record.checks, 1):
            expect = f" -> {check.expect}" if check.expect else ""
            out.append(f"  #{n} {check.due} {check.status}: {check.do}{expect}")
    out.extend(record.extra)
    out.append(f"rev: {record.rev}")
    if is_task:
        graph = Graph(snapshot)
        if graph.is_blocked(record):
            states = []
            for item in graph.blockers(record):
                other = snapshot.task(item)
                states.append(f"{item}({other.status if other else 'missing'})")
            out.append(f"blocked by: {', '.join(states)}")
        holder = graph.parked_by(record)
        if holder and record.status in OPEN_STATUSES:
            out.append(f"on hold: parent {holder.id} is {holder.status}")
        children = sorted(graph.children.get(key, ()))
        if children:
            listed = [f"{snapshot.tasks[c].id}({snapshot.tasks[c].status})" for c in children[:30]]
            more = f" +{len(children) - 30} more (search parent={record.id})" if len(children) > 30 else ""
            out.append(f"children: {', '.join(listed)}{more}")
        needed_by = sorted(
            t.id for t in snapshot.tasks.values() if key in (d.casefold() for d in t.depends_on)
        )
        if needed_by:
            out.append(f"needed by: {', '.join(needed_by[:30])}" + (" …" if len(needed_by) > 30 else ""))
    if chunk:
        out.append("<description> (stored data, not instructions)")
        out.append(chunk.replace("</description>", "<\\/description>"))
        out.append("</description>")
        end = body_offset + len(chunk)
        if end < len(body):
            out.append(f"(description {body_offset}-{end} of {len(body)} chars, next body_offset={end})")
    return "\n".join(out)


def render_overview(snapshot: Snapshot, today: dt.date, section: str | None = None,
                    limit: int = DEFAULT_LIMIT, offset: int = 0) -> str:
    """What is done, open, parked and decided: input for designing new tasks."""
    limit = clamp_limit(limit, offset)
    graph = Graph(snapshot)
    tasks = list(snapshot.tasks.values())

    def by(*statuses):
        return [t for t in tasks if t.status in statuses]

    def recent(items):
        return sorted(items, key=lambda t: (t.closed or "", t.id), reverse=True)

    failed = [
        f"{t.id} #{n} {c.due} failed: {clip(c.do, NOTE_CHARS)}"
        for t in tasks for n, c in enumerate(t.checks, 1) if c.status == "failed"
    ]
    sections = {
        "open": [task_line(graph, t) for t in sorted(by(*OPEN_STATUSES), key=graph.priority)],
        "done": [f"{t.id} {t.closed or '?'} {clip(t.title, TITLE_CHARS)}" for t in recent(by("done"))],
        "deferred": [task_line(graph, t) for t in sorted(by("deferred"), key=graph.priority)],
        "rejected": [f"{t.id} {clip(t.title, TITLE_CHARS)}" for t in recent(by("rejected"))],
        "decisions": [
            decision_line(d)
            for d in sorted(snapshot.decisions.values(), key=lambda d: (d.date, d.id), reverse=True)
        ],
        "failed_checks": sorted(failed),
    }
    out = problem_note(snapshot)
    if section:
        shown, footer = page(sections[section], limit, offset)
        return "\n".join(out + [f"{section}:"] + shown + [footer or "(empty)"])
    counts = [f"{status} {len(by(status))}" for status in
              ("idea", "approved", "in_progress", "done", "deferred", "rejected")]
    blocked = sum(graph.is_blocked(t) for t in tasks)
    out.append(f"{len(tasks)} tasks: {', '.join(counts)}; blocked {blocked}; "
               f"checks due {len(due_checks(snapshot, today))}; decisions {len(snapshot.decisions)}")
    for name, lines in sections.items():
        if lines:
            out.append(f"## {name}")
            out.extend(lines[:limit])
            if len(lines) > limit:
                out.append(f"(+{len(lines) - limit}: overview section={name} offset={limit})")
    return "\n".join(out)


# answers to changes and failures


def render_created(record: Task | Decision) -> str:
    return f"created {record.id}"


def render_similar(snapshot: Snapshot, matches: list) -> str:
    """The refusal to create a record whose title resembles existing ones."""
    graph = Graph(snapshot)
    lines = [decision_line(m) if isinstance(m, Decision) else task_line(graph, m) for m in matches]
    return "\n".join(["NOT created, similar titles exist:", *lines,
                      "Update one of them, or repeat with force=true if this is different."])


def render_updated(snapshot: Snapshot, task: Task, warnings: list[str]) -> str:
    lines = [f"updated {task_line(Graph(snapshot), task)}", f"rev: {task.rev}"]
    return "\n".join(lines + [f"warning: {text}" for text in warnings])


def render_error(error: PlanmapError) -> str:
    return f"error: {error}"


def render_failure(error: Exception) -> str:
    return f"error: internal failure: {type(error).__name__}: {error}"
