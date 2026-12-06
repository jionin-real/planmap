"""`planmap doctor` reads, never writes, and stays inside the project. All data here is invented."""

import json
import os
import stat
import subprocess
import sys
import sysconfig
import textwrap
from pathlib import Path

from tests.helpers import SRC, WINDOWS, directory_link, symlink
from tests.test_isolation import Isolated, tree

MCP = {"mcpServers": {"planmap": {"command": "planmap", "args": ["mcp"]}}}
TOML = '[mcp_servers.planmap]\ncommand = "planmap"\nargs = ["mcp"]\n'

AUDITED = textwrap.dedent("""
    import json, os, sys
    sys.path.insert(0, sys.argv[1])
    opened = []
    def hook(event, args):
        if event in ("open", "os.listdir", "os.scandir", "os.walk", "subprocess.Popen", "os.system", "os.exec"):
            opened.append([event, str(args[0]) if args else ""])
    sys.addaudithook(hook)
    from planmap.cli import main
    code = main(["doctor"])
    sys.stdout.flush()
    sys.stderr.write("AUDIT" + json.dumps(opened))
    sys.exit(code)
""")


class DoctorCase(Isolated):
    def setUp(self):
        super().setUp()
        self.project = self.folder("work/alpha")
        (self.project / ".git").mkdir()
        self.assertEqual(self.cli(self.project, "init").returncode, 0)

    def doctor(self, cwd=None, *arguments):
        return self.cli(cwd or self.project, "doctor", *arguments)

    def levels(self, run):
        return {line.split(":")[0].split(None, 1)[1]: line.split()[0]
                for line in run.stdout.splitlines() if line[:5].strip() in ("ok", "warn", "fail")}

    def mcp(self, data):
        (self.project / ".mcp.json").write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def toml(self, text):
        (self.project / ".codex").mkdir(exist_ok=True)
        (self.project / ".codex/config.toml").write_text(text, encoding="utf-8")


class Outside(DoctorCase):
    def test_outside_a_project(self):
        other = self.plant(self.folder("work/secret-neighbour"))
        (other / ".git").mkdir()
        empty = self.folder("work/empty")
        (empty / ".git").mkdir()
        run = self.doctor(empty)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("no project found", run.stdout)
        self.assertNotIn("secret-neighbour", run.stdout + run.stderr)
        self.assertNotIn("alpha", run.stdout + run.stderr)
        self.assertNotIn("Traceback", run.stderr)

    def test_home_directory_is_not_a_project(self):
        self.plant(self.home)
        for cwd in (self.home, self.folder("above/home/sub")):
            run = self.doctor(cwd)
            self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
            self.assertIn("no project found", run.stdout)
            self.assertNotIn(str(self.home), run.stdout + run.stderr)
            self.assertNotIn("Traceback", run.stderr)


class Connection(DoctorCase):
    def test_no_connection_files_is_fine(self):
        run = self.doctor()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        levels = self.levels(run)
        self.assertEqual(levels[".mcp.json"], "ok")
        self.assertEqual(levels[".codex/config.toml"], "ok")
        self.assertEqual(levels["server"], "ok")
        self.assertIn("6 tools", run.stdout)
        self.assertIn("claude mcp list", run.stdout)
        self.assertIn("codex mcp list", run.stdout)
        self.assertIn("no connection is needed", run.stdout)

    def test_right_files(self):
        self.mcp(MCP)
        self.toml(TOML)
        run = self.doctor()
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertEqual(self.levels(run)[".mcp.json"], "ok")
        self.assertEqual(self.levels(run)[".codex/config.toml"], "ok")
        self.assertIn("planmap is connected", run.stdout)

    def test_from_a_subfolder_and_with_root_inside(self):
        self.mcp({"mcpServers": {"planmap": {"command": "planmap", "args": ["mcp", "--root", "."]}}})
        sub = self.folder("work/alpha/src")
        run = self.doctor(sub)
        self.assertEqual(run.returncode, 0, run.stdout)

    def test_other_command_warns_and_other_root_fails(self):
        self.mcp({"mcpServers": {"planmap": {"command": "uvx", "args": ["planmap", "mcp"]}}})
        run = self.doctor()
        self.assertEqual((run.returncode, self.levels(run)[".mcp.json"]), (0, "warn"), run.stdout)
        self.assertIn("next:", run.stdout)
        self.mcp({"mcpServers": {"planmap": {"command": "planmap", "args": ["mcp", "--root", "../beta"]}}})
        run = self.doctor()
        self.assertEqual((run.returncode, self.levels(run)[".mcp.json"]), (1, "fail"), run.stdout)
        self.assertNotIn("beta", run.stdout)
        self.toml('[mcp_servers.planmap]\ncommand = "planmap"\nargs = ["mcp", "--root=/elsewhere"]\n')
        self.assertEqual(self.levels(self.doctor())[".codex/config.toml"], "fail")

    def test_missing_mcp_argument_warns(self):
        self.mcp({"mcpServers": {"planmap": {"command": "planmap"}}})
        self.assertEqual(self.levels(self.doctor())[".mcp.json"], "warn")

    def test_unreadable_json_is_explained(self):
        for text in ("{not json", '{"mcpServers": {"planmap": 5}}', '{"mcpServers": {"planmap": {"command": 1}}}'):
            self.mcp(text)
            run = self.doctor()
            self.assertEqual((run.returncode, self.levels(run)[".mcp.json"]), (1, "fail"), text)
            self.assertIn("next:", run.stdout)
            self.assertNotIn("Traceback", run.stderr)
        (self.project / ".mcp.json").write_bytes(b"\xff\xfe\x00")
        run = self.doctor()
        self.assertEqual(self.levels(run)[".mcp.json"], "fail")
        self.assertNotIn("Traceback", run.stderr)

    def test_file_without_planmap_server(self):
        self.mcp({"mcpServers": {"other": {"command": "x"}}})
        run = self.doctor()
        self.assertEqual((run.returncode, self.levels(run)[".mcp.json"]), (0, "ok"))
        self.assertIn("no planmap server", run.stdout)

    def test_toml_forms(self):
        cases = [
            ('# note\n[mcp_servers.other]\ncommand = "x"\n\n[ mcp_servers.planmap ]  # mine\n'
             "command = 'planmap'\nargs = [\n  \"mcp\",\n]\n\n[mcp_servers.planmap.env]\nA = \"1\"\n", "ok"),
            ('[mcp_servers."planmap"]\ncommand = "planmap"\nargs = ["mcp"]\n', "ok"),
            ('[mcp_servers.planmap]\ncommand = "/usr/bin/planmap.exe"\nargs = ["mcp"]\n', "ok"),
            ('[mcp_servers.planmap]\ncommand = "node"\nargs = ["mcp"]\n', "warn"),
            ('[mcp_servers.planmap]\nargs = ["mcp"]\n', "fail"),
            ('[mcp_servers.other]\ncommand = "planmap"\n', "ok"),
            ('', "ok"),
        ]
        for text, level in cases:
            self.toml(text)
            self.assertEqual(self.levels(self.doctor())[".codex/config.toml"], level, text)

    def test_linked_config_is_not_followed(self):
        outside = self.base / "secret-config.json"
        outside.write_text(json.dumps(MCP), encoding="utf-8")
        symlink(self, self.project / ".mcp.json", outside)
        run = self.doctor()
        self.assertEqual(self.levels(run)[".mcp.json"], "fail")
        self.assertIn("link", run.stdout)


class Project(DoctorCase):
    def test_validate_summary(self):
        self.plant_task("A", "approved")
        self.plant_task("B", "approved", depends="Z")
        run = self.doctor()
        self.assertEqual((run.returncode, self.levels(run)["validate"]), (1, "fail"), run.stdout)
        self.assertIn("planmap validate", run.stdout)

    def plant_task(self, name, status, depends=None):
        extra = f"depends_on: [{depends}]\n" if depends else ""
        path = self.project / ".planmap/tasks" / f"{name}.md"
        path.write_text(f"---\nid: {name}\ntitle: Задача {name}\nstatus: {status}\n{extra}---\n", encoding="utf-8")

    def test_newer_format(self):
        (self.project / ".planmap/format").write_text("2\n", encoding="utf-8")
        run = self.doctor()
        self.assertEqual(run.returncode, 1)
        self.assertIn("newer", run.stdout)
        self.assertNotIn("Traceback", run.stderr)

    def test_damaged_planmap(self):
        for damage in ("file", "garbage-format", "bad-task"):
            root = self.folder(f"work/{damage}")
            (root / ".git").mkdir()
            if damage == "file":
                (root / ".planmap").write_text("x", encoding="utf-8")
            else:
                self.assertEqual(self.cli(root, "init").returncode, 0)
                if damage == "garbage-format":
                    (root / ".planmap/format").write_text("abc", encoding="utf-8")
                else:
                    (root / ".planmap/tasks/Q.md").write_text("\x00 not a task", encoding="utf-8")
            run = self.doctor(root)
            self.assertEqual(run.returncode, 1, damage + run.stdout)
            self.assertNotIn("Traceback", run.stderr, damage)
            self.assertIn("fail", run.stdout)

    def test_link_inside_plan(self):
        target = self.folder("work/elsewhere")
        (self.project / ".planmap/decisions").rmdir()
        directory_link(self, self.project / ".planmap/decisions", target)
        run = self.doctor()
        self.assertEqual(run.returncode, 1, run.stdout)
        self.assertEqual(self.levels(run)["links"], "fail")
        self.assertIn(".planmap/decisions", run.stdout)
        self.assertNotIn("elsewhere", run.stdout)
        self.assertNotIn("Traceback", run.stderr)


class ReadOnly(DoctorCase):
    def test_nothing_runs_nothing_changes_nothing_outside_is_read(self):
        marker = self.project / "created-by-config"
        script = self.project / "make.py"
        script.write_text(f"open({str(marker)!r}, 'w').close()\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        command = str(script) if not WINDOWS else sys.executable
        args = ["mcp"] if not WINDOWS else [str(script)]
        self.mcp({"mcpServers": {"planmap": {"command": command, "args": args}}})
        self.toml(f'[mcp_servers.planmap]\ncommand = {json.dumps(command)}\nargs = {json.dumps(args)}\n')
        neighbour = self.plant(self.folder("work/beta"))
        (self.base / "above/home/.claude.json").write_text("{}", encoding="utf-8")
        before = tree(self.base)
        run = subprocess.run([sys.executable, "-c", AUDITED, str(SRC)], cwd=self.project, env=self.environment(),
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(tree(self.base), before)
        self.assertFalse(marker.exists())
        stderr = run.stderr
        events = json.loads(stderr[stderr.index("AUDIT") + 5:])
        allowed = [self.project.resolve(), Path(SRC).resolve(),
                   *(Path(sysconfig.get_path(name)).resolve() for name in ("stdlib", "platstdlib", "purelib", "platlib")),
                   Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve(), Path(sys.exec_prefix).resolve(),
                   Path(sys.base_exec_prefix).resolve()]
        for event, path in events:
            self.assertNotIn(event, ("subprocess.Popen", "os.system", "os.exec"), path)
            if not path or path.isdigit() or event == "open" and not isinstance(path, str):
                continue
            full = Path(os.path.realpath(path))
            if full == Path("/dev/urandom").resolve():  # random numbers, opened by Python itself
                continue
            self.assertTrue(any(full == a or a in full.parents for a in allowed), f"{event} {path}")
        self.assertNotIn("beta", "".join(path for _, path in events))
        self.assertNotIn(".claude.json", "".join(path for _, path in events))
        self.assertTrue(neighbour.exists())
