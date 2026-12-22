"""Tasks, decisions and claims, and their mapping to files."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field

from . import frontmatter as fm
from .errors import ParseError, PlanmapError

STATUSES = ("idea", "approved", "in_progress", "done", "deferred", "rejected")
OPEN_STATUSES = ("idea", "approved", "in_progress")
CLOSED_STATUSES = ("done", "rejected")
EFFORTS = {"S": 1, "M": 2, "L": 4}
VALUE_MIN, VALUE_MAX = 1, 5
CHECK_STATUSES = ("pending", "passed", "failed")
BASES = ("assumed",)
ORIGINS = ("user", "agent")
PLACE_MAX = 40
LOG_MARK = "<!-- planmap:log -->"  # in a task file: the description ends here, the work log begins
LOG_ENTRY_MAX = 4000
REVIEW = "review"  # the one value of `waits` with a meaning of its own: handed over for review
ACTOR_MAX = 40
ACTOR_PUNCTUATION = "._-@#+"

ID_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,62}[A-Za-z0-9_])?\Z")  # not $: it lets "\n" follow
# Whitespace (category Zs, tab, line breaks) of a single-line field becomes one space.
# Not str.strip() with no argument: that also drops U+000B, U+000C, U+001C-U+001F and U+0085.
SPACE_CHARS = ("\t\n\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
               "\u2028\u2029\u202f\u205f\u3000")
_SPACES = re.compile(f"[{SPACE_CHARS}]+")
# Controls (C0, DEL, C1), text direction controls and lone surrogates are refused, never dropped.
_REFUSED = "\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff"
_REFUSED_LINE = re.compile(f"[\x00-\x1f{_REFUSED}]")


def mark_refused(text: str) -> str:
    """The text with every character a single line refuses replaced by '?'."""
    return _REFUSED_LINE.sub("?", text)


_REFUSED_BODY = re.compile(f"[\x00-\x08\x0b-\x1f{_REFUSED}]")
# Forbidden characters that str.strip() takes for spaces: reading a file drops them at the edge of a value.
_DROPPED = re.compile("[\x0b\x0c\x1c-\x1f\x85]")
_LINE_BREAKS = re.compile("[\u2028\u2029]")
DEVICE_NAMES = frozenset(  # Windows opens a device instead of such a file, extension or not
    ["con", "prn", "aux", "nul", *(f"{port}{n}" for port in ("com", "lpt") for n in range(10))]
)
SOURCE_COMMIT = re.compile(r"commit:[0-9a-fA-F]{4,64}")
SOURCE_LINES = re.compile(r"([0-9]{1,9})(?:-([0-9]{1,9}))?")
_LOG_TIME = r"## [0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
LOG_HEADING = re.compile(rf"{_LOG_TIME}(?: \S+)?[ \t]*")
_LOG_HEADING_LIKE = re.compile(rf"^(\\*{_LOG_TIME})", re.MULTILINE)
CLAIM_TIME = "%Y-%m-%dT%H:%M:%SZ"
CLAIM_TEXT = re.compile(r"holder: (\S+)\nexpires: ([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z)\n?")

TASK_KEYS = (
    "id", "title", "status", "parent", "depends_on", "waits", "place", "value", "effort",
    "roi_reason", "created", "created_by", "origin", "closed", "closed_by", "commit", "basis", "source", "checks",
)
DECISION_KEYS = ("id", "title", "date", "replaces", "amends", "source")


def check_id(value: str) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value) or ".." in value:
        raise PlanmapError(
            f"invalid id {value!r}: use latin letters, digits, '-', '_', '.', up to 64 characters"
        )
    if is_device_name(value):
        raise PlanmapError(f"invalid id {value!r}: Windows reserves this name for a device")
    return value


def is_device_name(name: str) -> bool:
    return name.split(".")[0].casefold() in DEVICE_NAMES


def _refuse(match: re.Match, field: str):
    char = match.group()
    name = unicodedata.name(char, "control character")
    raise PlanmapError(f"{field} contains the forbidden character U+{ord(char):04X} ({name})")


def one_line(value: str | None, field: str = "text") -> str | None:
    """A single-line field: whitespace becomes one space; forbidden characters are an error."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise PlanmapError(f"{field} must be text")
    value = _SPACES.sub(" ", value)
    found = _REFUSED_LINE.search(value)
    if found:
        _refuse(found, field)
    return value.strip(" ") or None


def check_line(value: str | None, field: str) -> str | None:
    """A single-line field read from a file: it must already be what one_line would have kept."""
    if value is not None:
        found = _REFUSED_LINE.search(value) or _LINE_BREAKS.search(value)
        if found:
            _refuse(found, field)
    return value


def check_place(value: str | None, field: str = "place") -> str | None:
    """One short label: where a task is done or a check is made."""
    place = one_line(value, field)
    if place and len(place) > PLACE_MAX:
        raise PlanmapError(f"{field} must be one short label, up to {PLACE_MAX} characters")
    return place


def same_place(first: str | None, second: str | None) -> bool:
    return bool(first and second) and first.casefold() == second.casefold()


def is_review(waits: str | None) -> bool:
    return isinstance(waits, str) and waits.strip(SPACE_CHARS).casefold() == REVIEW


def clean_body(value: str | None, field: str = "description") -> str:
    if not value:
        return ""
    value = _LINE_BREAKS.sub("\n", value.replace("\r\n", "\n").replace("\r", "\n"))
    found = _REFUSED_BODY.search(value)
    if found:
        _refuse(found, field)
    body = value.strip("\n").rstrip()
    lines = body.split("\n")
    if fm.has_conflict_markers(lines):
        raise PlanmapError(f"{field} contains git conflict markers")
    if any(line.strip() == LOG_MARK for line in lines):
        raise PlanmapError(f"{field} contains the line {LOG_MARK}, which separates the work log in a task file")
    return body


def check_text(task: Task) -> None:
    """The halves of a conflict may come one by one, and together make the file unreadable."""
    if fm.has_conflict_markers([*task.body.split("\n"), *task.log.split("\n")]):
        raise PlanmapError("the description and the log together contain git conflict markers")


def split_log(text: str) -> tuple[str, str]:
    """(description, work log) of what follows the frontmatter of a task."""
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if line.rstrip() == LOG_MARK:
            return "\n".join(lines[:index]).rstrip("\n \t"), "\n".join(lines[index + 1:]).strip("\n")
    return text, ""


def with_entry(log: str, text: str, when: dt.datetime, actor: str | None) -> str:
    """The log with one more entry. A line of the text that looks like the heading of an entry
    gets a backslash in front, which Markdown does not show."""
    heading = f"## {when.strftime(CLAIM_TIME)}" + (f" {actor}" if actor else "")
    entry = f"{heading}\n\n" + _LOG_HEADING_LIKE.sub(r"\\\1", text)
    return f"{log}\n\n{entry}" if log else entry


def log_entries(log: str) -> list[str]:
    """The entries as they are written, headings included, oldest first.

    Nothing is dropped: what stands before the first heading is an entry of its own, and an entry
    whose heading is damaged is the end of the one above it.
    """
    entries: list[list[str]] = [[]]
    for line in log.split("\n"):
        if LOG_HEADING.fullmatch(line):
            entries.append([])
        elif line.rstrip() == LOG_MARK:  # a second one, left by a merge
            continue
        entries[-1].append(line)
    return [text for text in ("\n".join(lines).strip("\n") for lines in entries) if text.strip()]


def check_date(value: str, name: str) -> str:
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        raise PlanmapError(f"{name} must be a date YYYY-MM-DD, got {value!r}") from None
    return value


def check_choice(value, choices, name: str):
    if value not in choices:
        raise PlanmapError(f"{name} must be one of {', '.join(choices)}; got {value!r}")
    return value


def check_value(value) -> int:
    if isinstance(value, str) and value.strip().isdigit():
        try:
            value = int(value)
        except ValueError:  # "²" is a digit for isdigit, but not a number
            pass
    if isinstance(value, bool) or not isinstance(value, int) or not VALUE_MIN <= value <= VALUE_MAX:
        raise PlanmapError(f"value must be an integer {VALUE_MIN}-{VALUE_MAX}, got {value!r}")
    return value


def check_source(value: str) -> str:
    """Accept 'path:line', 'path:first-last' or 'commit:<hash>'. Only the form is checked."""
    if SOURCE_COMMIT.fullmatch(value):
        return value
    path, _, lines = value.rpartition(":")
    span = SOURCE_LINES.fullmatch(lines)
    if (
        span and path and path != "commit" and path.isprintable() and path == path.strip()
        and not re.match(r"[/\\]|[A-Za-z]:[/\\]", path)
        and ".." not in re.split(r"[/\\]", path)
        and 1 <= int(span.group(1)) <= int(span.group(2) or span.group(1))
    ):
        return value
    raise PlanmapError(
        f"source must be 'path:line', 'path:first-last' (relative, no '..') or 'commit:<hash>', got {value!r}"
    )


def clean_actor(value, limit: int = ACTOR_MAX) -> str | None:
    """A self-declared name reduced to characters that are safe in files and one-line answers."""
    if not isinstance(value, str):
        return None
    text = "-".join(value[:1000].split())
    return "".join(ch for ch in text if ch.isalnum() or ch in ACTOR_PUNCTUATION)[:limit] or None


@dataclass
class Misread:
    """A key with a value of the wrong kind. An older version, which did not know the key, let
    anyone write it: the file stays readable and the lines stay in it, as those of an unknown key."""

    key: str
    reason: str
    lines: list[str]  # as they stand in `extra`

    @property
    def text(self) -> str:
        return " ".join([self.lines[0].partition(":")[2], *self.lines[1:]]).strip()


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


@dataclass
class Claim:
    """Who is working on a task and until when. Local to one working copy."""

    holder: str
    expires: dt.datetime  # UTC

    @property
    def until(self) -> str:
        return self.expires.strftime(CLAIM_TIME)


def parse_claim(text: str) -> Claim:
    match = CLAIM_TEXT.fullmatch(text.replace("\r\n", "\n"))
    if not match or clean_actor(match.group(1)) != match.group(1):
        raise ParseError("expected the lines 'holder: name' and 'expires: YYYY-MM-DDTHH:MM:SSZ'")
    try:
        expires = dt.datetime.strptime(match.group(2), CLAIM_TIME)
    except ValueError:
        raise ParseError(f"bad expiry time: {match.group(2)}") from None
    return Claim(match.group(1), expires.replace(tzinfo=dt.timezone.utc))


def serialize_claim(claim: Claim) -> str:
    return f"holder: {claim.holder}\nexpires: {claim.until}\n"


@dataclass
class Check:
    due: str
    do: str
    expect: str | None = None
    status: str = "pending"
    extra: list[tuple[str, str]] = field(default_factory=list)
    place: str | None = None
    misread: str = ""  # why a `place` left in `extra` cannot be used


@dataclass
class Task:
    id: str
    title: str
    status: str = "idea"
    parent: str | None = None
    depends_on: list[str] = field(default_factory=list)
    waits: str | None = None  # an event or a decision with no date; cleared by hand
    value: int | None = None
    effort: str | None = None
    roi_reason: str | None = None
    created: str | None = None
    created_by: str | None = None
    closed: str | None = None
    closed_by: str | None = None
    commit: str | None = None
    basis: str | None = None
    source: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    body: str = ""
    extra: list[str] = field(default_factory=list)
    rev: str = ""
    trimmed: tuple[tuple[str, str], ...] = ()  # (field, character) that reading the file dropped
    dropped_end: str = ""  # a forbidden character that reading dropped from the end of the description
    origin: str | None = None  # who proposed it
    place: str | None = None  # where it is done, and its checks that name no place are made
    log: str = ""  # the work log as written; `log_entries` tells the entries apart
    misread: list[Misread] = field(default_factory=list)

    @property
    def roi(self) -> float | None:
        if self.value is None or self.effort is None:
            return None
        return self.value / EFFORTS[self.effort]


@dataclass
class Decision:
    id: str
    title: str
    date: str
    body: str = ""
    extra: list[str] = field(default_factory=list)
    rev: str = ""
    source: list[str] = field(default_factory=list)
    trimmed: tuple[tuple[str, str], ...] = ()  # as for a task
    dropped_end: str = ""  # as for a task
    replaces: list[str] = field(default_factory=list)  # decisions this one takes the place of
    amends: list[str] = field(default_factory=list)  # decisions it changes in part
    misread: list[Misread] = field(default_factory=list)


def _read_origin(inline: str, block: list[str]) -> str | None:
    origin = _scalar({"origin": (inline, block)}, "origin")
    return check_choice(origin, ORIGINS, "origin") if origin else None


def _read_place(inline: str, block: list[str] | None = None) -> str | None:
    if inline.startswith(("[", "{")):
        raise PlanmapError("place must be one short label, not a list")
    place = check_line(_scalar({"place": (inline, block or [])}, "place"), "place")
    return check_place(place)


def _read_ids(inline: str, block: list[str]) -> list[str]:
    return [check_id(item) for item in fm.decode_list(inline, block)]


# Keys that came after the first versions: a value of the wrong kind must not make a file unreadable.
_LATER_TASK_KEYS = {"origin": _read_origin, "place": _read_place}
_LATER_DECISION_KEYS = {"replaces": _read_ids, "amends": _read_ids}


def _read_entries(text: str, known: tuple[str, ...], later: dict):
    """`later`: key -> reader of its value; what the reader refuses is kept and named in `misread`."""
    lines, body, cut = fm.split_document(text)
    values: dict[str, tuple[str, list[str]]] = {}
    extra: list[str] = []
    fields: dict[str, object] = {"misread": []}
    entries = fm.group_entries(lines)
    for key, inline, block in entries:
        if key in later:
            try:
                if sum(other == key for other, _, _ in entries) > 1:
                    raise PlanmapError(f"'{key}' is given more than once")
                fields[key] = later[key](inline, block)
            except PlanmapError as error:
                kept = [f"{key}: {inline}" if inline else f"{key}:", *block]
                fields["misread"].append(Misread(key, str(error), kept))
                extra.extend(kept)
                continue
        if key is None:
            extra.append(inline)
            extra.extend(block)
        elif key in known:
            if key in values:
                raise ParseError(f"duplicate key '{key}'")
            values[key] = (inline, block)
            # Known fields are rewritten from parsed data, so keep their comments aside.
            extra.extend(line for line in block if line.lstrip().startswith("#"))
        else:
            extra.append(f"{key}: {inline}" if inline else f"{key}:")
            extra.extend(block)
    while extra and not extra[-1].strip():
        extra.pop()
    dropped = _DROPPED.search(cut)
    return values, extra, body, dropped.group() if dropped else "", fields


def _trimmed(values) -> tuple[tuple[str, str], ...]:
    """Call after the record has been read: a forbidden character that is still there was refused."""
    found = []
    for key, (inline, block) in values.items():
        lines = [inline, *(line for line in block if not line.lstrip().startswith("#"))]
        match = _DROPPED.search("\n".join(lines))
        if match:
            found.append((key, match.group()))
    return tuple(found)


def _scalar(values, key: str) -> str | None:
    if key not in values:
        return None
    inline, block = values[key]
    if any(line.strip() and not line.strip().startswith("#") for line in block):
        raise ParseError(f"'{key}' must be written on one line")
    return fm.decode_scalar(inline)


def _required(values, key: str) -> str:
    value = _scalar(values, key)
    if value is None:
        raise ParseError(f"missing '{key}'")
    return value


def parse_task(text: str) -> Task:
    values, extra, body, dropped_end, later = _read_entries(text, TASK_KEYS, _LATER_TASK_KEYS)
    body, log = split_log(body)
    try:
        task = Task(
            id=check_id(_required(values, "id")),
            title=check_line(_required(values, "title"), "title"),
            status=check_choice(_required(values, "status"), STATUSES, "status"),
            body=body,
            log=log,
            extra=extra,
            dropped_end=dropped_end,
            **later,
        )
        parent = _scalar(values, "parent")
        task.parent = check_id(parent) if parent else None
        if "depends_on" in values:
            task.depends_on = [check_id(item) for item in fm.decode_list(*values["depends_on"])]
        task.waits = check_line(_scalar(values, "waits"), "waits")
        value = _scalar(values, "value")
        task.value = check_value(value) if value is not None else None
        effort = _scalar(values, "effort")
        task.effort = check_choice(effort, tuple(EFFORTS), "effort") if effort else None
        task.roi_reason = check_line(_scalar(values, "roi_reason"), "roi_reason")
        for key in ("created", "closed"):
            date = _scalar(values, key)
            setattr(task, key, check_date(date, key) if date else None)
        task.commit = check_line(_scalar(values, "commit"), "commit")
        for key in ("created_by", "closed_by"):
            name = _scalar(values, key)
            setattr(task, key, check_line(name, key) or None)
        basis = _scalar(values, "basis")
        task.basis = check_choice(basis, BASES, "basis") if basis else None
        task.source = _read_source(values)
        if "checks" in values:
            task.checks = [_parse_check(pairs) for pairs in fm.decode_maps(*values["checks"])]
        task.trimmed = _trimmed(values)
    except ParseError:
        raise
    except PlanmapError as error:
        raise ParseError(str(error)) from None
    return task


def _read_source(values) -> list[str]:
    if "source" not in values:
        return []
    return [check_source(item) for item in fm.decode_list(*values["source"])]


def _source_lines(source: list[str]) -> list[str]:
    # A block list: a path may contain a comma, which the inline form cannot hold.
    return ["source:", *(f"  - {fm.encode_scalar(item)}" for item in source)] if source else []


def _parse_check(pairs: list[tuple[str, str]]) -> Check:
    known: dict[str, str | None] = {}
    extra = []
    place, misread = None, ""
    for key, raw in pairs:
        if key == "place":
            try:
                place = _read_place(raw)
            except PlanmapError as error:
                misread = str(error)
                extra.append((key, raw))
        elif key in ("due", "do", "expect", "status"):
            known[key] = fm.decode_scalar(raw)
        else:
            extra.append((key, raw))
    if not known.get("due") or not known.get("do"):
        raise ParseError("every check needs 'due' and 'do'")
    return Check(
        due=check_date(known["due"], "check due"),
        do=check_line(known["do"], "check do"),
        expect=check_line(known.get("expect"), "check expect"),
        status=check_choice(known.get("status") or "pending", CHECK_STATUSES, "check status"),
        extra=extra,
        place=place,
        misread=misread,
    )


def replace_misread(task: Task, key: str) -> None:
    """Take the unusable lines of a key out of the record: the key is getting a value, or none."""
    for item in [item for item in task.misread if item.key == key]:
        size = len(item.lines)
        at = next((n for n in range(len(task.extra)) if task.extra[n:n + size] == item.lines), None)
        if at is not None:
            del task.extra[at:at + size]
        task.misread.remove(item)


def serialize_task(task: Task) -> str:
    enc = fm.encode_scalar
    lines = [
        "---",
        f"id: {enc(task.id)}",
        f"title: {enc(task.title)}",
        f"status: {task.status}",
        f"parent: {enc(task.parent)}",
        f"depends_on: [{', '.join(enc(item) for item in task.depends_on)}]",
        *([f"waits: {enc(task.waits)}"] if task.waits else []),
        *([f"place: {enc(task.place)}"] if task.place else []),
        f"value: {'' if task.value is None else task.value}",
        f"effort: {task.effort or ''}",
        f"roi_reason: {enc(task.roi_reason)}",
        f"created: {task.created or ''}",
        *([f"created_by: {enc(task.created_by)}"] if task.created_by else []),
        *([f"origin: {task.origin}"] if task.origin else []),
        f"closed: {task.closed or ''}",
        *([f"closed_by: {enc(task.closed_by)}"] if task.closed_by else []),
        f"commit: {enc(task.commit)}",
        *([f"basis: {task.basis}"] if task.basis else []),
    ]
    lines.extend(_source_lines(task.source))
    if task.checks:
        lines.append("checks:")
        for check in task.checks:
            lines.append(f"  - due: {check.due}")
            lines.append(f"    do: {enc(check.do)}")
            lines.append(f"    expect: {enc(check.expect)}")
            lines.append(f"    status: {check.status}")
            if check.place:
                lines.append(f"    place: {enc(check.place)}")
            lines.extend(f"    {key}: {raw}" for key, raw in check.extra)
    else:
        lines.append("checks: []")
    body = "\n\n".join(filter(None, [task.body, LOG_MARK, task.log])) if task.log else task.body
    return _assemble(lines, task.extra, body)


def parse_decision(text: str) -> Decision:
    values, extra, body, dropped_end, later = _read_entries(text, DECISION_KEYS, _LATER_DECISION_KEYS)
    try:
        return Decision(
            id=check_id(_required(values, "id")),
            title=check_line(_required(values, "title"), "title"),
            date=check_date(_required(values, "date"), "date"),
            body=body,
            extra=extra,
            source=_read_source(values),
            trimmed=_trimmed(values),
            dropped_end=dropped_end,
            **later,
        )
    except ParseError:
        raise
    except PlanmapError as error:
        raise ParseError(str(error)) from None


def serialize_decision(decision: Decision) -> str:
    lines = [
        "---",
        f"id: {fm.encode_scalar(decision.id)}",
        f"title: {fm.encode_scalar(decision.title)}",
        f"date: {decision.date}",
        *(f"{key}: [{', '.join(map(fm.encode_scalar, ids))}]"
          for key, ids in (("replaces", decision.replaces), ("amends", decision.amends)) if ids),
        *_source_lines(decision.source),
    ]
    return _assemble(lines, decision.extra, decision.body)


def _assemble(lines: list[str], extra: list[str], body: str) -> str:
    # Trailing spaces after "key:" are noise in diffs.
    lines = [line.rstrip() for line in lines] + extra + ["---"]
    if body:
        lines.append(body)
    return "\n".join(lines) + "\n"
