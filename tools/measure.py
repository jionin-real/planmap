"""Measure what a chat pays, and compare it with reading the whole plan as one text.

Builds a throwaway project of invented tasks. Counted: the tool definitions and server
instructions, the default answers of `next`, `search` and `overview`, and the text of every
task and decision file (what an ordinary plan.md would be). No tokenizer for Claude is
available offline, so characters are counted exactly and tokens are estimated with two
rates. The test of the exit code is the ratio, by the pessimistic rate; the absolute
numbers are for reference (decision 33).

    python3 tools/measure.py [--tasks 500] [--keep DIR] [--dump FILE]

Exit code 1: the tools cost more than RATIO_LIMIT of the plan text.
"""

import argparse
import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from planmap import server, store  # noqa: E402
from planmap.model import Check, Decision, Task  # noqa: E402

RATIO_LIMIT = 0.20  # descriptions + next + search + overview, against the text of the plan, pessimistic estimate
VERBS = ["Добавить", "Переписать", "Ускорить", "Проверить", "Убрать", "Настроить", "Описать", "Исправить"]
OBJECTS = ["экспорт отчётов", "кэш изображений", "форму входа", "поиск по каталогу", "очередь писем",
           "тёмную тему", "загрузку библиотек", "расчёт скидок", "журнал ошибок", "мобильное меню"]
PLACES = ["в личном кабинете", "для администратора", "на главной странице", "в мобильной версии",
          "при медленной сети", "для новых пользователей", "в еженедельной сводке"]


def sample_id(rng: random.Random, taken: set[str]) -> str:
    """Like store.new_id, but from a seeded generator, so every run builds the same project."""
    while True:
        suffix = "".join(rng.choice(store.ID_ALPHABET) for _ in range(store.ID_LENGTH))
        candidate = f"T-{suffix}"
        if not suffix.isdigit() and candidate.casefold() not in taken:
            return candidate


def build(root: Path, count: int, seed: int = 1) -> None:
    rng = random.Random(seed)
    store.init(root)
    project = store.Project(root)
    ids, taken = [], set()
    for index in range(count):
        task_id = sample_id(rng, taken)
        taken.add(task_id.casefold())
        status = rng.choices(
            ["idea", "approved", "in_progress", "done", "deferred", "rejected"], [20, 30, 3, 37, 6, 4]
        )[0]
        task = Task(
            id=task_id,
            title=f"{rng.choice(VERBS)} {rng.choice(OBJECTS)} {rng.choice(PLACES)} (вариант {index})",
            status=status, value=rng.randint(1, 5), effort=rng.choice("SML"),
            roi_reason="Выдуманная причина для замера", created="2026-01-01",
            body="Выдуманное описание. " * rng.randint(1, 30),
        )
        # The first 20 tasks are groups: no links of their own, so no cycles can form.
        leaves = ids[20:]
        if leaves and rng.random() < 0.4:
            task.depends_on = rng.sample(leaves, min(len(leaves), rng.randint(1, 2)))
        if index >= 20 and rng.random() < 0.3:
            task.parent = rng.choice(ids[:20])
        if status == "done" and rng.random() < 0.1:
            task.checks = [Check(due="2026-01-15", do="Открыть страницу и посмотреть журнал ошибок",
                                 expect="Новых записей об этой функции нет")]
        ids.append(task_id)
        project.save(task, create=True)
    for n in range(30):
        project.save(Decision(id=f"D-{n:03d}A", title=f"Выдуманное решение номер {n}",
                              date="2026-01-02", body="Потому что."), create=True)


def estimate(text: str) -> tuple[int, int]:
    """(typical, pessimistic) token estimates."""
    ascii_chars = sum(ch < "\x80" for ch in text)
    other = len(text) - ascii_chars
    typical = ascii_chars / 4 + other / 2.2
    pessimistic = ascii_chars / 3 + other / 1.2
    return round(typical), round(pessimistic)


def ask(session, name, **arguments) -> str:
    reply = session.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": name, "arguments": arguments}})
    assert not reply["result"]["isError"], reply
    return reply["result"]["content"][0]["text"]


def plan_text(root: Path) -> str:
    """What reading an ordinary plan.md would cost: every task and decision file, claims left out."""
    base = root / ".planmap"
    files = sorted(p for folder in ("tasks", "decisions") for p in (base / folder).glob("*.md"))
    return "\n".join(p.read_text(encoding="utf-8") for p in files)


def tool_rows(root: Path) -> list[tuple[str, str]]:
    """The costs of the tools, one row each. Overview is the last row."""
    session = server.Server(root)
    listing = session.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    return [
        ("tools/list (all 6 tools)", server.encode(listing["result"]["tools"])),
        ("server instructions", server.INSTRUCTIONS),
        ("next (default, limit=10)", ask(session, "next")),
        ("search 'экспорт отчётов' (limit=10)", ask(session, "search", query="экспорт отчётов")),
        ("overview (default, limit=10)", ask(session, "overview")),
    ]


def ratio(rows: list[tuple[str, str]], plan: str) -> tuple[float, float]:
    """Tool texts against the plan text: (typical, pessimistic) estimate, as a share of the plan."""
    tools = [sum(estimate(text)[i] for _, text in rows) for i in (0, 1)]
    whole = estimate(plan)
    return tools[0] / whole[0], tools[1] / whole[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=int, default=500)
    parser.add_argument("--keep", help="build the sample project in this empty directory")
    parser.add_argument("--dump", help="write the measured texts to this file")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):  # a row names a Cyrillic query; a Windows console may not
        sys.stdout.reconfigure(encoding="utf-8")
    with tempfile.TemporaryDirectory() as temp:
        root = Path(args.keep or temp)
        build(root, args.tasks)
        rows = tool_rows(root)
        plan = plan_text(root)
        started = time.monotonic()
        ask(server.Server(root), "next")
        elapsed = time.monotonic() - started
    # Timing differs between runs, so it stays out of the comparable output.
    print(f"One next call: {elapsed:.2f} s", file=sys.stderr)
    print(f"Tasks: {args.tasks}")
    print(f"{'what':40} {'chars':>9} {'non-ASCII':>9} {'tok. typical':>12} {'tok. pessim.':>13}")

    def show(name: str, texts: list[str]) -> None:
        text = "".join(texts)
        typical, pessimistic = (sum(estimate(t)[i] for t in texts) for i in (0, 1))
        print(f"{name:40} {len(text):>9} {sum(ch >= chr(128) for ch in text):>9} "
              f"{typical:>12} {pessimistic:>13}")

    for name, text in rows:
        show(name, [text])
    show("descriptions (tools/list + instructions)", [t for _, t in rows[:2]])
    show("descriptions + next + search", [t for _, t in rows[:4]])
    show("descriptions + next + search + overview", [t for _, t in rows])
    show(f"plan text ({args.tasks} tasks + 30 decisions)", [plan])
    typical, pessimistic = ratio(rows, plan)
    print(f"Ratio to the plan text: {typical:.1%} typical, {pessimistic:.1%} pessimistic "
          f"(limit {RATIO_LIMIT:.0%} by the pessimistic estimate)")
    if args.dump:
        Path(args.dump).write_text("\n\n".join(f"=== {n}\n{t}" for n, t in rows), encoding="utf-8")
    return 0 if pessimistic <= RATIO_LIMIT else 1


if __name__ == "__main__":
    raise SystemExit(main())
