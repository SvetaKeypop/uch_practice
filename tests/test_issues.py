import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from algorithms.fifo import plan_fifo
from db import queries
from db.connection import connect
from db.init_db import create_database
from services import issues
from services.stock_operations import receive_stock, transfer_stock


class IssueTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = create_database(directory / "test.sqlite3", kind="demo-before-issue")
        self.connection = self.enterContext(closing(connect(self.path)))

    def stock(self):
        return tuple(queries.stock_by_depositor(self.connection, owner, "F-10") for owner in (1, 2))

    def issue_documents(self):
        return self.connection.execute(
            "SELECT document_id, status, recipient_verified_at FROM warehouse_document WHERE document_type = 'issue'",
        ).fetchall()

    def register(self, **overrides):
        fields = dict(number="Р-02", depositor_id=1, contract_id=101, sku="F-10", quantity_units=8, recipient="Получатель А")
        return issues.register_request(self.connection, **(fields | overrides))

    def test_disputed_position_is_held_for_other_requests_and_transfers_until_recount(self):
        second = self.register(quantity_units=14)
        old_plan = issues.preview_issue(self.connection, second)
        issues.confirm_issue(self.connection, issues.preview_issue(self.connection, 1),
                             observed_units=(8, 1), recipient_verified=False, discrepancy_reason="Недобор")
        result = issues.confirm_issue(self.connection, old_plan, observed_units=(8, 4, 2), recipient_verified=True)
        self.assertEqual((result.preview.status, result.preview.available_units), ("insufficient_stock", 13))
        self.assertEqual(self.stock(), (17, 20))
        self.assertEqual(self.issue_documents(), [])
        available = queries.inventory(self.connection, available_only=True)
        self.assertEqual({(r["lot_id"], r["cell_id"]) for r in available}, {(10, 1), (20, 3), (30, 1)})
        for source, target in [(1, 2), (2, 1)]:
            with self.assertRaisesRegex(ValueError, "пересчёте"):
                transfer_stock(self.connection, number="М-02", lot_id=10, source_cell_id=source,
                               target_cell_id=target, quantity_units=1)
        review, = queries.picking_discrepancies(self.connection, 1)
        issues.finish_pick_review(self.connection, 1, (review["discrepancy_id"],))
        self.assertEqual(issues.preview_issue(self.connection, second), old_plan)
        transfer_stock(self.connection, number="М-02", lot_id=10, source_cell_id=2, target_cell_id=1, quantity_units=1)
        self.assertEqual(self.stock(), (17, 20))

    def test_contract_validation_shortage_and_tampered_pick_list(self):
        with self.assertRaisesRegex(ValueError, "Договор не принадлежит"):
            self.register(contract_id=201)
        reference = issues.preview_issue(self.connection, 1)
        changed = replace(reference, lines=(replace(reference.lines[0], lot_id=30), reference.lines[1]))
        result = issues.confirm_issue(self.connection, changed, observed_units=(8, 2), recipient_verified=True)
        self.assertTrue(result.plan_changed)
        self.assertEqual(result.preview, reference)
        self.assertEqual(self.stock(), (17, 20))
        self.assertEqual(self.issue_documents(), [])
        issues.confirm_issue(self.connection, reference, observed_units=(8, 2), recipient_verified=True)
        self.connection.execute("INSERT INTO contract VALUES (102, 1, 'А-02', '2026-11-01')")
        receive_stock(self.connection, number="П-40", depositor_id=1, contract_id=102, sku="F-10", lot_code="40",
                      received_at="2026-11-26T07:05:00Z", cell_id=1, expected_units=5, actual_units=5,
                      inspection_status="accepted")
        before = tuple(queries.stock_by_contract(self.connection, contract_id, "F-10") for contract_id in (101, 102))
        self.assertEqual(before, (7, 5))
        request_id = self.register()
        self.assertEqual(self.register(), request_id)
        with self.assertRaisesRegex(ValueError, "другими данными"):
            self.register(recipient="Другой получатель")
        result = issues.preview_issue(self.connection, request_id)
        self.assertEqual((result.status, result.requested_units, result.available_units, result.missing_units),
                         ("insufficient_stock", 8, 7, 1))
        self.assertEqual(self.stock(), (12, 20))
        self.assertEqual(tuple(queries.stock_by_contract(self.connection, contract_id, "F-10")
                               for contract_id in (101, 102)), before)

    def test_competing_orders_cannot_both_issue_the_same_last_stock(self):
        first = self.register(number="Р-02", quantity_units=17)
        second = self.register(number="Р-03", quantity_units=17)
        plans = [issues.preview_issue(self.connection, request_id) for request_id in (first, second)]
        self.assertEqual(self.stock(), (17, 20))
        barrier = Barrier(2, timeout=5)

        def confirm(plan):
            with closing(connect(self.path)) as connection:
                barrier.wait()
                return issues.confirm_issue(connection, plan, observed_units=(8, 4, 5), recipient_verified=True).preview

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(confirm, plans))
        self.assertCountEqual([result.status for result in results], ["fulfilled", "insufficient_stock"])
        shortage = next(result for result in results if result.status == "insufficient_stock")
        self.assertEqual((shortage.available_units, shortage.missing_units), (0, 17))
        self.assertEqual(self.stock(), (0, 20))
        self.assertEqual(len(self.issue_documents()), 1)

    def test_failure_on_second_stock_movement_rolls_back_document_and_first_movement(self):
        expected = issues.preview_issue(self.connection, 1)
        self.connection.execute(
            """CREATE TEMP TRIGGER issue_failure BEFORE INSERT ON stock_movement
               WHEN NEW.direction = 'out' AND EXISTS (
                   SELECT 1 FROM stock_movement WHERE document_id = NEW.document_id AND direction = 'out'
               )
               BEGIN SELECT RAISE(ABORT, 'failed after first issue movement'); END""",
        )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "after first issue movement"):
            issues.confirm_issue(self.connection, expected, observed_units=(8, 2), recipient_verified=True)
        self.assertEqual(self.stock(), (17, 20))
        self.assertEqual(self.issue_documents(), [])
        self.assertEqual(self.connection.execute("SELECT count(*) FROM stock_movement").fetchone()[0], 5)
        self.assertEqual(queries.request_reconciliation(self.connection, 1)["request_status"], "open")

    def test_legacy_posted_issue_returns_its_document(self):
        path = create_database(self.path.with_name("legacy.sqlite3"), kind="demo")
        with closing(connect(path)) as connection:
            previous = issues.preview_issue(connection, 1)
            result = issues.confirm_issue(connection, previous, observed_units=(), recipient_verified=False)
            self.assertEqual((result.preview.status, result.preview.document_id, result.preview.document_number),
                             ("fulfilled", 50, "В-01"))
            self.assertEqual(queries.stock_by_depositor(connection, 1, "F-10"), 7)

    def test_equal_receipt_times_are_ordered_by_numeric_id_and_zero_is_rejected(self):
        self.connection.execute("INSERT INTO product (sku, name) VALUES ('F-TIE', 'Одинаковое время')")
        at = "2026-11-26T07:00:00Z"
        for number, label, cell in (("П-40", "90", 3), ("П-41", "01", 1)):
            receive_stock(self.connection, number=number, depositor_id=1, contract_id=101, sku="F-TIE", lot_code=label,
                          received_at=at, cell_id=cell, expected_units=1, actual_units=1, inspection_status="accepted")
        request_id = self.register(sku="F-TIE", quantity_units=2)
        stock, request = queries.load_fifo_input(self.connection, request_id)
        expected = {"status": "ok", "lines": [{"lot_id": 31, "cell_id": 3, "quantity_units": 1},
                                             {"lot_id": 32, "cell_id": 1, "quantity_units": 1}]}
        self.assertEqual(plan_fifo(stock, request), expected)
        plan = issues.preview_issue(self.connection, request_id)
        self.assertEqual([(line.lot_code, line.cell_code) for line in plan.lines], [("90", "Я03"), ("01", "Я01")])
        self.assertEqual(plan_fifo(stock, {**request, "quantity_units": 0}), {"status": "invalid_quantity"})
        with self.assertRaisesRegex(ValueError, "целое число от 1"):
            self.register(number="Р-00", sku="F-TIE", quantity_units=0)
        self.assertIsNone(self.connection.execute("SELECT 1 FROM release_request WHERE request_number = 'Р-00'").fetchone())
        self.assertEqual(self.issue_documents(), [])


@unittest.skipUnless(find_spec("streamlit"), "Install requirements.txt to run Streamlit tests")
class IssueScreenTests(unittest.TestCase):
    def setUp(self):
        from streamlit.testing.v1 import AppTest

        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = create_database(directory / "demo-before-issue.sqlite3", kind="demo-before-issue")
        self.connection = self.enterContext(closing(connect(self.path)))
        self.enterContext(patch.dict("os.environ", WAREHOUSE_DB_PATH=str(self.path)))
        self.open_app = lambda: AppTest.from_file("app.py", default_timeout=15).run()
        self.app = self.open_app()
        self.assertEqual(self.app.radio(key="page").value, "Заявки на выдачу")
        self.assertEqual(self.app.button(key="open_issue_1").label, "Открыть для отбора")
        self.app.button(key="open_issue_1").click().run()
        self.assertFalse(self.app.exception)

    def click(self, label):
        next(button for button in self.app.button if button.label == label).click().run()
        self.assertFalse(self.app.exception)

    def stock(self):
        return tuple(queries.stock_by_depositor(self.connection, owner, "F-10") for owner in (1, 2))

    def observed_fields(self):
        return [field for field in self.app.number_input if field.label.endswith("Собрано, шт.")]

    def set_observed(self, *quantities):
        for widget, quantity in zip(self.observed_fields(), quantities, strict=True):
            widget.set_value(quantity)

    def verify_recipient(self):
        next(field for field in self.app.checkbox if field.label == "Получатель по распоряжению сверён").check()

    def register_in_app(self, number, quantity):
        self.app.text_input(key="issue_request_number").set_value(number)
        self.app.text_input(key="issue_recipient").set_value("Получатель А")
        self.app.number_input(key="issue_requested_units").set_value(quantity)
        self.click("Сохранить распоряжение")

    def test_reference_sequence_matches_core_database_and_screen_with_unposted_draft(self):
        def read_ui_plan():
            return self.app.dataframe[0].value[["Партия", "Ячейка", "К выдаче, шт."]].values.tolist()

        def save_stock():
            return [(row["depositor_id"], row["lot_code"], row["label_code"], row["quantity_units"])
                    for row in queries.inventory(self.connection)]

        initial_rows = [(1, "10", "Я01", 8), (1, "10", "Я02", 4), (1, "20", "Я03", 5), (2, "30", "Я01", 20)]
        final_rows = [(1, "10", "Я02", 2), (1, "20", "Я03", 5), (2, "30", "Я01", 20)]
        self.assertEqual(save_stock(), initial_rows)
        self.assertEqual(self.stock(), (17, 20))
        self.assertEqual(self.connection.execute("SELECT count(*) FROM stock_movement").fetchone()[0], 5)
        self.assertEqual(plan_fifo(*queries.load_fifo_input(self.connection, 1)), {"status": "ok", "lines": [
            {"lot_id": 10, "cell_id": 1, "quantity_units": 8}, {"lot_id": 10, "cell_id": 2, "quantity_units": 2},
        ]})
        self.click("Подобрать FIFO")
        self.assertEqual(read_ui_plan(), [["10", "Я01", 8], ["10", "Я02", 2]])
        self.assertEqual(save_stock(), initial_rows)
        self.set_observed(8, 2)
        self.verify_recipient()
        self.click("Провести выдачу")
        self.assertEqual(save_stock(), final_rows)
        self.assertEqual(self.stock(), (7, 20))

        self.app = self.open_app()
        self.register_in_app("Р-02", 8)
        self.assertEqual(plan_fifo(*queries.load_fifo_input(self.connection, 2)),
                         {"status": "insufficient_stock", "available_units": 7, "missing_units": 1})
        self.click("Подобрать FIFO")
        self.assertEqual([item.value for item in self.app.error], ["Запрошено 8 шт., доступно 7 шт., не хватает 1 шт."])
        self.assertEqual(save_stock(), final_rows)

        self.click("К списку заявок")
        self.register_in_app("Р-03", 4)
        expected = {"status": "ok", "lines": [{"lot_id": 10, "cell_id": 2, "quantity_units": 2},
                                             {"lot_id": 20, "cell_id": 3, "quantity_units": 2}]}
        self.assertEqual(plan_fifo(*queries.load_fifo_input(self.connection, 3)), expected)
        self.click("Подобрать FIFO")
        self.assertEqual(read_ui_plan(), [["10", "Я02", 2], ["20", "Я03", 2]])
        self.assertEqual(save_stock(), final_rows)

        draft = self.connection.execute(
            """INSERT INTO warehouse_document (document_number, document_type, created_at, request_id)
               VALUES ('В-ЧЕРНОВИК', 'issue', '2026-11-26T09:00:00Z', 3)""",
        ).lastrowid
        self.connection.executemany(
            """INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units)
               VALUES (?, ?, ?, 'out', 2)""", [(draft, 10, 2), (draft, 20, 3)],
        )
        self.assertEqual(queries.request_reconciliation(self.connection, 3)["issued_units"], 0)
        self.assertEqual(plan_fifo(*queries.load_fifo_input(self.connection, 3)), expected)
        self.assertEqual(save_stock(), final_rows)
        ledger = self.connection.execute(
            """SELECT p.name, l.lot_code, s.label_code,
                      sum(CASE m.direction WHEN 'in' THEN m.quantity_units ELSE -m.quantity_units END) AS balance
               FROM stock_movement AS m JOIN warehouse_document AS d USING (document_id)
               JOIN lot AS l USING (lot_id) JOIN contract AS c USING (contract_id)
               JOIN depositor AS p USING (depositor_id) JOIN storage_cell AS s USING (cell_id)
               WHERE d.status = 'posted' GROUP BY p.name, l.lot_id, s.cell_id HAVING balance <> 0
               ORDER BY p.name, l.lot_id, s.cell_id""",
        ).fetchall()
        self.app.radio(key="page").set_value("Остатки и движения").run()
        visible = self.app.dataframe[0].value[["Поклажедатель", "Партия", "Ячейка", "Остаток, шт."]].values.tolist()
        self.assertEqual(visible, [list(row) for row in ledger])
        self.assertEqual(visible, [["Поклажедатель А", "10", "Я02", 2], ["Поклажедатель А", "20", "Я03", 5],
                                   ["Поклажедатель Б", "30", "Я01", 20]])
        self.assertEqual(self.app.metric[0].value, "27")
        self.assertEqual(self.connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(self.connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_success_duplicate_and_shortage_in_reference_scenario(self):
        self.assertEqual(self.stock(), (17, 20))
        self.click("Подобрать FIFO")
        self.assertEqual(self.app.dataframe[0].value.values.tolist(),
                         [["10", "2026-11-26T06:00:00Z", "Я01", 8], ["10", "2026-11-26T06:00:00Z", "Я02", 2]])
        self.assertEqual(self.stock(), (17, 20))
        expected = issues.preview_issue(self.connection, 1)
        self.set_observed(8, 2)
        self.click("Провести выдачу")
        self.assertEqual([item.value for item in self.app.error], ["Подтвердите сверку получателя по распоряжению."])
        self.assertEqual(self.stock(), (17, 20))
        self.verify_recipient()
        self.click("Провести выдачу")
        self.assertEqual([item.value for item in self.app.success], ["Выдача В-01 проведена. Выдано 10 шт."])
        self.assertEqual(self.stock(), (7, 20))
        self.assertEqual([(row["lot_code"], row["label_code"], row["quantity_units"])
                          for row in queries.stock_breakdown(self.connection, 1, "F-10")],
                         [("10", "Я02", 2), ("20", "Я03", 5)])
        ledger = self.connection.execute("SELECT * FROM stock_movement ORDER BY movement_id").fetchall()
        repeated = issues.confirm_issue(self.connection, expected, observed_units=(8, 2), recipient_verified=True)
        entry = queries.request_reconciliation(self.connection, 1)
        self.assertEqual(repeated.preview.document_id, entry["document_id"])
        self.assertIsNotNone(entry["recipient_verified_at"])
        self.assertEqual(self.connection.execute("SELECT * FROM stock_movement ORDER BY movement_id").fetchall(), ledger)

        self.app = self.open_app()
        self.assertEqual(self.app.radio(key="page").value, "Заявки на выдачу")
        self.assertEqual(self.app.button(key="open_issue_1").label, "Открыть выдачу")
        self.app.button(key="open_issue_1").click().run()
        self.assertEqual([item.value for item in self.app.success], ["Выдача В-01 проведена. Выдано 10 шт."])
        self.app.selectbox(key="issued_row_1").set_value(0).run()
        self.app.segmented_control(key="issued_documents_1_0").set_value("contract").run()
        self.assertIn("Договор А-01", [item.value for item in self.app.subheader])
        self.assertIn("Дата договора: 2026-11-01", [item.value for item in self.app.text])
        self.app.segmented_control(key="issued_documents_1_0").set_value("receipt").run()
        self.assertIn("Приёмка П-10", [item.value for item in self.app.subheader])
        self.assertEqual(self.app.dataframe[-1].value.values.tolist(), [["Я01", "Основная · Р01 · ярус 1 · позиция 01", 12]])
        self.click("К списку заявок")
        self.register_in_app("Р-02", 8)
        self.assertIn("Распоряжение Р-02", [item.value for item in self.app.subheader])
        self.click("Подобрать FIFO")
        self.assertEqual([item.value for item in self.app.error], ["Запрошено 8 шт., доступно 7 шт., не хватает 1 шт."])
        self.assertFalse(any(button.label == "Провести выдачу" for button in self.app.button))
        self.assertEqual(self.stock(), (7, 20))
        self.assertEqual(queries.request_reconciliation(self.connection, 2)["issued_units"], 0)
        self.connection.execute("INSERT INTO contract VALUES (102, 1, 'А-02', '2026-11-01')")
        receive_stock(self.connection, number="П-40", depositor_id=1, contract_id=102, sku="F-10", lot_code="40",
                      received_at="2026-11-26T07:05:00Z", cell_id=1, expected_units=5, actual_units=5,
                      inspection_status="accepted")
        self.click("Открыть остатки")
        self.assertEqual(self.app.radio(key="page").value, "Остатки и движения")
        self.assertEqual(self.app.selectbox(key="stock_depositor").value, 1)
        self.assertEqual(self.app.selectbox(key="stock_sku").value, "F-10")
        self.assertEqual(self.app.selectbox(key="stock_contract").value, 101)
        self.assertEqual(self.app.metric[0].value, "7")
        self.assertEqual(set(self.app.dataframe[0].value["Договор"]), {"А-01"})
        self.app.selectbox(key="stock_contract").set_value(None).run()
        self.assertEqual(self.app.metric[0].value, "12")
        self.app.selectbox(key="stock_contract").set_value(102).run()
        self.app.selectbox(key="stock_depositor").set_value(2).run()
        self.assertIsNone(self.app.selectbox(key="stock_contract").value)
        self.assertEqual(self.app.metric[0].value, "20")

    def test_long_product_name_and_combined_inventory_filters_show_lot_history(self):
        name = ("Фильтр F-10 — запасной комплект для промышленного оборудования с усиленной рамкой и сменным модулем " * 3).strip()
        self.connection.execute("UPDATE product SET name = ? WHERE sku = 'F-10'", (name,))
        self.app.run()
        self.assertIn(f"F-10 · {name}", [item.value for item in self.app.text])
        self.app.radio(key="page").set_value("Остатки и движения").run()
        self.app.selectbox(key="stock_depositor").set_value(1)
        self.app.selectbox(key="stock_sku").set_value("F-10")
        self.app.selectbox(key="stock_cell").set_value(2).run()
        rows = self.app.dataframe[0].value
        self.assertEqual(rows[["Партия", "Ячейка", "Остаток, шт."]].values.tolist(), [["10", "Я02", 4]])
        self.assertEqual(rows["Товар"].tolist(), [name])
        self.app.selectbox(key="stock_history").set_value((10, 2)).run()
        self.assertIn("История партии 10", [item.value for item in self.app.subheader])
        self.assertEqual(self.app.dataframe[1].value[["Документ", "Ячейка", "Количество, шт."]].values.tolist(),
                         [["П-10", "Я01", 12], ["М-01", "Я01", 4], ["М-01", "Я02", 4]])

    def test_short_pick_saved_for_recount_then_requires_fresh_confirmation(self):
        self.click("Подобрать FIFO")
        original = issues.preview_issue(self.connection, 1)
        self.set_observed(8, 1)
        self.click("Провести выдачу")
        self.assertEqual([item.value for item in self.app.error], ["Заполните поле «Причина недобора»."])
        next(field for field in self.app.text_input if field.label == "Причина недобора").set_value("Найдена одна штука")
        self.click("Провести выдачу")
        self.assertTrue(any("Требуется пересчёт" in item.value for item in self.app.warning))
        self.assertEqual(self.stock(), (17, 20))
        discrepancy, = queries.picking_discrepancies(self.connection, 1)
        self.assertEqual((discrepancy["lot_id"], discrepancy["cell_id"], discrepancy["reference_quantity_units"],
                          discrepancy["observed_quantity_units"], discrepancy["reason"]), (10, 2, 2, 1, "Найдена одна штука"))
        self.assertIsNone(discrepancy["resolved_at"])
        self.assertEqual(queries.request_reconciliation(self.connection, 1)["request_status"], "needs_review")
        self.assertIsNone(queries.request_reconciliation(self.connection, 1)["document_id"])
        self.click("Пересчёт выполнен")
        self.assertIsNotNone(queries.picking_discrepancies(self.connection, 1)[0]["resolved_at"])
        self.assertEqual(self.stock(), (17, 20))
        replay = issues.confirm_issue(self.connection, original, observed_units=(8, 2), recipient_verified=True)
        self.assertTrue(replay.plan_changed)
        self.click("Подобрать FIFO")
        self.assertEqual([field.value for field in self.observed_fields()], [None, None])
        self.set_observed(8, 2)
        self.verify_recipient()
        self.click("Провести выдачу")
        self.assertEqual(self.stock(), (7, 20))

    def test_duplicate_order_numbers_show_different_contracts_in_list(self):
        self.connection.execute("INSERT INTO contract VALUES (102, 1, 'А-02', '2026-11-01')")
        issues.register_request(self.connection, number="Р-01", depositor_id=1, contract_id=102,
                                sku="F-10", quantity_units=6, recipient="Получатель А")
        self.click("К списку заявок")
        labels = [t.value for t in self.app.text]
        for contract in ("А-01", "А-02"):
            self.assertIn(f"Поклажедатель А · {contract}", labels)
        self.assertIn("F-10 · 6 шт.", labels)
        self.assertIn("F-10 · 10 шт.", labels)

    def test_leaving_issue_invalidates_pick_list_and_shortage(self):
        self.click("Подобрать FIFO")
        self.app.radio(key="page").set_value("Перемещение").run()
        transfer_stock(self.connection, number="М-02", lot_id=10, source_cell_id=1, target_cell_id=2, quantity_units=8)
        self.app.radio(key="page").set_value("Заявки на выдачу").run()
        self.assertFalse(self.observed_fields())
        self.click("Подобрать FIFO")
        self.assertEqual(self.app.dataframe[0].value[["Ячейка", "К выдаче, шт."]].values.tolist(), [["Я02", 10]])
        self.click("К списку заявок")
        self.register_in_app("Р-50", 18)
        self.click("Подобрать FIFO")
        self.assertTrue(self.app.error)
        self.click("Открыть остатки")
        receive_stock(self.connection, number="П-40", depositor_id=1, contract_id=101, sku="F-10", lot_code="40",
                      received_at="2026-11-26T07:05:00Z", cell_id=1, expected_units=1, actual_units=1,
                      inspection_status="accepted")
        self.app.radio(key="page").set_value("Заявки на выдачу").run()
        self.assertFalse(self.app.error)
        self.click("Подобрать FIFO")
        self.assertEqual(len(self.observed_fields()), 3)

    def test_stale_plan_shows_updated_lines_and_clears_actual_confirmation(self):
        self.click("Подобрать FIFO")
        transfer_stock(self.connection, number="М-02", lot_id=10, source_cell_id=1, target_cell_id=2, quantity_units=2)
        self.set_observed(8, 2)
        self.verify_recipient()
        self.click("Провести выдачу")
        self.assertTrue(any("План FIFO изменился" in item.value for item in self.app.warning))
        self.assertEqual(self.app.dataframe[0].value[["Ячейка", "К выдаче, шт."]].values.tolist(), [["Я01", 6], ["Я02", 4]])
        self.assertEqual([field.value for field in self.observed_fields()], [None, None])
        self.assertFalse(self.app.checkbox[0].value)
        self.assertEqual(self.stock(), (17, 20))
        self.assertIsNone(queries.request_reconciliation(self.connection, 1)["document_id"])
        self.set_observed(6, 4)
        self.verify_recipient()
        self.click("Провести выдачу")
        self.assertEqual(self.stock(), (7, 20))

    def test_old_recount_button_cannot_close_a_later_discrepancy(self):
        def report_shortage(reason):
            plan = issues.preview_issue(self.connection, 1)
            issues.confirm_issue(self.connection, plan, observed_units=(8, 1),
                                 recipient_verified=False, discrepancy_reason=reason)

        report_shortage("Первый недобор")
        self.app.run()
        other = self.open_app()
        other.button(key="open_issue_1").click().run()
        other.button(key="finish_pick_review").click().run()
        report_shortage("Повторный недобор")

        self.click("Пересчёт выполнен")
        self.assertIn("Расхождения изменились", self.app.error[0].value)
        self.assertEqual(list(self.app.dataframe[0].value["Причина"]), ["Повторный недобор"])
        first, second = queries.picking_discrepancies(self.connection, 1)
        self.assertIsNotNone(first["resolved_at"])
        self.assertIsNone(second["resolved_at"])
        self.assertEqual(queries.request_reconciliation(self.connection, 1)["request_status"], "needs_review")
        self.click("Пересчёт выполнен")
        self.assertEqual(queries.request_reconciliation(self.connection, 1)["request_status"], "open")
        self.assertEqual(self.stock(), (17, 20))
