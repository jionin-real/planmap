"""Where an imported record comes from, and whether that place exists.

A reference is lines of a file or a commit. Only files the user named are read; a path
that merely appears in an imported text is compared as a string and never touched.
Commits are looked up by the local git, without a shell and without the network.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePath

from . import display, model, osfiles, store
from .errors import PlanmapError

GIT_SECONDS = 30
_SPAN = re.compile(r"([0-9]+)(?:[ \t]*-[ \t]*([0-9]+))?")
LINE_DIGITS = 9  # as many as a stored reference may have (model.SOURCE_LINES), leading zeros apart


@dataclass(frozen=True)
class Ref:
    """One reference as written in the converted file: a commit, or lines of a file."""

    line: int  # of the converted file
    commit: str | None = None
    path: str | None = None  # None with no commit: bare line numbers
    first: int = 0
    last: int = 0
    ranged: bool = False

    @property
    def bare(self) -> bool:
        return self.commit is None and self.path is None

    def written(self, path: str | None = None) -> str:
        if self.commit:
            return f"commit:{self.commit}"
        span = f"{self.first}-{self.last}" if self.ranged else str(self.first)
        path = path or self.path
        return f"{path}:{span}" if path else span


def parse_ref(text: str, line: int) -> Ref:
    """'path:12', 'path:12-18', 'commit:<hash>', or bare '12' and '12-18'.

    Only the form is judged: whether the lines exist is for `Checker`.
    """
    if model.SOURCE_COMMIT.fullmatch(text):
        return Ref(line, commit=text.partition(":")[2])
    path, colon, span = text.rpartition(":")
    match = _SPAN.fullmatch(span.strip(model.SPACE_CHARS))
    if match and (path or not colon):
        if path:
            try:
                model.check_source(f"{path}:1")  # the path: relative, without '..'
            except PlanmapError:
                match = None
            else:
                path = PurePath(path).as_posix()
        if match:
            first, last = _line_number(match.group(1)), match.group(2)
            return Ref(line, path=path or None, first=first, last=_line_number(last) if last else first,
                       ranged=last is not None)
    raise PlanmapError(
        f"source must be 'path:12', 'path:12-18' (relative to the project root, no '..'), "
        f"'commit:<hash>' or line numbers like 12, got {text!r}")


def _line_number(digits: str) -> int:
    """The number, checked for length first: int() itself fails on thousands of digits."""
    digits = digits.lstrip("0") or "0"
    if len(digits) > LINE_DIGITS:
        raise PlanmapError(f"source: a line number of {len(digits)} digits, at most {LINE_DIGITS} are possible")
    return int(digits)


@dataclass
class SourceFile:
    """A file named by the user."""

    label: str  # from the project root, with "/"
    inside: bool  # after links are resolved
    names: frozenset[str]  # the spellings by which a reference may mean this file
    lines: list[str]
    path: Path


def read(root: Path, name: str) -> SourceFile:
    """Read a file the user named and say where it lies relative to the project `root`."""
    path = Path(name)
    try:
        text = path.read_text(encoding="utf-8")
        resolved = path.resolve()
    except (OSError, UnicodeDecodeError, ValueError, RuntimeError) as error:
        raise PlanmapError(f"cannot read {name}: {error}") from None
    real = _below(resolved, root)
    # The name as typed may lead to the same file through a link.
    typed = _below(Path(os.path.abspath(path)), root)
    if typed is not None and (root / typed).resolve() != resolved:
        typed = None
    label = real or typed
    if label is None:
        try:
            label = PurePath(os.path.relpath(resolved, root)).as_posix()
        except ValueError:  # another drive
            label = resolved.as_posix()
    lines = text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    names = frozenset(item for item in (real, typed) if item)
    return SourceFile(label, real is not None, names, lines, resolved)


def _below(path: Path, root: Path) -> str | None:
    """`path` relative to `root` with "/", or None if it does not lie inside."""
    parts: list[str] = []
    while path != path.parent:
        parts.append(path.name)
        path = path.parent
        if store.same_directory(path, root):
            return "/".join(reversed(parts))
    return None


def same_file(first: SourceFile, second: SourceFile) -> bool:
    try:
        return os.path.samefile(first.path, second.path)
    except OSError:
        return first.path == second.path


class Checker:
    """Which references hold, given the project root and the files the user named."""

    def __init__(self, root: Path | None, files: list[SourceFile] | None = None):
        self.root = root
        self.files = files or []
        self._git: tuple[str | None, str | None, str] | None = None  # program, why it cannot be used, top level
        self._commits: dict[str, str | None] = {}

    def find(self, ref: Ref) -> SourceFile | None:
        """The named file a line reference means. Bare numbers mean the only one."""
        if ref.commit:
            return None
        if ref.path is None:
            return self.files[0] if len(self.files) == 1 else None
        return next((item for item in self.files if ref.path in item.names), None)

    def check(self, ref: Ref) -> tuple[str | None, str | None]:
        """(what to store, None) for a reference that holds, else (None, 'reference: reason')."""
        if ref.commit:
            reason = self._check_commit(ref.commit)
            return (None, f"{ref.written()}: {reason}") if reason else (ref.written(), None)
        file = self.find(ref)
        if file is None:
            return None, f"{ref.written()}: the file is not named with --source"
        shown = ref.written(file.label)
        if not 1 <= ref.first <= ref.last:
            reason = "not a range of lines"
        elif not file.inside:
            reason = "the file is outside the project, copy it into the project to keep the reference"
        elif ref.last > len(file.lines):
            reason = f"no such lines, the file has {len(file.lines)}"
        else:
            try:
                return model.check_source(shown), None
            except PlanmapError:
                reason = "this path cannot be stored in 'source'"
        return None, f"{shown}: {reason}"

    def _check_commit(self, name: str) -> str | None:
        if self._git is None:
            self._git = self._find_repository()
        program, trouble, top = self._git
        if trouble:
            return trouble
        if name not in self._commits:
            done = self._run(program, "rev-parse", "--verify", f"{name}^{{commit}}")
            # A branch or tag may be named like a hash: only the commit with that hash counts.
            found = done is not None and done.returncode == 0 and done.stdout.strip().startswith(name.lower())
            self._commits[name] = None if found else f"no such commit in the repository at {top}"
        return self._commits[name]

    def _find_repository(self) -> tuple[str | None, str | None, str]:
        program = _find_git()
        if program is None or self.root is None:
            return None, "not checked, git is not available", ""
        done = self._run(program, "rev-parse", "--git-dir")
        top = self._run(program, "rev-parse", "--show-toplevel") if done and done.returncode == 0 else None
        if top is None or top.returncode != 0 or not top.stdout.strip():
            return None, "not checked, no usable git repository at the project root", ""
        path = top.stdout.strip()
        shown = display.safe(path)
        try:
            foreign = store.cannot_be_project(Path(path).resolve())
        except (OSError, RuntimeError, ValueError):
            foreign = False
        if foreign:  # a repository of the home directory (dotfiles) says nothing about this project
            return None, f"not checked, the repository around the project is not its own ({shown})", shown
        return program, None, shown

    def _run(self, program: str, *arguments: str) -> subprocess.CompletedProcess | None:
        # GIT_* could point at another repository; the rest keeps git away from the network,
        # also from fetching a missing object into a partial clone.
        environment = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        environment.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="none",
                           GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
        try:
            return subprocess.run(
                [program, "-C", str(self.root), *arguments], env=environment, capture_output=True,
                stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", timeout=GIT_SECONDS)
        except (OSError, subprocess.SubprocessError):
            return None


def _find_git() -> str | None:
    """git from an absolute folder of PATH: never a program lying in the current directory."""
    name = "git.exe" if osfiles.WINDOWS else "git"
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip('"')
        if os.path.isabs(folder):
            program = os.path.join(folder, name)
            if os.path.isfile(program) and os.access(program, os.X_OK):
                return program
    return None
