"""P-33: TOML 1.1 in .codex/config.toml and the character dropped at the end of a description,
checked through the command line. All files, servers and keys here are invented."""

import unittest

from tests.test_isolation import tree
from tests.test_p32 import CONTROLS, Project
from tests.test_setup import SECRET, SECTION, Setup

from planmap import tomlread

# Each is valid TOML 1.1 and not TOML 1.0. tomllib reads 1.1 only from Python 3.15, so it is not asked.
TOML_1_1 = {
    "inline table on several lines": f'[other]\nx = {{\n  a = "{SECRET}",\n  b = 2\n}}\n',
    "comments in an inline table": f'[other]\nx = {{ # {SECRET}\n  a = 1, # one\n  # two\n}}\n',
    "trailing comma": "[other]\nx = { a = 1, }\n",
    "nested": "[other]\nx = {\n  a = { b = [\n    1,\n  ], },\n}\n",
    "escapes": f'[other]\ne = "\\e[0m {SECRET}"\nh = "\\x41\\xe9"\nm = """\\e\\x41"""\n"\\x6bey" = 1\n',
    "time without seconds": "[other]\nt = 07:32\nd = 1979-05-27T07:32\nz = 1979-05-27 07:32Z\n"
                            "o = 1979-05-27T07:32-07:00\nl = [07:32, 08:00]\ni = {t = 07:32}\n",
}
OUR_SERVER_1_1 = (
    '[mcp_servers]\nplanmap = {\n  command = "planmap", # why\n  args = ["mcp"],\n}\n',
    'mcp_servers = {\n  planmap = {\n    command = "planmap",\n    args = ["mcp"],\n  },\n}\n',
    '[mcp_servers."pl\\x61nmap"]\ncommand = "pl\\x61nmap"\nargs = ["mcp"]\n',
)
CONNECTED = "planmap is connected ('planmap mcp')"
BROKEN = (
    "x = {\n  a = 1,\n", "x = {\n  a = 1\n  b = 2\n}\n", "x = { a = 1,, }\n", "x = {,}\n",
    "x = {\n  a\n  = 1 }\n", "x = {\n  a =\n  1 }\n", "x = {\n  a = 1,\n  a = 2,\n}\n",
    'x = "\\x4"\n', 'x = "\\xzz"\n', "x = 07\n", "x = 07:32.5\n", "x = 1979-05-27T07\n", "x = 7:32\n",
)


class CodexToml11Test(Setup):
    def doctor_line(self, code=0):
        done = self.cli(self.root, "doctor")
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        self.assertNotIn(SECRET, done.stdout)
        return done.stdout.split(".codex/config.toml: ", 1)[1].split("\n")[0]

    def test_the_section_is_added_and_not_one_other_byte_changed(self):
        for name, text in TOML_1_1.items():
            for end in ("\n", "\r\n"):
                with self.subTest(name, end=end):
                    old = text.replace("\n", end)
                    self.put(".codex/config.toml", old)
                    out = self.write("--client", "codex")
                    self.assertNotIn(SECRET, out)
                    new = self.read(".codex/config.toml")
                    self.assertEqual(new, old + end + SECTION.replace("\n", end))
                    self.assertTrue(self.doctor_line().startswith(CONNECTED))
                    self.write("--client", "codex")
                    self.assertEqual(self.read(".codex/config.toml"), new)

    def test_a_server_written_this_way_is_known_and_not_doubled(self):
        self.cli(self.root, "init")
        for old in OUR_SERVER_1_1:
            with self.subTest(old):
                self.put(".codex/config.toml", old)
                out = self.write("--client", "codex")
                self.assertIn("Unchanged: .codex/config.toml", out)
                self.assertEqual(self.read(".codex/config.toml"), old)
                self.assertTrue(self.doctor_line().startswith(CONNECTED))

    def test_a_broken_file_is_still_refused(self):
        self.cli(self.root, "init")
        for old in BROKEN:
            with self.subTest(old):
                self.put(".codex/config.toml", old)
                self.refused("--client", "codex", says="not valid TOML at line ")
                self.assertIn("not valid TOML at line ", self.doctor_line(code=1))


class Toml11ValuesTest(unittest.TestCase):
    def test_strings_and_keys_read_as_the_specification_says(self):
        found = tomlread.parse('"\\x6bey" = "\\e\\x41\\xE9\\x00"\nm = """\\x41\\\n  \\e"""\n'
                               "l = '\\x41'\nt = {\n  a.b = 'c',\n  d = {\n  },\n}\n")
        self.assertEqual(found, {"key": "\x1bA\xe9\x00", "m": "A\x1b", "l": "\\x41",
                                 "t": {"a": {"b": "c"}, "d": {}}})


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
