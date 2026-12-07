"""Time the command line on large invented plans of five shapes.

Every shape is built in a temporary directory: `flat` (no relations), `chain` (each task
depends on the one before), `nested` (each task is a child of the one before), `one_dep`
(all depend on the first) and `one_parent` (all are children of the first). Each command
is one run of the program, start included; `update` and `add` come last, as they change
the plan.

    python3 tools/scale.py [--tasks 10000] [--repeat 1] [--src DIR]

`--src` times another copy of the sources, for instance an export of an older version.
Not run by the tests or by CI.
"""

import argparse
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "src"
SHAPES = ("flat", "chain", "nested", "one_dep", "one_parent")
STATUSES = ("idea", "approved", "approved", "in_progress", "done", "done", "deferred", "rejected")


def build(root: Path, shape: str, count: int, model, store) -> list[str]:
    """Write the task files directly: through the operations it would take hours."""
    rng = random.Random(1)
    store.init(root)
    folder = root / ".planmap" / "tasks"
    folder.mkdir(exist_ok=True)
    ids = [f"S-{index:05d}" for index in range(count)]
    for index, task_id in enumerate(ids):
        # Different words, so that `add` does not find every title similar.
        words = " ".join("".join(rng.choices("abcdefghijklmnopqrstuvwxyz", k=7)) for _ in range(3))
        task = model.Task(id=task_id, title=f"Invented {words}", status=STATUSES[index % len(STATUSES)],
                          value=1 + index % 5, effort="SML"[index % 3], created="2026-01-01")
        if task.status in model.CLOSED_STATUSES:
            task.closed = "2026-01-02"
        if index:
            if shape == "chain":
                task.depends_on = [ids[index - 1]]
            elif shape == "nested":
                task.parent = ids[index - 1]
            elif shape == "one_dep":
                task.depends_on = [ids[0]]
            elif shape == "one_parent":
                task.parent = ids[0]
        (folder / f"{task_id}.md").write_text(model.serialize_task(task), encoding="utf-8", newline="\n")
    return ids


def commands(ids: list[str]) -> dict[str, list[str]]:
    last = ids[-1]
    return {
        "next": ["next"],
        "search": ["search", "invented"],
        "search blocked": ["search", "--status", "blocked"],
        "overview": ["overview"],
        "progress": ["overview", "--section", "progress"],
        "get": ["get", last],
        "validate": ["validate"],
        "update": ["update", last, "--status", "approved", "--value", "4"],
        "add": ["add", "Quartz zebra probe of the scale", "--parent", last],
    }


def run(src: Path, root: Path, arguments: list[str]) -> float:
    environment = {**os.environ, "PYTHONPATH": str(src), "PYTHONDONTWRITEBYTECODE": "1"}
    environment.pop("PLANMAP_ACTOR", None)
    start = time.perf_counter()
    done = subprocess.run([sys.executable, "-m", "planmap", *arguments], cwd=root, env=environment,
                          capture_output=True)
    seconds = time.perf_counter() - start
    if done.returncode != 0:
        raise SystemExit(f"{' '.join(arguments)}: exit code {done.returncode}\n"
                         f"{done.stderr.decode(errors='replace')[-2000:]}")
    return seconds


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Time the command line on large invented plans.")
    parser.add_argument("--tasks", type=int, default=10000)
    parser.add_argument("--repeat", type=int, default=1, help="runs of each reading command, the best counts")
    parser.add_argument("--src", type=Path, default=HERE, help="folder that holds the planmap package")
    options = parser.parse_args(argv)
    src = options.src.resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(src))
    from planmap import model, store

    table: dict[str, list[str]] = {}
    for shape in SHAPES:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            ids = build(root, shape, options.tasks, model, store)
            for name, arguments in commands(ids).items():
                repeat = 1 if name in ("update", "add") else options.repeat
                seconds = min(run(src, root, arguments) for _ in range(repeat))
                table.setdefault(name, []).append(f"{seconds:.2f}")
                print(f"{shape} {name}: {seconds:.2f} s", file=sys.stderr, flush=True)
    print(f"Seconds, {options.tasks} tasks, Python {sys.version.split()[0]}, {sys.platform}")
    print("| command | " + " | ".join(SHAPES) + " |")
    print("|---" * (len(SHAPES) + 1) + "|")
    for name, row in table.items():
        print(f"| {name} | " + " | ".join(row) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
