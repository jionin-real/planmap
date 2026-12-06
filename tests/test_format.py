"""Format v1: version marker, actor, claims, assumed tasks, revision check."""

import contextlib
import datetime as dt
import errno
import getpass
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import ROOT_USER, SRC, WINDOWS, directory_link_kinds, git, symlink
from tests.test_mcp import ServerCase

from planmap import importer, model, ops, server, store
from planmap.cli import main
from planmap.errors import ParseError, PlanmapError
from planmap.model import Claim, Task
from planmap.validate import report

START = dt.datetime(2026, 6, 1, 12, 0, tzinfo=dt.timezone.utc)
OLD_TASK = (
    "---\nid: OLD\ntitle: Старая задача\nstatus: approved\nparent:\ndepends_on: []\nvalue: 3\n"
    "effort: M\nroi_reason:\ncreated: 2026-01-01\nclosed:\ncommit:\nchecks: []\n---\nОписание\n"
)
NEW_KEYS = ("created_by", "closed_by", "basis", "source")


def files(root: Path) -> dict:
    """Every entry below .planmap/ with its content."""
    found = {}
    for path in sorted((root / ".planmap").rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            found[name] = os.readlink(path)
        else:
            found[name] = path.read_bytes() if path.is_file() else None
    return found


class Clock:
    def __init__(self, case):
        self.now = START
        patcher = mock.patch.object(model, "utc_now", lambda: self.now)
        patcher.start()
        case.addCleanup(patcher.stop)

    def advance(self, minutes):
        self.now += dt.timedelta(minutes=minutes)


class Process:
    """A real MCP server process."""

    def __init__(self, case, root, client="tester", **environment):
        env = {k: v for k, v in os.environ.items() if k != "PLANMAP_ACTOR"}
        env.update(PYTHONPATH=str(SRC), **environment)
        self.pipe = subprocess.Popen([sys.executable, "-m", "planmap", "mcp"], cwd=root, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        case.addCleanup(self.close)
        self.transcript = []
        self.send("initialize", {"protocolVersion": "2025-11-25", "clientInfo": {"name": client}})
        self.receive()

    def send(self, method, params):
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        self.pipe.stdin.write(json.dumps(message).encode() + b"\n")
        self.pipe.stdin.flush()

    def receive(self):
        line = self.pipe.stdout.readline().decode("utf-8")
        self.transcript.append(line)
        return json.loads(line)["result"]

    def ask(self, name, **arguments):
        self.send("tools/call", {"name": name, "arguments": arguments})

    def call(self, name, ok=True, **arguments):
        self.ask(name, **arguments)
        result = self.receive()
        text = result["content"][0]["text"]
        assert result["isError"] is not ok, text
        return text

    def close(self):
        self.pipe.stdin.close()
        self.pipe.wait(30)
        self.pipe.stdout.close()


class Case(ServerCase):
    def setUp(self):
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("PLANMAP_ACTOR", None)
        super().setUp()

    def path(self, task_id):
        return self.root / ".planmap/tasks" / f"{task_id}.md"

    def claim_path(self, task_id):
        return self.root / ".planmap/claims" / task_id

    def holder(self, task_id):
        return self.project.load().claims[task_id].holder

    def other(self, name="someone-else"):
        """A second server on the same working copy, acting under another name."""
        second = server.Server(self.root)
        second.actor = name
        return second

    def as_(self, who, name, ok=True, **arguments):
        mine, self.server = self.server, who
        try:
            return self.call(name, ok=ok, **arguments)
        finally:
            self.server = mine


class FormatMarkerTest(Case):
    def marker(self):
        return self.root / ".planmap/format"

    def test_init_writes_the_marker(self):
        self.assertEqual(self.marker().read_text(encoding="utf-8"), "1\n")

    def test_project_without_marker_works_and_old_files_gain_no_keys(self):
        self.marker().unlink()
        self.path("OLD").write_text(OLD_TASK, encoding="utf-8")
        for name in ("next", "search", "overview"):
            self.call(name)
        self.call("get", id="OLD")
        self.assertFalse(self.marker().exists())
        self.call("update", id="OLD", value=4)
        self.assertEqual(self.path("OLD").read_text(encoding="utf-8"), OLD_TASK.replace("value: 3", "value: 4"))
        self.assertFalse(self.marker().exists())

    def assert_refused(self, expected):
        self.put("A", status="approved")
        before = files(self.root)
        calls = {
            "next": {}, "search": {}, "get": {"id": "A"}, "overview": {},
            "add": {"title": "Новая", "status": "in_progress"}, "update": {"id": "A", "status": "in_progress"},
        }
        self.assertEqual(sorted(calls), sorted(tool["name"] for tool in server.TOOLS))
        for name, arguments in calls.items():
            with self.subTest(tool=name):
                self.assertIn(expected, self.call(name, ok=False, **arguments))
        with tempfile.TemporaryDirectory() as elsewhere:
            plan = Path(elsewhere) / "plan.md"
            plan.write_text("- пункт\n", encoding="utf-8")
            root = str(self.root)
            for argv in (["init", "--root", root], ["validate", "--root", root],
                         ["import", str(plan), "--root", root], ["import", str(plan), "--write", "--root", root]):
                with self.subTest(command=argv[:3]):
                    stderr, stdout = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
                        self.assertEqual(main(argv), 2)
                    self.assertIn(expected, stderr.getvalue())
        with self.assertRaises(PlanmapError):
            ops.update_task(self.project, "A", title="мимо сервера")  # opened before the upgrade
        after = files(self.root)
        after.pop(".planmap/.lock", None), before.pop(".planmap/.lock", None)
        self.assertEqual(after, before)

    def test_newer_format_is_refused_everywhere(self):
        self.marker().write_text("2\n", encoding="utf-8")
        self.assert_refused("upgrade planmap")

    def test_unreadable_marker_is_refused(self):
        for text in ("one\n", "", "0\n", "1.5\n"):
            self.marker().write_text(text, encoding="utf-8")
            with self.subTest(text), self.assertRaisesRegex(PlanmapError, "format number"):
                store.Project(self.root)

    def test_symlinked_marker_is_not_followed(self):
        self.marker().unlink()
        symlink(self, self.marker(), "/dev/null")
        with self.assertRaisesRegex(PlanmapError, "symbolic"):
            store.Project(self.root)


class TaskKeysTest(Case):
    def test_round_trip_and_empty_keys_are_omitted(self):
        plain = model.serialize_task(Task(id="A", title="x"))
        for key in NEW_KEYS:
            self.assertNotIn(f"{key}:", plain)
        task = Task(id="A", title="x", status="done", closed="2026-01-02", created_by="кто-то",
                    closed_by="bot#AB12", basis="assumed",
                    source=["docs/a, b.md:3", "src/x.py:10-12", "commit:1a2b3c4d", "a: b #c.md:1"])
        self.assertEqual(model.parse_task(model.serialize_task(task)), task)
        inline = "---\nid: A\ntitle: x\nstatus: idea\nsource: [a.py:1, commit:abcd]\n---\n"
        self.assertEqual(model.parse_task(inline).source, ["a.py:1", "commit:abcd"])

    def test_invalid_values_make_the_file_unreadable(self):
        bad = ["basis: guessed", "source: [a.py]", "source: [/etc/passwd:1]", 'source: ["C:/x.py:1"]', "source: [../a.py:1]",
               "source: [a/../b:1]", "source: [a.py:0]", "source: [a.py:5-2]", "source: [commit:xyz]",
               "source: [commit:12]", "source: a.py:1", "created_by:\n  - a", 'closed_by: "a\\nb"']
        for line in bad:
            with self.subTest(line), self.assertRaises(ParseError):
                model.parse_task(f"---\nid: A\ntitle: x\nstatus: idea\n{line}\n---\n")

    def test_authors_follow_creation_and_closing(self):
        os.environ["PLANMAP_ACTOR"] = "alice"
        self.call("add", title="Задача", id="A")
        task = self.project.load().task("A")
        self.assertEqual((task.created_by, task.closed_by), ("alice", None))
        self.call("update", id="A", status="done")
        self.assertEqual(self.project.load().task("A").closed_by, "alice")
        self.as_(self.other("bob"), "update", id="A", status="rejected")
        self.assertEqual(self.project.load().task("A").closed_by, "alice")  # `closed` did not change
        self.call("update", id="A", status="approved")
        self.assertNotIn("closed_by", self.path("A").read_text(encoding="utf-8"))
        full = self.call("get", id="A")
        self.assertIn("created_by: alice", full)

    def test_decisions_are_unchanged(self):
        os.environ["PLANMAP_ACTOR"] = "alice"
        record = self.call("add", kind="decision", title="Решение", description="почему").split()[1]
        text = (self.root / f".planmap/decisions/{record}.md").read_text(encoding="utf-8")
        self.assertNotIn("alice", text)


class ClaimTest(Case):
    def setUp(self):
        super().setUp()
        self.clock = Clock(self)
        self.server.actor = "me#1"
        self.put("A", status="approved")

    def test_in_progress_takes_and_repeat_extends(self):
        answer = self.call("update", id="A", status="in_progress")
        self.assertIn("claim: yours until 2026-06-01T16:00:00Z", answer)
        self.assertEqual(self.claim_path("A").read_text(encoding="utf-8"), "holder: me#1\nexpires: 2026-06-01T16:00:00Z\n")
        self.clock.advance(60)
        answer = self.call("update", id="A", status="in_progress")
        self.assertIn("until 2026-06-01T17:00:00Z", answer)
        self.assertNotIn("warning", answer)

    def test_claim_minutes(self):
        self.call("update", id="A", status="in_progress", claim=10080)
        self.assertIn("until 2026-06-08T12:00:00Z", self.call("update", id="A", status="in_progress"))
        self.assertIn("until 2026-06-01T12:05:00Z", self.call("update", id="A", claim=5))
        for minutes in (-1, 10081):
            self.assertIn("claim must be", self.call("update", ok=False, id="A", claim=minutes))

    def test_claim_needs_in_progress_after_the_call(self):
        before = files(self.root)
        self.assertIn("only a task in_progress", self.call("update", ok=False, id="A", claim=30, title="y"))
        self.assertEqual(files(self.root) | {".planmap/.lock": b""}, before | {".planmap/.lock": b""})
        self.call("update", id="A", status="in_progress")
        self.assertIn("only a task in_progress",
                      self.call("update", ok=False, id="A", status="done", claim=30))

    def test_release_by_zero_and_by_leaving_in_progress(self):
        self.call("update", id="A", status="in_progress")
        task_before = self.path("A").read_bytes()
        self.call("update", id="A", claim=0)
        self.assertFalse(self.claim_path("A").exists())
        self.assertEqual(self.path("A").read_bytes(), task_before)
        self.call("update", id="A", claim=30)
        self.assertTrue(self.claim_path("A").exists())
        self.assertEqual(self.path("A").read_bytes(), task_before)
        self.call("update", id="A", status="done")
        self.assertFalse(self.claim_path("A").exists())

    def test_task_file_holds_no_claim(self):
        self.server.actor = "unique-holder"
        self.call("update", id="A", status="in_progress")
        text = self.path("A").read_text(encoding="utf-8")
        for fragment in ("unique-holder", "claim", "expires", "2026-06-01T"):
            self.assertNotIn(fragment, text)

    def test_add_in_progress_takes_a_claim(self):
        self.call("add", title="Сразу в работу", id="NEW1", status="in_progress")
        self.assertEqual(self.holder("NEW1"), "me#1")

    def test_foreign_claim_guards_status_and_claim(self):
        self.call("update", id="A", status="in_progress")
        second = self.other()
        before = files(self.root)
        for arguments in ({"status": "done"}, {"status": "in_progress"}, {"claim": 30}, {"claim": 0},
                          {"status": "approved", "append": "x"}):
            with self.subTest(arguments):
                answer = self.as_(second, "update", ok=False, id="A", **arguments)
                self.assertIn("claimed by me#1 until 2026-06-01T16:00:00Z", answer)
                self.assertEqual(files(self.root), before)
        answer = self.as_(second, "update", id="A", append="заметка")
        self.assertIn("warning: A is claimed by me#1", answer)
        self.assertEqual(self.holder("A"), "me#1")
        answer = self.as_(second, "update", id="A", status="in_progress", force=True)
        self.assertIn("warning: claim taken from me#1", answer)
        self.assertEqual(self.holder("A"), "someone-else")
        answer = self.call("update", id="A", status="done", force=True)
        self.assertIn("claim taken from someone-else", answer)
        self.assertFalse(self.claim_path("A").exists())

    def test_force_release(self):
        self.call("update", id="A", status="in_progress")
        answer = self.as_(self.other(), "update", id="A", claim=0, force=True)
        self.assertIn("claim taken from me#1", answer)
        self.assertFalse(self.claim_path("A").exists())

    def test_claimed_task_is_not_ready_for_others(self):
        # a claim is in force only on a task in progress (P-24)
        task = self.project.load().task("A")
        task.status = "in_progress"
        self.project.save(task)
        self.project.save_claim("A", Claim("me#1", START + dt.timedelta(hours=1)))
        second = self.other()
        self.assertIn("no ready tasks", self.as_(second, "next"))
        self.assertIn("A @me#1 Задача A", self.as_(second, "next"))
        self.assertIn("A (mine) Задача A", self.call("next"))
        self.assertIn("A in_progress @me#1 Задача A", self.as_(second, "search"))
        self.assertIn("A in_progress (mine) Задача A", self.call("search"))
        self.assertIn("claim: me#1 until 2026-06-01T13:00:00Z", self.as_(second, "get", id="A"))
        self.assertIn("claim: yours (me#1) until", self.call("get", id="A"))

    def test_long_holder_is_short_in_lists_and_full_in_get(self):
        self.server.actor = "a-rather-long-client-name#7Q2F"
        self.call("update", id="A", status="in_progress")
        second = self.other()
        for answer in (self.as_(second, "next"), self.as_(second, "search")):
            self.assertIn("@a-rather…#7Q2F", answer)
            self.assertNotIn("a-rather-long", answer)
        self.assertIn("a-rather-long-client-name#7Q2F", self.as_(second, "get", id="A"))

    def test_expiry(self):
        self.call("update", id="A", status="in_progress", claim=10)
        second = self.other()
        self.clock.advance(9)
        self.as_(second, "update", ok=False, id="A", claim=30)
        self.clock.advance(1)
        self.assertNotIn("@me#1", self.as_(second, "search"))
        self.assertNotIn("claim:", self.as_(second, "get", id="A"))
        answer = self.as_(second, "update", id="A", status="in_progress")
        self.assertIn("already in_progress", answer)
        self.assertNotIn("taken from", answer)
        self.assertEqual(self.holder("A"), "someone-else")

    def test_unreadable_and_orphan_claims_are_free_and_reported(self):
        self.call("update", id="A", status="in_progress")
        for text in ("garbage", "holder: a b\nexpires: 2030-01-01T00:00:00Z\n",
                     "holder: x\nexpires: 2030-13-01T00:00:00Z\n"):
            self.claim_path("A").write_text(text, encoding="utf-8")
            with self.subTest(text):
                self.assertIn("unreadable claim", report(self.project)[0])
                self.assertNotIn("@", self.as_(self.other(), "search"))
        self.as_(self.other(), "update", id="A", status="in_progress")
        self.assertEqual(self.holder("A"), "someone-else")
        self.project.save_claim("GONE", Claim("x", START + dt.timedelta(hours=1)))
        text, failed = report(self.project)
        self.assertIn(".planmap/claims/GONE: claim of a task that does not exist", text)
        self.assertFalse(failed)

    def test_symlinked_claims_are_not_followed(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            target = Path(elsewhere) / "A"
            target.write_text("holder: intruder\nexpires: 2030-01-01T00:00:00Z\n", encoding="utf-8")
            (self.root / ".planmap/claims").mkdir()
            symlink(self, self.claim_path("A"), target)
            self.assertNotIn("intruder", self.call("search"))
            self.assertIn("symbolic", report(self.project)[0])
            self.call("update", id="A", status="in_progress")
            self.assertFalse(self.claim_path("A").is_symlink())
            self.assertIn("intruder", target.read_text(encoding="utf-8"))

    def test_a_linked_claims_folder_is_not_followed(self):
        self.put("A", status="approved")
        for kind, link in directory_link_kinds():
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as elsewhere:
                self.check_linked_claims(link, Path(elsewhere))

    def check_linked_claims(self, link, elsewhere):
        target = elsewhere / "A"
        target.write_text("holder: intruder\nexpires: 2030-01-01T00:00:00Z\n", encoding="utf-8")
        claims = self.root / ".planmap/claims"
        link(self, claims, elsewhere)
        self.addCleanup(lambda: os.path.lexists(claims) and os.unlink(claims))
        self.call("update", id="A", status="approved", force=True)
        self.assertNotIn("intruder", self.call("search"))
        before = self.path("A").read_bytes()
        self.call("update", ok=False, id="A", status="in_progress", title="не записывать")
        self.assertEqual(self.path("A").read_bytes(), before)
        self.call("update", id="A", status="done", force=True)
        self.assertIn("intruder", target.read_text(encoding="utf-8"))
        os.unlink(claims)  # the link itself, so that the next kind can take its place

    def test_import_takes_no_claims(self):
        parsed = importer.parse("<!-- planmap-import v1 -->\n## task: IMP | из плана\nstatus: in_progress\n")
        importer.write(self.project, parsed, False)
        self.assertEqual(self.project.load().claims, {})
        self.assertIsNone(self.project.load().task("IMP").created_by)
        os.environ["PLANMAP_ACTOR"] = "importer"
        parsed = importer.parse("<!-- planmap-import v1 -->\n## task: IMP2 | ещё одна из плана\n")
        importer.write(self.project, parsed, False)
        self.assertEqual(self.project.load().task("IMP2").created_by, "importer")

    def test_without_an_actor_nothing_is_claimed(self):
        ops.update_task(self.project, "A", status="in_progress")
        self.assertEqual(self.project.load().claims, {})
        with self.assertRaisesRegex(PlanmapError, "PLANMAP_ACTOR"):
            ops.update_task(self.project, "A", claim=5)
        task = ops.add_task(self.project, "Без автора", status="done")
        self.assertEqual((task.created_by, task.closed_by), (None, None))


class ClaimWriteFailureTest(Case):
    def setUp(self):
        super().setUp()
        self.clock = Clock(self)
        self.server.actor = "me#1"
        self.claims = self.root / ".planmap/claims"

    def entries(self):
        return {p.name: p.read_bytes() for p in self.claims.iterdir()} if self.claims.is_dir() else {}

    @unittest.skipIf(WINDOWS, "Windows folders ignore permission bits; see the test with a refused write")
    @unittest.skipIf(ROOT_USER, "root ignores file permissions")
    def test_unwritable_claims_refuse_and_leave_tasks_alone(self):
        self.claims.mkdir(exist_ok=True)
        self.addCleanup(self.claims.chmod, 0o700)
        self.check_refused_claims(lambda: self.claims.chmod(0o500))

    def test_refused_claim_writes_leave_tasks_alone(self):
        write = store.Project._write_temp

        def refuse(project, path, text):
            if path.parent.name == "claims":
                raise PermissionError(errno.EACCES, "Permission denied")
            return write(project, path, text)

        def start():
            patch = mock.patch.object(store.Project, "_write_temp", refuse)
            patch.start()
            self.addCleanup(patch.stop)

        self.check_refused_claims(start)

    def check_refused_claims(self, break_claims):
        self.put("A", status="approved")
        self.put("B", status="in_progress")
        self.call("update", id="B", claim=30)
        break_claims()
        tasks = self.root / ".planmap/tasks"
        before = {p.name: p.read_bytes() for p in tasks.iterdir()}
        held = self.entries()
        calls = [
            ("add", {"title": "Новая задача", "id": "NEW1", "status": "in_progress"}),
            ("update", {"id": "A", "status": "in_progress"}),
            ("update", {"id": "A", "status": "in_progress", "title": "не записывать"}),
            ("update", {"id": "B", "claim": 60, "append": "не записывать"}),
            ("update", {"id": "B", "claim": 60}),
        ]
        for name, arguments in calls:
            with self.subTest(arguments):
                answer = self.call(name, ok=False, **arguments)
                self.assertIn("cannot write the claim", answer)
                self.assertNotIn("internal failure", answer)
                self.assertEqual({p.name: p.read_bytes() for p in tasks.iterdir()}, before)
                self.assertEqual(self.entries(), held)

    def failing_save(self):
        full = OSError(errno.ENOSPC, "No space left on device")
        return mock.patch.object(store.Project, "save", side_effect=full)

    def test_failed_task_write_leaves_no_new_claim(self):
        self.put("A", status="approved")
        with self.failing_save():
            with self.assertRaises(OSError):
                ops.update_task(self.project, "A", status="in_progress", actor="me#1")
            with self.assertRaises(OSError):
                ops.add_task(self.project, "Новая задача", task_id="NEW1", status="in_progress", actor="me#1")
        self.assertEqual(self.entries(), {})

    def test_failed_task_write_keeps_the_previous_claim(self):
        self.put("A", status="approved")
        self.call("update", id="A", status="in_progress", claim=10)
        before = self.entries()
        self.clock.advance(5)
        with self.failing_save():
            for arguments in ({"claim": 600, "actor": "me#1"},
                              {"status": "in_progress", "actor": "other", "force": True}):
                with self.subTest(arguments), self.assertRaises(OSError):
                    ops.update_task(self.project, "A", append="x", **arguments)
                self.assertEqual(self.entries(), before)

    def test_refused_task_write_keeps_even_an_unreadable_claim(self):
        self.put("A", status="approved")
        self.claims.mkdir()
        (self.claims / "A").write_text("garbage", encoding="utf-8")
        with self.assertRaisesRegex(PlanmapError, "larger than"):
            ops.update_task(self.project, "A", status="in_progress", actor="me#1",
                            append="x" * (store.MAX_FILE_BYTES + 1))
        self.assertEqual(self.entries(), {"A": b"garbage"})

    def test_failed_claim_replacement_keeps_the_previous_one(self):
        self.put("A", status="approved")
        self.call("update", id="A", status="in_progress")
        before, task = self.entries(), self.path("A").read_bytes()
        replace = os.replace

        def refuse_new(source, target):
            if Path(target).name == "A" and ".old" not in Path(source).name:
                raise PermissionError(errno.EPERM, "Operation not permitted")
            replace(source, target)

        with mock.patch.object(os, "replace", refuse_new):
            answer = self.call("update", ok=False, id="A", claim=600, append="x")
        self.assertIn("cannot write the claim", answer)
        self.assertEqual((self.entries(), self.path("A").read_bytes()), (before, task))


class AssumedTest(Case):
    def test_left_out_of_ready_until_confirmed(self):
        self.put("A", status="approved", basis="assumed", source=["old/plan.md:4"])
        self.put("B", status="approved", depends_on=["A"])
        self.put("Z", status="done", basis="assumed", closed="2026-01-01")
        self.assertIn("no ready tasks", self.call("next"))
        self.assertIn("A approved assumed Задача A", self.call("search", query="A"))
        self.assertIn("B approved blocked(A)", self.call("search"))
        overview = self.call("overview", section="open")
        self.assertIn("A approved assumed Задача A", overview)
        self.assertIn("Z 2026-01-01 assumed Задача Z", self.call("overview", section="done"))
        self.assertIn("basis: assumed\nsource: old/plan.md:4", self.call("get", id="A"))
        self.call("update", id="A", confirm=True)
        self.assertIn("A unblocks1 Задача A", self.call("next"))
        task = self.project.load().task("A")
        self.assertEqual((task.basis, task.source), (None, ["old/plan.md:4"]))

    def test_confirm_without_the_mark_changes_nothing(self):
        self.put("A", status="approved")
        before = self.path("A").read_bytes()
        answer = self.call("update", ok=False, id="A", confirm=True, title="другое")
        self.assertIn("nothing to confirm", answer)
        self.assertEqual(self.path("A").read_bytes(), before)

    def test_add_and_update_cannot_set_the_mark(self):
        self.put("A")
        for arguments in ({"basis": "assumed"}, {"source": ["a:1"]}, {"actor": "x"}):
            with self.subTest(arguments):
                self.call("update", ok=False, id="A", **arguments)
                self.call("add", ok=False, title="y", **arguments)
        self.assertEqual(len(server.TOOLS), 6)


class RevisionTest(Case):
    def test_stale_rev_refuses_any_change(self):
        self.put("A", status="approved")
        stale = self.project.load().task("A").rev
        self.call("update", id="A", append="чужая правка")
        before = self.path("A").read_bytes()
        for arguments in ({"status": "done"}, {"value": 2}, {"claim": 0}, {"append": "x"}):
            with self.subTest(arguments):
                self.assertIn("stale rev", self.call("update", ok=False, id="A", rev=stale, **arguments))
                self.assertEqual(self.path("A").read_bytes(), before)
        fresh = self.project.load().task("A").rev
        self.call("update", id="A", rev=fresh, status="done")


class NextOffsetTest(Case):
    def test_offset_past_the_end_is_explained(self):
        self.put("A", status="approved")
        self.assertEqual(self.call("next", offset=5), "ready (1):\n(nothing at offset 5, total 1)")


class ActorTest(Case):
    def test_environment_wins_and_is_cleaned(self):
        process = Process(self, self.root, PLANMAP_ACTOR="Анна Петрова\n<x>" + "y" * 100)
        process.call("add", title="Задача", id="A", status="in_progress")
        expected = ("Анна-Петрова-x" + "y" * 100)[:model.ACTOR_MAX]
        self.assertEqual(self.holder("A"), expected)
        self.assertEqual(self.project.load().task("A").created_by, expected)

    def test_two_processes_have_different_names_kept_for_their_life(self):
        first, second = Process(self, self.root), Process(self, self.root)
        first.call("add", title="Первая вещь", id="A", status="in_progress")
        first.call("add", title="Совсем другое", id="B", status="in_progress")
        second.call("add", title="Третье дело", id="C", status="in_progress")
        self.assertRegex(self.holder("A"), r"^tester#[0-9A-Z]{4}$")
        self.assertEqual(self.holder("A"), self.holder("B"))
        self.assertNotEqual(self.holder("A"), self.holder("C"))

    def test_hostile_client_name(self):
        process = Process(self, self.root, client="evil\nholder: root\n---\r" + "z" * 100_000)
        process.call("add", title="Задача", id="A", status="in_progress")
        name = self.holder("A")
        self.assertLessEqual(len(name), model.ACTOR_MAX)
        self.assertRegex(name, r"^evil-holder-root-----z+#[0-9A-Z]{4}$")
        self.assertEqual(len(self.claim_path("A").read_text(encoding="utf-8").splitlines()), 2)
        self.assertEqual(self.project.load().task("A").created_by, name)
        self.assertEqual(report(self.project)[0].count("\n"), 0)
        self.assertEqual(len(process.call("search").splitlines()), 2)

    def test_odd_client_info(self):
        for info in (None, "x", {"name": 5}, {"name": "\n\n"}):
            fresh = server.Server(self.root)
            fresh.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": info}})
            self.as_(fresh, "next")
            self.assertRegex(fresh.actor, r"^mcp#[0-9A-Z]{4}$")

    def test_system_user_name_is_never_used(self):
        sentinel = "osuser-sentinel"
        process = Process(self, self.root, USER=sentinel, LOGNAME=sentinel, USERNAME=sentinel)
        process.call("add", title="Задача", id="A", status="in_progress")
        process.call("update", id="A", status="done")
        process.call("add", title="Другое дело", id="B", status="in_progress")
        process.call("get", id="B")
        written = b"".join(v for v in files(self.root).values() if isinstance(v, bytes)).decode()
        everything = written + "".join(process.transcript)
        self.assertNotIn(sentinel, everything)
        task = self.project.load().task("A")
        for name in (task.created_by, task.closed_by, self.holder("B")):
            self.assertNotIn(getpass.getuser(), name)


class TwoProcessesTest(Case):
    def test_second_process_is_guarded(self):
        self.put("A", status="approved")
        first, second = Process(self, self.root), Process(self, self.root)
        first.call("update", id="A", status="in_progress")
        for arguments in ({"status": "done"}, {"status": "in_progress"}, {"claim": 60}):
            self.assertIn("claimed by tester#", second.call("update", ok=False, id="A", **arguments))
        self.assertIn("warning: A is claimed by", second.call("update", id="A", append="заметка"))
        self.assertIn("claim taken from tester#", second.call("update", id="A", status="done", force=True))

    def test_simultaneous_take_has_one_winner(self):
        processes = [Process(self, self.root), Process(self, self.root)]
        for round_ in range(50):
            task_id = f"R{round_}"
            self.put(task_id, status="approved")
            for process in processes:
                process.ask("update", id=task_id, status="in_progress")
            results = [process.receive() for process in processes]
            self.assertEqual(sorted(r["isError"] for r in results), [False, True], results)


@unittest.skipUnless(shutil.which("git"), "git not available")
class ClaimsStayOutOfGitTest(Case):
    def check(self, old_ignore):
        self.server.actor = "me"
        ignore = self.root / ".planmap/.gitignore"
        if old_ignore is not None:
            ignore.write_bytes(old_ignore)
        self.put("A", status="approved")
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "init")
        self.call("update", id="A", status="in_progress")
        self.call("update", id="A", claim=30)
        self.assertTrue(self.claim_path("A").is_file())
        status = git(self.root, "status", "--porcelain", "--untracked-files=all").stdout
        self.assertNotIn("claims", status)
        return ignore.read_bytes(), status

    def test_new_project(self):
        content, status = self.check(None)
        self.assertEqual(content, b".lock\n*.tmp\nclaims/\n")
        self.assertNotIn(".gitignore", status)

    def test_old_ignore_file_gains_one_line(self):
        old = "# моё\n.lock\r\n*.tmp\nnotes".encode()
        content, _ = self.check(old)
        self.assertEqual(content, old + b"\nclaims/\n")

    def test_missing_ignore_file_is_created(self):
        (self.root / ".planmap/.gitignore").unlink()
        self.server.actor = "me"
        self.put("A", status="approved")
        self.call("update", id="A", status="in_progress")
        self.assertIn("claims/", (self.root / ".planmap/.gitignore").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
