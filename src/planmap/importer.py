"""Import a plan from markdown.

Two inputs are understood: the intermediate format (first line
'<!-- planmap-import v1 -->') and plain markdown tables and lists. Free text is
not interpreted. Every non-blank line either ends up in a record or is reported.

A task rewritten into the intermediate format is the converter's reading of the
original: unless every source it names is found, it is marked 'assumed'.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import journal, model, similar, sources, store
from .errors import PlanmapError
from .graph import Graph
from .model import CHECK_STATUSES, CLOSED_STATUSES, EFFORTS, STATUSES, Check, Decision, Task
from .ops import env_actor, today

MARKER = "<!-- planmap-import v1 -->"
HEADING = re.compile(r"^##[ \t]+(task|decision)[ \t]*:[ \t]*(.*)$", re.IGNORECASE)
FIELD = re.compile(r"^([\w-]+)[ \t]*:(?!//)[ \t]*(.*)$")
TASK_FIELDS = {"status", "parent", "depends_on", "value", "effort", "roi_reason",
               "created", "closed", "commit", "check", "source", "waits"}
DECISION_FIELDS = {"date", "source"}
FENCE = re.compile(r"^[ \t]*(```|~~~)")
LIST_ITEM = re.compile(r"^([ \t]*)(?:[-*+]|\d{1,4}[.)])[ \t]+(.*)$")
CHECKBOX = re.compile(r"^\[(.)\][ \t]+(.*)$")
# An id is only taken from a list item when it is clearly marked as one.
ITEM_ID = re.compile(
    r"^(?:\[(?P<a>[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)\]"
    r"|\*\*(?P<b>[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+):?\*\*:?"
    r"|(?P<c>[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)(?::|[ \t]+[—–-](?=[ \t])))"
    r"[ \t]*(?:[—–-][ \t]+)?(?P<title>.+)$"
)
# What looks like a numbered id. Without --id-pattern, reconciliation only counts such a
# word if the sources mark its prefix as one of ids.
DEFAULT_ID_PATTERN = r"\b[A-Z][A-Z0-9]{0,9}-\d+\b"
ID_WORD = re.compile(r"(?<![\w-])[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+(?!\w)")
HEADING_ID = re.compile(
    r"^[ ]{0,3}#{1,6}[ \t]+(?:\[|\*\*|`)?([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)(?!-?\w)")
COLUMNS = {
    "title": ("title", "task", "name", "название", "задача", "заголовок"),
    "id": ("id", "ид", "код", "key"),
    "status": ("status", "статус"),
    "value": ("value", "польза", "ценность"),
    "effort": ("effort", "size", "размер", "трудоёмкость", "трудоемкость"),
    "roi_reason": ("roi_reason", "обоснование"),
    "depends_on": ("depends_on", "depends", "зависит от", "зависит", "зависимости"),
    "parent": ("parent", "родитель"),
    "description": ("description", "описание"),
    "created": ("created", "создана", "создано"),
    "closed": ("closed", "закрыта", "закрыто"),
    "commit": ("commit", "коммит"),
}
STATUS_WORDS = {
    **{status: status for status in STATUSES},
    "in progress": "in_progress", "in-progress": "in_progress",
    "идея": "idea", "одобрено": "approved", "одобрена": "approved",
    "в работе": "in_progress", "готово": "done", "сделано": "done",
    "отложено": "deferred", "отложена": "deferred", "отклонено": "rejected", "отклонена": "rejected",
}


@dataclass
class Entry:
    line: int
    kind: str  # "task" or "decision"
    title: str
    given_id: str | None = None
    alias: str | None = None  # "@name" in the intermediate format
    fields: dict = field(default_factory=dict)
    checks: list = field(default_factory=list)
    body: list[str] = field(default_factory=list)
    parent_entry: "Entry | None" = None  # from list nesting
    refs: list[sources.Ref] = field(default_factory=list)  # 'source:' of the intermediate format
    lines: list[int] = field(default_factory=list)  # its own lines in a plain list or table
    unverified: list[str] = field(default_factory=list)  # why its sources are not all verified
    errors: list[str] = field(default_factory=list)
    skip: str | None = None
    record: Task | Decision | None = None

    @property
    def label(self) -> str:
        return self.given_id or self.alias or "(new)"


@dataclass
class Parsed:
    format: str
    entries: list[Entry] = field(default_factory=list)
    unrecognized: list[tuple[int, str]] = field(default_factory=list)
    notes: list[tuple[int, str]] = field(default_factory=list)  # kept, but worth a look
    marked: list[tuple[int, str]] = field(default_factory=list)  # ids a plain text marks as such
    path: str | None = None  # of a plain file inside the project, to be recorded as the source
    blank: set[int] = field(default_factory=set)  # numbers of its blank lines


INTERMEDIATE = "intermediate v1"


def parse(text: str, default_status: str = "idea") -> Parsed:
    lines = text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n")
    first = next((line.strip() for line in lines if line.strip()), "")
    if first == MARKER:
        return _parse_intermediate(lines, default_status)
    return _parse_plain(lines, default_status)


def _blank(line: str) -> bool:
    """Not str.strip(): a line of one forbidden character is not blank."""
    return not line.strip(model.SPACE_CHARS)


def _check_line(entry: Entry, line: str, number: int) -> bool:
    """Report a forbidden character in a line that becomes part of a description."""
    try:
        model.clean_body(line, f"line {number}")
    except PlanmapError as error:
        entry.errors.append(str(error))
        return False
    return True


# intermediate format

def _parse_intermediate(lines: list[str], default_status: str) -> Parsed:
    parsed = Parsed(INTERMEDIATE)
    entry: Entry | None = None
    in_header = loose = in_fence = False
    for number, line in enumerate(lines, 1):
        match = None if in_fence else HEADING.match(line)
        if FENCE.match(line):
            in_fence = not in_fence
            fence_line = number
        if match:
            entry = _intermediate_heading(match, number, parsed)
            in_header, loose = entry is not None, False
            if entry and entry.kind == "task":
                entry.fields["status"] = default_status
            continue
        if line.strip() == MARKER:
            continue
        if entry is None:
            if not _blank(line) and not re.fullmatch(r"<!--.*-->", line.strip()):
                parsed.unrecognized.append((number, line))
            continue
        known = TASK_FIELDS if entry.kind == "task" else DECISION_FIELDS
        pair = FIELD.match(line)
        if in_header:
            if _blank(line):
                in_header = False
                continue
            if not line.strip() and not _check_line(entry, line, number):
                continue  # nothing but forbidden characters: the header goes on
            if pair and pair.group(1) in known:
                _intermediate_field(entry, pair.group(1), pair.group(2).strip(model.SPACE_CHARS), number)
                continue
            parsed.notes.append((number, f"not a known field, kept in the description: {line.strip()}"))
            if not pair:  # ordinary text without the blank line before it
                in_header, loose = False, True
        elif loose:
            if _blank(line):
                loose = False
            elif pair and pair.group(1) in known:
                entry.errors.append(
                    f"line {number}: field '{pair.group(1)}' follows ordinary text; "
                    "separate the description with a blank line")
        elif line.startswith("## ") and not in_fence:
            parsed.notes.append((number, f"heading is part of the previous description: {line.strip()}"))
        entry.body.append(line)
    if in_fence:
        message = f"line {fence_line}: code block is never closed, later records may be inside it"
        if entry:
            entry.errors.append(message)
        else:
            parsed.unrecognized.append((fence_line, message))
    return parsed


def _title(text: str) -> tuple[str | None, str | None]:
    """(title, None), or (the title with forbidden characters as '?', why it is refused).

    A forbidden character is the fault of one record, not of the whole file.
    """
    try:
        return model.one_line(text, "title"), None
    except PlanmapError as error:
        return model.one_line(model.mark_refused(text)), str(error)


def _intermediate_heading(match, number: int, parsed: Parsed) -> Entry | None:
    kind, rest = match.group(1).lower(), match.group(2)
    ref, bar, title = rest.partition("|")
    ref = ref.strip(model.SPACE_CHARS)  # never drops a forbidden character: it must be refused
    title, refused = _title(title)
    if not bar or not ref or not title:
        parsed.unrecognized.append((number, f"{match.group(0)}   <- expected '## {kind}: ID | Title'"))
        return None
    entry = Entry(number, kind, title)
    if refused:
        entry.errors.append(refused)
    if ref.startswith("@"):
        entry.alias = ref
        if not model.ID_PATTERN.match(ref[1:]):
            entry.errors.append(f"bad temporary name {ref!r}")
    elif ref.lower() != "new":
        entry.given_id = ref
        try:
            model.check_id(ref)
        except PlanmapError as error:
            entry.errors.append(str(error))
    parsed.entries.append(entry)
    return entry


def _source_items(value: str) -> list[str]:
    """The items of a `source:` line: separated by commas; an item in double quotes is taken whole."""
    spaces = model.SPACE_CHARS
    items, rest = [], value
    while rest.strip(spaces):
        rest = rest.lstrip(spaces)
        if rest.startswith('"'):
            end = rest.find('"', 1)
            if end < 0:
                raise PlanmapError("source: a double quote is never closed")
            after = rest[end + 1:].lstrip(spaces)
            if after and not after.startswith(","):
                raise PlanmapError("source: a quoted item must be followed by a comma or the end of the line")
            items.append(rest[1:end].strip(spaces))
            rest = after[1:]
        else:
            head, _, rest = rest.partition(",")
            if head.strip(spaces):
                items.append(head.strip(spaces))
    return items


def _intermediate_field(entry: Entry, name: str, value: str, number: int) -> None:
    if name == "check":
        parts = [part.strip(model.SPACE_CHARS) for part in value.split("|")]
        if len(parts) < 2 or len(parts) > 4:
            entry.errors.append(f"line {number}: check must be 'date | do | expect | status'")
            return
        parts += [""] * (4 - len(parts))
        entry.checks.append((number, parts))
    elif name == "source":
        try:
            parts = _source_items(value)
        except PlanmapError as error:
            entry.errors.append(f"line {number}: {error}")
            return
        for part in parts:
            try:
                entry.refs.append(sources.parse_ref(part, number))
            except PlanmapError as error:
                entry.errors.append(f"line {number}: {error}")
    elif value:
        if name != "status" and name in entry.fields:
            entry.errors.append(f"line {number}: '{name}' given twice")
        entry.fields[name] = value


# plain tables and lists

def _parse_plain(lines: list[str], default_status: str) -> Parsed:
    parsed = Parsed("tables and lists")
    parsed.blank = {number for number, line in enumerate(lines, 1) if _blank(line)}
    stack: list[tuple[int, Entry]] = []  # open list items by indentation
    index, in_fence = 0, False
    while index < len(lines):
        line, number = lines[index], index + 1
        index += 1
        if in_fence or FENCE.match(line):
            in_fence ^= bool(FENCE.match(line))
            indent = len(line) - len(line.lstrip())
            if stack and (indent > stack[-1][0] or _blank(line)):
                stack[-1][1].body.append(line)
                if not _blank(line):
                    _check_line(stack[-1][1], line, number)
                    stack[-1][1].lines.append(number)
            elif not _blank(line):
                parsed.unrecognized.append((number, line))
            continue
        if _blank(line):
            if stack:
                stack[-1][1].body.append("")
            continue
        heading = HEADING_ID.match(line)
        if heading:
            parsed.marked.append((number, heading.group(1)))
        if line.lstrip().startswith("|") and index < len(lines) and _is_separator(lines[index]):
            stack.clear()
            index = _parse_table(lines, index - 1, parsed, default_status)
            continue
        item = LIST_ITEM.match(line)
        if item:
            indent = len(item.group(1).expandtabs(4))
            while stack and stack[-1][0] >= indent:
                stack.pop()
            entry = _list_entry(item.group(2), number, default_status, parsed)
            if entry:
                if stack:
                    entry.parent_entry = stack[-1][1]
                parsed.entries.append(entry)
                stack.append((indent, entry))
            else:
                parsed.unrecognized.append((number, line))
            continue
        indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip(model.SPACE_CHARS))
        owner = next((entry for level, entry in reversed(stack) if indent > level), None)
        if owner:
            _check_line(owner, line, number)
            owner.body.append(line.strip(model.SPACE_CHARS))
            owner.lines.append(number)
        else:
            stack.clear()
            parsed.unrecognized.append((number, line))
    return parsed


def _list_entry(text: str, number: int, default_status: str, parsed: Parsed) -> Entry | None:
    status = default_status
    box = CHECKBOX.match(text)
    extra = None
    if box:
        mark, text = box.group(1), box.group(2)
        if mark in "xX":
            status = "done"
        elif mark != " ":
            extra = f"Checkbox in the original plan: [{mark}]"
            parsed.notes.append((number, f"unknown checkbox [{mark}], status set to {default_status}"))
    given = None
    found = ITEM_ID.match(text.strip(model.SPACE_CHARS))
    if found:
        given = found.group("a") or found.group("b") or found.group("c")
        parsed.marked.append((number, given))
        text = found.group("title")
    title, refused = _title(text)
    if not title:
        return None
    entry = Entry(number, "task", title, given_id=given, fields={"status": status}, lines=[number])
    if refused:
        entry.errors.append(refused)
    if extra:
        entry.body.append(extra)
    return entry


def _cells(line: str) -> list[str]:
    """The cells of a table row. A forbidden character is kept: its record must refuse it."""
    text = line.strip(model.SPACE_CHARS)
    text = text[1:] if text.startswith("|") else text
    text = text[:-1] if text.endswith("|") and not text.endswith("\\|") else text
    return [cell.strip(model.SPACE_CHARS).replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", text)]


def _is_separator(line: str) -> bool:
    cells = _cells(line.strip())  # the line under the header carries no data
    return line.strip().startswith("|") and all(re.fullmatch(r":?-+:?", cell) for cell in cells)


def _parse_table(lines: list[str], start: int, parsed: Parsed, default_status: str) -> int:
    header = _cells(lines[start])
    names = []
    for cell in header:
        plain = cell.strip("*_` ").casefold()
        names.append(next((key for key, words in COLUMNS.items() if plain in words), None))
    usable = "title" in names
    if not usable:
        parsed.unrecognized.append((start + 1, f"{lines[start]}   <- table without a title column"))
    else:
        unknown = [cell for cell, name in zip(header, names) if name is None]
        if unknown:
            parsed.notes.append((start + 1, f"unknown columns, kept in descriptions: {', '.join(unknown)}"))
    index = start + 2
    while index < len(lines) and lines[index].lstrip().startswith("|"):
        line, number = lines[index], index + 1
        index += 1
        cells = _cells(line)
        text, outside = line.strip(), None
        if text != line.strip(model.SPACE_CHARS) and text.startswith("|") and text.endswith("|"):
            cells, outside = _cells(text), line  # a forbidden character before or after the row
        if "id" in names[:len(cells)]:
            cell = cells[names.index("id")].strip("*` ")
            if model.ID_PATTERN.match(cell):
                parsed.marked.append((number, cell))
        if not usable or len(cells) > len(header):
            reason = "" if not usable else "   <- more cells than columns"
            parsed.unrecognized.append((number, line + reason))
            continue
        entry = Entry(number, "task", "", fields={"status": default_status}, lines=[number])
        if outside is not None:
            _check_line(entry, outside, number)
        for position, cell in enumerate(cells):
            name = names[position]
            if not cell or cell in ("-", "—"):
                continue
            if name is None:
                entry.body.append(f"{header[position]}: {cell}")
            elif name == "title":
                title, refused = _title(cell)
                entry.title = title or ""
                if refused:
                    entry.errors.append(refused)
            elif name == "id":
                entry.given_id = cell.strip("*` ")
                try:
                    model.check_id(entry.given_id)
                except PlanmapError as error:
                    entry.errors.append(str(error))
            elif name == "description":
                entry.body.insert(0, cell)
            elif name in names[:position]:
                entry.body.append(f"{header[position]}: {cell}")
            else:
                entry.fields[name] = cell
        if entry.title:
            parsed.entries.append(entry)
        else:
            parsed.unrecognized.append((number, f"{line}   <- row without a title"))
    return index


# planning and writing

@dataclass
class Plan:
    parsed: Parsed
    ready: list[Entry]
    skipped: list[Entry]
    invalid: list[Entry]
    similar: list[str]
    unwritten: list[Entry] = field(default_factory=list)  # ready, but the system failed before they were written
    failure: str = ""
    journal_warning: str | None = None


def plan(parsed: Parsed, snapshot, checker: sources.Checker | None = None) -> Plan:
    """Turn entries into records and decide what can be written. Writes nothing.

    Without a checker no file is named and no repository is known: nothing is verified.
    """
    checker = checker or sources.Checker(None)
    entries = parsed.entries
    for entry in entries:
        if len(checker.files) != 1:
            entry.errors.extend(
                f"line {ref.line}: bare line numbers need exactly one --source; "
                f"write 'path:{ref.written()}'" for ref in entry.refs if ref.bare)
        entry.errors = list(dict.fromkeys(entry.errors))
        entry.skip, entry.record, entry.unverified = None, None, []
    _mark_duplicates(entries)

    index = similar.TitleIndex([*snapshot.tasks.values(), *snapshot.decisions.values()])
    taken = snapshot.taken_ids()
    taken.update(e.given_id.casefold() for e in entries if e.given_id)
    resolved: dict[str, str] = {}  # reference in the file -> final id
    similar_notes: list[str] = []
    for entry in entries:
        existing = None
        if entry.given_id and entry.given_id.casefold() in snapshot.names:
            existing = entry.given_id
            entry.skip = "id already exists, left untouched"
        elif not entry.given_id and not entry.errors:
            pool = snapshot.tasks if entry.kind == "task" else snapshot.decisions
            wanted = similar.normalize(entry.title)
            same = next((r for r in pool.values() if similar.normalize(r.title) == wanted), None)
            if same:
                existing = same.id
                entry.skip = f"same title as {same.id}, left untouched"
        if existing:
            final = existing
        elif entry.given_id:
            final = entry.given_id
        else:
            final = store.new_id("T" if entry.kind == "task" else "D", taken)
            taken.add(final.casefold())
        entry.fields["_id"] = final
        for ref in (entry.given_id, entry.alias):
            if ref and entry.kind == "task":
                resolved[ref.casefold()] = final
        if not entry.skip:
            matches = index.find(entry.title, limit=3)
            if matches:
                similar_notes.append(
                    f"line {entry.line}: '{entry.title}' resembles {', '.join(m.id for m in matches)}"
                )

    for entry in entries:
        if not entry.skip and not entry.errors:
            _build_record(entry, resolved, snapshot)
            if entry.record:
                _set_source(entry, parsed, checker)
    _reject_broken_links(entries, snapshot)
    return Plan(
        parsed,
        ready=[e for e in entries if not e.skip and not e.errors],
        skipped=[e for e in entries if e.skip],
        invalid=[e for e in entries if e.errors and not e.skip],
        similar=similar_notes,
    )


def _mark_duplicates(entries: list[Entry]) -> None:
    for attribute in ("given_id", "alias"):
        seen: dict[str, list[Entry]] = {}
        for entry in entries:
            value = getattr(entry, attribute)
            if value:
                seen.setdefault(value.casefold(), []).append(entry)
        for group in seen.values():
            if len(group) > 1:
                where = ", ".join(str(e.line) for e in group)
                for entry in group:
                    message = f"{getattr(entry, attribute)} is used more than once (lines {where})"
                    if message not in entry.errors:
                        entry.errors.append(message)


def _build_record(entry: Entry, resolved: dict[str, str], snapshot) -> None:
    fields = entry.fields

    def attempt(action):
        try:
            return action()
        except PlanmapError as error:
            entry.errors.append(str(error))
            return None

    def reference(text: str, role: str):
        key = text.strip(model.SPACE_CHARS).strip("*`").casefold()
        if key in resolved:
            return resolved[key]
        existing = snapshot.task(key)
        if existing:
            return existing.id
        entry.errors.append(f"{role}: unknown task {text.strip(model.SPACE_CHARS)}")
        return None

    body = attempt(lambda: model.clean_body("\n".join(entry.body))) or ""
    if entry.kind == "decision":
        date = attempt(lambda: model.check_date(fields.get("date", ""), "date"))
        if not body:
            entry.errors.append("a decision needs a description: why")
        if not entry.errors:
            entry.record = Decision(id=fields["_id"], title=entry.title, date=date, body=body)
        return

    task = Task(id=fields["_id"], title=entry.title, body=body)
    word = fields["status"].strip(model.SPACE_CHARS).strip("*`").casefold()
    status = STATUS_WORDS.get(word)
    if status is None:
        entry.errors.append(f"unknown status {fields['status']!r}; use {', '.join(STATUSES)}")
    task.status = status or "idea"
    if "value" in fields:
        task.value = attempt(lambda: model.check_value(model.one_line(fields["value"], "value")))
    if "effort" in fields:
        task.effort = attempt(
            lambda: model.check_choice(fields["effort"].upper(), tuple(EFFORTS), "effort"))
    for key in ("roi_reason", "commit", "waits"):
        setattr(task, key, attempt(lambda: model.one_line(fields.get(key), key)))
    for key in ("created", "closed"):
        if fields.get(key):
            setattr(task, key, attempt(lambda: model.check_date(fields[key], key)))
    task.created = task.created or today().isoformat()
    if task.status not in CLOSED_STATUSES and task.closed:
        entry.errors.append(f"closed date given for status {task.status}")
    if "parent" in fields:
        task.parent = reference(fields["parent"], "parent")
    elif entry.parent_entry is not None:
        task.parent = entry.parent_entry.fields["_id"]
    names = [n for n in re.split(r"[,;]", fields.get("depends_on", "")) if n.strip(model.SPACE_CHARS)]
    deps = [reference(name, "depends_on") for name in names]
    task.depends_on = list(dict.fromkeys(d for d in deps if d))
    for number, (due, do, expect, state) in entry.checks:
        check = attempt(lambda: Check(
            due=model.check_date(due, f"line {number}: check date"),
            do=model.one_line(do, f"line {number}: check do") or _fail(f"line {number}: check needs an action"),
            expect=model.one_line(expect, f"line {number}: check expect"),
            status=model.check_choice(state or "pending", CHECK_STATUSES, f"line {number}: check status"),
        ))
        if check:
            task.checks.append(check)
    if not entry.errors:
        entry.record = task


def _set_source(entry: Entry, parsed: Parsed, checker: sources.Checker) -> None:
    """Record where the record comes from: only what has been verified."""
    record = entry.record
    if parsed.format != INTERMEDIATE:
        # Read as written, nothing is interpreted: the lines of a file of the project are enough.
        if parsed.path:
            record.source = [f"{parsed.path}:{span}" for span in _spans(entry.lines, parsed)]
        return
    found = []
    for ref in entry.refs:
        text, reason = checker.check(ref)
        if reason:
            entry.unverified.append(reason)
        else:
            found.append(text)
    record.source = list(dict.fromkeys(found))
    if not entry.refs:
        entry.unverified.append("no source")
    if entry.unverified and isinstance(record, Task):
        record.basis = "assumed"


def _spans(numbers: list[int], parsed: Parsed) -> list[str]:
    """Line numbers as ranges. Blank lines do not split a range."""
    spans: list[list[int]] = []
    for number in numbers:
        if spans and all(gap in parsed.blank for gap in range(spans[-1][1] + 1, number)):
            spans[-1][1] = number
        else:
            spans.append([number, number])
    return [str(a) if a == b else f"{a}-{b}" for a, b in spans]


def _fail(message: str):
    raise PlanmapError(message)


def _reject_broken_links(entries: list[Entry], snapshot) -> None:
    """A record must not be written if it would point at one that is not, or close a cycle."""
    while True:
        good = {e.record.id.casefold(): e for e in entries if e.record and not e.errors and not e.skip}
        changed = False
        for entry in good.values():
            record = entry.record
            if not isinstance(record, Task):
                continue
            for item in [*record.depends_on, *([record.parent] if record.parent else [])]:
                key = item.casefold()
                if key not in good and key not in snapshot.tasks:
                    entry.errors.append(f"points to {item}, which will not be imported")
                    changed = True
                    break
        if changed:
            continue
        combined = store.Snapshot(tasks=dict(snapshot.tasks))
        combined.tasks.update(
            {key: e.record for key, e in good.items() if isinstance(e.record, Task)})
        graph = Graph(combined)
        for cycle in graph.cycles():
            for name in cycle:
                entry = good.get(name.casefold())
                if entry and not entry.errors:
                    entry.errors.append(f"part of a cycle: {' -> '.join(cycle)}")
                    changed = True
        if not changed:
            return


def write(project: store.Project, parsed: Parsed, skip_invalid: bool,
          checker: sources.Checker | None = None) -> Plan:
    """Re-plan under the lock and create the new files. Never overwrites."""
    checker = checker or sources.Checker(project.root)
    plan(parsed, project.load(), checker)  # asks git (once per commit) before the lock is taken
    with project.lock():
        result = plan(parsed, project.load(), checker)  # the answers are known now
        if result.invalid and not skip_invalid:
            return result
        author = env_actor()
        events = []
        for number, entry in enumerate(result.ready):
            if isinstance(entry.record, Task):
                entry.record.created_by = author
            try:
                project.save(entry.record, create=True)
                events.append(journal.event("import", entry.record, None, author))
            except OSError as error:  # the files written so far stay; a second run does the rest
                result.unwritten = result.ready[number:]
                result.ready = result.ready[:number]
                result.failure = f"{error.strerror or error} ({entry.record.id})"
                break
        result.journal_warning = journal.write(project, events)
    return result


# reconciliation with the original plans

@dataclass
class Reconciliation:
    """What one source mentions that the converted file did not bring in."""

    path: str
    outside: bool
    ids_total: int
    ids_missing: list[tuple[int, str]]
    lookalikes: list[tuple[int, str]]  # look like ids, not counted
    items_total: int
    items_missing: list[tuple[int, str]]
    lines_total: int | None
    lines_uncovered: list[tuple[int, str]]
    bad_ranges: list[str]


def compile_id_pattern(id_pattern: str) -> re.Pattern:
    try:
        return re.compile(id_pattern)
    except (re.error, OverflowError, RecursionError) as error:
        raise PlanmapError(f"bad --id-pattern: {error}") from None


def reconcile(result: Plan, snapshot, checker: sources.Checker,
              id_pattern: str | None = None) -> list[Reconciliation]:
    """Compare each file named by the user with what the converted file brought in.

    Ids are matched exactly. With `id_pattern` every match counts as an id. Without
    it, the ids a source marks as such count, and every word with the prefix of
    one; other words shaped like a numbered id are only listed. List items and
    table rows without an id are matched by line numbers ('source:') or by title,
    which is a heuristic. Tasks buried in prose can only be traced through 'source:'.
    """
    custom = compile_id_pattern(id_pattern) if id_pattern is not None else None
    parsed = [_parse_plain(file.lines, "idea") for file in checker.files]
    marked = {name.casefold() for item in parsed for _, name in item.marked}
    prefixes = {name.split("-")[0] for item in parsed for _, name in item.marked
                if "-" in name and name[0].isalpha()}

    included = [*result.ready, *result.skipped]
    present = set(snapshot.names)
    present.update(e.fields["_id"].casefold() for e in included)
    present.update(e.given_id.casefold() for e in included if e.given_id)
    refs = [(checker.find(ref), ref) for e in included for ref in e.refs if not ref.commit]
    titles = similar.TitleIndex(
        [_Titled(str(i), e.title) for i, e in enumerate(included)] + list(snapshot.tasks.values()))

    out = []
    for file, plain in zip(checker.files, parsed):
        if custom:
            found = [(n, m.group(0)) for n, line in enumerate(file.lines, 1) for m in custom.finditer(line)]
            others = []
        else:
            found = list(plain.marked)
            for number, line in enumerate(file.lines, 1):
                found.extend((number, m.group(0)) for m in ID_WORD.finditer(line)
                             if m.group(0).split("-")[0] in prefixes or m.group(0).casefold() in marked)
            others = [(n, m.group(0)) for n, line in enumerate(file.lines, 1)
                      for m in re.finditer(DEFAULT_ID_PATTERN, line)]
        first_seen = _first_seen(found)
        lookalikes = sorted(v for k, v in _first_seen(others).items() if k not in first_seen)

        spans = [(ref.first, ref.last) for target, ref in refs if target is file]
        total = len(file.lines)
        covered = {n for a, b in spans for n in range(max(a, 1), min(b, total) + 1)}
        bad_ranges = [ref.written(file.label) for target, ref in refs
                      if target is file and not 1 <= ref.first <= ref.last <= total]

        def counted(title: str) -> bool:
            if custom:
                return bool(custom.search(title))
            return any(m.group(0).casefold() in first_seen for m in ID_WORD.finditer(title))

        unnumbered = [e for e in plain.entries
                      if not (e.given_id and e.given_id.casefold() in first_seen) and not counted(e.title)]
        items_missing = [
            (e.line, e.title) for e in unnumbered if e.line not in covered and not titles.find(e.title, 1)
        ]

        lines_total, uncovered = None, []
        if refs:
            meaningful = [
                (n, line) for n, line in enumerate(file.lines, 1)
                if line.strip() and not line.lstrip().startswith("#")
                and not re.fullmatch(r"[\s|:*_=-]+", line)
            ]
            lines_total = len(meaningful)
            uncovered = [(n, line) for n, line in meaningful if n not in covered]
        out.append(Reconciliation(
            file.label, not file.inside, len(first_seen),
            sorted(v for k, v in first_seen.items() if k not in present), lookalikes,
            len(unnumbered), items_missing, lines_total, uncovered, bad_ranges))
    return out


def _first_seen(found: list[tuple[int, str]]) -> dict[str, tuple[int, str]]:
    first: dict[str, tuple[int, str]] = {}
    for number, name in sorted(found, key=lambda item: item[0]):
        first.setdefault(name.casefold(), (number, name))
    return first


@dataclass
class _Titled:
    id: str
    title: str


# report

def report(result: Plan, written: bool, recons: list[Reconciliation] | tuple = ()) -> str:
    parsed = result.parsed
    tasks = sum(e.kind == "task" for e in parsed.entries)
    assumed = [e for e in result.ready if isinstance(e.record, Task) and e.record.basis]
    unverified = [e for e in result.ready if isinstance(e.record, Decision) and e.unverified]
    out = [
        f"Format: {parsed.format}",
        f"Records recognized: {len(parsed.entries)} (tasks {tasks}, decisions {len(parsed.entries) - tasks})",
        f"  {'written' if written else 'can be written'}: {len(result.ready)}",
        f"  skipped, already in the plan: {len(result.skipped)}",
        f"  with errors: {len(result.invalid)}",
        f"Tasks {'marked' if written else 'to be marked'} assumed: {len(assumed)}",
        f"Unrecognized lines: {len(parsed.unrecognized)}",
    ]

    def block(title: str, rows: list[str]):
        if rows:
            out.append("")
            out.append(f"{title} ({len(rows)}):")
            out.extend(f"  {row}" for row in rows)

    block("Records" if written else "Records preview", [
        f"line {e.line}: {e.record.id if e.given_id else e.alias or 'new id'} "
        f"{getattr(e.record, 'status', 'decision')} {e.record.title}"
        + (f" [in {e.parent_entry.title}]" if e.parent_entry else "")
        for e in result.ready
    ])
    block("With errors, will not be written" if not written else "With errors, not written", [
        f"line {e.line}: {e.label} {e.title}: {'; '.join(e.errors)}" for e in result.invalid
    ])
    block("Skipped", [f"line {e.line}: {e.label} {e.title}: {e.skip}" for e in result.skipped])
    block("Assumed, left out of 'next' until confirmed", [
        f"line {e.line}: {e.title}: {'; '.join(e.unverified)}" for e in assumed
    ])
    block("Decisions with unverified or no sources", [
        f"line {e.line}: {e.title}: {'; '.join(e.unverified)}" for e in unverified
    ])
    block("Unrecognized", [f"line {n}: {text.strip(model.SPACE_CHARS)}" for n, text in parsed.unrecognized])
    block("Notes", [f"line {n}: {text}" for n, text in parsed.notes])
    block("Similar titles", result.similar)

    for recon in recons:
        path = recon.path
        out.append("")
        out.append(f"Reconciliation with {path}")
        if recon.outside:
            out.append("  outside the project: references to it are not stored; copy it into the project")
        out.append(f"  ids in the original: {recon.ids_total}, included: {recon.ids_total - len(recon.ids_missing)}, "
                   f"missing: {len(recon.ids_missing)}")
        out.append(f"  list items and table rows without an id: {recon.items_total}, "
                   f"matched: {recon.items_total - len(recon.items_missing)}, "
                   f"unmatched: {len(recon.items_missing)} (matching by title is approximate)")
        if recon.lines_total is None:
            out.append("  line by line check is impossible: the file has no 'source:' line references; "
                       "tasks described in running text are not checked")
        else:
            out.append(f"  meaningful lines in the original: {recon.lines_total}, "
                       f"covered by 'source:' fields: {recon.lines_total - len(recon.lines_uncovered)}")
        block("Missing ids", [f"{path}:{n}: {i}" for n, i in recon.ids_missing])
        block("Look like ids, not counted", [f"{path}:{n}: {i}" for n, i in recon.lookalikes])
        block("Unmatched items", [f"{path}:{n}: {t}" for n, t in recon.items_missing])
        block("Uncovered lines", [f"{path}:{n}: {t.strip()}" for n, t in recon.lines_uncovered])
        block("Bad source ranges", recon.bad_ranges)
    return "\n".join(out)


# the whole run


def run(project: store.Project, file: str, *, source: list[str] | None = None, write_files: bool = False,
        skip_invalid: bool = False, status: str = "idea",
        id_pattern: str | None = None) -> tuple[str, bool]:
    """Read, preview or write, and reconcile. Returns the text and whether some records have errors.

    Everything wrong with the input is found before anything is written.
    """
    if id_pattern is not None:
        compile_id_pattern(id_pattern)
    original = sources.read(project.root, file)
    files: list[sources.SourceFile] = []
    for name in source or ():
        item = sources.read(project.root, name)
        if sources.same_file(item, original):
            raise PlanmapError(f"{name}: the file being imported cannot be its own --source")
        if not any(sources.same_file(item, other) for other in files):
            files.append(item)
    parsed = parse("\n".join(original.lines), status)
    if parsed.format != INTERMEDIATE and original.inside:
        try:
            model.check_source(f"{original.label}:1")
            parsed.path = original.label
        except PlanmapError:
            parsed.notes.append((1, f"this path cannot be stored in 'source': {original.label}"))
    checker = sources.Checker(project.root, files)
    before = project.load()
    if write_files:
        result = write(project, parsed, skip_invalid, checker)
        written = bool(not result.invalid or skip_invalid)
    else:
        result, written = plan(parsed, before, checker), False
    recons = reconcile(result, before, checker, id_pattern)
    if result.failure:
        ids = lambda entries: ", ".join(e.record.id for e in entries) or "none"
        outcome = (f"error: writing stopped: {result.failure}\n"
                   f"Written ({len(result.ready)}): {ids(result.ready)}\n"
                   f"Not written ({len(result.unwritten)}): {ids(result.unwritten)}\n"
                   "Run the same command again: the records written are skipped.")
    elif written:
        outcome = f"Files written: {len(result.ready)}. Check with: planmap validate"
    elif write_files:
        outcome = "Nothing written: some records have errors. Fix them or add --skip-invalid."
    else:
        outcome = "This is a preview, nothing was written. Add --write to write."
    if result.journal_warning:
        outcome += f"\nwarning: {result.journal_warning}"
    return f"{report(result, written, recons)}\n\n{outcome}", bool(result.invalid or result.failure)
