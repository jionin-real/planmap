"""Reading .codex/config.toml, TOML 1.1 included: `setup` and `doctor` through the command line.
All files, servers and keys here are invented."""

import unittest

from tests.test_stray_characters import Project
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


class DoctorTomlTest(Project):
    SECRET = "invented-secret-5d1a"

    def doctor(self, text, code=0):
        (self.root / ".codex").mkdir(exist_ok=True)
        (self.root / ".codex/config.toml").write_bytes(text.encode())
        out = self.ran("doctor", code=code)
        self.assertNotIn(self.SECRET, out)
        self.assertNotIn("Traceback", out)
        return out.split(".codex/config.toml: ", 1)[1].split("\n")[0]

    def test_every_way_of_writing_the_entry(self):
        env = f'env = {{ KEY = "{self.SECRET}" }}'
        for text in (
            f'[mcp_servers.planmap]\ncommand = "planmap"\nargs = ["mcp"]\n{env}\n',
            'mcp_servers.planmap.command = "planmap"\nmcp_servers.planmap.args = ["mcp"]\n',
            '[mcp_servers]\nplanmap = { command = "planmap", args = ["mcp"] }\n',
            '[mcp_servers]\nplanmap.command = "planmap"\nplanmap.args = ["mcp"]\n',
            f'mcp_servers = {{ planmap = {{ command = "planmap", args = ["mcp"] }}, '
            f'k = {{ command = "{self.SECRET}" }} }}\n',
            "[mcp_servers.'planmap']\ncommand = '''planmap'''\nargs = [\n  'mcp',  # yes\n]\n",
        ):
            with self.subTest(text[:50]):
                self.assertIn("planmap is connected ('planmap mcp')", self.doctor(text))

    def test_other_servers_only(self):
        for text in (f'[mcp_servers.other]\ncommand = "{self.SECRET}"\n', f'mcp_servers = "{self.SECRET}"\n',
                     f'[[mcp_servers]]\nname = "{self.SECRET}"\n',
                     f'[a]\nb = """\n[mcp_servers.planmap]\n{self.SECRET}"""\n'):
            with self.subTest(text[:40]):
                self.assertIn("no planmap server", self.doctor(text))

    def test_unusable(self):
        for text, says in (
            (f'key = "{self.SECRET}\n', "not valid TOML at line 1"),
            (f'mcp_servers.planmap = "{self.SECRET}"\n', "no string 'command'"),
            (f'mcp_servers.planmap.args = ["{self.SECRET}"]\n', "no string 'command'"),
            ('mcp_servers.planmap = { command = "planmap", args = [1] }\n', "list of strings 'args'"),
            ("a = " + "[" * 5000, "not valid TOML"),
        ):
            with self.subTest(says):
                self.assertIn(says, self.doctor(text, code=1))


if __name__ == "__main__":
    unittest.main()
