"""Moving a project: verified sources, several originals, ids. Every plan here is invented."""

import builtins
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import ProjectCase, git, symlink

from planmap import importer, model, sources, store
from planmap.cli import main
from planmap.errors import PlanmapError

HEADER = "<!-- planmap-import v1 -->\n"


def converted(*tasks):
    """(id, source or None) pairs as an approved plan in the intermediate format."""
    text = HEADER
    for task_id, source in tasks:
        text += f"\n## task: {task_id} | Задача номер {task_id}\nstatus: approved\n"
        if source is not None:
            text += f"source: {source}\n"
    return text


def commit(folder, message="выдуманный коммит"):
    git(folder, "commit", "--allow-empty", "-q", "-m", message)
    return git(folder, "rev-parse", "HEAD").stdout.strip()


class ImportCase(ProjectCase):
    def setUp(self):
        super().setUp()
        previous = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for name in [n for n in os.environ if n.upper().startswith("GIT_") or n == "PLANMAP_ACTOR"]:
            del os.environ[name]

    def file(self, name, text="строка один\nстрока два\nстрока три\n", base=None):
        path = (base or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def elsewhere(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Path(temp.name).resolve()

    def repository(self, folder=None):
        folder = folder or self.root
        git(folder, "init", "-q")
        return commit(folder)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue() + err.getvalue()

    def imported(self, text, *args, code=0):
        """Import the text with --write; returns the report."""
        self.file("converted.md", text)
        status, out = self.run_cli("import", "converted.md", "--write", *args)
        self.assertEqual(status, code, out)
        return out

    def task(self, task_id):
        return self.project.load().task(task_id)

    def stored(self, task_id):
        task = self.task(task_id)
        return task.basis, task.source

    def files(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for p in (self.root / ".planmap").rglob("*") if p.is_file()}


class VerifiedTest(ImportCase):
    def test_two_sources_and_a_commit(self):
        head = self.repository()
        self.file("docs/plan.md")
        self.file("TODO.md")
        out = self.imported(
            converted(("A-1", "docs/plan.md:1, TODO.md:2-3"), ("A-2", f"commit:{head[:10]}"),
                      ("A-3", f"./TODO.md:1 - 2, commit:{head}")),
            "--source", "docs/plan.md", "--source", str(self.root / "TODO.md"))
        self.assertIn("Tasks marked assumed: 0", out)
        self.assertEqual(self.stored("A-1"), (None, ["docs/plan.md:1", "TODO.md:2-3"]))
        self.assertEqual(self.stored("A-2"), (None, [f"commit:{head[:10]}"]))
        self.assertEqual(self.stored("A-3"), (None, ["TODO.md:1-2", f"commit:{head}"]))
        self.assertNotIn("basis", (self.root / ".planmap/tasks/A-1.md").read_text(encoding="utf-8"))
        ready = self.run_cli("next")[1]
        for name in ("A-1", "A-2", "A-3"):
            self.assertIn(name, ready)

    def test_without_source_everything_is_assumed_until_confirmed(self):
        head = self.repository()
        self.file("docs/plan.md")
        out = self.imported(converted(("A-1", f"docs/plan.md:1, commit:{head}"), ("A-2", None)))
        self.assertIn("Tasks marked assumed: 2", out)
        self.assertIn("line 3: Задача номер A-1: docs/plan.md:1: the file is not named with --source", out)
        self.assertIn("line 7: Задача номер A-2: no source", out)
        self.assertEqual(self.stored("A-1"), ("assumed", [f"commit:{head}"]))
        self.assertEqual(self.stored("A-2"), ("assumed", []))
        ready = self.run_cli("next")[1]
        self.assertNotIn("A-1", ready)
        self.assertNotIn("A-2", ready)
        self.assertEqual(self.run_cli("update", "A-1", "--confirm")[0], 0)
        self.assertEqual(self.stored("A-1"), (None, [f"commit:{head}"]))
        self.assertIn("A-1", self.run_cli("next")[1])

    def test_preview_reports_the_same_and_writes_nothing(self):
        self.file("converted.md", converted(("A-1", None)))
        before = self.files()
        code, out = self.run_cli("import", "converted.md")
        self.assertEqual(code, 0, out)
        self.assertIn("Tasks to be marked assumed: 1", out)
        self.assertIn("line 3: Задача номер A-1: no source", out)
        self.assertEqual(self.files(), before)

    def test_file_not_named(self):
        self.file("a.md")
        self.file("b.md")
        out = self.imported(converted(("A-1", "b.md:1")), "--source", "a.md")
        self.assertIn("b.md:1: the file is not named with --source", out)
        self.assertEqual(self.stored("A-1"), ("assumed", []))

    def test_lines_past_the_end_and_bad_ranges(self):
        self.file("a.md")  # three lines
        out = self.imported(converted(("A-1", "a.md:4"), ("A-2", "a.md:2-9"), ("A-3", "a.md:3-2"),
                                      ("A-4", "a.md:0"), ("A-5", "a.md:3")), "--source", "a.md")
        self.assertIn("a.md:4: no such lines, the file has 3", out)
        self.assertIn("Bad source ranges (4):\n  a.md:4\n  a.md:2-9\n  a.md:3-2\n  a.md:0", out)
        for name in ("A-1", "A-2", "A-3", "A-4"):
            self.assertEqual(self.stored(name), ("assumed", []), name)
        self.assertEqual(self.stored("A-5"), (None, ["a.md:3"]))

    def test_missing_commit_and_a_branch_named_like_a_hash(self):
        self.repository()
        git(self.root, "branch", "abcd1234")
        git(self.root, "tag", "-a", "-m", "метка", "v1")
        tag = git(self.root, "rev-parse", "v1").stdout.strip()
        out = self.imported(converted(("A-1", "commit:" + "0" * 40), ("A-2", "commit:abcd1234"),
                                      ("A-3", f"commit:{tag}")))
        self.assertIn("commit:abcd1234: no such commit", out)
        for name in ("A-1", "A-2", "A-3"):
            self.assertEqual(self.stored(name), ("assumed", []), name)

    def test_file_outside_the_project(self):
        outside = self.file("old.md", base=self.elsewhere())
        out = self.imported(converted(("A-1", "1-2")), "--source", str(outside))
        self.assertIn("outside the project, copy it into the project", out)
        self.assertIn("references to it are not stored", out)
        self.assertIn("covered by 'source:' fields: 2", out)
        self.assertEqual(self.stored("A-1"), ("assumed", []))

    def test_symbolic_link_leading_outside(self):
        outside = self.file("old.md", base=self.elsewhere())
        symlink(self, self.root / "inside.md", outside)
        out = self.imported(converted(("A-1", "inside.md:1")), "--source", "inside.md")
        self.assertIn("inside.md:1: the file is outside the project", out)
        self.assertIn("Reconciliation with inside.md", out)
        self.assertEqual(self.stored("A-1"), ("assumed", []))

    def test_symbolic_link_inside_the_project(self):
        self.file("docs/real.md")
        symlink(self, self.root / "alias.md", self.root / "docs/real.md")
        self.imported(converted(("A-1", "alias.md:1"), ("A-2", "docs/real.md:2")), "--source", "alias.md")
        self.assertEqual(self.stored("A-1"), (None, ["docs/real.md:1"]))
        self.assertEqual(self.stored("A-2"), (None, ["docs/real.md:2"]))

    def test_some_references_hold_and_some_do_not(self):
        head = self.repository()
        self.file("a.md")
        out = self.imported(converted(("A-1", f"a.md:2, a.md:7, commit:ffff0000, commit:{head}")),
                            "--source", "a.md")
        self.assertIn("a.md:7: no such lines, the file has 3; commit:ffff0000: no such commit", out)
        self.assertEqual(self.stored("A-1"), ("assumed", ["a.md:2", f"commit:{head}"]))

    def test_a_path_only_mentioned_is_never_touched(self):
        self.file("a.md")
        secret = self.file("secret-notes.md", "тайна\n")
        self.file("converted.md", converted(("A-1", "secret-notes.md:1")))
        touched = []

        def watch(real):
            def call(path, *args, **kwargs):
                if "secret-notes" in str(path):
                    touched.append((real.__name__, str(path)))
                return real(path, *args, **kwargs)
            return call

        with mock.patch.object(builtins, "open", watch(builtins.open)), \
                mock.patch.object(io, "open", watch(io.open)), mock.patch.object(os, "open", watch(os.open)), \
                mock.patch.object(os, "stat", watch(os.stat)), mock.patch.object(os, "lstat", watch(os.lstat)):
            present = self.run_cli("import", "converted.md", "--source", "a.md")
        self.assertEqual(touched, [])
        secret.unlink()
        self.assertEqual(self.run_cli("import", "converted.md", "--source", "a.md"), present)
        self.assertIn("secret-notes.md:1: the file is not named", present[1])

    def test_parent_and_absolute_paths_are_refused(self):
        self.file("a.md")
        for source in ("../a.md:1", "docs/../a.md:1", f"{self.root.as_posix()}/a.md:1", "/etc/passwd:1",
                       "C:/x.md:1", "a.md", "commit:xyz", "12; 15"):
            with self.subTest(source=source):
                out = self.imported(converted(("A-1", source)), "--source", "a.md", code=1)
                self.assertIn("source must be", out)
                self.assertIsNone(self.task("A-1"))

    def test_the_imported_file_cannot_be_its_own_source(self):
        self.file("converted.md", converted(("A-1", "1")))
        before = self.files()
        for name in ("converted.md", str(self.root / "converted.md")):
            code, out = self.run_cli("import", "converted.md", "--source", name, "--write")
            self.assertEqual(code, 2, out)
            self.assertIn("cannot be its own --source", out)
        self.assertEqual(self.files(), before)

    def test_bare_numbers_need_exactly_one_source(self):
        self.file("a.md")
        self.file("b.md")
        out = self.imported(converted(("A-1", "1, 2-3")), "--source", "a.md")
        self.assertEqual(self.stored("A-1"), (None, ["a.md:1", "a.md:2-3"]))
        before = self.files()
        for arguments in (["--source", "a.md", "--source", "b.md"], []):
            out = self.imported(converted(("B-1", "a.md:1"), ("B-2", "2")), *arguments, code=1)
            self.assertIn("bare line numbers need exactly one --source; write 'path:2'", out)
            self.assertIn("Nothing written", out)
        self.assertEqual(self.files(), before)

    def test_input_errors_are_found_before_writing(self):
        self.file("a.md")
        (self.root / "latin.md").write_bytes(b"\xff\xfe\x00")
        self.file("converted.md", converted(("A-1", None)))
        before = self.files()
        for arguments in (["--id-pattern", "("], ["--source", "a.md", "--id-pattern", "("],
                          ["--source", "a.md", "--source", "missing.md"], ["--source", "latin.md"],
                          ["--source", "."]):
            with self.subTest(arguments=arguments):
                code, out = self.run_cli("import", "converted.md", "--write", *arguments)
                self.assertEqual(code, 2, out)
                self.assertEqual(self.files(), before)


class GitTest(ImportCase):
    def test_git_variables_cannot_point_at_another_repository(self):
        self.repository()
        other = self.elsewhere()
        self.repository(other)
        foreign = commit(other, "только там")
        os.environ.update(GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other),
                          GIT_OBJECT_DIRECTORY=str(other / ".git/objects"))
        self.imported(converted(("A-1", f"commit:{foreign}")))
        self.assertEqual(self.stored("A-1"), ("assumed", []))

    def test_no_repository(self):
        if git(self.root, "rev-parse", "--git-dir", check=False).returncode == 0:
            self.skipTest("the temporary folder lies inside a repository")
        out = self.imported(converted(("A-1", "commit:abcd1234")))
        self.assertIn("not checked, no usable git repository", out)
        self.assertEqual(self.stored("A-1"), ("assumed", []))

    def test_without_git_in_path(self):
        head = self.repository()
        self.file("converted.md", converted(("A-1", f"commit:{head}")))
        os.environ["PATH"] = str(self.elsewhere())
        code, out = self.run_cli("import", "converted.md", "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("not checked, git is not available", out)
        self.assertNotIn("Traceback", out)
        self.assertEqual(self.stored("A-1"), ("assumed", []))

    def test_a_partial_clone_fetches_nothing(self):
        origin = self.elsewhere()
        self.repository(origin)
        git(origin, "config", "uploadpack.allowFilter", "true")
        git(origin, "config", "uploadpack.allowAnySHA1InWant", "true")
        clone = self.elsewhere() / "clone"
        git(origin, "clone", "-q", "--filter=blob:none", "--no-local", origin.as_uri(), str(clone))
        later = commit(origin, "появился после клонирования")
        checker = sources.Checker(clone)
        reason = checker.check(sources.parse_ref(f"commit:{later}", 1))[1]
        self.assertIn("no such commit", reason)
        # Without the guard git would have gone and fetched it.
        self.assertEqual(git(clone, "cat-file", "-e", later, check=False).returncode, 0)


class PlainSourceTest(ImportCase):
    LIST = ("# Список\n\n- [ ] Первый пункт\n  пояснение\n\n  ещё абзац\n"
            "    - Вложенный пункт\n  хвост первого\n- Второй пункт\n\n"
            "| Задача | ID |\n|---|---|\n| Строка таблицы | T-9 |\n")

    def titles(self):
        return {t.title: (t.basis, t.source) for t in self.project.load().tasks.values()}

    def test_inside_the_project(self):
        self.file("docs/list.md", self.LIST)
        code, out = self.run_cli("import", "docs/list.md", "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.titles(), {
            "Первый пункт": (None, ["docs/list.md:3-6", "docs/list.md:8"]),
            "Вложенный пункт": (None, ["docs/list.md:7"]),
            "Второй пункт": (None, ["docs/list.md:9"]),
            "Строка таблицы": (None, ["docs/list.md:13"]),
        })
        self.assertIn("Tasks marked assumed: 0", out)

    def test_outside_the_project(self):
        outside = self.file("list.md", self.LIST, base=self.elsewhere())
        code, out = self.run_cli("import", str(outside), "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(list(self.titles().values()), [(None, [])] * 4)


class DecisionTest(ImportCase):
    TEXT = HEADER + """
## decision: D-1 | Хранить в файлах
date: 2026-01-05
source: a.md:2, a.md:8

Так проще.

## decision: D-2 | Без сети
date: 2026-01-05

Так надёжнее.

## decision: D-3 | Один процесс
date: 2026-01-05
source: a.md:1

Так понятнее.
"""

    def test_only_verified_sources_are_kept_and_shown(self):
        self.file("a.md")
        out = self.imported(self.TEXT, "--source", "a.md")
        self.assertIn("Decisions with unverified or no sources (2):", out)
        self.assertIn("Хранить в файлах: a.md:8: no such lines", out)
        self.assertIn("Без сети: no source", out)
        decisions = self.project.load().decisions
        self.assertEqual([decisions[k].source for k in ("d-1", "d-2", "d-3")], [["a.md:2"], [], ["a.md:1"]])
        self.assertIn("source: a.md:2\n", self.run_cli("get", "D-1")[1])
        self.assertNotIn("source", self.run_cli("get", "D-2")[1])
        text = (self.root / ".planmap/decisions/D-2.md").read_text(encoding="utf-8")
        self.assertNotIn("source", text)
        self.assertNotIn("basis", (self.root / ".planmap/decisions/D-1.md").read_text(encoding="utf-8"))

    def test_old_decision_files_gain_no_keys(self):
        old = "---\nid: D-9\ntitle: Старое решение\ndate: 2026-01-01\n---\nПочему.\n"
        decision = model.parse_decision(old)
        self.assertEqual(decision.source, [])
        self.assertEqual(model.serialize_decision(decision), old)
        with self.assertRaises(PlanmapError):
            model.parse_decision(old.replace("date: 2026-01-01", "date: 2026-01-01\nsource: [../x:1]"))


class IdTest(ImportCase):
    def recons(self, text, *originals, pattern=None):
        files = [sources.read(self.root, str(self.file(f"o{n}.md", body))) for n, body in enumerate(originals)]
        checker = sources.Checker(self.root, files)
        result = importer.plan(importer.parse(text), self.project.load(), checker)
        return result, importer.reconcile(result, self.project.load(), checker, pattern)

    def test_marked_ids_and_their_prefixes(self):
        original = "- JS-LIBS — библиотеки\n\nНужен ещё JS-CORE, в UTF-8 и с датами ISO-8601.\n"
        result, (recon,) = self.recons(HEADER, original)
        self.assertEqual((recon.ids_total, recon.ids_missing), (2, [(1, "JS-LIBS"), (3, "JS-CORE")]))
        self.assertEqual(recon.lookalikes, [(3, "ISO-8601"), (3, "UTF-8")])
        text = importer.report(result, False, [recon])
        self.assertIn("Missing ids (2):\n  o0.md:1: JS-LIBS\n  o0.md:3: JS-CORE", text)
        self.assertIn("Look like ids, not counted (2):\n  o0.md:3: ISO-8601\n  o0.md:3: UTF-8", text)

    def test_headings_and_id_columns_mark_ids(self):
        original = ("## AB-NEW: раздел\n```\n# ZZ-1 в коде\n```\n| ID | Что |\n|---|---|\n| QA-7 | x |\n"
                    "| 17 | y |\n\nПотом QA-8 и AB-2, но не ZZ-3.\n")
        _, (recon,) = self.recons(HEADER, original)
        self.assertEqual([name for _, name in recon.ids_missing], ["AB-NEW", "QA-7", "17", "AB-2", "QA-8"])
        self.assertEqual([name for _, name in recon.lookalikes], ["ZZ-1", "ZZ-3"])

    def test_a_custom_pattern_counts_every_match(self):
        _, (recon,) = self.recons(HEADER, "- JS-LIBS — x\nUTF-8 и ISO-8601\n",
                                  pattern=importer.DEFAULT_ID_PATTERN)
        self.assertEqual([name for _, name in recon.ids_missing], ["ISO-8601", "UTF-8"])
        self.assertEqual(recon.lookalikes, [])

    def test_an_item_with_an_uncounted_word_is_still_matched_by_title(self):
        _, (recon,) = self.recons(HEADER, "- Перейти на UTF-8\n")
        self.assertEqual(recon.items_missing, [(1, "Перейти на UTF-8")])

    def test_each_source_is_reconciled_on_its_own(self):
        first = "- T-1: сделано\n- Пропущенный пункт про печать\n"
        second = "Вводный текст.\nПотом T-2.\n"
        result, (one, two) = self.recons(
            converted(("T-1", "o0.md:1"), ("X-1", "o1.md:1, o1.md:5")), first, second)
        self.assertEqual((one.ids_missing, [n for n, _ in one.lines_uncovered], one.bad_ranges), ([], [2], []))
        self.assertEqual((two.ids_missing, [n for n, _ in two.lines_uncovered], two.bad_ranges),
                         ([(2, "T-2")], [2], ["o1.md:5"]))
        text = importer.report(result, False, [one, two])
        for row in ("o0.md:2: Пропущенный пункт про печать", "o0.md:2: - Пропущенный", "o1.md:2: T-2",
                    "o1.md:2: Потом T-2."):
            self.assertIn(row, text)


if __name__ == "__main__":
    unittest.main()


class RepositoryOwnershipTest(ImportCase):
    def project_in(self, home):
        """A project in a folder of `home`; `home` itself is a repository (dotfiles)."""
        work = home / "work"
        work.mkdir(exist_ok=True)
        self.work = work
        store.init(work)
        os.chdir(work)
        return work

    def import_in(self, text, work):
        (work / "converted.md").write_text(text, encoding="utf-8")
        return self.run_cli("import", "converted.md", "--write")

    def test_a_repository_of_the_home_directory_is_not_consulted(self):
        home = self.elsewhere()
        head = self.repository(home)
        os.environ.update(HOME=str(home), USERPROFILE=str(home))
        work = self.project_in(home)
        code, out = self.import_in(converted(("A-1", f"commit:{head}")), work)
        self.assertEqual(code, 0, out)
        self.assertIn("not checked, the repository around the project is not its own", out)
        self.assertIn(str(home), out)
        self.assertEqual(store.Project(work).load().task("A-1").basis, "assumed")

    def test_a_repository_of_its_own_passes_and_names_itself_when_a_commit_is_missing(self):
        home = self.elsewhere()
        os.environ.update(HOME=str(home), USERPROFILE=str(home))
        work = home / "work"
        work.mkdir()
        head = self.repository(work)
        store.init(work)
        os.chdir(work)
        code, out = self.import_in(converted(("A-1", f"commit:{head}"), ("A-2", "commit:ffff0000")), work)
        self.assertIn(f"no such commit in the repository at {work}", out)
        self.assertEqual(store.Project(work).load().task("A-1").basis, None)
        self.assertEqual(store.Project(work).load().task("A-2").basis, "assumed")


class QuotedSourceTest(ImportCase):
    def preview(self, source_lines):
        text = HEADER + "\n## task: A-1 | Задача номер A-1\nstatus: approved\n" + source_lines
        self.file("converted.md", text)
        return self.run_cli("import", "converted.md", "--write", "--source", "docs/a,b.md", "--source", "other.py")

    def setUp(self):
        super().setUp()
        self.file("docs/a,b.md", "1\n2\n3\n4\n")
        self.file("other.py", "1\n2\n3\n4\n5\n")

    def test_a_quoted_path_may_hold_a_comma(self):
        code, out = self.preview('source: "docs/a,b.md:3", other.py:4\n')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored("A-1"), (None, ["docs/a,b.md:3", "other.py:4"]))

    def test_mixed_list_and_repeated_line_adds(self):
        code, out = self.preview('source: other.py:1, "docs/a,b.md:2-3"\nsource: other.py:5\n')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored("A-1"), (None, ["other.py:1", "docs/a,b.md:2-3", "other.py:5"]))

    def test_unclosed_and_stray_quotes_are_errors_of_the_record(self):
        for line in ('source: "docs/a,b.md:3, other.py:4\n', 'source: "other.py:4"x, other.py:1\n',
                     'source: "other"".py:4"\n'):
            with self.subTest(line=line):
                code, out = self.preview(line)
                self.assertEqual(code, 1, out)
                self.assertRegex(out, r"line \d+: source: ")

    def test_without_quotes_nothing_changes(self):
        self.assertEqual(importer._source_items("a.md:1,  b.md:2 ,, c.md:3"), ["a.md:1", "b.md:2", "c.md:3"])
