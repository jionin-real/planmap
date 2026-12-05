import datetime as dt
import unittest

from tests.helpers import ProjectCase

from planmap import ops
from planmap.errors import PlanmapError
from planmap.graph import Graph, due_checks
from planmap.model import Check


class GraphCase(ProjectCase):
    def graph(self):
        return Graph(self.project.load())

    def ready_ids(self):
        return [task.id for task in self.graph().ready()]


class ReadinessTest(GraphCase):
    def test_only_done_satisfies_a_dependency(self):
        self.put("A", status="approved")
        self.put("B", status="approved", depends_on=["A"])
        self.assertEqual(self.ready_ids(), ["A"])
        ops.update_task(self.project, "A", status="done")
        self.assertEqual(self.ready_ids(), ["B"])
        ops.update_task(self.project, "A", status="rejected")
        self.assertEqual(self.ready_ids(), [])

    def test_missing_dependency_blocks(self):
        self.put("B", status="approved", depends_on=["GONE"])
        self.assertEqual(self.ready_ids(), [])

    def test_only_approved_is_ready(self):
        for status in ("idea", "in_progress", "done", "deferred", "rejected"):
            self.put(f"T-{status}", status=status)
        self.assertEqual(self.ready_ids(), [])

    def test_children_inherit_dependencies_and_parents_wait(self):
        self.put("BASE", status="approved")
        self.put("EPIC", status="approved", depends_on=["BASE"])
        self.put("KID", status="approved", parent="EPIC")
        self.assertEqual(self.ready_ids(), ["BASE"])
        ops.update_task(self.project, "BASE", status="done")
        self.assertEqual(self.ready_ids(), ["KID"])
        ops.update_task(self.project, "KID", status="done")
        self.assertEqual(self.ready_ids(), ["EPIC"])

    def test_deferred_parent_parks_children(self):
        self.put("EPIC", status="deferred")
        self.put("KID", status="approved", parent="EPIC")
        self.assertEqual(self.ready_ids(), [])

    def test_order_by_roi_then_unblocks_unrated_last(self):
        self.put("LOW", status="approved", value=2, effort="L")
        self.put("HIGH", status="approved", value=5, effort="S")
        self.put("NONE", status="approved")
        self.put("TIE1", status="approved", value=4, effort="M")
        self.put("TIE2", status="approved", value=4, effort="M")
        self.put("W", status="approved", depends_on=["TIE2"])
        self.assertEqual(self.ready_ids(), ["HIGH", "TIE2", "TIE1", "LOW", "NONE"])


class CycleTest(GraphCase):
    def assert_cycle(self, task_id, **fields):
        path = self.project.path_for("task", task_id)
        before = path.read_bytes()
        with self.assertRaisesRegex(PlanmapError, "cycle"):
            ops.update_task(self.project, task_id, **fields)
        self.assertEqual(path.read_bytes(), before)

    def test_direct_and_long_cycles(self):
        self.put("A")
        self.put("B", depends_on=["A"])
        self.put("C", depends_on=["B"])
        self.assert_cycle("A", depends_add=["A"])
        self.assert_cycle("A", depends_add=["B"])
        self.assert_cycle("A", depends_add=["c"])

    def test_parent_cycles(self):
        self.put("P")
        self.put("K", parent="P")
        self.assert_cycle("P", parent="K")
        self.assert_cycle("P", parent="P")

    def test_parent_child_deadlocks(self):
        self.put("P")
        self.put("K", parent="P")
        self.assert_cycle("K", depends_add=["P"])
        self.assert_cycle("P", depends_add=["K"])

    def test_deadlock_between_groups(self):
        self.put("P1")
        self.put("P2")
        self.put("K1", parent="P1")
        self.put("K2", parent="P2", depends_on=["K1"])
        self.assert_cycle("K1", depends_add=["P2"])

    def test_legitimate_structures_are_allowed(self):
        self.put("P")
        self.put("K1", parent="P")
        self.put("K2", parent="P")
        self.put("OTHER")
        ops.update_task(self.project, "K2", depends_add=["K1"])
        ops.update_task(self.project, "OTHER", depends_add=["P"])
        ops.update_task(self.project, "P", depends_add=[])
        self.assertEqual(self.graph().cycles(), [])

    def test_existing_cycle_is_found_and_does_not_block_other_work(self):
        self.put("A", depends_on=["B"])
        self.put("B", depends_on=["A"])
        self.put("C")
        self.put("D")
        self.assertEqual(len(self.graph().cycles()), 1)
        ops.update_task(self.project, "D", depends_add=["C"])
        ops.update_task(self.project, "A", depends_remove=["B"])
        self.assertEqual(self.graph().cycles(), [])


class ChangeTest(GraphCase):
    def test_closed_date_follows_status(self):
        self.put("A")
        task, _ = ops.update_task(self.project, "A", status="done", commit="abc123")
        self.assertEqual((task.closed, task.commit), (dt.date.today().isoformat(), "abc123"))
        task, _ = ops.update_task(self.project, "A", status="approved")
        self.assertIsNone(task.closed)

    def test_second_claim_warns(self):
        self.put("A", status="approved")
        _, first = ops.update_task(self.project, "A", status="in_progress")
        _, second = ops.update_task(self.project, "A", status="in_progress")
        self.assertEqual(first, [])
        self.assertIn("already", second[0])

    def test_description_needs_fresh_rev(self):
        self.put("A", body="первая версия")
        stale = self.project.load().task("A").rev
        ops.update_task(self.project, "A", append="правка из другого чата")
        with self.assertRaisesRegex(PlanmapError, "rev"):
            ops.update_task(self.project, "A", description="затираю", rev=stale)
        with self.assertRaisesRegex(PlanmapError, "rev"):
            ops.update_task(self.project, "A", description="затираю")
        fresh = self.project.load().task("A").rev
        task, _ = ops.update_task(self.project, "A", description="новая", rev=fresh)
        self.assertEqual(task.body, "новая")

    def test_field_updates_from_stale_chats_do_not_clobber(self):
        self.put("A")
        self.put("B")
        self.put("X")
        ops.update_task(self.project, "X", depends_add=["A"], value=5)
        ops.update_task(self.project, "X", depends_add=["B"], effort="s")
        task = self.project.load().task("X")
        self.assertEqual((task.depends_on, task.value, task.effort), (["A", "B"], 5, "S"))

    def test_add_warns_about_similar_titles(self):
        ops.add_task(self.project, "Ленивая загрузка библиотек")
        with self.assertRaises(ops.SimilarTitles) as caught:
            ops.add_task(self.project, "Ленивую загрузку библиотеки")
        self.assertEqual(len(caught.exception.matches), 1)
        ops.add_task(self.project, "Ленивую загрузку библиотеки", force=True)
        ops.add_task(self.project, "Экспорт отчёта в CSV")
        self.assertEqual(len(self.project.load().tasks), 3)

    def test_add_validates_references_and_ids(self):
        ops.add_task(self.project, "Основа", task_id="JS-LIBS")
        with self.assertRaisesRegex(PlanmapError, "never reused"):
            ops.add_task(self.project, "Совсем другое", task_id="js-libs")
        with self.assertRaisesRegex(PlanmapError, "not found"):
            ops.add_task(self.project, "Что-то третье", depends_on=["T-NOPE"])
        task = ops.add_task(self.project, "Четвёртая вещь", parent="js-libs", depends_on=[])
        self.assertEqual(task.parent, "JS-LIBS")

    def test_decision_needs_a_reason(self):
        with self.assertRaises(PlanmapError):
            ops.add_decision(self.project, "Без сторонних библиотек", "")
        decision = ops.add_decision(self.project, "Без сторонних библиотек", "проще ставить")
        self.assertRegex(decision.id, r"^D-")


class DueCheckTest(GraphCase):
    def test_pending_and_due_only(self):
        today = dt.date(2026, 6, 15)
        self.put("A", status="done", checks=[
            Check(due="2026-06-15", do="сегодня"),
            Check(due="2026-06-01", do="давно"),
            Check(due="2026-06-16", do="завтра"),
            Check(due="2026-06-01", do="сделано", status="passed"),
        ])
        self.put("B", status="rejected", checks=[Check(due="2026-01-01", do="неважно")])
        found = due_checks(self.project.load(), today)
        self.assertEqual([(d.number, d.check.do) for d in found], [(2, "давно"), (1, "сегодня")])


if __name__ == "__main__":
    unittest.main()
