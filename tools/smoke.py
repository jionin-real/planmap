"""Install the package into a clean environment and drive the installed program.

    python3 tools/smoke.py                  # a new virtual environment, pip install of this repository
    python3 tools/smoke.py --program PATH   # an already installed planmap

Everything happens in a temporary directory outside the repository. pip downloads
the build backend named in pyproject.toml. Exit code 0 means every step passed.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
TOOLS = ["next", "search", "get", "add", "update", "overview"]


def run(command, cwd, environment, stdin=b"") -> str:
    done = subprocess.run(command, cwd=cwd, env=environment, input=stdin, capture_output=True, timeout=600)
    out, err = done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")
    print(f"$ {' '.join(map(str, command))}\n{out}{err}", flush=True)
    if done.returncode != 0:
        raise SystemExit(f"failed with code {done.returncode}")
    return out


def install(base: Path, environment) -> Path:
    venv.create(base / "venv", with_pip=True)
    windows = sys.platform == "win32"
    scripts = base / "venv" / ("Scripts" if windows else "bin")
    python = scripts / ("python.exe" if windows else "python")
    probe = ("import sys, traceback, runpy\n"
             "def hook(event, args):\n"
             "    if event == 'import' and args[0].startswith('encodings.cp'):\n"
             "        sys.stderr.write('PROBE import ' + args[0] + '\\n' + ''.join(traceback.format_stack()))\n"
             "sys.addaudithook(hook)\n"
             "sys.argv = ['pip', 'install', '--no-deps', '--disable-pip-version-check', "
             "'--target', sys.argv[1], sys.argv[2]]\n"
             "runpy.run_module('pip', run_name='__main__')\n")
    try:
        run([python, "-c", probe, base / "probe", REPOSITORY], base, environment)
    except SystemExit as error:
        print(f"PROBE plain: {error}", flush=True)
    for extra in ({"PYTHONIOENCODING": "utf-8"}, {"PYTHONUTF8": "1"}):
        try:
            run([python, "-m", "pip", "install", "--disable-pip-version-check", "--target", base / f"t{len(extra)}{list(extra)[0]}",
                 REPOSITORY], base, {**environment, **extra})
            print(f"PROBE {extra}: passed", flush=True)
        except SystemExit as error:
            print(f"PROBE {extra}: {error}", flush=True)
    run([python, "-m", "pip", "install", "-v", "--disable-pip-version-check", REPOSITORY], base, environment)
    return scripts / ("planmap.exe" if windows else "planmap")


def expect(condition, what: str) -> None:
    if not condition:
        raise SystemExit(f"unexpected result: {what}")


def drive(program: Path, project: Path, environment) -> None:
    def planmap(*arguments, stdin=b""):
        return run([program, *arguments], project, environment, stdin)

    planmap("init")
    expect((project / ".planmap" / "format").read_bytes() == b"1\n", "format marker")
    expect(planmap("add", "Выдуманная задача", "--id", "A", "--status", "approved") == "created A\n", "add")
    expect("Выдуманная задача" in planmap("next"), "next shows the task")
    expect("errors: 0" in planmap("validate"), "validate")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-11-25", "clientInfo": {"name": "smoke"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    sent = "".join(json.dumps(message) + "\n" for message in messages).encode("utf-8")
    replies = [json.loads(line) for line in planmap("mcp", stdin=sent).splitlines()]
    expect([reply["id"] for reply in replies] == [1, 2], "two replies")
    expect(replies[0]["result"]["serverInfo"]["name"] == "planmap", "initialize")
    expect([tool["name"] for tool in replies[1]["result"]["tools"]] == TOOLS, "tools/list")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--program", help="installed planmap to drive; omit to install into a new environment")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    environment = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "PLANMAP_ACTOR")}
    environment["PLANMAP_ACTOR"] = "smoke"
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        program = Path(args.program).resolve() if args.program else install(base, environment)
        project = base / "project"
        project.mkdir()
        drive(program, project, environment)
    print("smoke: passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
