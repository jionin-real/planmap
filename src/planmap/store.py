"""File storage. Every read and write stays inside <project>/.planmap/ (records shared by
the working copies of a clone are in shared.py).

There is no cache: the files are the only source of truth and are re-read on
each operation.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import secrets
import stat
from dataclasses import dataclass, field
from pathlib import Path

from . import model, osfiles
from .errors import ParseError, PlanmapError

DIR_NAME = ".planmap"
KINDS = {"task": "tasks", "decision": "decisions"}
FORMAT = 1
FORMAT_NAME = "format"
CLAIMS = "claims"
ID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # no I, L, O, U
ID_LENGTH = 4
MAX_FILE_BYTES = 1_000_000
_GITIGNORE = f".lock\n*.tmp\n{CLAIMS}/\n"


def find_root(start: Path) -> Path | None:
    """Nearest directory at or above `start` holding .planmap/, within one repository.

    None also if that directory cannot be a project.
    """
    nearest = _nearest(start)
    return None if nearest is None or cannot_be_project(nearest) else nearest


def _nearest(start: Path) -> Path | None:
    current = start.resolve()
    for directory in (current, *current.parents):
        if os.path.lexists(directory / DIR_NAME):
            return directory
        if os.path.lexists(directory / ".git"):
            return None
    return None


_NOT_A_PROJECT = "the home directory, folders above it and the file system root cannot be a project"


def cannot_be_project(directory: Path) -> bool:
    """The home directory, every folder above it and the file system root.

    A plan there would be seen from every folder below. `directory` is resolved.
    The home directory is the one the environment of this process names and, on POSIX,
    the one the account database names: an empty or foreign HOME does not hide the real one.
    """
    return directory == directory.parent or any(_at_or_below(home, directory) for home in _homes())


def _homes() -> list[Path]:
    homes = [Path(os.path.expanduser("~")).resolve()]  # USERPROFILE on Windows, HOME elsewhere
    if not osfiles.WINDOWS:
        try:
            import pwd

            homes.append(Path(pwd.getpwuid(os.getuid()).pw_dir).resolve())
        except (ImportError, KeyError, OSError, RuntimeError, ValueError):  # no record: the environment alone
            pass
    return homes


def _at_or_below(path: Path, directory: Path) -> bool:
    """Is `path` that directory or inside it? Both are resolved."""
    return any(same_directory(step, directory) for step in (path, *path.parents))


def same_directory(first: Path, second: Path) -> bool:
    """One directory, however it is spelled: a file system may ignore letter case."""
    if first == second:
        return True
    try:
        one, other = os.stat(first), os.stat(second)
    except OSError:
        return False
    return one.st_ino != 0 and os.path.samestat(one, other)  # 0: the file system gives no numbers


def require_root(start: Path) -> Path:
    """Like find_root, but explains why there is no project."""
    nearest = _nearest(start)
    if nearest is None:
        raise PlanmapError(f"no {DIR_NAME}/ found from {start}; run 'planmap init' in the project root")
    if cannot_be_project(nearest):
        raise PlanmapError(
            f"{nearest / DIR_NAME} is ignored: {_NOT_A_PROJECT}; run 'planmap init' in the project folder"
        )
    return nearest


class Binding:
    """The one project a long-running process may serve.

    The project is looked up anew each time, but once found, no other one is
    accepted. With `workdir`, the project is served only to a process working
    at or below its root.
    """

    def __init__(self, start: Path, workdir: Path | None = None):
        self.start = start
        self.workdir = workdir
        self.bound: Path | None = None

    def root(self) -> Path:
        """Root of the project to serve now, or PlanmapError saying why there is none."""
        try:
            root = require_root(self.start)
            if self.workdir is not None and not _at_or_below(self.workdir.resolve(), root):
                raise PlanmapError("the working directory is outside the project given by --root")
        except (OSError, RuntimeError) as error:  # a removed working directory, a loop of links
            raise PlanmapError(f"cannot look for a project: {error}") from None
        if self.bound is None:
            self.bound = root
        elif root != self.bound:
            raise PlanmapError(
                f"this server works with {self.bound / DIR_NAME} and does not switch projects; "
                "restart it to use another one"
            )
        return root


def init(root: Path) -> bool:
    """Create .planmap/ in `root`. Returns False if it already existed."""
    if cannot_be_project(root.resolve()):
        raise PlanmapError(f"{root}: {_NOT_A_PROJECT}")
    base = root / DIR_NAME
    existed = os.path.lexists(base)
    if not existed:
        base.mkdir()
    project = Project(root)
    for sub in KINDS.values():
        project.subdir(sub, create=True)
    if not os.path.lexists(base / ".gitignore"):
        project.create_file(base / ".gitignore", _GITIGNORE)
    if not os.path.lexists(base / FORMAT_NAME):
        project.create_file(base / FORMAT_NAME, f"{FORMAT}\n")
    return not existed


def init_project(root: Path) -> str:
    """Create .planmap/ for the project at `root`, never inside another one. Returns what happened."""
    root = root.resolve()
    if not root.is_dir():
        raise PlanmapError(f"{root} is not a directory")
    outer = find_root(root)
    if outer is not None and outer != root:
        raise PlanmapError(f"this project already has {outer / DIR_NAME}")
    created = init(root)
    return f"{'Created' if created else 'Already exists'}: {root / DIR_NAME}"


@dataclass
class Problem:
    path: str
    message: str


@dataclass
class Snapshot:
    """All readable records, keyed by casefolded id."""

    tasks: dict[str, model.Task] = field(default_factory=dict)
    decisions: dict[str, model.Decision] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)
    names: set[str] = field(default_factory=set)  # every id a file name occupies
    claims: dict[str, model.Claim] = field(default_factory=dict)  # by file name, expired ones too
    claim_problems: list[Problem] = field(default_factory=list)  # unreadable claims count as free
    # Filled by shared.load only: records of other working copies by casefolded id, and warnings.
    elsewhere: dict = field(default_factory=dict)
    shared_notes: list[str] = field(default_factory=list)

    def task(self, task_id: str) -> model.Task | None:
        return self.tasks.get(task_id.casefold())

    def taken_ids(self) -> set[str]:
        """Ids that must not be handed out: files, plus ids still referenced."""
        taken = set(self.names)
        for task in self.tasks.values():
            taken.update(item.casefold() for item in task.depends_on)
            if task.parent:
                taken.add(task.parent.casefold())
        return taken


class Project:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.base = self.root / DIR_NAME
        _require_real_dir(self.base)
        _check_format(self.base)

    @classmethod
    def discover(cls, start: Path) -> "Project":
        return cls(require_root(start))

    def subdir(self, name: str, create: bool = False) -> Path:
        path = self.base / name
        if create:
            with contextlib.suppress(FileExistsError):
                path.mkdir()
        if os.path.lexists(path):
            _require_real_dir(path)
        return path

    def path_for(self, kind: str, record_id: str) -> Path:
        model.check_id(record_id)
        return self.subdir(KINDS[kind]) / f"{record_id}.md"

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    # reading

    def load(self) -> Snapshot:
        snapshot = Snapshot()
        owners: dict[str, str] = {}
        for kind, sub in KINDS.items():
            try:
                directory = self.subdir(sub)
            except PlanmapError as error:
                snapshot.problems.append(Problem(f"{DIR_NAME}/{sub}", str(error)))
                continue
            if not directory.is_dir():
                continue
            # By name, and ".md" as written: Windows would sort and match ignoring case.
            for path in sorted(directory.glob("*.md"), key=lambda item: item.name):
                if not path.name.endswith(".md"):
                    continue
                name = self.relative(path)
                key = path.stem.casefold()
                snapshot.names.add(key)
                if key in owners:
                    snapshot.problems.append(
                        Problem(name, f"id {path.stem} is also used by {owners[key]} (ids ignore letter case)")
                    )
                    continue
                owners[key] = name
                try:
                    record = self.read(kind, path)
                except (ParseError, PlanmapError, OSError, UnicodeDecodeError) as error:
                    snapshot.problems.append(Problem(name, str(error)))
                    continue
                target = snapshot.tasks if kind == "task" else snapshot.decisions
                target[key] = record
        self._load_claims(snapshot)
        return snapshot

    def _load_claims(self, snapshot: Snapshot) -> None:
        try:
            directory = self.subdir(CLAIMS)
            paths = sorted(directory.iterdir(), key=lambda item: item.name) if directory.is_dir() else []
        except (PlanmapError, OSError) as error:
            snapshot.claim_problems.append(Problem(f"{DIR_NAME}/{CLAIMS}", str(error)))
            return
        for path in paths:
            if path.name.startswith(".") or path.name.endswith(".tmp"):  # temporary files, a killed process may leave one
                continue
            try:
                model.check_id(path.name)
                snapshot.claims[path.name] = model.parse_claim(read_text(path))
            except FileNotFoundError:  # released while we were reading
                continue
            except (PlanmapError, OSError, UnicodeDecodeError) as error:
                snapshot.claim_problems.append(Problem(self.relative(path), str(error)))

    def read(self, kind: str, path: Path):
        if model.is_device_name(path.stem):  # opening it on Windows could reach the device
            raise ParseError(f"invalid id {path.stem!r}: Windows reserves this name for a device")
        text = read_text(path)
        parse = model.parse_task if kind == "task" else model.parse_decision
        record = parse(text)
        if record.id != path.stem:
            raise ParseError(f"id {record.id!r} does not match the file name")
        record.rev = revision(text)
        return record

    # writing (call inside lock())

    @contextlib.contextmanager
    def lock(self):
        """Serialise writers working on the same copy of the project."""
        try:
            handle = osfiles.open_lock(self.base / ".lock")
        except OSError as error:
            raise PlanmapError(f"cannot open lock file: {error.strerror}") from None
        try:
            with osfiles.locked(handle):
                _check_format(self.base)  # it may have been upgraded while we waited
                yield
        finally:
            os.close(handle)

    def save(self, record, create: bool = False) -> None:
        kind = "task" if isinstance(record, model.Task) else "decision"
        serialize = model.serialize_task if kind == "task" else model.serialize_decision
        text = serialize(record)
        if len(text.encode("utf-8")) > MAX_FILE_BYTES:
            raise PlanmapError("record is larger than 1 MB")
        self.subdir(KINDS[kind], create=True)
        path = self.path_for(kind, record.id)
        if create:
            self.create_file(path, text)
        else:
            self.replace_file(path, text)
        record.rev = revision(text)

    def prepare_claim(self, task_id: str) -> Path:
        """Make sure a claim of the task can be written and stays out of git. Returns its path."""
        model.check_id(task_id)
        self._ignore_claims()
        path = self.subdir(CLAIMS, create=True) / task_id
        if path.is_dir() and not os.path.islink(path):
            raise PlanmapError(f"{self.relative(path)} is a directory")
        return path

    def save_claim(self, task_id: str, claim: model.Claim) -> None:
        with self.claiming(task_id, claim):
            pass

    @contextlib.contextmanager
    def claiming(self, task_id: str, claim: model.Claim | None):
        """Write the claim around a write of its task, so that one never lands without the other.

        If the claim cannot be written, the body does not run. If the body fails,
        whatever stood in place of the claim before is back; putting it back only
        renames, so it works on a full disk too. None leaves claims alone.

        A process killed at any point leaves the old claim or the new one in place,
        never none: the new claim replaces the old in one step, and the old one is kept
        under a second name (a hard link) until the body is done.
        """
        if claim is None:
            yield
            return
        temp = previous = None
        try:
            path = self.prepare_claim(task_id)
            temp = self._write_temp(path, model.serialize_claim(claim))
            if os.path.lexists(path):
                previous = self._keep(path, temp.with_suffix(".old.tmp"))
            osfiles.replace(temp, path)
            temp = None
        except OSError as error:
            if previous:  # the same file under two names stays put when "replaced" by itself
                with contextlib.suppress(OSError):
                    osfiles.replace(previous, path)
                with contextlib.suppress(OSError):
                    osfiles.unlink(previous)
            if temp:
                with contextlib.suppress(OSError):
                    osfiles.unlink(temp)
            raise PlanmapError(
                f"cannot write the claim of {task_id} in {DIR_NAME}/: {error.strerror}; "
                "the task was not written"
            ) from None
        try:
            yield
        except BaseException:
            with contextlib.suppress(OSError):
                if previous:
                    osfiles.replace(previous, path)
                else:
                    osfiles.unlink(path)
            raise
        if previous:
            with contextlib.suppress(OSError):
                osfiles.unlink(previous)

    def _keep(self, path: Path, aside: Path) -> Path | None:
        """A second name for the file at `path`, without touching it. None if it cannot be had."""
        try:
            os.link(path, aside)
            return aside
        except OSError:  # no hard links here: a copy, or nothing for a claim that cannot be read
            try:
                text = read_text(path)
            except (PlanmapError, OSError, UnicodeDecodeError):
                return None
        temp = self._write_temp(path, text)
        osfiles.replace(temp, aside)
        return aside

    def remove_claim(self, task_id: str) -> bool:
        """Delete the claim file, if any. False if something is there and stays."""
        model.check_id(task_id)
        try:
            osfiles.unlink(self.subdir(CLAIMS) / task_id)
        except FileNotFoundError:
            pass
        except (PlanmapError, OSError):
            return False
        return True

    def _ignore_claims(self) -> None:
        """Projects created before claims existed lack the ignore line: add it, keep the rest."""
        path = self.base / ".gitignore"
        if not os.path.lexists(path):
            self.create_file(path, _GITIGNORE)
            return
        try:
            text = read_text(path)
        except (PlanmapError, OSError, UnicodeDecodeError) as error:
            raise PlanmapError(f"{self.relative(path)}: {error}") from None
        if any(line.strip().strip("/") == CLAIMS for line in text.split("\n")):
            return
        separator = "" if not text or text.endswith("\n") else "\n"
        self.replace_file(path, f"{text}{separator}{CLAIMS}/\n")

    def create_file(self, path: Path, text: str) -> None:
        """Atomically create a file, never overwriting an existing one."""
        temp = self._write_temp(path, text)
        try:
            try:
                os.link(temp, path)
            except FileExistsError:
                raise PlanmapError(f"{self.relative(path)} already exists") from None
            except OSError:  # file system without hard links
                if os.path.lexists(path):
                    raise PlanmapError(f"{self.relative(path)} already exists") from None
                osfiles.replace(temp, path)
            else:
                osfiles.sync_directory(path.parent)
        finally:
            # The record is in place by now: a temporary file left over must not fail the call.
            with contextlib.suppress(OSError):
                osfiles.unlink(temp)

    def replace_file(self, path: Path, text: str) -> None:
        """Atomically put `text` in place of a file; a failure leaves the file as it was."""
        temp = self._write_temp(path, text)
        try:
            osfiles.replace(temp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                osfiles.unlink(temp)
            raise

    def _write_temp(self, path: Path, text: str) -> Path:
        temp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL  # EXCL follows no link
        handle = os.open(temp, flags, 0o644)
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            with contextlib.suppress(OSError):
                osfiles.unlink(temp)
            raise
        return temp


def new_id(prefix: str, taken: set[str]) -> str:
    """Random id such as T-7K3Q.

    At least one letter is required, so a random id never looks like a
    sequential one (T-1042) brought in by import.
    """
    for _ in range(1000):
        suffix = "".join(secrets.choice(ID_ALPHABET) for _ in range(ID_LENGTH))
        candidate = f"{prefix}-{suffix}"
        if not suffix.isdigit() and candidate.casefold() not in taken:
            return candidate
    raise PlanmapError("could not find a free id")


def revision(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()[:8]


def _check_format(base: Path) -> None:
    """Refuse a project this version does not understand. A missing marker means format 1."""
    path = base / FORMAT_NAME
    if not os.path.lexists(path):
        return
    try:
        text = read_text(path).strip()
    except (PlanmapError, OSError, UnicodeDecodeError) as error:
        raise PlanmapError(f"{path}: {error}; the project is left untouched") from None
    number = text.lstrip("0") if re.fullmatch(r"[0-9]+", text) else ""
    if not number:
        raise PlanmapError(f"{path} does not hold a format number; the project is left untouched")
    if number != str(FORMAT):
        raise PlanmapError(
            f"{path}: format {number[:20]} is newer than {FORMAT}, which this planmap understands; "
            "upgrade planmap"
        )


def _require_real_dir(path: Path) -> None:
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        raise PlanmapError(f"{path} does not exist; run 'planmap init'") from None
    if not stat.S_ISDIR(mode) or osfiles.is_link(path):
        raise PlanmapError(f"{path} must be a real directory, not a link or a file")


def read_text(path: Path) -> str:
    """The text of a file of the plan, without a byte order mark."""
    try:
        handle = osfiles.open_read(path)
    except osfiles.IsLink as error:
        raise PlanmapError(error.strerror) from None
    except FileNotFoundError:
        raise
    except OSError as error:
        raise PlanmapError(f"cannot read: {error.strerror}") from None
    with os.fdopen(handle, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise PlanmapError("not a regular file")
        if info.st_size > MAX_FILE_BYTES:
            raise PlanmapError("file is larger than 1 MB")
        return stream.read().decode("utf-8-sig")
