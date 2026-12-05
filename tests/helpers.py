"""Shared test fixtures. All task data here is invented."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from planmap import store  # noqa: E402
from planmap.model import Task  # noqa: E402


class ProjectCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        store.init(self.root)
        self.project = store.Project(self.root)

    def put(self, task_id, **fields):
        """Write a task file directly, bypassing the checks done by operations."""
        fields.setdefault("title", f"Задача {task_id}")
        fields.setdefault("created", "2026-01-01")
        task = Task(id=task_id, **fields)
        self.project.save(task)
        return task


def git(cwd, *args, check=True):
    command = ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
               "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args]
    return subprocess.run(command, cwd=cwd, check=check, capture_output=True, text=True)
