"""Writing: claims survive a killed process, directories are synced, values keep their type,
imports run git outside the lock, one bad title does not stop an import. All data is invented."""

import contextlib
import errno
import io
import os
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import SRC, ProjectCase, git

from planmap import frontmatter, importer, model, osfiles, sources, store
from planmap.cli import main
from planmap.model import Task
from planmap.validate import validate

try:
    import yaml
except ImportError:
    yaml = None

OLD = model.parse_claim("holder: old-holder\nexpires: 2999-01-01T00:00:00Z\n")
NEW = model.parse_claim("holder: new-holder\nexpires: 2999-01-01T00:00:00Z\n")

KILLED_CHILD = """
import os, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from planmap import model, osfiles, store

root, point = Path(sys.argv[2]), sys.argv[3]
claim = model.parse_claim("holder: new-holder\\nexpires: 2999-01-01T00:00:00Z\\n")
project = store.Project(root)

def die(*args, **kwargs):
    os._exit(9)

def after(real):
    def wrapper(*args, **kwargs):
        result = real(*args, **kwargs)
        die()
        return result
    return wrapper

if point == "after_temp":
    store.Project._write_temp = after(store.Project._write_temp)
elif point == "after_link":
    os.link = after(os.link)
elif point == "before_replace":
    osfiles.replace = die
elif point == "after_replace":
    osfiles.replace = after(osfiles.replace)
with project.claiming("T-1", claim):
    if point == "in_body":
        die()
os._exit(0)
"""


class KilledClaimTest(ProjectCase):
    def killed_at(self, point):
        self.project.save_claim("T-1", OLD)
        done = subprocess.run([sys.executable, "-c", KILLED_CHILD, str(SRC), str(self.root), point],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 9, done.stderr)
        snapshot = self.project.load()
        self.assertEqual(snapshot.claim_problems, [])
        self.assertIn("T-1", snapshot.claims)  # never none
        self.assertIn(snapshot.claims["T-1"].holder, ("old-holder", "new-holder"))
        return snapshot.claims["T-1"].holder

    def test_killed_after_the_new_claim_was_written_aside(self):
        self.assertEqual(self.killed_at("after_temp"), "old-holder")

    def test_killed_after_the_old_claim_got_a_second_name(self):
        self.assertEqual(self.killed_at("after_link"), "old-holder")

    def test_killed_before_the_replacement(self):
        self.assertEqual(self.killed_at("before_replace"), "old-holder")

    def test_killed_after_the_replacement(self):
        self.assertEqual(self.killed_at("after_replace"), "new-holder")

    def test_killed_while_the_task_is_written(self):
        self.assertEqual(self.killed_at("in_body"), "new-holder")

    def test_a_failing_body_puts_the_old_claim_back(self):
        self.project.save_claim("T-1", OLD)
        with self.assertRaises(RuntimeError), self.project.claiming("T-1", NEW):
            raise RuntimeError("boom")
        self.assertEqual(self.project.load().claims["T-1"].holder, "old-holder")
        self.assertEqual(sorted(p.name for p in (self.root / ".planmap/claims").iterdir()), ["T-1"])

    def test_a_refused_replacement_leaves_the_old_claim_and_no_leftovers(self):
        self.project.save_claim("T-1", OLD)
        with mock.patch.object(osfiles, "replace", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(model.PlanmapError):
                self.project.save_claim("T-1", NEW)
        self.assertEqual(self.project.load().claims["T-1"].holder, "old-holder")
        self.assertEqual(sorted(p.name for p in (self.root / ".planmap/claims").iterdir()), ["T-1"])

    def test_without_hard_links_the_old_claim_is_still_kept(self):
        self.project.save_claim("T-1", OLD)
        with mock.patch("os.link", side_effect=OSError(1, "no links")):
            with self.assertRaises(RuntimeError), self.project.claiming("T-1", NEW):
                raise RuntimeError("boom")
        self.assertEqual(self.project.load().claims["T-1"].holder, "old-holder")

    def test_a_stray_tmp_file_does_not_break_reading_and_validate_warns(self):
        self.project.save_claim("T-1", OLD)
        claims = self.root / ".planmap/claims"
        (claims / "T-1.tmp").write_text("junk", encoding="utf-8")
        (claims / ".T-1.ab12.old.tmp").write_text("junk", encoding="utf-8")
        snapshot, errors, warnings = validate(self.project)
        self.assertEqual(snapshot.claim_problems, [])
        self.assertEqual(snapshot.claims["T-1"].holder, "old-holder")
        self.assertEqual(errors, [])
        for name in ("T-1.tmp", ".T-1.ab12.old.tmp"):
            self.assertTrue(any(f"claims/{name}: temporary file" in w for w in warnings), warnings)
            self.assertTrue((claims / name).exists())  # never deleted


class DirectorySyncTest(ProjectCase):
    def synced(self, action):
        calls = []
        with mock.patch.object(osfiles, "sync_directory", side_effect=calls.append):
            action()
        return [Path(c).name for c in calls]

    def test_every_creation_and_replacement_is_followed_by_a_sync(self):
        task = Task(id="T-1", title="Первая", status="idea")
        self.assertIn("tasks", self.synced(lambda: self.project.save(task, create=True)))
        task.title = "Другая"
        self.assertIn("tasks", self.synced(lambda: self.project.save(task)))
        self.assertIn("claims", self.synced(lambda: self.project.save_claim("T-1", OLD)))
        self.assertIn("claims", self.synced(lambda: self.project.save_claim("T-1", NEW)))
        self.assertIn("planmap", [n.replace(".planmap", "planmap") for n in
                                  self.synced(lambda: self.project.create_file(
                                      self.project.base / "x.txt", "x\n"))])

    def test_the_real_call_syncs_the_folder_on_posix_and_nothing_on_windows(self):
        # Nothing real is opened: on Windows a folder cannot be opened this way.
        with mock.patch.object(osfiles, "WINDOWS", False), mock.patch("os.open", return_value=77) as opened, \
                mock.patch("os.fsync") as fsync, mock.patch("os.close") as closed:
            osfiles.sync_directory("some-folder")
        opened.assert_called_once()
        fsync.assert_called_once_with(77)
        closed.assert_called_once_with(77)
        with mock.patch.object(osfiles, "WINDOWS", True), mock.patch("os.open") as opened, \
                mock.patch("os.fsync") as fsync:
            osfiles.sync_directory("some-folder")
        opened.assert_not_called()
        fsync.assert_not_called()

    def sync_failing_with(self, number):
        """Run the real sync_directory with os.fsync raising the error; True if it came out as a failure."""
        with mock.patch.object(osfiles, "WINDOWS", False), mock.patch("os.open", return_value=77), \
                mock.patch("os.fsync", side_effect=OSError(number, os.strerror(number))), \
                mock.patch("os.close") as closed:
            try:
                osfiles.sync_directory("some-folder")
            except OSError as error:
                closed.assert_called_once_with(77)
                return error
            closed.assert_called_once_with(77)
            return None

    def test_a_folder_that_cannot_be_synced_is_skipped_silently(self):
        for number in {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}:
            with self.subTest(error=errno.errorcode[number]):
                self.assertIsNone(self.sync_failing_with(number))

    def test_every_other_sync_error_still_fails(self):
        for number in (errno.EIO, errno.ENOSPC, errno.EACCES, errno.EBADF):
            with self.subTest(error=errno.errorcode[number]):
                self.assertEqual(self.sync_failing_with(number).errno, number)

    @unittest.skipIf(osfiles.WINDOWS, "POSIX only")
    def test_a_save_succeeds_when_the_folder_cannot_be_synced_and_refuses_on_io_error(self):
        task = Task(id="T-1", title="Первая", status="idea")
        real = os.fsync

        def failing(number):  # only a folder fails; the file's own fsync stays real
            def fsync(handle):
                if stat.S_ISDIR(os.fstat(handle).st_mode):
                    raise OSError(number, os.strerror(number))
                real(handle)
            return fsync

        with mock.patch("os.fsync", side_effect=failing(errno.EINVAL)) as fsync:
            self.project.save(task, create=True)
        self.assertTrue(fsync.called)
        self.assertEqual(self.project.load().tasks["t-1"].title, "Первая")
        (self.root / "plan.md").write_text("- Первая задача\n", encoding="utf-8")
        with mock.patch("os.fsync", side_effect=failing(errno.EIO)):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = main(["add", "Название", "--root", str(self.root)])
        self.assertEqual(code, 2)
        self.assertIn("Input/output error", err.getvalue())

    @unittest.skipIf(osfiles.WINDOWS, "POSIX only")
    def test_a_failed_sync_is_a_refusal_not_a_traceback(self):
        (self.root / "plan.md").write_text("- Первая задача\n", encoding="utf-8")
        with mock.patch.object(osfiles, "sync_directory", side_effect=OSError(5, "Input/output error")):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = main(["add", "Название", "--root", str(self.root)])
        self.assertEqual(code, 2)
        self.assertIn("Input/output error", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


class QuotedValuesTest(ProjectCase):
    VALUES = ["2026-01-02", "1_000", "0x10", "0o7", "1e3", "0b101", "1:30", ".inf", "2026-01-02T10:00:00Z",
              "2026-1-2", "+12", "1.5", "-.5"]

    def test_values_that_a_reader_would_turn_into_numbers_or_dates_are_quoted(self):
        for value in self.VALUES:
            with self.subTest(value=value):
                self.assertTrue(frontmatter.encode_scalar(value).startswith('"'))
                task = Task(id="T-1", title=value, status="idea", roi_reason=value, body="x")
                text = model.serialize_task(task)
                again = model.parse_task(text)
                self.assertEqual((again.title, again.roi_reason), (value, value))
                self.assertEqual(model.serialize_task(again), text)  # byte for byte
                if yaml is not None:
                    data = yaml.safe_load(text.split("---\n")[1])
                    self.assertEqual((data["title"], data["roi_reason"]), (value, value))
                    self.assertIsInstance(data["title"], str)

    def test_ordinary_text_stays_plain(self):
        for value in ("Версия 2", "2026-01-02 релиз", "v1_000", "e3", "Fix 0x"):
            with self.subTest(value=value):
                self.assertEqual(frontmatter.encode_scalar(value), value)

    @unittest.skipIf(yaml is None, "PyYAML is not installed")
    def test_a_foreign_reader_agrees_with_what_is_written(self):
        for value in self.VALUES:
            self.assertEqual(yaml.safe_load("title: " + frontmatter.encode_scalar(value))["title"], value)


class GitOutsideTheLockTest(ProjectCase):
    def test_git_runs_before_the_lock_and_never_under_it(self):
        git(self.root, "init", "-q")
        git(self.root, "commit", "--allow-empty", "-q", "-m", "выдуманный коммит")
        head = git(self.root, "rev-parse", "HEAD").stdout.strip()
        text = f"<!-- planmap-import v1 -->\n\n## task: A-1 | Первая\nstatus: approved\nsource: commit:{head}\n"
        held = []
        under_lock = []
        real_locked, real_run = osfiles.locked, sources.Checker._run

        @contextlib.contextmanager
        def locked(handle):
            with real_locked(handle):
                held.append(True)
                try:
                    yield
                finally:
                    held.pop()

        def run(checker, *args):
            under_lock.append(bool(held))
            return real_run(checker, *args)

        with mock.patch.object(osfiles, "locked", locked), mock.patch.object(sources.Checker, "_run", run):
            result = importer.write(self.project, importer.parse(text), False,
                                    sources.Checker(self.root))
        self.assertEqual(result.invalid, [])
        self.assertEqual(len(result.ready), 1)
        self.assertEqual(result.ready[0].unverified, [])  # the commit was found
        self.assertTrue(under_lock)  # git did run
        self.assertEqual(under_lock, [False] * len(under_lock))


class BadTitleTest(ProjectCase):
    PLAN = (
        "- Первая \u202e задача\n"
        "- Хорошая задача\n"
        "- Вторая \u0007 задача\n"
        "\n"
        "| Задача | Статус |\n"
        "|--------|--------|\n"
        "| Хорошая из таблицы | идея |\n"
        "| Третья \u2066 задача | идея |\n"
    )

    def test_every_bad_title_is_one_error_with_its_line_and_nothing_is_written(self):
        plan = self.root / "plan.md"
        plan.write_text(self.PLAN, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["import", str(plan), "--write", "--root", str(self.root)])
        text = out.getvalue()
        self.assertEqual(code, 1, text)
        self.assertIn("Nothing written", text)
        self.assertIn("with errors: 3", text)
        for number, char in ((1, "U+202E"), (3, "U+0007"), (8, "U+2066")):
            self.assertRegex(text, rf"line {number}: .*title contains the forbidden character {re.escape(char)}")
        self.assertEqual(self.project.load().names, set())

    def test_with_skip_invalid_the_good_records_are_written(self):
        plan = self.root / "plan.md"
        plan.write_text(self.PLAN, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["import", str(plan), "--write", "--skip-invalid", "--root", str(self.root)])
        self.assertEqual(sorted(t.title for t in self.project.load().tasks.values()),
                         sorted(["Хорошая из таблицы", "Хорошая задача"]))

    def test_a_bad_title_in_the_intermediate_format_is_that_records_error(self):
        parsed = importer.parse("<!-- planmap-import v1 -->\n\n## task: new | Плохая \u202e\nstatus: idea\n")
        self.assertEqual(len(parsed.entries), 1)
        self.assertIn("title contains the forbidden character U+202E", parsed.entries[0].errors[0])


class RawInvisibleCharactersTest(unittest.TestCase):
    def test_no_raw_invisible_or_format_characters_in_code_and_tests(self):
        base = Path(__file__).resolve().parent.parent
        files = [*sorted((base / "src/planmap").glob("*.py")), *sorted((base / "tests").glob("*.py"))]
        self.assertGreater(len(files), 10)
        for path in files:
            for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
                for char in line:
                    if char in "\t":
                        continue
                    kind = unicodedata.category(char)
                    with self.subTest(file=path.name, line=number):
                        self.assertFalse(
                            (char != " " and kind in ("Cc", "Cf", "Zs", "Zl", "Zp", "Co", "Cn")),
                            f"{path.name}:{number}: raw U+{ord(char):04X}, write it as \\u{ord(char):04x}")

    def test_display_and_its_test_hold_only_printable_ascii_and_cyrillic_in_text(self):
        base = Path(__file__).resolve().parent.parent
        for path in (base / "src/planmap/display.py", base / "tests/test_output.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
                for char in line:
                    with self.subTest(file=path.name, line=number):
                        self.assertTrue(
                            " " <= char <= "~" or "Ѐ" <= char <= "ӿ",
                            f"{path.name}:{number}: U+{ord(char):04X}")


if __name__ == "__main__":
    unittest.main()
