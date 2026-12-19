"""The working copies of one clone see each other's claims and closed tasks. All data is invented."""

import contextlib
import datetime as dt
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import ROOT_USER, SRC, WINDOWS, directory_link, git, home_environment

from planmap import model, osfiles, server, shared, store
from planmap.cli import main
from planmap.model import Task

DONE_TEXT = "is done in another working copy"


def tree(base):
    """Every file and folder below `base`, with the contents of the files."""
    found = {}
    for directory, folders, files in os.walk(base):
        for name in folders + files:
            path = Path(directory) / name
            found[path.relative_to(base).as_posix()] = path.read_bytes() if path.is_file() else None
    return found


def stamp(delta):
    return (model.utc_now() + delta).strftime(model.CLAIM_TIME)


class Copies(unittest.TestCase):
    """A repository `a` and a linked worktree `b` of it, both holding the same committed plan."""

    TASKS = ("T-1", "T-2")
    SUBFOLDER = "."

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.folder("home")
        # Nothing of the user's: no home, no git configuration, no GIT_DIR of a surrounding hook.
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith("GIT_") and key != "PLANMAP_ACTOR"}
        environment.update(home_environment(self.home), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        patch = mock.patch.dict(os.environ, environment, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        main_tree = self.folder("copy-a")
        git(main_tree, "init", "-q", "-b", "main")
        self.plan(main_tree / self.SUBFOLDER)
        self.commit(main_tree, "plan")
        git(main_tree, "worktree", "add", "-q", "-b", "other", str(self.base / "copy-b"))
        self.tree_a, self.tree_b = main_tree, self.base / "copy-b"
        self.a, self.b = self.tree_a / self.SUBFOLDER, self.tree_b / self.SUBFOLDER

    def folder(self, name):
        path = self.base / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def plan(self, root, tasks=None):
        root.mkdir(parents=True, exist_ok=True)
        store.init(root)
        project = store.Project(root)
        for task_id in tasks or self.TASKS:
            project.save(Task(id=task_id, title=f"Invented work {task_id}", status="approved",
                              created="2026-01-01"), create=True)

    def commit(self, copy, message):
        git(copy, "add", "-A")
        git(copy, "commit", "-qm", message)

    def run_cli(self, root, *arguments, actor=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"PLANMAP_ACTOR": actor} if actor else {}):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main([arguments[0], "--root", str(root), *arguments[1:]])
        return code, out.getvalue(), err.getvalue()

    def ok(self, root, *arguments, actor=None):
        code, out, err = self.run_cli(root, *arguments, actor=actor)
        self.assertEqual(code, 0, out + err)
        return out

    def refused(self, root, *arguments, actor=None):
        code, out, err = self.run_cli(root, *arguments, actor=actor)
        self.assertEqual(code, 2, out + err)
        return err

    def take(self, root, task="T-1", actor="agent-a", *more):
        return self.ok(root, "update", task, "--status", "in_progress", *more, actor=actor)

    def record_path(self, root, task="T-1"):
        return shared.locate(root.resolve()).directory / "claims" / task

    def record(self, root, task="T-1"):
        return shared.parse(self.record_path(root, task).read_text(encoding="utf-8"))

    def age(self, root, key, delta, task="T-1"):
        """Move one time of a record."""
        path = self.record_path(root, task)
        lines = path.read_text(encoding="utf-8").split("\n")
        lines = [f"{key}: {stamp(delta)}" if line.startswith(f"{key}:") else line for line in lines]
        path.write_text("\n".join(lines), encoding="utf-8", newline="\n")

    def ready(self, root, actor="agent-b"):
        return self.ok(root, "next", "--section", "ready", actor=actor)

    def elsewhere(self, root, actor="agent-b"):
        return self.ok(root, "next", "--section", "elsewhere", actor=actor)


class TwoCopiesTest(Copies):
    def check_claim_is_seen(self, name_a, name_b):
        self.take(self.a, actor=name_a)
        until = self.record(self.a).expires.strftime(model.CLAIM_TIME)

        self.assertNotIn("T-1", self.ready(self.b, name_b))
        line = f"T-1 in_progress Invented work T-1 — copy-a, @{name_a} until {until}"
        self.assertEqual(self.elsewhere(self.b, name_b), f"elsewhere (1):\n{line}\n(1-1 of 1)\n")
        whole = self.ok(self.b, "next", actor=name_b)
        self.assertIn(f"elsewhere (1):\n{line}\n", whole)
        self.assertEqual([row for row in whole.split("\n") if row.startswith("T-1 ")], [line])

        before = tree(self.base)
        error = self.refused(self.b, "update", "T-1", "--status", "in_progress", actor=name_b)
        self.assertEqual(error, f"error: T-1 is claimed in another working copy {self.a} by {name_a} "
                                f"until {until}; nothing changed, --force overrides\n")
        for arguments in (("--status", "deferred"), ("--status", "idea"), ("--claim", "60"), ("--claim", "0")):
            self.assertIn("nothing changed", self.refused(self.b, "update", "T-1", *arguments, actor=name_b))
        after = tree(self.base)
        changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
        # Only the lock of the shared records may appear.
        self.assertEqual({name for name in changed if not name.endswith("/.lock")}, set())

        answer = self.take(self.b, "T-1", name_b, "--force")
        self.assertIn(f"warning: overridden: T-1 is claimed in another working copy {self.a} by {name_a}", answer)
        self.assertEqual(self.record(self.b).copy, str(self.tree_b))
        error = self.refused(self.a, "update", "T-1", "--status", "in_progress", actor=name_a)
        self.assertIn(f"claimed in another working copy {self.tree_b} by {name_b}", error)
        self.assertIn("T-1", self.elsewhere(self.a, name_a))
        self.assertNotIn("in progress (", self.ok(self.a, "next", actor=name_a))

    def test_a_claim_is_seen_and_force_moves_it(self):
        self.check_claim_is_seen("agent-a", "agent-b")

    def test_the_same_holder_name_in_another_copy_is_still_another(self):
        self.check_claim_is_seen("agent-a", "agent-a")

    def test_the_local_claim_looks_as_before(self):
        self.take(self.a)
        text = (self.a / ".planmap/claims/T-1").read_text(encoding="utf-8")
        self.assertRegex(text, r"\Aholder: agent-a\nexpires: \S+Z\n\Z")

    def test_the_record(self):
        self.take(self.a)
        text = self.record_path(self.a).read_text(encoding="utf-8")
        self.assertRegex(text, rf"\Atree: main\ncopy: .*copy-a\nstate: in_progress\nholder: agent-a\n"
                               rf"expires: \S+Z\nupdated: \S+Z\n\Z")
        self.assertEqual(self.record_path(self.a), self.record_path(self.b))
        # "." is the key of a project in the root of its working tree.
        self.assertEqual(self.record_path(self.a),
                         self.tree_a / ".git/planmap/cdb4ee2aea69cc6a/claims/T-1")

    def test_a_done_task_stays_taken_until_merged(self):
        self.take(self.a)
        self.ok(self.a, "update", "T-1", "--status", "done", actor="agent-a")
        self.assertIsNone(self.record(self.a).expires)
        self.assertNotIn("T-1", self.ready(self.b))
        self.assertEqual(self.elsewhere(self.b),
                         "elsewhere (1):\nT-1 done Invented work T-1 — copy-a, @agent-a\n(1-1 of 1)\n")
        expected = (f"error: T-1 is done in another working copy {self.a} by agent-a, and that is not "
                    "merged here; nothing changed, --force overrides\n")
        for arguments in (("--status", "in_progress"), ("--status", "done"), ("--claim", "60"),
                          ("--claim", "0"), ("--status", "deferred")):
            self.assertEqual(self.refused(self.b, "update", "T-1", *arguments, actor="agent-b"), expected)
        answer = self.ok(self.b, "update", "T-1", "--title", "Renamed work", "--rev",
                         store.Project(self.b).load().task("T-1").rev, actor="agent-b")
        self.assertIn(f"warning: T-1 {DONE_TEXT}", answer)
        git(self.tree_b, "checkout", "-q", "--", ".")
        git(self.tree_b, "clean", "-qfd")

        self.commit(self.tree_a, "T-1 done")
        git(self.tree_b, "merge", "-q", "main")
        self.assertNotIn("elsewhere", self.ok(self.b, "next", actor="agent-b"))
        self.assertNotIn("elsewhere", self.ok(self.b, "get", "T-1", actor="agent-b"))

    def test_rejected_and_deferred(self):
        self.ok(self.a, "update", "T-1", "--status", "rejected", actor="agent-a")
        self.ok(self.a, "update", "T-2", "--status", "deferred")  # without a name
        self.assertEqual(self.record(self.a, "T-2").holder, None)
        self.assertEqual(self.elsewhere(self.b), "elsewhere (2):\nT-1 rejected Invented work T-1 — copy-a, @agent-a\n"
                                                 "T-2 deferred Invented work T-2 — copy-a\n(1-2 of 2)\n")
        self.assertIn("T-1 is rejected in another", self.refused(self.b, "update", "T-1", "--status", "in_progress"))
        self.assertIn("T-2 is deferred in another working copy", self.refused(
            self.b, "update", "T-2", "--status", "in_progress"))
        # Deferred here too: that branch is merged.
        self.commit(self.tree_a, "parked")
        git(self.tree_b, "merge", "-q", "main")
        self.assertNotIn("elsewhere", self.ok(self.b, "next"))

    def test_force_deletes_the_record_even_if_the_status_stays(self):
        self.ok(self.a, "update", "T-1", "--status", "done", actor="agent-a")
        answer = self.ok(self.b, "update", "T-1", "--status", "approved", "--force", actor="agent-b")
        self.assertIn(f"warning: overridden: T-1 {DONE_TEXT}", answer)
        self.assertFalse(self.record_path(self.a).exists())
        self.assertIn("T-1", self.ready(self.b))

    def test_returned_to_approved_or_idea_is_free_again(self):
        for status in ("approved", "idea"):
            with self.subTest(status=status):
                self.take(self.a)
                self.ok(self.a, "update", "T-1", "--status", status, actor="agent-a")
                self.assertFalse(self.record_path(self.a).exists())
                self.assertIn("T-1", self.ready(self.b))  # this copy has not merged anything
                self.assertNotIn("elsewhere", self.ok(self.b, "next"))
                self.ok(self.a, "update", "T-1", "--status", "approved", actor="agent-a")

    def test_claim_changes_the_term_of_the_record(self):
        self.take(self.a)
        first = self.record(self.a).expires
        self.ok(self.a, "update", "T-1", "--claim", "600", actor="agent-a")
        self.assertGreater(self.record(self.a).expires, first)
        self.ok(self.a, "update", "T-1", "--claim", "0", actor="agent-a")
        record = self.record(self.a)
        self.assertEqual((record.state, record.expires), ("in_progress", None))
        answer = self.take(self.b, actor="agent-b")
        self.assertIn(f"warning: T-1 is in progress in another working copy {self.a} by agent-a, "
                      "with no claim in force", answer)

    def test_release_without_a_record_creates_none(self):
        self.ok(self.a, "update", "T-1", "--status", "done", actor="agent-a")
        self.record_path(self.a).unlink()
        self.ok(self.a, "update", "T-1", "--claim", "0", actor="agent-a")
        self.assertFalse(self.record_path(self.a).exists())

    def test_expired_claim_and_old_record(self):
        self.take(self.a)
        self.age(self.a, "expires", -dt.timedelta(minutes=1))
        expired = self.record(self.a).expires.strftime(model.CLAIM_TIME)
        self.assertNotIn("T-1", self.ready(self.b))
        self.assertIn(f"copy-a, @agent-a expired {expired}", self.elsewhere(self.b))
        self.assertIn(f", holder agent-a, claim expired {expired}", self.ok(self.b, "get", "T-1"))

        self.age(self.a, "updated", -dt.timedelta(days=13))
        self.assertIn("T-1", self.elsewhere(self.b))
        self.age(self.a, "updated", -dt.timedelta(days=14, minutes=1))
        self.assertIn("T-1", self.ready(self.b))
        self.assertNotIn("elsewhere", self.ok(self.b, "next"))
        self.assertNotIn("warning", self.take(self.b, actor="agent-b"))

    def test_an_expired_claim_can_be_taken_with_a_warning(self):
        self.take(self.a)
        self.age(self.a, "expires", -dt.timedelta(minutes=1))
        answer = self.take(self.b, actor="agent-b")
        self.assertIn("with no claim in force", answer)
        self.assertEqual(self.record(self.b).copy, str(self.tree_b))

    def test_a_record_of_a_task_this_copy_lacks_is_ignored(self):
        self.ok(self.a, "add", "Only in one copy", "--id", "NEW-1", "--status", "approved")
        self.take(self.a, "NEW-1")
        self.assertNotIn("NEW-1", self.ok(self.b, "next"))

    def test_get_and_mcp_words(self):
        self.take(self.a)
        until = self.record(self.a).expires.strftime(model.CLAIM_TIME)
        line = f"elsewhere: in_progress in working copy {self.a}, holder agent-a, claim until {until}\n"
        self.assertIn(line, self.ok(self.b, "get", "T-1"))

        session = server.Server(self.b)

        def call(name, **arguments):
            reply = session.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": name, "arguments": arguments}})["result"]
            return reply["isError"], reply["content"][0]["text"]

        self.assertIn("T-1 in_progress", call("next", section="elsewhere")[1])
        self.assertIn(line.strip(), call("get", id="T-1")[1])
        failed, text = call("update", id="T-1", status="in_progress")
        self.assertTrue(failed)
        self.assertTrue(text.endswith(f"by agent-a until {until}; nothing changed, force=true overrides"), text)
        failed, text = call("update", id="T-1", status="in_progress", force=True)
        self.assertFalse(failed, text)

    def test_names_of_folders_are_one_printable_line(self):
        self.take(self.a)
        path = self.record_path(self.a)
        odd = str(self.base / "odd\x1b[31m\u202ename\u2028x")
        text = path.read_text(encoding="utf-8").replace(str(self.tree_a), odd)
        path.write_text(text, encoding="utf-8", newline="\n")
        for answer in (self.elsewhere(self.b), self.ok(self.b, "get", "T-1"),
                       self.refused(self.b, "update", "T-1", "--status", "deferred")):
            self.assertIn("odd?[31m?name?x", answer)
            self.assertNotIn("\\x1b", answer)

    def test_damaged_records_are_skipped_with_a_warning(self):
        self.take(self.a)
        good = self.record_path(self.a).read_bytes()
        for damage in (b"", b"nonsense\n", b"\xff\xfe\x00", good.replace(b"in_progress", b"approved"),
                       good.replace(b"copy: ", b"copy: relative/"), good + b"extra: 1\n"):
            with self.subTest(damage=damage[:30]):
                self.record_path(self.a).write_bytes(damage)
                for arguments in (("next",), ("get", "T-1"), ("update", "T-1", "--append", "note")):
                    code, out, err = self.run_cli(self.b, *arguments)
                    self.assertEqual(code, 0, err)
                    self.assertIn("damaged record of another working copy skipped: ", out)
                    self.assertNotIn("Traceback", out + err)
        answer = self.take(self.b, actor="agent-b")
        self.assertIn("damaged record", answer)
        self.assertEqual(self.record(self.b).holder, "agent-b")

    def test_a_record_that_is_a_link_or_a_folder(self):
        self.take(self.a)
        self.record_path(self.a).unlink()
        self.record_path(self.a).mkdir()
        self.assertIn("damaged record", self.ok(self.b, "next"))
        answer = self.take(self.b, actor="agent-b")
        self.assertIn("other working copies will not see this change: ", answer)

    def test_validate_and_doctor_do_not_look(self):
        with mock.patch.object(shared, "locate", side_effect=AssertionError("looked into .git")):
            self.ok(self.a, "validate")
            code, out, err = self.run_cli(self.a, "doctor")
        self.assertNotIn("looked into", out + err)


class MovedCopyTest(Copies):
    """A copy is its place in the common git directory; its path is only shown."""

    def assert_still_own(self, root):
        self.assertNotIn("elsewhere", self.ok(root, "next", actor="agent-a"))
        self.assertIn("in progress (1):\nT-1 (mine)", self.ok(root, "next", actor="agent-a"))
        answer = self.ok(root, "update", "T-1", "--status", "done", actor="agent-a")
        self.assertNotIn("warning", answer)

    def test_the_repository_folder_is_renamed(self):
        self.take(self.a)
        moved = self.base / "renamed"
        self.tree_a.rename(moved)
        self.assert_still_own(moved)
        self.assertEqual(self.record(moved).copy, str(moved))

    def test_a_linked_worktree_is_moved(self):
        self.take(self.b, actor="agent-a")
        self.assertEqual(self.record(self.b).tree, "worktrees/copy-b")
        moved = self.base / "moved-b"
        git(self.tree_a, "worktree", "move", str(self.tree_b), str(moved))
        self.assert_still_own(moved)
        self.assertIn("T-1 done Invented work T-1 — moved-b", self.elsewhere(self.a))

    def test_a_copy_of_the_whole_folder_owns_its_records(self):
        self.take(self.a)
        copied = self.base / "copied"
        shutil.copytree(self.tree_a, copied)
        self.assert_still_own(copied)

    def test_a_worktree_created_again_under_the_same_name_is_the_same_copy(self):
        self.take(self.b, actor="agent-a")
        git(self.tree_a, "worktree", "remove", "--force", str(self.tree_b))
        git(self.tree_a, "worktree", "add", "-q", str(self.tree_b), "other")
        self.assertNotIn("elsewhere", self.ok(self.b, "next"))


class ClosedHereTest(Copies):
    """A claim in force elsewhere counts even for a task that is closed here."""

    def test_a_live_claim_on_a_task_closed_here(self):
        for status in ("done", "rejected"):
            with self.subTest(status=status):
                for root in (self.a, self.b):
                    self.ok(root, "update", "T-1", "--status", status, "--force", actor="agent-a")
                self.assertNotIn("elsewhere", self.ok(self.b, "next"))
                self.take(self.a)

                self.assertIn("T-1 in_progress", self.elsewhere(self.b))
                self.assertIn("elsewhere: in_progress", self.ok(self.b, "get", "T-1"))
                error = self.refused(self.b, "update", "T-1", "--status", "in_progress", actor="agent-b")
                self.assertIn(f"claimed in another working copy {self.a} by agent-a", error)
                self.assertEqual(self.record(self.a).holder, "agent-a")

                # Once the other copy has closed it, nothing is left to say here.
                self.ok(self.a, "update", "T-1", "--status", status, actor="agent-a")
                self.assertNotIn("elsewhere", self.ok(self.b, "next"))

                self.take(self.a)
                answer = self.take(self.b, "T-1", "agent-b", "--force")
                self.assertIn("warning: overridden: T-1 is claimed in another working copy", answer)
                self.assertEqual(self.record(self.b).holder, "agent-b")


class SubfolderTest(Copies):
    SUBFOLDER = "apps/web"

    def test_a_project_in_a_subfolder_and_its_neighbour(self):
        self.take(self.a)
        self.assertIn("T-1", self.elsewhere(self.b))
        self.assertIn("claimed in another working copy", self.refused(
            self.b, "update", "T-1", "--status", "in_progress"))
        # Another project of the same repository, with tasks of the same ids.
        neighbour = self.tree_b / "apps/api"
        self.plan(neighbour)
        self.assertNotIn("elsewhere", self.ok(neighbour, "next"))
        self.assertIn("T-1", self.ready(neighbour))
        self.assertNotIn("warning", self.take(neighbour, actor="agent-b"))
        self.assertNotEqual(self.record_path(neighbour), self.record_path(self.a))
        self.assertEqual(self.record(self.a).holder, "agent-a")


class RelativePointersTest(Copies):
    def test_relative_pointers_of_a_worktree(self):
        """git can write both pointers as relative paths (worktree.useRelativePaths)."""
        own = self.tree_a / ".git/worktrees/copy-b"
        (own / "gitdir").write_text("../../../../copy-b/.git\n", encoding="utf-8")
        (self.tree_b / ".git").unlink()  # hidden on Windows, which refuses to write over it
        (self.tree_b / ".git").write_text("gitdir: ../copy-a/.git/worktrees/copy-b\n", encoding="utf-8")
        self.take(self.a)
        self.assertIn("T-1", self.elsewhere(self.b))


class NotSharedTest(Copies):
    """Places that must get no records: the update works as it did before."""

    def assert_alone(self, root):
        self.assertIsNone(shared.locate(root.resolve()))
        answer = self.take(root)
        self.assertNotIn("working cop", answer)

    def project(self, name, pointer=None):
        root = self.folder(name)
        self.plan(root)
        if pointer is not None:
            (root / ".git").write_text(pointer, encoding="utf-8")
        return root

    def test_a_forged_git_file_creates_nothing(self):
        victim = self.folder("victim")
        git(victim, "init", "-q", "-b", "main")
        before = tree(victim)
        pointers = (
            f"gitdir: {victim / '.git'}\n",  # no pointer back at all
            f"gitdir: {self.tree_a / '.git/worktrees/copy-b'}\n",  # points back at another worktree
            f"gitdir: {self.base / 'nowhere'}\n", "gitdir: \n", "something else\n", "gitdir: a\nb\n", "",
            "gitdir: \x00\n",
        )
        shared_before = tree(self.tree_a / ".git")
        for number, pointer in enumerate(pointers):
            with self.subTest(pointer=pointer[:60]):
                self.assert_alone(self.project(f"forged-{number}", pointer))
        self.assertEqual(tree(victim), before)
        self.assertEqual(tree(self.tree_a / ".git"), shared_before)

    def test_a_pointer_back_without_being_in_worktrees(self):
        for number, commondir in enumerate(("../elsewhere\n", "..\n")):
            root = self.project(f"loose-{number}", f"gitdir: {self.base / f'loose-git-{number}/inner'}\n")
            loose = self.folder(f"loose-git-{number}/inner")
            (loose / "gitdir").write_text(f"{root / '.git'}\n", encoding="utf-8")
            (loose / "commondir").write_text(commondir, encoding="utf-8")
            self.assert_alone(root)
            self.assertFalse((self.base / f"loose-git-{number}/planmap").exists())

    def test_separate_git_dir(self):
        root = self.folder("separate")
        git(root, "init", "-q", f"--separate-git-dir={self.base / 'separate-git'}")
        self.plan(root)
        self.assert_alone(root)
        self.assertFalse((self.base / "separate-git/planmap").exists())

    def test_a_git_directory_reached_through_a_link(self):
        root = self.project("linked")
        directory_link(self, root / ".git", self.tree_a / ".git")
        self.assert_alone(root)
        self.assertFalse((self.tree_a / ".git/planmap").exists())

    def test_a_link_in_place_of_the_records_is_not_followed(self):
        place = shared.locate(self.a)
        outside = self.folder("outside")
        for level in (place.common / "planmap", place.directory, place.directory / "claims"):
            with self.subTest(level=level.name):
                level.parent.mkdir(parents=True, exist_ok=True)
                directory_link(self, level, outside)
                answer = self.take(self.a)
                self.assertIn("warning: other working copies will not see this change: ", answer)
                self.assertIn("is not a real directory", answer)
                self.assertIn("could not be read", self.ok(self.b, "next"))
                self.assertEqual(list(outside.iterdir()), [])
                self.ok(self.a, "update", "T-1", "--status", "approved", actor="agent-a")
                if WINDOWS:
                    os.rmdir(level)
                else:
                    level.unlink()

    def test_a_repository_in_the_home_directory(self):
        git(self.home, "init", "-q")
        root = self.home / "project"
        self.plan(root)
        self.assert_alone(root)
        self.assertFalse((self.home / ".git/planmap").exists())

    def test_outside_git_nothing_changes(self):
        root = self.project("plain")
        before = {name: data for name, data in tree(self.base).items() if not name.startswith("plain/.planmap")}
        self.assertIsNone(shared.locate(root.resolve()))
        self.take(root)
        self.ok(root, "update", "T-2", "--status", "done", actor="agent-a")
        self.assertNotIn("elsewhere", self.ok(root, "next", actor="agent-b"))
        self.assertNotIn("elsewhere", self.ok(root, "get", "T-1", actor="agent-b"))
        self.assertEqual(self.elsewhere(root), "elsewhere (0):\n")
        after = {name: data for name, data in tree(self.base).items() if not name.startswith("plain/.planmap")}
        self.assertEqual(after, before)


class UnwritableTest(Copies):
    WARNING = "warning: other working copies will not see this change: "

    def assert_goes_through(self):
        code, out, err = self.run_cli(self.a, "update", "T-1", "--status", "in_progress", actor="agent-a")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("warning:"), 1, out)
        self.assertIn(self.WARNING, out)
        self.assertEqual(store.Project(self.a).load().task("T-1").status, "in_progress")
        return out

    def read_only(self, path):
        mode = stat.S_IMODE(os.stat(path).st_mode)
        os.chmod(path, 0o500)
        self.addCleanup(os.chmod, path, mode)

    @unittest.skipIf(WINDOWS or ROOT_USER, "folder permissions do not stop this account")
    def test_a_read_only_git_directory(self):
        self.read_only(self.tree_a / ".git")
        self.assertIn("Permission denied", self.assert_goes_through())

    @unittest.skipIf(WINDOWS or ROOT_USER, "folder permissions do not stop this account")
    def test_read_only_records_are_still_obeyed(self):
        self.take(self.b, "T-2", "agent-b")
        directory = shared.locate(self.a).directory
        self.read_only(directory / "claims")
        self.assertIn("claimed in another working copy", self.refused(
            self.a, "update", "T-2", "--status", "in_progress", actor="agent-a"))
        self.assert_goes_through()
        os.chmod(directory / ".lock", 0o400)
        self.assertIn("claimed in another working copy", self.refused(
            self.a, "update", "T-2", "--status", "in_progress", actor="agent-a"))

    def test_every_step_that_may_fail(self):
        """Without permissions to rely on: the shared lock, its file or the record refuses."""
        denied = PermissionError(13, "Permission denied")
        open_lock, locked, replace, locks = osfiles.open_lock, osfiles.locked, store.Project.replace_file, []

        def open_of_the_project_only(path):
            if ".git" in Path(path).parts:
                raise denied
            return open_lock(path)

        def lock_once(handle):
            locks.append(handle)
            if len(locks) == 2:  # the project's own lock comes first
                raise denied
            return locked(handle)

        def replace_in_the_project_only(project, path, text):
            if ".git" in path.parts:
                raise denied
            return replace(project, path, text)

        for target, name, fake in ((osfiles, "open_lock", open_of_the_project_only),
                                   (osfiles, "locked", lock_once),
                                   (store.Project, "replace_file", replace_in_the_project_only)):
            with self.subTest(step=name):
                with mock.patch.object(target, name, fake):
                    self.assert_goes_through()
                self.ok(self.a, "update", "T-1", "--status", "approved", actor="agent-a")


WORKER = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from planmap import ops, store
from planmap.errors import PlanmapError

project = store.Project(Path(sys.argv[2]))
for line in sys.stdin:
    print("ready", flush=True)
    sys.stdin.readline()
    try:
        ops.update_task(project, line.strip(), status="in_progress", actor=sys.argv[3])
        print("taken", flush=True)
    except PlanmapError as error:
        print(f"refused {error}", flush=True)
"""


class RaceTest(Copies):
    ROUNDS = 50
    TASKS = tuple(f"R-{number}" for number in range(ROUNDS))

    def test_of_two_copies_exactly_one_takes_a_task(self):
        workers = [subprocess.Popen([sys.executable, "-c", WORKER, str(SRC), str(root), name], text=True,
                                    encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                   for root, name in ((self.a, "agent-a"), (self.b, "agent-b"))]
        for worker in workers:
            self.addCleanup(worker.wait, 30)
            self.addCleanup(worker.stdout.close)
            self.addCleanup(worker.stdin.close)

        watchdog = threading.Timer(120, lambda: [worker.kill() for worker in workers])  # no endless readline
        watchdog.start()
        self.addCleanup(watchdog.cancel)

        def say(worker, text):
            worker.stdin.write(text + "\n")
            worker.stdin.flush()

        for number, task in enumerate(self.TASKS):
            order = workers if number % 2 else workers[::-1]
            for worker in order:
                say(worker, task)
            for worker in order:
                self.assertEqual(worker.stdout.readline(), "ready\n")
            for worker in order:
                say(worker, "go")
            answers = [worker.stdout.readline() for worker in order]
            self.assertEqual(sorted(answer.split()[0] for answer in answers), ["refused", "taken"], answers)
            self.assertIn("claimed in another working copy", "".join(answers))


KILLED = """
import os, sys
sys.path.insert(0, sys.argv[1])
function, number = sys.argv[3], int(sys.argv[4])
real, calls = getattr(os, function), [0]

def counted(*args, **kwargs):
    calls[0] += 1
    if calls[0] == number:
        if sys.argv[5] == "after":
            real(*args, **kwargs)
        os._exit(9)
    return real(*args, **kwargs)

setattr(os, function, counted)
from planmap.cli import main
os._exit(main(["update", "T-1", "--root", sys.argv[2], "--status", sys.argv[6]]))
"""


class KilledTest(Copies):
    """A process killed before or after any replace, link, fsync or unlink of one update."""

    def killed(self, function, number, when, status):
        done = subprocess.run(
            [sys.executable, "-c", KILLED, str(SRC), str(self.a), function, str(number), when, status],
            env={**os.environ, "PLANMAP_ACTOR": "agent-a"}, capture_output=True, text=True, encoding="utf-8",
            timeout=60)
        self.assertIn(done.returncode, (0, 9), done.stderr)
        return done.returncode == 9

    def reset(self, before):
        """Both copies as committed, no records; then the state the killed update starts from."""
        for root in (self.a, self.b):
            git(root, "checkout", "-q", "--", ".")
            git(root, "clean", "-qfdx", "--", ".planmap")
        directory = shared.locate(self.a).common / "planmap"
        if directory.exists():
            for path in sorted(directory.rglob("*"), reverse=True):
                path.rmdir() if path.is_dir() else path.unlink()
        for status in before:
            self.ok(self.a, "update", "T-1", "--status", status, actor="agent-a")

    def check(self, old, new):
        path = self.record_path(self.a)
        state = self.record(self.a).state if path.exists() else None
        self.assertIn(state, (old, new))
        for root in (self.a, self.b):
            code, out, err = self.run_cli(root, "next", actor="agent-a")
            self.assertEqual(code, 0, err)
            self.assertNotIn("damaged", out)
        # The other copy can take the task, at worst with --force; the first copy works too.
        code, out, err = self.run_cli(self.b, "update", "T-1", "--status", "in_progress", actor="agent-b")
        if code:
            self.assertIn("--force overrides", err)
            out = self.take(self.b, "T-1", "agent-b", "--force")
        self.assertNotIn("will not see", out)
        self.assertEqual(self.record(self.b).holder, "agent-b")
        self.ok(self.a, "update", "T-1", "--status", "approved", "--force", actor="agent-a")
        self.assertFalse(path.exists())

    def check_every_step(self, before, status, old, new, functions):
        for function in functions:
            for when in ("before", "after"):
                for number in range(1, 30):  # a failed step must end the loop, not repeat it
                    killed = False
                    with self.subTest(function=function, number=number, when=when):
                        self.reset(before)
                        killed = self.killed(function, number, when, status)
                        self.check(old, new)
                    if not killed:
                        break
                self.assertFalse(killed)
                self.assertGreater(number, 1, f"{function} was never called")

    def test_while_a_task_is_taken(self):
        self.check_every_step((), "in_progress", None, "in_progress", ("replace", "fsync"))

    def test_while_a_claim_is_renewed(self):
        self.check_every_step(("in_progress",), "in_progress", "in_progress", "in_progress",
                              ("replace", "link", "fsync"))

    def test_while_a_record_is_replaced(self):
        self.check_every_step(("in_progress",), "done", "in_progress", "done", ("replace", "fsync"))

    def test_while_a_record_is_removed(self):
        self.check_every_step(("in_progress",), "approved", "in_progress", None, ("replace", "unlink"))


if __name__ == "__main__":
    unittest.main()
