"""Control characters that would be dropped without a word, in imported text and in files written by hand,
checked through the command line. All data is invented."""

import unittest

from tests.helpers import git
from tests.test_isolation import Isolated, tree

MARKER = "<!-- planmap-import v1 -->\n"
CONTROLS = "\x0b\x0c\x1c\x1d\x1e\x1f\x85"  # forbidden, and spaces to str.strip()


class Project(Isolated):
    def setUp(self):
        super().setUp()
        self.root = self.folder("work/project")
        git(self.root, "init", "-q")
        self.ran("init")

    def ran(self, *arguments, code=0, cwd=None):
        done = self.cli(cwd or self.root, *arguments)
        self.assertEqual(done.returncode, code, f"{arguments}: {done.stdout}{done.stderr}")
        return done.stdout + done.stderr


class ImportPlainTest(Project):
    def refused(self, text, line, char="\x1f"):
        """The record is an error that names the line; nothing of it is written."""
        (self.root / "plan.md").write_bytes(text.encode())
        out = self.ran("import", "plan.md", code=1)
        errors = out.split("With errors, will not be written", 1)[1].split("\n\n")[0]
        # Named by its code, or shown escaped in the value that is refused.
        self.assertRegex(errors, rf"U\+{ord(char):04X}|\\x{ord(char):02x}")
        self.assertRegex(errors, rf"line {line}\b")
        return out

    def test_lists(self):
        for char in CONTROLS:
            with self.subTest(f"U+{ord(char):04X}"):
                self.refused(f"- Plain item{char}\n", 1, char)
                self.refused(f"- T-1: With an id{char}\n", 1, char)
        self.refused("- [x] T-1: Done one\x1f\n", 1)
        self.refused("- Item\n  more of it\x1f\n", 2)
        self.refused("- Item\n  more of it\x1f\n  and the rest\n", 2)
        self.refused("- Item\n\n  ```\n  code\x1f\n  ```\n", 4)

    def test_tables(self):
        head = "| id | title | status | depends | description | owner |\n|---|---|---|---|---|---|\n"
        row = ["A-1", "Invented row", "idea", "", "text", "mira"]
        for column in (0, 1, 2, 4, 5):
            cells = [*row]
            cells[column] += "\x1f"
            with self.subTest(column):
                self.refused(head + "| " + " | ".join(cells) + " |\n", 3)
        self.refused(head + "| B-1 | Base | | | | |\n| B-2 | Next | idea | B-1\x1f | | |\n", 4)
        self.refused(head + "| A-1 | Invented row |\x1f\n", 3)
        self.refused(head + "\x1f| A-1 | Invented row |\n", 3)
        self.refused("| title | commit |\n|---|---|\n| Row | abc\x1f |\n", 3)

    def test_a_line_of_one_character_is_not_blank(self):
        (self.root / "plan.md").write_bytes(b"- First\n\x1f\n- Second\n")
        self.assertIn("Unrecognized lines: 1", self.ran("import", "plan.md"))

    def test_ordinary_spaces_are_still_trimmed(self):
        (self.root / "plan.md").write_bytes("- T-1: Item\u00a0\t\n\n| title |\n|---|\n|\u3000Row\u00a0 |\n".encode())
        out = self.ran("import", "plan.md")
        self.assertIn("T-1 idea Item\n", out)
        self.assertIn("new id idea Row\n", out)

    def test_a_header_line_of_the_intermediate_format(self):
        for number, line in enumerate(("\x1f", "  \x1c ")):
            with self.subTest(number):
                out = self.refused(f"{MARKER}## task: X-1 | Invented\nstatus: approved\n{line}\nvalue: 3\n", 4,
                                   line.strip(" "))
                self.assertIn("line 4 contains the forbidden character", out)
                self.assertNotIn("follows ordinary text", out)


class HandWrittenFileTest(Project):
    def put(self, name, text):
        (self.root / ".planmap" / name).write_bytes(text.encode())

    def test_validate_warns_and_the_record_is_read(self):
        self.put("tasks/H-1.md", "---\nid: H-1\ntitle: Written by hand\x1f\nstatus: approved\n"
                                 "waits: later\x1f\nchecks:\n  - due: 2030-01-01\n    do: Look\x0c\n---\n")
        self.put("decisions/H-2.md", "---\nid: H-2\ntitle: \x1cKept\ndate: 2026-01-05\n---\nWhy.\n")
        before = tree(self.root / ".planmap")
        out = self.ran("validate")
        for expected in ("H-1: title has the forbidden character U+001F", "H-1: waits has", "H-1: checks has",
                         "U+000C", "H-2: title has the forbidden character U+001C"):
            self.assertIn(expected, out)
        self.assertIn("errors: 0, warnings: 4", out)
        self.assertIn("waits: later\n", self.ran("get", "H-1"))
        self.assertEqual(tree(self.root / ".planmap"), before)
        self.assertIn("warn  validate:", self.ran("doctor"))

    def test_nothing_to_warn_about(self):
        # A comment and a key planmap does not know are kept as written, so nothing is read past.
        self.put("tasks/H-1.md", "---\nid: H-1\ntitle: Fine\u00a0\nstatus: idea\n# note\x1f\nmine: x\x1f\n---\n")
        self.assertIn("errors: 0, warnings: 0", self.ran("validate"))


class DescriptionEndTest(Project):
    def put(self, name, text):
        (self.root / ".planmap" / name).write_bytes(text.encode())

    def task(self, body, end="\n"):
        text = f"---\nid: H-1\ntitle: Written by hand\nstatus: idea\n---\n{body}"
        self.put("tasks/H-1.md", text.replace("\n", end))

    def warning(self, record, char):
        return (f"warning: {record}: description ends with the forbidden character U+{ord(char):04X}, "
                "it is read without it and the next write of the file removes it\n")

    def test_validate_names_the_record_and_the_character(self):
        for char in CONTROLS:
            for body in (f"Text{char}\n", f"Text\n{char}\n", f"Text {char} \n\n", f"{char}\n", f"Text{char}"):
                for end in ("\n", "\r\n"):
                    with self.subTest(body=body, end=end):
                        self.task(body, end)
                        before = tree(self.root / ".planmap")
                        out = self.ran("validate")
                        self.assertIn(self.warning("H-1", char), out)
                        self.assertIn("errors: 0, warnings: 1", out)
                        self.assertEqual(tree(self.root / ".planmap"), before)

    def test_a_decision(self):
        self.put("decisions/H-2.md", "---\nid: H-2\ntitle: Kept\ndate: 2026-01-05\n---\nWhy.\x85\n")
        self.assertIn(self.warning("H-2", "\x85"), self.ran("validate"))
        self.assertIn("warn  validate:", self.ran("doctor"))

    def test_the_next_write_removes_it_as_the_warning_says(self):
        self.task("Text\n\x1f\n", "\r\n")
        self.assertIn("\nText\n", self.ran("get", "H-1"))
        self.ran("update", "H-1", "--value", "3")
        written = (self.root / ".planmap/tasks/H-1.md").read_bytes()
        self.assertTrue(written.endswith(b"---\nText\n"), written)
        self.assertIn("errors: 0, warnings: 0", self.ran("validate"))

    def test_in_the_middle_or_an_ordinary_space_at_the_end(self):
        for body in ("One\x1ftwo\n", "One\x0c\ntwo\n", "\x0bText\n", "Text \t\u00a0\u3000\n\n", ""):
            with self.subTest(body=body):
                self.task(body)
                self.assertIn("errors: 0, warnings: 0", self.ran("validate"))
        self.task("One\x1ftwo\n")
        self.ran("update", "H-1", "--value", "3")
        self.assertTrue((self.root / ".planmap/tasks/H-1.md").read_bytes().endswith(b"---\nOne\x1ftwo\n"))


if __name__ == "__main__":
    unittest.main()
