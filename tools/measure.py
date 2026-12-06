"""Measure what a chat pays: tool definitions plus `next` and `search` answers, and `overview` apart.

Builds a throwaway project of invented tasks. No tokenizer for Claude is
available offline, so characters are counted exactly and tokens are estimated
with two rates; the pessimistic one is the figure to compare with the budget.

    python3 tools/measure.py [--tasks 500] [--keep DIR] [--dump FILE]
"""

import argparse
import datetime as dt
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from planmap import server, store  # noqa: E402
from planmap.model import ACTOR_MAX, Check, Claim, Decision, Task  # noqa: E402

BUDGET = 3000
OVERVIEW_BUDGET = 1500  # `overview` by default, counted apart from the 3000
# Marks of the worst case: (assumed, claimed). A mark takes room from the title and its ASCII
# letters cost less than Cyrillic ones, so which variant is worst has to be measured.
VARIANTS = {
    "no marks": (False, False),
    "claimed": (False, True),
    "assumed": (True, False),
    "assumed and claimed": (True, True),
}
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


def worst_case(root: Path, assumed: bool = False, claimed: bool = False,
               working: int = 5) -> list[tuple[str, str]]:
    """Every shown title is longer than the cut-off and entirely Cyrillic.

    On request every task that can carry the mark is assumed, or claimed by
    someone else under the longest allowed name, entirely Cyrillic too.
    """
    store.init(root)
    project = store.Project(root)
    long = "щ" * 200
    # A fixed far future: the claims are in force and every run writes the same files.
    held = Claim("щ" * ACTOR_MAX, dt.datetime(2999, 1, 1, tzinfo=dt.timezone.utc))
    project.save(Task(id="T-ROOT", title=long, status="idea", created="2026-01-01"), create=True)
    for index in range(60):
        status = "in_progress" if index < working else "approved"
        checks = [Check(due="2026-01-02", do=long, expect=long)] if index < working else []
        # Ids sort before the others so that search shows blocked lines.
        waits = ["T-ROOT", "T-B000", "T-B001"] if working <= index < 30 else []
        # Ready tasks (T-A030 on) stay unmarked: an assumed or claimed one would leave the list.
        marked = index < 30
        task = Task(id=f"T-A{index:03d}", title=long, status=status, value=5, effort="M",
                    parent="T-ROOT", depends_on=waits, checks=checks, created="2026-01-01",
                    basis="assumed" if assumed and marked else None)
        project.save(task, create=True)
        if claimed and marked:
            project.save_claim(task.id, held)
    for name in ("T-B000", "T-B001"):
        project.save(Task(id=name, title=long, status="approved", created="2026-01-01"), create=True)
    session = server.Server(root)
    return [("next, longest titles", ask(session, "next")),
            ("search, longest titles", ask(session, "search", query="щ")),
            ("overview, longest titles", ask(session, "overview"))]


def worst_totals(fixed: list[tuple[str, str]]) -> dict[str, int]:
    """Pessimistic estimate per variant: the fixed rows plus its longest answers."""
    totals = {}
    for name, marks in VARIANTS.items():
        with tempfile.TemporaryDirectory() as temp:
            rows = fixed + worst_case(Path(temp), *marks)[:2]
        totals[name] = sum(estimate(text)[1] for _, text in rows)
    return totals


def worst_overviews() -> dict[str, int]:
    """Pessimistic estimate of the longest `overview` (a dozen tasks in progress), per variant of marks."""
    totals = {}
    for name, marks in VARIANTS.items():
        with tempfile.TemporaryDirectory() as temp:
            totals[name] = estimate(worst_case(Path(temp), *marks, working=12)[2][1])[1]
    return totals


def measure_overview(root: Path) -> tuple[str, str]:
    return ("overview (default, limit=10)", ask(server.Server(root), "overview"))


def measure(root: Path) -> list[tuple[str, str]]:
    session = server.Server(root)
    listing = session.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    return [
        ("tools/list (all 6 tools)", server.encode(listing["result"]["tools"])),
        ("server instructions", server.INSTRUCTIONS),
        ("next (default, limit=10)", ask(session, "next")),
        ("search 'экспорт отчётов' (limit=10)", ask(session, "search", query="экспорт отчётов")),
    ]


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
        rows = measure(root)
        overview = measure_overview(root)
        started = dt.datetime.now()
        ask(server.Server(root), "next")
        elapsed = (dt.datetime.now() - started).total_seconds()
    # Timing differs between runs, so it stays out of the comparable output.
    print(f"One next call: {elapsed:.2f} s", file=sys.stderr)
    print(f"Tasks: {args.tasks}")
    print(f"{'what':40} {'chars':>9} {'non-ASCII':>9} {'tok. typical':>12} {'tok. pessim.':>13}")
    totals = [0, 0, 0, 0]
    for name, text in rows:
        values = [len(text), sum(ch >= "\x80" for ch in text), *estimate(text)]
        totals = [a + b for a, b in zip(totals, values)]
        print(f"{name:40} {values[0]:>9} {values[1]:>9} {values[2]:>12} {values[3]:>13}")
    print(f"{'TOTAL':40} {totals[0]:>9} {totals[1]:>9} {totals[2]:>12} {totals[3]:>13}")
    print(f"Budget {BUDGET}: {'fits' if totals[3] <= BUDGET else 'does NOT fit'} by the pessimistic estimate")
    overview_typical = estimate(overview[1])[1]
    print(f"{overview[0]:40} {len(overview[1]):>9} {sum(ch >= chr(128) for ch in overview[1]):>9} "
          f"{estimate(overview[1])[0]:>12} {overview_typical:>13}   (apart from the total)")
    overview_worst = max(worst_overviews().values())
    print(f"Overview budget {OVERVIEW_BUDGET}: {overview_typical} on the sample, {overview_worst} in the worst case")
    variants = worst_totals(rows[:2])
    for name, total in variants.items():
        print(f"  worst case, {name}: {total}")
    top = max(variants.values())
    print(f"Worst case (all texts longer than the cut-off and entirely Cyrillic), maximum of "
          f"{len(variants)} variants: {top} by the pessimistic estimate")
    if args.dump:
        Path(args.dump).write_text("\n\n".join(f"=== {n}\n{t}" for n, t in rows), encoding="utf-8")
    fits = max(totals[3], top) <= BUDGET and max(overview_typical, overview_worst) <= OVERVIEW_BUDGET
    return 0 if fits else 1


if __name__ == "__main__":
    raise SystemExit(main())
