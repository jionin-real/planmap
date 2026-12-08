"""Makes the plans of the released versions that tests/test_compat.py reads (decision 48).

    python3 tests/old_plans/make.py v0.1.0 v0.2.0 v0.3.0

Every file is written by the code of that git tag, run in a temporary directory with a
temporary home; all data is invented. The one thing no command can do, a key planmap does
not know, is put into a file by hand and the file is then rewritten by an `update` of the
same tag. Run it once for a new release; ids, dates and journal times differ between runs.

The claim folder is kept as `claims/` beside the project: `.planmap/.gitignore` would hide
it from git where it belongs. The test puts it back.
"""

import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parent.parent

# A command of the tag with its clock set, so that a claim stays in force, or has run out,
# whenever the tests run.
CLOCK = """
import datetime, sys
from planmap import cli, model
model.utc_now = lambda: datetime.datetime({}, 1, 1, tzinfo=datetime.timezone.utc)
sys.exit(cli.main(sys.argv[1:]))
"""

IMPORT = """<!-- planmap-import v1 -->

## task: IMP-1 | Rewrite the tide table printer
status: approved
value: 2
effort: M
check: 2030-03-01 | Print a month | Every day is on the page

Taken from an invented note, with no source.

## decision: DEC-IMP | Heights are stored in centimetres
date: 2026-01-05

Whole numbers are enough for a tide table.
"""


def make(tag: str, base: Path) -> None:
    code, project, home = base / "code", base / "project", base / "home"
    for folder in (code, project, home):
        folder.mkdir()
    archive = subprocess.run(["git", "archive", tag, "src"], cwd=REPOSITORY, check=True, capture_output=True)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as packed:
        packed.extractall(code)
    environment = {"PATH": os.environ["PATH"], "HOME": str(home), "USERPROFILE": str(home),
                   "PYTHONPATH": str(code / "src"), "PYTHONDONTWRITEBYTECODE": "1", "PLANMAP_ACTOR": "mira"}

    def run(*arguments, actor="mira", program=("-m", "planmap")):
        subprocess.run([sys.executable, *program, *arguments], cwd=project, check=True,
                       env={**environment, "PLANMAP_ACTOR": actor}, stdout=subprocess.DEVNULL)

    def add(task_id, title, *options):
        run("add", title, "--id", task_id, "--force", *options)

    waits = tag != "v0.1.0"
    run("init")
    add("GRP", "Harbour almanac", "--status", "approved")
    add("A-DONE", "Read the station list", "--status", "approved", "--parent", "GRP", "--value", "3",
        "--effort", "S", "--roi-reason", "Everything else needs it")
    add("B-READY", "Draw the tide curve", "--status", "approved", "--parent", "GRP", "--depends-on", "A-DONE",
        "--value", "5", "--effort", "M", "--description", "Кривая приливов за сутки.\n\n- одна на станцию",
        "--checks", "2026-01-15", "Open the page of a station", "The curve is there",
        "--checks", "2030-01-01", "Open it on a phone", "")
    add("C-TAKEN", "Export to a calendar", "--status", "approved", "--depends-on", "B-READY")
    add("D-IDEA", "Warn about a spring tide")
    add("E-LATER", "Draw the moon phases", "--status", "deferred")
    add("F-NO", "Send tide tables by fax", "--status", "rejected")
    add("G-WORK", "Choose the colours of the chart", "--status", "approved")
    run("update", "A-DONE", "--status", "done", "--commit", "abc1234",
        "--add-checks", "2026-02-01", "Count the stations", "All are listed")
    run("update", "A-DONE", "--check", "1", "passed")
    run("update", "B-READY", "--add-checks", "2026-02-02", "Print the curve", "It fits a page")
    run("update", "B-READY", "--check", "3", "failed")
    run("add", "Times are shown in the zone of the station", "--kind", "decision", "--id", "DEC-ZONE",
        "--description", "A table in another zone misleads at the pier.")
    if waits:
        run("update", "B-READY", "--waits", "the station sends its new datum")
        add("W-ASK", "Name the almanac", "--status", "approved", "--waits", "a decision of the harbour office")
    (project / "notes.md").write_text(IMPORT, encoding="utf-8", newline="\n")
    run("import", "notes.md", "--write")

    # A key and a comment that planmap does not know, then a rewrite by the same code.
    for name, extra in (("tasks/D-IDEA.md", "# kept by hand\nowner-note: ask the lighthouse\ntags:\n  - sea\n"),
                        ("decisions/DEC-ZONE.md", "reviewed-by: nobody yet\n")):
        path = project / ".planmap" / name
        head, fence, body = path.read_text(encoding="utf-8").partition("\n---\n")
        path.write_text(head + "\n" + extra.rstrip("\n") + fence + body, encoding="utf-8", newline="\n")
    run("update", "D-IDEA", "--value", "2")

    run("update", "C-TAKEN", "--status", "in_progress", "--force", actor="otto",
        program=("-c", CLOCK.format(2099)))
    run("update", "G-WORK", "--status", "in_progress", program=("-c", CLOCK.format(2020)))  # run out

    target = HERE / tag
    shutil.rmtree(target, ignore_errors=True)
    planmap = project / ".planmap"
    shutil.copytree(planmap / "claims", target / "claims")
    shutil.copytree(planmap, target / "project" / ".planmap", ignore=shutil.ignore_patterns("claims", ".lock"))


def main(tags: list[str]) -> int:
    for tag in tags:
        with tempfile.TemporaryDirectory() as temp:
            make(tag, Path(temp).resolve())
        print(f"made {HERE / tag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
