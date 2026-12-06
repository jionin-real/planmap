"""The change journal (decision 34). All data is invented."""

import datetime as dt
import errno
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import SRC, ProjectCase, symlink

from planmap import importer, journal, ops, osfiles, server
from planmap.cli import main
from planmap.errors import PlanmapError
from planmap.validate import validate

ACTOR = "agent-a"


def lines(project):
    folder = project.base / "journal"
    out = []
    for path in sorted(folder.glob("*.log")):
        out += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return out


class JournalCase(ProjectCase):
    def call(self, name, **arguments):
        return server.call_tool(self.project, name, arguments, ACTOR)

    def log_path(self):
        return next((self.project.base / "journal").glob("*.log"))


class WritingTest(JournalCase):
    def test_add_and_update_are_recorded(self):
        self.put("A")
        self.call("add", title="Новая", id="N1", status="approved", depends_on=["A"],
                  checks=[{"due": "2030-01-02", "do": "Открыть"}], description="Текст")
        self.call("update", id="N1", status="in_progress", append="Ещё", value=3)
        first, second = lines(self.project)
        self.assertEqual((first["kind"], first["id"], first["op"], first["by"]), ("task", "N1", "add", ACTOR))
        self.assertRegex(first["t"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
        self.assertEqual(first["changes"]["status"], [None, "approved"])
        self.assertEqual(first["changes"]["depends_on"], [None, "+A"])
        self.assertTrue(first["body"])
        self.assertEqual(second["op"], "update")
        self.assertEqual(second["changes"]["status"], ["approved", "in_progress"])
        self.assertEqual(second["changes"]["value"], [None, "3"])
        self.assertTrue(second["body"])
        self.assertNotIn("Текст", self.log_path().read_text(encoding="utf-8"))

    def test_decision_check_and_depends_summaries(self):
        self.put("A")
        self.put("B")
        self.call("add", title="Решили так", kind="decision", description="Потому что")
        self.call("add", title="Экспорт отчётов", id="N1", checks=[{"due": "2030-01-02", "do": "Открыть"}])
        self.call("update", id="N1", check={"n": 1, "status": "passed"}, depends_add=["A", "B"])
        self.call("update", id="N1", depends_remove=["A"])
        decision, _, third, fourth = lines(self.project)
        self.assertEqual(decision["kind"], "decision")
        self.assertEqual(set(decision["changes"]), {"title", "date"})
        self.assertEqual(third["changes"]["checks"], [None, "#1 pending→passed"])
        self.assertEqual(third["changes"]["depends_on"], [None, "+A +B"])
        self.assertEqual(fourth["changes"], {"depends_on": [None, "-A"]})

    def test_claims_and_unchanged_updates_are_not_recorded(self):
        self.put("A", status="in_progress")
        self.call("update", id="A", claim=30)
        self.call("update", id="A", status="in_progress")
        self.assertFalse((self.project.base / "journal").exists())

    def test_values_are_clipped(self):
        self.put("A")
        self.call("update", id="A", title="я" * 300)
        (event,) = lines(self.project)
        self.assertLessEqual(len(event["changes"]["title"][1]), journal.VALUE_CHARS)

    def test_month_follows_the_time_of_the_event_in_utc(self):
        self.put("A")
        late = dt.datetime(2026, 12, 31, 23, 59, 59, 123456, dt.timezone.utc)
        with mock.patch.object(journal, "now", return_value=late):
            self.call("update", id="A", status="approved")
        with mock.patch.object(journal, "now", return_value=late + dt.timedelta(seconds=1)):
            self.call("update", id="A", status="done")
        names = sorted(p.name for p in (self.project.base / "journal").iterdir())
        self.assertEqual(names, ["2026-12.log", "2027-01.log"])
        self.assertEqual(lines(self.project)[0]["t"], "2026-12-31T23:59:59.123456Z")

    def test_a_line_stays_within_its_limit(self):
        self.put("A")
        many = [f"X-{n:03d}" for n in range(40)]
        for name in many:
            self.put(name)
        self.call("update", id="A", depends_add=many, title="я" * 70)
        data = self.log_path().read_bytes()
        self.assertLessEqual(len(data), journal.MAX_LINE_BYTES)
        self.assertTrue(data.endswith(b"\n"))

    def test_forbidden_characters_never_reach_a_line(self):
        for bad in ("a\u202eb", "a\x07b", "a\x85b"):
            with self.assertRaises(PlanmapError):
                journal.encode({"kind": "task", "id": "A", "op": "update", "by": ACTOR,
                                "changes": {"title": [None, bad]}, "body": False},
                               journal.now())
        self.put("A")
        with self.assertRaises(PlanmapError):
            self.call("update", id="A", title="a\u202eb")
        self.assertFalse((self.project.base / "journal").exists())

    def test_a_killed_write_leaves_a_stub_and_the_next_line_starts_afresh(self):
        self.put("A")
        self.call("update", id="A", status="approved")
        path = self.log_path()
        with open(path, "ab") as stream:
            stream.write(b'{"t":"2026-12-06T10:00:00.1234')
        self.call("update", id="A", status="done")
        data = path.read_bytes().split(b"\n")
        self.assertEqual(len(data), 4)  # three lines and the empty end
        self.assertTrue(data[1].startswith(b'{"t":"2026-12-06T10:00:00.1234'))
        self.assertEqual(len(lines_ok(path)), 2)
        text = self.call("get", id="A", history=True)
        self.assertIn("approved→done", text)
        _, errors, warnings = validate(self.project)
        self.assertEqual(errors, [])
        self.assertTrue(any("1 unreadable line" in w and "journal/" in w for w in warnings), warnings)

    def test_conflict_markers_are_skipped_and_reported(self):
        self.put("A")
        self.call("update", id="A", status="approved")
        path = self.log_path()
        mine = path.read_text(encoding="utf-8")
        path.write_text(f"<<<<<<< HEAD\n{mine}=======\n{mine}>>>>>>> other\n", encoding="utf-8")
        self.assertEqual(len(journal.read(self.project).events), 2)
        _, errors, warnings = validate(self.project)
        self.assertEqual(errors, [])
        self.assertTrue(any("3 unreadable line" in w for w in warnings), warnings)
        self.assertIn("approved", self.call("get", id="A", history=True))

    def test_a_failed_write_keeps_the_change_and_warns(self):
        self.put("A")
        with mock.patch.object(osfiles, "open_append", side_effect=OSError(errno.ENOSPC, "No space left")):
            text = self.call("update", id="A", status="approved")
            added = self.call("add", title="Другая", id="N1")
        self.assertEqual(text.splitlines()[-1], "warning: journal not written: No space left")
        self.assertEqual(added.splitlines()[-1], "warning: journal not written: No space left")
        self.assertEqual(self.project.load().task("A").status, "approved")
        self.assertIsNotNone(self.project.load().task("N1"))

    def test_a_failed_write_exits_with_zero_on_the_command_line(self):
        self.put("A")
        with mock.patch.object(osfiles, "open_append", side_effect=OSError(errno.EIO, "I/O error")), \
                mock.patch.dict(os.environ, {"PLANMAP_ACTOR": ACTOR}), \
                mock.patch("sys.stdout") as out:
            code = main(["update", "A", "--status", "approved", "--root", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn("journal not written", "".join(c.args[0] for c in out.write.call_args_list))

    def test_a_linked_journal_file_is_neither_read_nor_written(self):
        self.put("A")
        folder = self.project.base / "journal"
        folder.mkdir()
        target = self.root / "elsewhere.log"
        target.write_text("", encoding="utf-8")
        month = journal.now().strftime("%Y-%m.log")
        symlink(self, folder / month, target)
        text = self.call("update", id="A", status="approved")
        self.assertIn("warning: journal not written", text.splitlines()[-1])
        self.assertIn("symbolic links", text.splitlines()[-1])
        self.assertEqual(target.read_text(encoding="utf-8"), "")
        reading = journal.read(self.project)
        self.assertEqual(reading.events, [])
        self.assertIn("symbolic links", reading.problems[0][1])
        _, errors, warnings = validate(self.project)
        self.assertEqual(errors, [])
        self.assertTrue(any("symbolic links" in w for w in warnings))
        self.assertIn("## history", self.call("get", id="A", history=True))

    def test_a_linked_journal_folder_is_refused(self):
        self.put("A")
        target = self.root / "elsewhere"
        target.mkdir()
        symlink(self, self.project.base / "journal", target)
        text = self.call("update", id="A", status="approved")
        self.assertIn("journal not written", text.splitlines()[-1])
        self.assertEqual(list(target.iterdir()), [])
        self.assertEqual(self.project.load().task("A").status, "approved")

    def test_a_damaged_journal_never_stops_the_plan(self):
        self.put("A")
        folder = self.project.base / "journal"
        folder.mkdir()
        (folder / journal.now().strftime("%Y-%m.log")).write_bytes(b"\xff\xfe garbage\n\x00\x00")
        before = {n: self.call(n) for n in ("next", "search", "overview")}
        self.assertIn("A", before["search"])
        self.assertIn("updated A", self.call("update", id="A", status="approved"))
        self.assertIn("created", self.call("add", title="Вторая"))
        self.assertEqual(self.call("get", id="A").count("history"), 0)

    def test_a_file_over_the_limit_is_read_from_its_end(self):
        self.put("A")
        self.call("update", id="A", status="approved")
        path = self.log_path()
        good = path.read_bytes()
        filler = b'{"t":"2020-01-01T00:00:00.000000Z","by":null,"kind":"task","id":"Z","op":"add","changes":{}}\n'
        path.write_bytes(filler * (journal.MAX_READ_BYTES // len(filler) + 10) + good)
        reading = journal.read(self.project, "A")
        self.assertEqual([e.id for e in reading.events], ["A"])
        self.assertTrue(any("only its end" in text for _, text in reading.problems))
        _, _, warnings = validate(self.project)
        self.assertTrue(any("only its end" in w for w in warnings))

    def test_validate_knows_the_folder_and_flags_strangers(self):
        self.put("A")
        self.call("update", id="A", status="approved")
        _, _, warnings = validate(self.project)
        self.assertEqual(warnings, [])
        (self.project.base / "journal" / "notes.txt").write_text("x", encoding="utf-8")
        _, _, warnings = validate(self.project)
        self.assertEqual(len(warnings), 1)
        self.assertIn("notes.txt", warnings[0])


def lines_ok(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.endswith("}")]


WORKER = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from planmap import ops, store
project = store.Project(Path(sys.argv[2]))
for name in sys.argv[3:]:
    ops.update_reply(project, name, actor="worker", status="approved", append="x")
"""


class ParallelTest(JournalCase):
    def test_thirty_updates_by_three_processes_give_thirty_lines(self):
        names = [f"T-{n:02d}" for n in range(30)]
        for name in names:
            self.put(name)
        workers = [subprocess.Popen([sys.executable, "-c", WORKER, str(SRC), str(self.root), *names[i::3]])
                   for i in range(3)]
        self.assertEqual([w.wait(timeout=120) for w in workers], [0, 0, 0])
        events = lines(self.project)
        self.assertEqual(sorted(e["id"] for e in events), names)
        self.assertTrue(all(e["op"] == "update" and e["by"] == "worker" for e in events))
        raw = self.log_path().read_bytes()
        self.assertEqual(raw.count(b"\n"), 30)


class ReadingTest(JournalCase):
    def setUp(self):
        super().setUp()
        self.put("A")
        self.put("B")
        self.clock = dt.datetime(2026, 11, 30, 23, 0, 0, 5, dt.timezone.utc)

    def step(self, name, hours=1, **fields):
        self.clock += dt.timedelta(hours=hours)
        with mock.patch.object(journal, "now", return_value=self.clock):
            self.call("update", id=name, **fields)

    def test_history_is_the_last_three_newest_first(self):
        for n in range(5):
            self.step("A", title=f"Имя {n}")
        self.step("B", title="Чужая")
        text = self.call("get", id="A", history=True)
        head, section = text.split("## history (last 3)\n")
        self.assertEqual(len(section.splitlines()), 3)
        self.assertIn("Имя 3→Имя 4", section.splitlines()[0])
        self.assertIn("Имя 2→Имя 3", section.splitlines()[1])
        self.assertNotIn("Чужая", section)
        self.assertEqual(text.count("\n## "), 1)
        self.assertEqual(head.rstrip("\n"), self.call("get", id="A"))

    def test_history_of_a_record_without_events(self):
        self.assertTrue(self.call("get", id="A", history=True).endswith("## history (last 3)\nno history"))
        self.assertNotIn("history", self.call("get", id="A", history=False))

    def test_get_without_history_is_what_it_was(self):
        self.step("A", status="approved")
        self.assertNotIn("history", self.call("get", id="A"))

    def test_changes_across_a_month_boundary(self):
        self.step("A", status="approved")          # 2026-11-30 24:00 -> December
        self.step("B", status="approved", hours=0)
        self.step("A", status="done")
        names = sorted(p.name for p in (self.project.base / "journal").iterdir())
        self.assertEqual(names, ["2026-12.log"])
        self.clock -= dt.timedelta(days=40)
        self.step("B", title="Старое", hours=0)
        names = sorted(p.name for p in (self.project.base / "journal").iterdir())
        self.assertEqual(len(names), 2)
        text = self.call("overview", section="changes")
        self.assertEqual(sum(1 for line in text.splitlines() if " B " in line or " A " in line), 4)
        newest = text.splitlines()[1]
        self.assertIn("A status approved→done", newest)

    def test_since_is_strictly_after_a_time_and_starts_at_midnight_for_a_date(self):
        self.step("A", status="approved", hours=1)   # 2026-12-01 00:00:00.000005
        self.step("B", status="approved", hours=1)   # 01:00
        first = "2026-12-01T00:00:00.000005Z"
        both = self.call("overview", section="changes", since="2026-12-01")
        self.assertEqual(both.count("→approved"), 2)
        after = self.call("overview", section="changes", since=first)
        self.assertEqual(after.count("status"), 1)
        self.assertIn(" B ", after)
        self.assertNotIn(" A ", after)
        none = self.call("overview", section="changes", since="2026-12-02")
        self.assertEqual(none, "no changes since 2026-12-02")
        exact = "2026-12-01T01:00:00.000005Z"
        self.assertEqual(self.call("overview", section="changes", since=exact), f"no changes since {exact}")
        self.assertIn(" B ", self.call("overview", section="changes", since="2026-12-01T01:00:00Z"))

    def test_the_last_line_names_the_newest_event(self):
        self.step("A", status="approved")
        self.step("B", status="approved")
        text = self.call("overview", section="changes", since="2026-11-01")
        self.assertTrue(text.splitlines()[-1].startswith("next: overview section=changes since="))
        stamp = text.splitlines()[-1].rsplit("since=", 1)[1]
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
        self.assertEqual(self.call("overview", section="changes", since=stamp), f"no changes since {stamp}")

    def test_without_since_the_last_events_and_paging(self):
        for n in range(4):
            self.step("A", title=f"Имя {n}")
        text = self.call("overview", section="changes", limit=2)
        self.assertEqual(sum(" A " in line for line in text.splitlines()), 2)
        self.assertIn("next offset=2", text)
        page = self.call("overview", section="changes", limit=2, offset=2)
        self.assertIn("Имя 0", page.splitlines()[2])
        self.assertEqual(self.call("overview", section="changes").splitlines()[0], "changes (4):")

    def test_event_line_shape(self):
        self.step("A", status="approved", title="Новое имя")
        line = self.call("overview", section="changes").splitlines()[1]
        self.assertRegex(line, r"^2026-12-01 00:\d\d agent-a A (title .*|status idea→approved)")
        self.assertIn("; ", line)

    def test_a_wrong_since_is_an_error(self):
        for bad in ("вчера", "2026-13-01", "2026-12-01 10:00", "2026-12-1", ""):
            with self.assertRaisesRegex(PlanmapError, "since must be"):
                self.call("overview", section="changes", since=bad)
        with self.assertRaisesRegex(PlanmapError, "section=changes"):
            self.call("overview", since="2026-12-01")

    def test_a_line_from_the_file_cannot_smuggle_controls_into_an_answer(self):
        folder = self.project.base / "journal"
        folder.mkdir()
        evil = {"t": "2026-12-01T00:00:00.000000Z", "by": "x", "kind": "task", "id": "A", "op": "update",
                "changes": {"title": ["a", "b\u202e\x1b[31m"]}}
        (folder / "2026-12.log").write_text(json.dumps(evil) + "\n", encoding="utf-8")
        self.assertEqual(journal.read(self.project).events, [])
        self.assertIn("1 unreadable line", "\n".join(journal.read(self.project).notes()))


class ImportTest(JournalCase):
    def test_each_imported_record_is_one_event(self):
        text = "<!-- planmap-import v1 -->\n\n" + "".join(
            f"## task: new | Выдуманная задача номер {chr(65 + n)} про {chr(97 + n) * 4}\nstatus: approved\n\n"
            for n in range(19)) + "## decision: D-1 | Без сети\ndate: 2026-01-05\n\nПотому что.\n"
        path = self.root / "plan.md"
        path.write_text(text, encoding="utf-8")
        with mock.patch.dict(os.environ, {"PLANMAP_ACTOR": "importer"}):
            out, bad = importer.run(self.project, str(path), write_files=True, skip_invalid=False,
                                    status="idea", source=None, id_pattern=None)
        self.assertFalse(bad, out)
        events = lines(self.project)
        self.assertEqual(len(events), 20)
        self.assertEqual({e["op"] for e in events}, {"import"})
        self.assertEqual({e["by"] for e in events}, {"importer"})
        self.assertEqual(sum(e["kind"] == "decision" for e in events), 1)


class CommandLineTest(JournalCase):
    def test_history_and_changes_keys(self):
        self.put("A")
        self.call("update", id="A", status="approved")
        for argv in (["get", "A", "--history"], ["overview", "--section", "changes", "--since", "2020-01-01"]):
            with mock.patch("sys.stdout") as out:
                code = main([*argv, "--root", str(self.root)])
            self.assertEqual(code, 0)
            self.assertIn("status idea→approved", "".join(c.args[0] for c in out.write.call_args_list))
        with mock.patch("sys.stderr"), mock.patch("sys.stdout"):
            self.assertEqual(main(["overview", "--section", "changes", "--since", "вчера", "--root", str(self.root)]), 2)


if __name__ == "__main__":
    unittest.main()
