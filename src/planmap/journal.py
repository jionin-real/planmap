"""The change journal: .planmap/journal/YYYY-MM.log, one JSON object per line.

The journal is not a source of truth. Writing happens under the project lock, after the
record itself; a failure is reported to the caller and never undoes the change. Reading
skips every line it cannot use and says how many it skipped.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import stat
from dataclasses import dataclass, field

from . import model, osfiles
from .errors import PlanmapError

FOLDER = "journal"
MAX_LINE_BYTES = 4096
VALUE_CHARS = 80
SHRINK_TO = (80, 40, 20, 8)  # a line too long for the limit is written again with shorter values
MAX_READ_BYTES = 1_000_000
OPS = ("add", "update", "import")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")
_STAMP = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,6}))?Z")
_FILE = re.compile(r"(?:19|20|21)[0-9]{2}-(?:0[1-9]|1[0-2])\.log")
TASK_FIELDS = ("title", "status", "parent", "value", "effort", "roi_reason", "waits", "commit", "basis", "closed",
               "origin", "place")


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _clip(text: str, size: int) -> str:
    return text if len(text) <= size else text[: size - 1] + "…"


def _scalar(value) -> str | None:
    return None if value in (None, "") else str(value)


# what changed

def _list_summary(old: list[str], new: list[str]) -> str:
    before, after = {item.casefold() for item in old}, {item.casefold() for item in new}
    added = [item for item in new if item.casefold() not in before]
    dropped = [item for item in old if item.casefold() not in after]
    return " ".join([f"+{item}" for item in added] + [f"-{item}" for item in dropped])


def _checks_summary(old, new) -> str:
    parts = []
    for n, (a, b) in enumerate(zip(old, new), 1):
        if a.status != b.status:
            parts.append(f"#{n} {a.status}→{b.status}")
        if a.place != b.place:
            parts.append(f"#{n} place {a.place or '-'}→{b.place or '-'}")
    for n, check in enumerate(new[len(old):], len(old) + 1):
        parts.append(f"+#{n} {check.due} " + (f"place={check.place} " if check.place else "") + check.do)
    return ", ".join(parts)


def changes(old, new) -> dict[str, list]:
    """Field -> [before, after]. `old` None: a record that did not exist, nothing is 'before'.

    Lists and checks are one short summary each: [None, "+T-4"], [None, "#2 pending→passed"].
    """
    result: dict[str, list] = {}
    if isinstance(new, model.Decision):
        names = ("title", "date")
    else:
        names = TASK_FIELDS
    for name in names:
        before = _scalar(getattr(old, name)) if old is not None else None
        after = _scalar(getattr(new, name))
        if before != after:
            result[name] = [before, after]
    for name in ("depends_on",) if isinstance(new, model.Task) else ("replaces", "amends"):
        summary = _list_summary(getattr(old, name) if old else [], getattr(new, name))
        if summary:
            result[name] = [None, summary]
    if isinstance(new, model.Task):
        summary = _checks_summary(old.checks if old else [], new.checks)
        if summary:
            result["checks"] = [None, summary]
    return result


def event(op: str, record, old, actor: str | None) -> dict | None:
    """The event of one record that was added or changed. None if nothing the journal shows changed."""
    if op not in OPS:
        raise ValueError(op)
    shown = changes(old, record)
    body = (old.body if old else "") != record.body
    log = isinstance(record, model.Task) and (old.log if old else "") != record.log
    if not shown and not body and not log:
        return None
    return {"kind": "task" if isinstance(record, model.Task) else "decision", "id": record.id,
            "op": op, "by": actor, "changes": shown, "body": body, "log": log}


def _line(item: dict, when: dt.datetime, size: int) -> bytes:
    shown = {}
    for name, (before, after) in item["changes"].items():
        pair = [None if value is None else model.check_line(_clip(value, size), name) for value in (before, after)]
        shown[name] = pair
    data = {"t": when.astimezone(dt.timezone.utc).strftime(TIME_FORMAT), "by": item["by"],
            "kind": item["kind"], "id": item["id"], "op": item["op"], "changes": shown}
    if item["body"]:
        data["body"] = True
    if item.get("log"):
        data["log"] = True
    model.check_line(data["by"], "by")
    model.check_id(item["id"])
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def encode(item: dict, when: dt.datetime) -> bytes:
    """One journal line without its line feed: UTF-8, no controls, within MAX_LINE_BYTES."""
    for size in SHRINK_TO:
        line = _line(item, when, size)
        if len(line) + 1 <= MAX_LINE_BYTES:
            return line
    raise PlanmapError(f"the journal line of {item['id']} is longer than {MAX_LINE_BYTES} bytes")


# writing

def write(project, items: list[dict]) -> str | None:
    """Append the events, under the project lock. Returns the warning to show, or None.

    Never raises: the change is already made.
    """
    items = [item for item in items if item]
    if not items:
        return None
    try:
        _append(project, items)
    except (PlanmapError, OSError) as error:
        reason = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
        return f"journal not written: {reason}"
    return None


def _append(project, items: list[dict]) -> None:
    when = now()
    lines = [encode(item, when) + b"\n" for item in items]
    folder_new = not os.path.lexists(project.base / FOLDER)
    folder = project.subdir(FOLDER, create=True)
    if folder_new:
        osfiles.sync_directory(project.base)
    path = folder / when.strftime("%Y-%m.log")
    file_new = not os.path.lexists(path)
    try:
        handle = osfiles.open_append(path)
    except osfiles.IsLink as error:
        raise PlanmapError(f"{project.relative(path)}: {error.strerror}") from None
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode):
            raise PlanmapError(f"{project.relative(path)} is not a regular file")
        data = b"".join(lines)
        if info.st_size:  # a process killed in the middle of a line leaves no line feed
            os.lseek(handle, info.st_size - 1, os.SEEK_SET)
            if os.read(handle, 1) != b"\n":
                data = b"\n" + data
        view = memoryview(data)
        while view:
            view = view[os.write(handle, view):]
        os.fsync(handle)
    finally:
        os.close(handle)
    if file_new:
        osfiles.sync_directory(folder)


# reading

@dataclass
class Event:
    t: str
    by: str | None
    kind: str
    id: str
    op: str
    changes: dict
    body: bool
    log: bool = False


@dataclass
class Reading:
    events: list[Event] = field(default_factory=list)  # oldest first
    skipped: dict[str, int] = field(default_factory=dict)  # file -> lines that could not be used
    problems: list[str] = field(default_factory=list)  # whole files or the folder that could not be read
    unexpected: list[str] = field(default_factory=list)  # files in the folder that are not journal files

    def newest_first(self) -> list[Event]:
        order = sorted(enumerate(self.events), key=lambda item: (item[1].t, item[0]), reverse=True)
        return [item for _, item in order]

    def notes(self) -> list[str]:
        """The problems as the text of answers: what the journal could not give."""
        return ([f"{name}: {text}" for name, text in self.problems]
                + [f"{name}: {count} unreadable line(s) skipped" for name, count in sorted(self.skipped.items())])


@dataclass
class Since:
    text: str
    threshold: str  # a journal time
    inclusive: bool  # a date starts at 00:00 UTC of that day; a time stamp is exclusive

    def admits(self, t: str) -> bool:
        return t >= self.threshold if self.inclusive else t > self.threshold


def parse_since(value: str | None) -> Since | None:
    if value is None:
        return None
    text = value if isinstance(value, str) else ""
    stamp = _STAMP.fullmatch(text)
    try:
        if stamp:
            dt.datetime.strptime(stamp.group(1), "%Y-%m-%dT%H:%M:%S")
            return Since(text, f"{stamp.group(1)}.{(stamp.group(2) or '').ljust(6, '0')}Z", False)
        day = dt.datetime.strptime(text, "%Y-%m-%d")
        if len(text) == 10:
            return Since(text, day.strftime(TIME_FORMAT), True)
    except ValueError:
        pass
    shown = _clip(text, 40)
    raise PlanmapError(f"since must be a date YYYY-MM-DD or a time from the journal "
                       f"such as 2026-12-06T10:00:00.123456Z, got {shown!r}")


def read(project, record_id: str | None = None, since: Since | None = None, last: int | None = None,
         by: str | None = None) -> Reading:
    """The events of the journal, newest month first so that `last` can stop early.

    `record_id` keeps the events of one record; `by` those of one actor; `since` the months and
    events it admits; `last` stops after that many events have been found (months are read whole).
    """
    result = Reading()
    key = record_id.casefold() if record_id else None
    try:
        folder = project.subdir(FOLDER)
        if not folder.is_dir():
            return result
        names = sorted((p.name for p in folder.iterdir()), reverse=True)
    except (PlanmapError, OSError) as error:
        result.problems.append((f"{project.base.name}/{FOLDER}", str(error)))
        return result
    for name in names:
        if not _FILE.fullmatch(name):
            if name != ".gitkeep":
                result.unexpected.append(f"{project.base.name}/{FOLDER}/{name}")
            continue
        if since and name[:7] < since.threshold[:7]:
            continue
        if last is not None and len(result.events) >= last:
            continue
        where = f"{project.base.name}/{FOLDER}/{name}"
        found = _read_file(folder / name, where, result)
        result.events = [e for e in found if (key is None or e.id.casefold() == key)
                         and (by is None or e.by == by)
                         and (since is None or since.admits(e.t))] + result.events
    return result


def last_change(project, record_id: str, actor: str) -> Event | None:
    """The newest event of one record made by one actor. Reads the newest months only, up to
    the first that has one; a journal that cannot be read gives None, never an error."""
    try:
        events = read(project, record_id, last=1, by=actor).newest_first()
    except (PlanmapError, OSError, ValueError):
        return None
    return events[0] if events else None


def last_changes(project, record_id: str, names: list[str]) -> dict[str, Event]:
    """For each field of one record, the newest event that changed it.

    Only lines that hold the id are parsed. A field is left out if no event is found, or if the
    search met something it could not read, where a newer one may be.
    """
    found: dict[str, Event] = {}
    try:
        folder = project.subdir(FOLDER)
        months = sorted((p.name for p in folder.iterdir() if _FILE.fullmatch(p.name)), reverse=True)
        for month in months:
            reading = Reading()
            events = _read_file(folder / month, month, reading, record_id)
            newest: dict[str, Event] = {}
            for item in sorted(events, key=lambda e: e.t):  # equal times: the later line wins
                if item.id.casefold() == record_id.casefold():
                    newest.update((name, item) for name in names if name in item.changes)
            found = {**newest, **found}
            if reading.problems or all(name in found for name in names):
                break
    except (PlanmapError, OSError, ValueError):
        pass
    return found


def left_by(event: Event | None, name: str, value: str, actor: str | None) -> bool:
    """Whether this actor's change left the field with this value, by the journal."""
    if event is None or actor is None or event.by != actor:
        return False
    after = event.changes[name][1] or ""
    return after == value or (after.endswith("…") and value.startswith(after[:-1]))


def parse_time(t: str) -> dt.datetime:
    return dt.datetime.strptime(t, TIME_FORMAT).replace(tzinfo=dt.timezone.utc)


def _read_file(path, where: str, result: Reading, only: str | None = None) -> list[Event]:
    """`only`: the lines without this record id are passed over unread."""
    try:
        handle = osfiles.open_read(path)
    except osfiles.IsLink as error:
        result.problems.append((where, error.strerror))
        return []
    except OSError as error:
        result.problems.append((where, f"cannot read: {error.strerror or error}"))
        return []
    try:
        with os.fdopen(handle, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                result.problems.append((where, "not a regular file"))
                return []
            partial = info.st_size > MAX_READ_BYTES
            if partial:
                stream.seek(info.st_size - MAX_READ_BYTES)
                result.problems.append((where, "larger than 1 MB, only its end is read"))
            raw = stream.read(MAX_READ_BYTES)
    except OSError as error:
        result.problems.append((where, f"cannot read: {error.strerror or error}"))
        return []
    lines = raw.split(b"\n")
    if partial:
        lines = lines[1:]  # the first line is cut
    found, bad = [], 0
    if only is not None:
        wanted = only.lower().encode()
        lines = [line for line in lines if wanted in line.lower()] if wanted in raw.lower() else []
    for line in lines:
        if not line.strip():
            continue
        item = _parse(line.rstrip(b"\r"))  # git may have turned the line feeds into CRLF
        if item is None:
            bad += 1
        else:
            found.append(item)
    if bad:
        result.skipped[where] = bad
    return found


def _parse(line: bytes) -> Event | None:
    """The event of a line, or None for anything else: broken text, a conflict marker, another shape."""
    try:
        data = json.loads(line.decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("t"), str) or not _TIME.fullmatch(data["t"]):
            return None
        by, kind, record, op = data.get("by"), data.get("kind"), data.get("id"), data.get("op")
        shown = data.get("changes", {})
        if (by is not None and not isinstance(by, str)) or kind not in ("task", "decision") \
                or op not in OPS or not isinstance(shown, dict):
            return None
        model.check_id(record)
        model.check_line(by, "by")
        for name, pair in shown.items():
            if not (isinstance(name, str) and isinstance(pair, list) and len(pair) == 2):
                return None
            model.check_line(name, "field")
            for value in pair:
                if value is not None and not isinstance(value, str):
                    return None
                model.check_line(value, name)
        return Event(data["t"], by, kind, record, op, shown, data.get("body") is True, data.get("log") is True)
    except (ValueError, PlanmapError, RecursionError):  # UnicodeDecodeError is a ValueError
        return None
