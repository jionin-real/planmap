"""The same guarantees on every system. All task data here is invented."""

import os
import subprocess
import sys
import time
import unittest

from tests.helpers import SRC, WINDOWS, ProjectCase

from planmap import importer, model, ops, server, store
from planmap.errors import PlanmapError
from planmap.validate import report

DEVICES = ("CON", "nul.txt", "Com1", "prn", "AUX.md", "com0", "LPT9", "lpt1.a.b")
NOT_DEVICES = ("CONSOLE", "con-1", "con_", "COM10", "LPT", "nulls", "a.con", "T-NUL")

HOLD_THE_LOCK = """
import sys, time
from pathlib import Path
from planmap import store
with store.Project(Path(sys.argv[1])).lock():
    print("held", flush=True)
    time.sleep(120)
"""

# Reads without the lock until the stop file appears; any trouble ends it with a failure.
KEEP_READING = """
import sys
from pathlib import Path
from planmap import query, store, ops
project = store.Project(Path(sys.argv[1]))
stop = project.root / "stop"
rounds = 0
print("ready", flush=True)
while not stop.exists():
    snapshot = project.load()
    troubles = snapshot.problems + snapshot.claim_problems
    assert not troubles, troubles
    assert len(snapshot.tasks) >= 5, sorted(snapshot.tasks)
    query.render_get(snapshot, "A0")
    rounds += 1
print(rounds)
"""


class Processes(ProjectCase):
    def environment(self):
        return {**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1", "PLANMAP_ACTOR": "other"}

    def start(self, arguments):
        process = subprocess.Popen([sys.executable, *arguments], cwd=self.root, env=self.environment(),
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

        def stop():
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=30)

        self.addCleanup(stop)
        return process


class LockTest(Processes):
    def test_a_writer_waits_and_the_death_of_the_holder_frees_the_lock(self):
        self.put("A", status="approved")
        holder = self.start(["-c", HOLD_THE_LOCK, str(self.root)])
        self.assertEqual(holder.stdout.readline(), "held\n")
        writer = self.start(["-m", "planmap", "update", "A", "--title", "Новое название"])
        with self.assertRaises(subprocess.TimeoutExpired):
            writer.wait(12)  # longer than the 10 s after which a Windows blocking lock gives up
        self.assertNotEqual(self.project.load().task("A").title, "Новое название")
        holder.kill()
        out, err = writer.communicate(timeout=60)
        self.assertEqual(writer.returncode, 0, err)
        self.assertEqual(self.project.load().task("A").title, "Новое название", out)
        ops.update_task(self.project, "A", append="следующая запись")


class ReadingDuringWritesTest(Processes):
    def test_two_hundred_writes_beside_a_reader(self):
        names = [f"A{n}" for n in range(5)]
        for name in names:
            self.put(name, status="approved")
        reader = self.start(["-c", KEEP_READING, str(self.root)])
        self.assertEqual(reader.stdout.readline(), "ready\n")
        started = time.monotonic()
        for number in range(200):
            name = names[number % 5]
            if number % 20 == 19:
                ops.add_task(self.project, f"Выдуманная запись {number}", task_id=f"N{number}", force=True,
                             status="in_progress", actor="me#1")
            else:  # rewrites the task and takes, renews or frees its claim
                status = "approved" if number % 3 == 0 else "in_progress"
                ops.update_task(self.project, name, status=status, append=f"запись {number}", actor="me#1")
            self.assertIsNone(reader.poll(), "the reader stopped")
        elapsed = time.monotonic() - started
        (self.root / "stop").write_text("", encoding="utf-8")
        out, err = reader.communicate(timeout=60)
        self.assertEqual(reader.returncode, 0, err)
        self.assertGreater(int(out), 3, f"the reader barely ran in {elapsed:.1f} s")
        self.assertEqual(self.project.load().problems, [])
        self.assertEqual(list((self.root / ".planmap").rglob("*.tmp")), [])


class DeviceNameTest(ProjectCase):
    def test_which_names_are_devices(self):
        for name in DEVICES:
            with self.subTest(name), self.assertRaisesRegex(PlanmapError, "reserves this name"):
                model.check_id(name)
        for name in NOT_DEVICES:
            self.assertEqual(model.check_id(name), name)

    def test_add_refuses(self):
        session = server.Server(self.root)
        for name in ("CON", "nul.txt", "Com1"):
            for kind in ("task", "decision"):
                with self.subTest(name=name, kind=kind):
                    reply = session.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                        "name": "add", "arguments": {"title": "Новая", "id": name, "kind": kind,
                                                     "description": "почему"}}})["result"]
                    self.assertTrue(reply["isError"])
                    self.assertIn("reserves this name", reply["content"][0]["text"])
        self.assertEqual(self.project.load().names, set())

    def test_import_refuses(self):
        converted = "<!-- planmap-import v1 -->\n" + "".join(
            f"## task: {name} | Выдуманная {name}\n" for name in ("CON", "nul.txt", "Com1"))
        table = "| id | Задача |\n|---|---|\n| CON | один |\n| nul.txt | два |\n| Com1 | три |\n"
        for text in (converted, table):
            result = importer.write(self.project, importer.parse(text), skip_invalid=True)
            self.assertEqual((len(result.ready), len(result.invalid)), (0, 3))
            for entry in result.invalid:
                self.assertIn("reserves this name", " ".join(entry.errors))
        self.assertEqual(self.project.load().names, set())

    def test_validate_refuses_references(self):
        for number, line in enumerate(("parent: CON", "depends_on: [nul.txt]", "parent: Com1")):
            (self.root / f".planmap/tasks/T-{number}.md").write_text(
                f"---\nid: T-{number}\ntitle: x\nstatus: idea\n{line}\n---\n", encoding="utf-8")
        text, failed = report(self.project)
        self.assertTrue(failed)
        self.assertEqual(text.count("reserves this name"), 3, text)

    def test_validate_refuses_files_without_opening_them(self):
        tasks = self.root / ".planmap/tasks"
        for name in ("CON", "nul.txt", "Com1"):
            # The prefix makes Windows create an ordinary file under a device name.
            path = f"\\\\?\\{tasks}\\{name}.md" if WINDOWS else str(tasks / f"{name}.md")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(f"---\nid: {name}\ntitle: x\nstatus: idea\n---\n")
            self.addCleanup(os.unlink, path)
        text, failed = report(self.project)
        self.assertTrue(failed)
        self.assertEqual(text.count("reserves this name"), 3, text)


class LineEndingTest(ProjectCase):
    TEXT = ("---\nid: A\ntitle: Выдуманная задача\nstatus: approved\n# заметка\nowner: кто-то\n"
            "depends_on:\n  - B\nvalue: 3\n---\nПервая строка\n\nВторая\n")

    def foreign(self, name, text):
        """As an editor on Windows may save it: a byte order mark and CRLF."""
        (self.root / ".planmap" / name).write_bytes(text.replace("\n", "\r\n").encode("utf-8-sig"))

    def test_read_with_the_same_revision_and_written_with_lf(self):
        self.put("B")
        path = self.root / ".planmap/tasks/A.md"
        path.write_bytes(self.TEXT.encode("utf-8"))
        plain = self.project.load().task("A")
        self.foreign("tasks/A.md", self.TEXT)
        task = self.project.load().task("A")
        self.assertEqual(task, plain)
        self.assertEqual(task.rev, plain.rev)
        ops.update_task(self.project, "A", title="Другое название", rev=task.rev)
        data = path.read_bytes()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.startswith(b"---\n"), data[:8])
        text = data.decode("utf-8")
        for part in ("title: Другое название", "# заметка", "owner: кто-то", "depends_on: [B]", "value: 3",
                     "Первая строка\n\nВторая\n"):
            self.assertIn(part, text)

    def test_the_other_files_of_the_plan(self):
        self.put("A", status="approved")
        self.foreign("format", "1\n")
        self.foreign(".gitignore", ".lock\n*.tmp\n")
        (self.root / ".planmap/claims").mkdir()
        self.foreign("claims/A", "holder: other\nexpires: 2999-01-01T00:00:00Z\n")
        project = store.Project(self.root)
        self.assertEqual(project.load().claims["A"].holder, "other")
        ops.update_task(project, "A", status="in_progress", actor="me#1", force=True)
        for name in ("claims/A", ".gitignore"):
            data = (self.root / ".planmap" / name).read_bytes()
            self.assertFalse(data.startswith(b"\xef\xbb\xbf"), name)
            self.assertTrue(data.endswith(b"\n"), name)
        self.assertNotIn(b"\r", (self.root / ".planmap/claims/A").read_bytes())


if __name__ == "__main__":
    unittest.main()
