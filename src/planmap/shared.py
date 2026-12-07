"""Records that the working copies of one clone share: who holds or has closed a task.

They lie in <git common dir>/planmap/<key>/claims/<id>, outside every working copy.
The git directory is found by reading files only; no program is run. Below the common
directory no link is followed. A failure here never stops a change of the plan.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from . import model, osfiles, store
from .errors import ParseError, PlanmapError

FOLDER = "planmap"
CLAIMS = "claims"
LOCK = ".lock"
MAIN = "main"  # the working copy whose .git is the common directory itself
STATES = ("in_progress", "done", "rejected", "deferred")  # idea and approved leave no record
MAX_AGE = dt.timedelta(days=14)
_TIME = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
_TEXT = re.compile(
    rf"tree: ({MAIN}|worktrees/[^/\n]+)\ncopy: ([^\n]+)\nstate: ({'|'.join(STATES)})\nholder:(?: (\S+))?\n"
    rf"expires:(?: ({_TIME}))?\nupdated: ({_TIME})\n?"
)
# What reading or writing here may raise: the file system, our own checks, odd paths.
_FAILURES = (OSError, PlanmapError, ValueError, RuntimeError)


@dataclass
class Place:
    """Where one project of one working copy keeps its shared records."""

    copy: Path  # root of this working tree, to show to the others
    tree: str  # which working copy this is: MAIN or worktrees/<name> in the common directory
    common: Path  # the git directory all working copies of the clone share
    key: str  # the project's folder inside the working tree

    @property
    def directory(self) -> Path:
        return self.common / FOLDER / self.key


@dataclass
class Record:
    """What a working copy left about one task."""

    tree: str  # which copy wrote it, as Place.tree
    copy: str  # where its working tree was then; only shown, never compared
    state: str
    holder: str | None
    expires: dt.datetime | None
    updated: dt.datetime

    def live(self, now: dt.datetime) -> bool:
        """A claim in force."""
        return self.state == "in_progress" and self.expires is not None and self.expires > now

    @property
    def path(self) -> str:
        return printable(self.copy)

    @property
    def folder(self) -> str:
        return printable(Path(self.copy).name or self.copy)


def printable(text: str) -> str:
    """One line without control or invisible characters: names of folders are data."""
    return "".join(char if char.isprintable() else "?" for char in text)


def locate(root: Path) -> Place | None:
    """The shared records of the project at `root` (resolved), or None: not in a usable repository."""
    try:
        for tree in (root, *root.parents):
            marker = tree / ".git"
            if os.path.lexists(marker):
                break
        else:
            return None
        if store.cannot_be_project(tree) or osfiles.is_link(marker):
            return None
        mode = os.lstat(marker).st_mode
        if stat.S_ISDIR(mode):
            found = marker, MAIN
        elif stat.S_ISREG(mode):
            found = _linked(tree, marker)
        else:
            found = None
        if found is None:
            return None
        common, name = found
        key = hashlib.sha256(os.fsencode(root.relative_to(tree).as_posix())).hexdigest()[:16]
        return Place(tree, name, common, key)
    except _FAILURES:
        return None


def _linked(tree: Path, marker: Path) -> tuple[Path, str] | None:
    """(common directory, name) of a linked worktree, whose git directory points back at it."""
    pointer = _line(marker)
    if not pointer.startswith("gitdir: "):
        return None
    git_dir = tree / pointer[len("gitdir: "):]
    if osfiles.is_link(git_dir):
        return None
    git_dir = git_dir.resolve()
    back = git_dir / _line(git_dir / "gitdir")
    if back.name != ".git" or not store.same_directory(back.parent.resolve(), tree):
        return None
    common = (git_dir / _line(git_dir / "commondir")).resolve()
    worktrees = common / "worktrees"
    if osfiles.is_link(worktrees) or not store.same_directory(git_dir.parent, worktrees):
        return None
    return common, f"worktrees/{git_dir.name}"


def _line(path: Path) -> str:
    """The one line of a pointer file of git."""
    line = store.read_text(path).rstrip("\r\n")
    if not line or "\n" in line:
        raise ParseError("not a git pointer file")
    return line


def parse(text: str) -> Record:
    match = _TEXT.fullmatch(text.replace("\r\n", "\n"))
    if not match:
        raise ParseError("expected the lines tree, copy, state, holder, expires, updated")
    tree, copy, state, holder, expires, updated = match.groups()
    if "\0" in copy or not os.path.isabs(copy):
        raise ParseError("copy must be an absolute path")
    if holder is not None and model.clean_actor(holder) != holder:
        raise ParseError("bad holder name")
    if expires is not None and (holder is None or state != "in_progress"):
        raise ParseError("only a claim of a task in progress expires")
    try:
        return Record(tree, copy, state, holder, expires and _time(expires), _time(updated))
    except ValueError:
        raise ParseError("bad time") from None


def _time(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, model.CLAIM_TIME).replace(tzinfo=dt.timezone.utc)


def serialize(record: Record) -> str:
    holder = f" {record.holder}" if record.holder else ""
    expires = f" {record.expires.strftime(model.CLAIM_TIME)}" if record.expires else ""
    return (f"tree: {record.tree}\ncopy: {record.copy}\nstate: {record.state}\nholder:{holder}\nexpires:{expires}\n"
            f"updated: {record.updated.strftime(model.CLAIM_TIME)}\n")


def counts(record: Record, task: model.Task | None, now: dt.datetime) -> bool:
    """Does the record of another copy still say something about the task as it is here?"""
    if task is None or now - record.updated > MAX_AGE:
        return False
    return record.live(now) or (  # a claim in force counts whatever the status here
        task.status not in ("done", "rejected")
        and not (record.state == "deferred" and task.status == "deferred")  # that branch is merged
    )


def load(project: store.Project) -> store.Snapshot:
    """The plan together with what other working copies say about its tasks."""
    snapshot = project.load()
    place = locate(project.root)
    if place is None:
        return snapshot
    try:
        directory = _directory(place)
        paths = sorted(directory.iterdir(), key=lambda item: item.name) if directory else []
    except _FAILURES as error:
        snapshot.shared_notes.append(_unreadable(error))
        return snapshot
    for path in paths:
        if path.name.startswith(".") or path.name.endswith(".tmp"):  # a killed process may leave one
            continue
        try:
            model.check_id(path.name)
            record = parse(store.read_text(path))
        except FileNotFoundError:  # removed while we were reading
            continue
        except _FAILURES as error:
            snapshot.shared_notes.append(_damaged(path, error))
            continue
        if not _own(place, record):
            snapshot.elsewhere[path.name.casefold()] = record
    return snapshot


class Peers:
    """What one update learns from the other working copies and leaves for them."""

    def __init__(self, place: Place | None, project: store.Project, failure: str | None = None):
        self.place = place
        self.project = project
        self.failure = failure  # why nothing can be written here
        self._unread: str | None = None
        self._notes: list[str] = []

    def warnings(self) -> list[str]:
        """For the answer; one cause is told once."""
        return list(dict.fromkeys(filter(None, [self._unread, *self._notes])))

    def read(self, task_id: str) -> Record | None:
        """The record of the task, this copy's own included."""
        if self.place is None:
            return None
        try:
            directory = _directory(self.place)
        except _FAILURES as error:
            self._unread = _unreadable(error)
            return None
        if directory is None:
            return None
        path = directory / task_id
        try:
            return parse(store.read_text(path))
        except FileNotFoundError:
            return None
        except _FAILURES as error:
            self._notes.append(_damaged(path, error))
            return None

    def other(self, task: model.Task) -> Record | None:
        """What another copy says about the task, if that still counts."""
        record = self.read(task.id)
        if record is None or _own(self.place, record) or not counts(record, task, model.utc_now()):
            return None
        return record

    def own(self, record: Record) -> bool:
        return _own(self.place, record)

    def publish(self, task: model.Task, claim: model.Claim | None, actor: str | None) -> None:
        """Leave the state of the task for the other copies, in place of any earlier record."""
        if self.place is None:
            return
        if self.failure is None:
            try:
                self._write(task, claim, actor)
                return
            except _FAILURES as error:
                self.failure = _reason(error)
        self._unread = None  # the same trouble, and this says more
        self._notes.append(f"other working copies will not see this change: {self.failure}")

    def _write(self, task: model.Task, claim: model.Claim | None, actor: str | None) -> None:
        model.check_id(task.id)
        path = _directory(self.place, create=True) / task.id
        if task.status not in STATES:
            with contextlib.suppress(FileNotFoundError):
                osfiles.unlink(path)
            return
        tree, copy = self.place.tree, str(self.place.copy)
        if any(char in tree + copy for char in "\r\n"):
            raise PlanmapError("the path of this working copy has a line break")
        expires = claim.expires if claim and task.status == "in_progress" else None
        holder = claim.holder if claim else actor
        self.project.replace_file(path, serialize(Record(tree, copy, task.status, holder, expires, model.utc_now())))


@contextlib.contextmanager
def peers(project: store.Project, writing: bool):
    """The other working copies for one update. Take it inside the project lock, never before it.

    With `writing`, the shared lock is held, so that the check of another copy's record
    and the write of ours are one step. If it cannot be had, records are still read.
    """
    place = locate(project.root)
    if place is None or not writing:
        yield Peers(place, project)
        return
    with _locked(place) as failure:
        yield Peers(place, project, failure)


@contextlib.contextmanager
def _locked(place: Place):
    """Hold the shared lock; yield None, or why it cannot be had."""
    try:
        _directory(place, create=True)
        handle = osfiles.open_lock(place.directory / LOCK)
    except _FAILURES as error:
        yield _reason(error)
        return
    try:
        try:
            lock = osfiles.locked(handle)
            lock.__enter__()
        except OSError as error:
            yield _reason(error)
            return
        try:
            yield None
        finally:
            lock.__exit__(None, None, None)
    finally:
        os.close(handle)


def _directory(place: Place, create: bool = False) -> Path | None:
    """The folder of the records, every level below the common directory a real folder."""
    path = place.common
    for name in (FOLDER, place.key, CLAIMS):
        path = path / name
        if create:
            with contextlib.suppress(FileExistsError):
                path.mkdir()
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            return None
        if not stat.S_ISDIR(mode) or osfiles.is_link(path):
            raise PlanmapError(f"{path} is not a real directory")
    return path


def _own(place: Place, record: Record) -> bool:
    """By the place in the common directory, not by the path: a renamed or moved copy stays itself."""
    return record.tree == place.tree


def _reason(error: Exception) -> str:
    if isinstance(error, OSError) and error.strerror:
        where = f": {error.filename}" if error.filename else ""
        return printable(f"{error.strerror}{where}")
    return printable(str(error) or type(error).__name__)


def _unreadable(error: Exception) -> str:
    return f"records of other working copies could not be read: {_reason(error)}"


def _damaged(path: Path, error: Exception) -> str:
    return f"damaged record of another working copy skipped: {printable(str(path))}: {_reason(error)}"
