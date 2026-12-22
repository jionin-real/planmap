"""Changes to the plan. Every change re-reads the files under the project lock."""

from __future__ import annotations

import copy
import datetime as dt
import os
import secrets

from . import journal, model, query, shared, similar, store
from .errors import PlanmapError
from .graph import Graph
from .model import ACTOR_MAX, CLOSED_STATUSES, STATUSES, Check, Claim, Decision, Task

CLAIM_MINUTES = 240  # taken by status=in_progress
CLAIM_MAX_MINUTES = 7 * 24 * 60
SUFFIX_LENGTH = 4
ACTOR_VARIABLE = "PLANMAP_ACTOR"
NO_CLAIM = f"no claim taken: set the environment variable {ACTOR_VARIABLE} to your name"


class SimilarTitles(PlanmapError):
    def __init__(self, matches):
        self.matches = matches
        super().__init__("similar titles exist")


class NotCreated(str):
    """The reply of an add that created nothing, so a caller can tell it from success."""


def today() -> dt.date:
    return dt.date.today()


def env_actor() -> str | None:
    """The declared name of whoever acts. The operating system user name is never used."""
    return model.clean_actor(os.environ.get(ACTOR_VARIABLE))


def session_actor(client_name) -> str:
    """The name of one MCP server process: declared, or the client name plus a random suffix."""
    declared = env_actor()
    if declared:
        return declared
    name = model.clean_actor(client_name, ACTOR_MAX - SUFFIX_LENGTH - 1) or "mcp"
    return f"{name}#{''.join(secrets.choice(store.ID_ALPHABET) for _ in range(SUFFIX_LENGTH))}"


def _claim_for(actor: str, minutes: int) -> Claim:
    return Claim(actor, model.utc_now() + dt.timedelta(minutes=minutes))


def _claimed(task_id: str, claim: Claim) -> str:
    return f"{task_id} is claimed by {claim.holder} until {claim.until}"


def _activity(project: store.Project, task_id: str, claim: Claim) -> str:
    """When the holder last changed this task, so a caller can tell a claim worked on from a left one."""
    return query.last_change_text(claim.holder, journal.last_change(project, task_id, claim.holder),
                                  model.utc_now())


def _journal(notes: list[str] | None, project: store.Project, events: list) -> None:
    """Record the events; a failure becomes a warning, the change stands."""
    warning = journal.write(project, events)
    if warning and notes is not None:
        notes.append(warning)


def _last(warnings: list[str]) -> list[str]:
    """The warning about the journal comes last."""
    return sorted(warnings, key=lambda text: text.startswith("journal not written"))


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


def _linked(snapshot, ids: list[str] | None, role: str) -> list[str]:
    """The canonical spelling of the decisions a new one replaces or amends."""
    found = []
    for item in ids or []:
        model.check_id(item)
        decision = snapshot.decisions.get(item.casefold())
        if decision is None:
            if snapshot.task(item):
                raise PlanmapError(f"{role}: {item} is a task, not a decision")
            hint = " (its file is unreadable, run 'planmap validate')" if item.casefold() in snapshot.names else ""
            raise PlanmapError(f"{role}: decision {item} not found{hint}")
        found.append(decision.id)
    return _unique(found)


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
        place=model.check_place(data.get("place"), "check place"),
    )


def _change_check(task: Task, change: dict) -> None:
    number = change.get("n")
    if not isinstance(number, int) or not 1 <= number <= len(task.checks):
        raise PlanmapError(f"{task.id} has {len(task.checks)} checks, there is no #{number}")
    if "status" not in change and "place" not in change:
        raise PlanmapError("check needs a status or a place")
    check = task.checks[number - 1]
    if "status" in change:
        check.status = model.check_choice(change["status"], model.CHECK_STATUSES, "check status")
    if "place" in change:
        check.place, check.misread = model.check_place(change["place"], "check place"), ""
        check.extra = [pair for pair in check.extra if pair[0] != "place"]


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
    if "waits" in fields:
        task.waits = model.one_line(fields["waits"], "waits")
    if "place" in fields:
        model.replace_misread(task, "place")
        task.place = model.check_place(fields["place"])
    if "origin" in fields:
        model.replace_misread(task, "origin")
        task.origin = model.check_choice(fields["origin"], model.ORIGINS, "origin") if fields["origin"] else None
    if "commit" in fields:
        task.commit = model.one_line(fields["commit"])


REPLACED_CHARS = 60
REPLACED_FIELDS = ("title", "parent", "value", "effort", "roi_reason", "commit", "waits", "origin", "place")


def _replaced(project: store.Project, old: Task, task: Task, fields: dict, actor: str | None) -> list[str]:
    """What an update without `rev` overwrote: one warning per field, with the old value.

    Not for a cleared `waits` (what it waited for has happened), nor for a value that this same
    actor left there, by the journal.
    """
    replaced = {}
    for name in REPLACED_FIELDS:
        before = getattr(old, name) or ", ".join(item.text for item in old.misread if item.key == name)
        if name in fields and before not in (None, "") and before != getattr(task, name):
            if name != "waits" or task.waits:
                replaced[name] = str(before)
    last = journal.last_changes(project, task.id, list(replaced)) if replaced and actor else {}
    out = [f'no rev given, replaced {name} "{query.clip(before, REPLACED_CHARS)}"'
           for name, before in replaced.items() if not journal.left_by(last.get(name), name, before, actor)]
    dropped = [item for item in old.depends_on if item not in task.depends_on]
    if dropped:
        out.append(f'no rev given, removed depends_on "{query.clip(", ".join(dropped), REPLACED_CHARS)}"')
    return out


def _consequences(graph: Graph, task: Task, old: Task, was_blocked: list[Task]) -> list[str]:
    """What a change of status did to other tasks: whom it unblocked, and a parent left with no open child."""
    out = []
    freed = [t for t in was_blocked if t is not task and t.status in model.OPEN_STATUSES and not graph.is_blocked(t)]
    if freed:
        out.append(query.unblocked_text(sorted(freed, key=graph.priority)))
    parent = graph.tasks.get(task.parent.casefold()) if task.parent else None
    if (parent and parent.status in model.OPEN_STATUSES and task.status in CLOSED_STATUSES
            and old.status not in CLOSED_STATUSES and graph.all_children_closed(parent)):
        out.append(query.children_closed_text(parent, graph.children_closed(parent)[1]))
    return out


def _set_status(task: Task, status: str, actor: str | None) -> None:
    model.check_choice(status, STATUSES, "status")
    task.status = status
    if status not in CLOSED_STATUSES:
        task.closed = task.closed_by = None
    elif not task.closed:
        task.closed, task.closed_by = today().isoformat(), actor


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
             checks: list[dict] | None = None, force: bool = False, actor: str | None = None,
             notes: list[str] | None = None, **fields) -> Task:
    """Create a task. A warning about the journal, if any, is added to `notes`."""
    title = _title(title)
    if fields.get("effort") == "":  # only an update can clear
        model.check_choice("", tuple(model.EFFORTS), "effort")
    with project.lock():
        snapshot = project.load()
        if not force:
            matches = similar.TitleIndex(snapshot.tasks.values()).find(title)
            if matches:
                raise SimilarTitles(matches)
        task = Task(id=_new_or_given_id(snapshot, task_id, "T"), title=title,
                    created=today().isoformat(), created_by=actor, body=model.clean_body(description))
        _set_status(task, status, actor)
        _apply_simple_fields(task, fields)
        if parent:
            task.parent = _existing(snapshot, parent, "parent")
        task.depends_on = _unique([_existing(snapshot, item, "depends_on") for item in depends_on or []])
        task.checks = [build_check(item) for item in checks or []]
        snapshot.tasks[task.id.casefold()] = task
        _reject_cycle(snapshot, task)
        claim = None
        if status == "in_progress" and actor and not model.is_review(task.waits):
            # A claim can outlive its file, for instance after a switch of branches.
            other = Graph(snapshot, actor).foreign_claim(task)
            if other:
                raise PlanmapError(f"{_claimed(task.id, other)} ({_activity(project, task.id, other)}); "
                                   "use another id")
            claim = _claim_for(actor, CLAIM_MINUTES)
        with project.claiming(task.id, claim):
            project.save(task, create=True)
        _journal(notes, project, [journal.event("add", task, None, actor)])
    return task


def add_decision(project: store.Project, title: str, why: str, *, decision_id: str | None = None,
                 date: str | None = None, replaces: list[str] | None = None, amends: list[str] | None = None,
                 force: bool = False, actor: str | None = None, notes: list[str] | None = None) -> Decision:
    title = _title(title)
    body = model.clean_body(why)
    if not body:
        raise PlanmapError("a decision needs a description: why it was taken")
    with project.lock():
        snapshot = project.load()
        links = {"replaces": _linked(snapshot, replaces, "replaces"), "amends": _linked(snapshot, amends, "amends")}
        both = set(links["replaces"]) & set(links["amends"])
        if both:
            raise PlanmapError(f"{', '.join(sorted(both))}: either replaced or amended, not both")
        if not force:
            # A decision about the same thing as the one it names is meant to be alike.
            named = {*links["replaces"], *links["amends"]}
            matches = similar.TitleIndex(
                d for d in snapshot.decisions.values() if d.id not in named).find(title)
            if matches:
                raise SimilarTitles(matches)
        decision = Decision(
            id=_new_or_given_id(snapshot, decision_id, "D"), title=title, body=body,
            date=model.check_date(date, "date") if date else today().isoformat(), **links,
        )
        project.save(decision, create=True)
        _journal(notes, project, [journal.event("add", decision, None, actor)])
    return decision


def update_task(project: store.Project, task_id: str, *, rev: str | None = None,
                actor: str | None = None, claim: int | None = None, force: bool = False,
                confirm: bool = False, cli: bool = False, remarks: list[str] | None = None,
                **fields) -> tuple[Task, list[str]]:
    """Change the named fields only. Returns the task and warnings; what else the change did,
    and nobody needs to mend, is added to `remarks`.

    Someone else's claim guards the status and the claim itself unless `force`. So does what
    another working copy of the clone left: its claim in force, or a task it has closed or put off.
    Closing (`done` or `rejected`) passes over a claim in force, here or in another copy, and
    releases it: a task is usually closed by whoever reviews it, not by the chat that took it.
    `waits="review"` hands the task over: it releases the caller's own claim, and closing the task
    clears it.
    """
    if not fields and claim is None and not confirm:
        raise PlanmapError("nothing to change")
    if claim is not None and not 0 <= claim <= CLAIM_MAX_MINUTES:
        raise PlanmapError(f"claim must be 0 (release) or 1-{CLAIM_MAX_MINUTES} minutes, got {claim}")
    warnings: list[str] = []
    warnings_journal: list[str] = []
    told = remarks if remarks is not None else []
    # The shared lock is taken inside the project lock, always in this order.
    writing = claim is not None or "status" in fields
    hands_over = claim is None and model.is_review(fields.get("waits"))
    with project.lock(), shared.peers(project, writing or hands_over) as peers:
        snapshot = project.load()
        task = snapshot.task(task_id)
        if task is None:
            if task_id.casefold() in snapshot.decisions:
                raise PlanmapError(query.decisions_stay_text(snapshot.decisions[task_id.casefold()].id, cli))
            _existing(snapshot, task_id, "update")
        before = model.serialize_task(task)
        old = copy.deepcopy(task)

        if "description" in fields and rev != task.rev:
            raise PlanmapError(
                f"replacing the description needs the current rev: call get {task.id} again "
                "(someone may have edited it), or use 'append'"
            )
        if rev is not None and rev != task.rev:
            raise PlanmapError(f"stale rev, nothing changed: {task.id} was edited, call get {task.id} again")

        graph = Graph(snapshot, actor)
        held, foreign = graph.claim(task), graph.foreign_claim(task)
        status = None
        if "status" in fields:
            status = model.check_choice(fields["status"], STATUSES, "status")
        # Taken now: the graph reads the tasks when first asked, and the task is about to change.
        was_blocked = [t for t in snapshot.tasks.values() if graph.is_blocked(t)] if status == "done" else []
        takes = status == "in_progress"
        moves = status is not None and status != task.status
        touches_claim = claim is not None or takes or moves
        closes = status in CLOSED_STATUSES
        activity = _activity(project, task.id, foreign) if foreign else ""
        if foreign and touches_claim and not force and not closes:
            raise PlanmapError(f"{_claimed(task.id, foreign)} ({activity}); nothing changed, "
                               f"{query.claimed_hint(cli)}")
        away = peers.other(task)
        away_live = away is not None and away.live(model.utc_now())
        guarded = away is not None and (away.state != "in_progress" or away_live)
        closes_over = bool(not force and closes and (foreign or (guarded and away_live)))
        if guarded and touches_claim and not force and not (closes and away_live):
            raise PlanmapError(
                f"{query.elsewhere_text(task.id, away)}; nothing changed, {query.claimed_hint(cli)}")

        if confirm:
            if task.basis != "assumed":
                raise PlanmapError(f"{task.id} is not marked assumed, there is nothing to confirm")
            task.basis = None
        if "description" in fields:
            task.body = model.clean_body(fields["description"])
        if fields.get("append"):
            addition = model.clean_body(fields["append"])
            task.body = f"{task.body}\n\n{addition}" if task.body else addition
        if fields.get("log"):
            entry = model.clean_body(fields["log"], "log")
            if len(entry) > model.LOG_ENTRY_MAX:
                raise PlanmapError(f"log takes up to {model.LOG_ENTRY_MAX} characters, got {len(entry)}: "
                                   "shorten it, or split it into several entries")
            if entry:
                task.log = model.with_entry(task.log, entry, model.utc_now(), actor)
        model.check_text(task)
        if "title" in fields:
            task.title = _title(fields["title"])
        if fields.get("value") == 0:
            fields["value"] = None  # only an update can clear; add_task rejects 0
        _apply_simple_fields(task, fields)
        if closes and "waits" not in fields and model.is_review(task.waits):
            task.waits = None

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
        if rev is None:
            warnings.extend(_replaced(project, old, task, fields, actor))

        if fields.get("add_checks"):
            task.checks.extend(build_check(item) for item in fields["add_checks"])
        if fields.get("check"):
            _change_check(task, fields["check"])

        if takes and not moves and held is None:
            warnings.append("was already in_progress: another chat may be working on it")
        if moves:
            _set_status(task, status, actor)
            graph = Graph(snapshot, actor)
            if status in ("in_progress", "done") and graph.blockers(task):
                warnings.append(f"still blocked by {', '.join(graph.blockers(task))}")
            if status == "done" and graph.has_open_children(task):
                warnings.append("has unfinished child tasks")
            told.extend(_consequences(graph, task, old, was_blocked))
        elif task.status == "idea" and (fields.get("append") or fields.get("log")):
            told.append(query.still_idea_text(task.id, cli))
        if fields.get("status") == "done" and task.waits and "waits" not in fields:
            warnings.append(f"still waits: {query.clip(task.waits, REPLACED_CHARS)}")

        if claim:
            if task.status != "in_progress":
                raise PlanmapError(f"{task.id} is {task.status}: only a task in_progress can be claimed")
            if not actor:
                raise PlanmapError(f"a claim needs a holder: set {ACTOR_VARIABLE}")
        new_claim = None
        if actor and (claim or (claim is None and takes and not hands_over)):
            new_claim = _claim_for(actor, claim or CLAIM_MINUTES)
            if claim is None and held and not foreign:  # a repeated status never shortens
                new_claim.expires = max(new_claim.expires, held.expires)
        gives_up = hands_over and held is not None and foreign is None
        release = new_claim is None and (
            claim == 0 or gives_up or (moves and task.status != "in_progress") or (takes and foreign is not None)
        )

        with project.claiming(task.id, new_claim):
            if model.serialize_task(task) != before:
                project.save(task)
                journaled = journal.event("update", task, old, actor)
            else:
                journaled = None
        _journal(warnings_journal, project, [journaled])
        if release and not project.remove_claim(task.id):
            warnings.append("the claim file could not be removed, run 'planmap validate'")
        if foreign:
            if closes_over:
                warnings.append(f"released the claim of {foreign.holder}, held until {foreign.until} ({activity})")
            elif touches_claim:
                warnings.append(f"claim taken from {foreign.holder} ({activity})")
            else:
                warnings.append(f"{_claimed(task.id, foreign)} ({activity})")
        if gives_up and not moves:
            told.append(query.HANDED_OVER)
        # force replaces the other copy's record even when the status stays as it was; so does closing.
        replaces = bool((force or closes_over) and writing and away)
        # Handed over for review there, and that is merged here: closing it is what was asked for.
        reviewed = (closes and model.is_review(old.waits) and away is not None
                    and away.state == "in_progress" and not away_live)
        if away and not reviewed:
            text = query.elsewhere_text(task.id, away)
            warnings.append(f"overridden: {text}" if guarded and replaces else text)
        if takes or moves or claim or replaces:
            peers.publish(task, new_claim, actor)
        elif claim == 0 or gives_up:  # a release only changes this copy's own record
            record = peers.read(task.id)
            if record and peers.own(record):
                peers.publish(task, None, actor)
        warnings.extend(peers.warnings())
    return task, warnings + warnings_journal


# changes that answer with text


def add_reply(project: store.Project, title: str, *, kind: str = "task", force: bool = False,
              actor: str | None = None, cli: bool = False, **fields) -> str:
    """Create a task or a decision from the fields of one request."""
    record_id = fields.pop("id", None)
    warnings = []
    try:
        if kind == "decision":
            extra = sorted(set(fields) - {"description", "replaces", "amends"})
            if extra:
                raise PlanmapError("a decision takes only title, description, id, replaces, amends; "
                                   f"got {', '.join(extra)}")
            record = add_decision(
                project, title, fields.pop("description", ""), decision_id=record_id, force=force,
                actor=actor, notes=warnings, **fields
            )
        else:
            if "replaces" in fields or "amends" in fields:
                raise PlanmapError(query.links_error(cli))
            record = add_task(project, title, task_id=record_id, force=force, actor=actor, notes=warnings, **fields)
            if record.status == "in_progress" and not actor:
                warnings.append(NO_CLAIM)
    except SimilarTitles as found:
        return NotCreated(query.render_similar(shared.load(project), found.matches, actor, cli))
    return query.render_created(record, _last(warnings))


def update_reply(project: store.Project, task_id: str, *, actor: str | None = None, cli: bool = False,
                 **fields) -> str:
    remarks: list[str] = []
    task, warnings = update_task(project, task_id, actor=actor, cli=cli, remarks=remarks, **fields)
    if fields.get("status") == "in_progress" and not actor:
        warnings.append(NO_CLAIM)
    return query.render_updated(shared.load(project), task, _last(warnings), actor, cli, remarks)
