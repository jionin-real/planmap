"""Import tests. Every plan here is invented."""

import contextlib
import io
import unittest

from tests.helpers import ProjectCase

from planmap import importer, sources
from planmap.cli import main
from planmap.validate import validate

CONVERTED = """<!-- planmap-import v1 -->

## task: JS-LIBS | Подключаемые библиотеки
status: approved
source: 3

## task: T-104 | Ленивая загрузка графиков
status: done
parent: JS-LIBS
value: 4
effort: S
roi_reason: Быстрее первый экран
created: 2026-01-10
closed: 2026-02-01
commit: abc1234
check: 2026-03-01 | Открыть главную | Графики появляются | pending
source: 4-5

Описание первой строкой.

## Подзаголовок внутри описания

```
## task: fake | это пример в блоке кода
```

## task: @cache | Кэш ответов
depends_on: T-104
priority: высокий
source: 6

## task: new | Экспорт отчётов
depends_on: @cache

## decision: D-1 | Без внешних сервисов
date: 2026-01-05

Приложение должно работать без сети.
"""

PLAIN = """# Выдуманный план

Вступительный абзац, это не задача.

## Первая часть
- [x] T-1: Каркас проекта
  с пояснением на второй строке
- [ ] JS-LIBS — Библиотеки
    - [ ] Графики
    - Таблицы
1. [~] Странная отметка
- UTF-8 в именах файлов

| ID | Задача | Статус | Польза | Размер | Зависит от | Кто |
|----|--------|--------|--------|--------|------------|-----|
| T-7 | Экспорт | готово | 3 | m | T-1 | Аня |
| T-8 | Импорт \\| разбор | в работе | | | T-1, T-7 | |
| T-9 | | идея | | | | |

| Колонка А | Колонка Б |
|-----------|-----------|
| 1 | 2 |
"""


def named(case, text):
    """A checker with one named source, 'original.md' of the project."""
    path = case.root / "original.md"
    path.write_text(text, encoding="utf-8")
    return sources.Checker(case.root, [sources.read(case.root, str(path))])


NUMBERED = "".join(f"строка {n}\n" for n in range(1, 8))  # for the bare numbers of CONVERTED


class IntermediateTest(ProjectCase):
    def plan(self, text):
        return importer.plan(importer.parse(text), self.project.load())

    def test_full_record(self):
        parsed = importer.parse(CONVERTED)
        result = importer.write(self.project, parsed, False, named(self, NUMBERED))
        self.assertEqual(result.invalid, [])
        self.assertEqual(len(result.ready), 5)
        self.assertEqual(parsed.unrecognized, [])
        snapshot = self.project.load()
        task = snapshot.task("T-104")
        self.assertEqual(
            (task.status, task.parent, task.value, task.effort, task.created, task.closed, task.commit),
            ("done", "JS-LIBS", 4, "S", "2026-01-10", "2026-02-01", "abc1234"))
        self.assertEqual(task.checks[0].expect, "Графики появляются")
        self.assertIn("## task: fake", task.body)
        self.assertIn("## Подзаголовок", task.body)
        cache = next(t for t in snapshot.tasks.values() if t.title == "Кэш ответов")
        export = next(t for t in snapshot.tasks.values() if t.title == "Экспорт отчётов")
        self.assertRegex(cache.id, r"^T-")
        self.assertEqual(export.depends_on, [cache.id])
        self.assertIn("priority: высокий", cache.body)
        self.assertEqual(snapshot.decisions["d-1"].body, "Приложение должно работать без сети.")
        self.assertEqual(validate(self.project)[1], [])
        self.assertEqual(len(parsed.notes), 2)

    def test_preview_writes_nothing(self):
        self.plan(CONVERTED)
        self.assertEqual(self.project.load().names, set())

    def test_second_run_is_idempotent_and_never_overwrites(self):
        checker = named(self, NUMBERED)
        importer.write(self.project, importer.parse(CONVERTED), False, checker)
        (self.root / ".planmap/tasks/T-104.md").write_text(
            "---\nid: T-104\ntitle: изменено руками\nstatus: idea\n---\n", encoding="utf-8")
        result = importer.write(self.project, importer.parse(CONVERTED), False, checker)
        self.assertEqual((len(result.ready), len(result.skipped)), (0, 5))
        self.assertEqual(self.project.load().task("T-104").title, "изменено руками")

    def test_errors_block_writing_unless_asked(self):
        text = """<!-- planmap-import v1 -->
лишняя строка до первой записи
## task: A | Хорошая
## task: B | Плохой статус
status: когда-нибудь
## task: C | Зависит от плохой
depends_on: B
## task: D | Нет такой зависимости
depends_on: ZZZ
## task: E | Цикл раз
depends_on: F
## task: F | Цикл два
depends_on: E
## task: G | Дубль
## task: g | Дубль другой
## task: без разделителя
## decision: new | Без объяснения
date: 2026-01-01
"""
        parsed = importer.parse(text)
        result = importer.write(self.project, parsed, skip_invalid=False)
        self.assertEqual(self.project.load().names, set())
        self.assertEqual([e.given_id for e in result.ready], ["A"])
        self.assertEqual(len(result.invalid), 8)
        self.assertEqual(len(parsed.unrecognized), 2)
        report = importer.report(result, False)
        for fragment in ("когда-нибудь", "ZZZ", "cycle", "more than once", "will not be imported",
                         "лишняя строка", "без разделителя"):
            self.assertIn(fragment, report)
        importer.write(self.project, importer.parse(text), skip_invalid=True)
        self.assertEqual(list(self.project.load().tasks), ["a"])

    def test_unknown_field_does_not_swallow_the_next_ones(self):
        result = self.plan("<!-- planmap-import v1 -->\n## task: A | a\n"
                           "приоритет: 1\nstatus: done\n")
        self.assertEqual(result.ready[0].record.status, "done")
        self.assertIn("приоритет: 1", result.ready[0].record.body)

    def test_field_after_plain_text_is_an_error_not_silence(self):
        result = self.plan("<!-- planmap-import v1 -->\n## task: A | a\n"
                           "просто текст\nstatus: done\n")
        self.assertIn("blank line", result.invalid[0].errors[0])

    def test_unclosed_code_block_is_an_error(self):
        result = self.plan("<!-- planmap-import v1 -->\n## task: A | a\n\n```\n## task: B | b\n")
        self.assertIn("never closed", result.invalid[0].errors[0])

    def test_cycle_through_existing_tasks(self):
        self.put("OLD", depends_on=["NEW1"])
        result = self.plan("<!-- planmap-import v1 -->\n## task: NEW1 | новая\ndepends_on: OLD\n")
        self.assertIn("cycle", result.invalid[0].errors[0])


class PlainTest(ProjectCase):
    def test_lists_and_tables(self):
        parsed = importer.parse(PLAIN)
        result = importer.write(self.project, parsed, False)
        self.assertEqual(result.invalid, [], [e.errors for e in result.invalid])
        tasks = {t.title: t for t in self.project.load().tasks.values()}
        self.assertEqual(len(tasks), 8)
        self.assertEqual((tasks["Каркас проекта"].id, tasks["Каркас проекта"].status), ("T-1", "done"))
        self.assertEqual(tasks["Каркас проекта"].body, "с пояснением на второй строке")
        self.assertEqual(tasks["Графики"].parent, "JS-LIBS")
        self.assertEqual(tasks["Таблицы"].parent, "JS-LIBS")
        self.assertEqual(tasks["Странная отметка"].status, "idea")
        self.assertIn("[~]", tasks["Странная отметка"].body)
        self.assertIn("UTF-8 в именах файлов", tasks)
        export = tasks["Экспорт"]
        self.assertEqual((export.status, export.value, export.effort, export.depends_on),
                         ("done", 3, "M", ["T-1"]))
        self.assertEqual(export.body, "Кто: Аня")
        self.assertEqual(tasks["Импорт | разбор"].depends_on, ["T-1", "T-7"])

    def test_every_line_is_accounted_for(self):
        parsed = importer.parse(PLAIN)
        lines = PLAIN.split("\n")
        listed = {n for n, _ in parsed.unrecognized}
        for expected in ("# Выдуманный план", "Вступительный абзац", "## Первая часть",
                         "| T-9 |", "Колонка А", "| 1 | 2 |"):
            number = next(n for n, line in enumerate(lines, 1) if expected in line)
            self.assertIn(number, listed, expected)
        stored = " ".join(" ".join([e.title, *e.body, e.given_id or "", *e.fields.values()])
                          for e in parsed.entries)
        reported = " ".join(text for _, text in parsed.unrecognized)
        for number, line in enumerate(lines, 1):
            words = [w for w in line.split() if w.isalpha() and len(w) > 4]
            if words and "Задача" not in line:  # table header
                self.assertTrue(number in listed or all(w in stored + reported for w in words), line)

    def test_nothing_to_import_lists_everything(self):
        parsed = importer.parse("Просто текст.\nЕщё текст.\n```\n- не задача\n```\n")
        self.assertEqual(parsed.entries, [])
        self.assertEqual(len(parsed.unrecognized), 5)


class ReconcileTest(ProjectCase):
    ORIGINAL = """# Старый план
Тут свободный текст.
Сначала JS-LIBS и всё вокруг библиотек,
потом T-104: графики грузим лениво,
это уже сделано.
Ещё нужен кэш.
Не забыть T-999 про печать.
- [ ] Экспорт отчётов
- [ ] Потерянный пункт про уведомления
"""

    def reconcile(self, converted, original):
        checker = named(self, original)
        result = importer.plan(importer.parse(converted), self.project.load(), checker)
        # Every word shaped like a numbered id counts: the original marks none.
        recon, = importer.reconcile(result, self.project.load(), checker, importer.DEFAULT_ID_PATTERN)
        return result, recon

    def test_report_shows_what_is_missing(self):
        result, recon = self.reconcile(CONVERTED, self.ORIGINAL)
        self.assertEqual((recon.ids_total, recon.ids_missing), (2, [(7, "T-999")]))
        self.assertEqual(recon.items_total, 2)
        self.assertEqual(recon.items_missing, [(9, "Потерянный пункт про уведомления")])
        self.assertEqual([n for n, _ in recon.lines_uncovered], [2, 7, 8, 9])
        text = importer.report(result, False, [recon])
        self.assertIn("missing: 1", text)
        self.assertIn("T-999", text)

    def test_invalid_entries_count_as_missing(self):
        converted = "<!-- planmap-import v1 -->\n## task: T-5 | x\nstatus: wat\n"
        result, recon = self.reconcile(converted, "T-5 сделать x")
        self.assertEqual(len(recon.ids_missing), 1)
        self.assertIsNone(recon.lines_total)
        self.assertIn("impossible", importer.report(result, False, [recon]))


class CommandTest(ProjectCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main([*args, "--root", str(self.root)])
        return code, out.getvalue()

    def test_preview_then_write_then_validate(self):
        source = self.root / "plan.md"
        source.write_text(CONVERTED, encoding="utf-8")
        original = self.root / "original.md"
        original.write_text(NUMBERED, encoding="utf-8")
        code, out = self.run_cli("import", str(source), "--source", str(original))
        self.assertEqual(code, 0, out)
        self.assertIn("preview", out)
        self.assertEqual(self.project.load().names, set())
        code, out = self.run_cli("import", str(source), "--source", str(original), "--write")
        self.assertIn("Files written: 5", out)
        code, out = self.run_cli("validate")
        self.assertEqual(code, 0, out)

    def test_validate_reports_damage(self):
        self.put("A", depends_on=["B"])
        self.put("B", depends_on=["A"])
        self.put("C", depends_on=["GONE"], parent="NOPE")
        (self.root / ".planmap/tasks/X.md").write_text("<<<<<<< a\n>>>>>>> b\n", encoding="utf-8")
        (self.root / ".planmap/notes.txt").write_text("x", encoding="utf-8")
        code, out = self.run_cli("validate")
        self.assertEqual(code, 1)
        for fragment in ("cycle: ", "GONE", "NOPE", "conflict markers", "notes.txt", "errors: 4"):
            self.assertIn(fragment, out)


if __name__ == "__main__":
    unittest.main()
