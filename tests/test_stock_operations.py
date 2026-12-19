import sqlite3
import unittest
from contextlib import closing
from datetime import date, time
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from algorithms.fifo import plan_fifo
from db import queries
from db.connection import connect
from db.init_db import create_database
from services import catalog, warehouse_setup
from services.posting import post_document
from services.issues import register_request
from services.opening_stock import post_opening_balance
from services.stock_operations import receive_stock, resolve_receipt, transfer_stock


RECEIVED_AT = "2026-11-26T06:00:00Z"


class StockOperationsTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = create_database(directory / "work.sqlite3")
        self.connection = self.enterContext(closing(connect(self.path)))
        warehouse_setup.save_warehouse_name(self.connection, "Учебный склад")
        for position in (1, 2, 3):
            warehouse_setup.save_draft_cell(self.connection, None, f"Я0{position}", "Основная", "Р01", 1, position)
        warehouse_setup.confirm_cells(self.connection)
        for depositor_id, label in ((1, "А"), (2, "Б")):
            catalog.add_depositor(self.connection, label)
            catalog.add_contract(self.connection, depositor_id, f"{label}-01", date(2026, 11, 1))
        catalog.add_product(self.connection, "F-10", "Фильтр F-10")

    def receipt(self, **overrides):
        values = dict(number="П-10", depositor_id=1, contract_id=1, sku="F-10", lot_code="10",
                      received_at=RECEIVED_AT, cell_id=1, expected_units=12, actual_units=12,
                      inspection_status="accepted")
        values.update(overrides)
        return receive_stock(self.connection, **values)

    def breakdown(self, depositor_id=1):
        return [(row["lot_code"], row["label_code"], row["quantity_units"], row["received_at"])
                for row in queries.stock_breakdown(self.connection, depositor_id, "F-10")]

    def movements(self):
        return self.connection.execute("SELECT * FROM stock_movement ORDER BY movement_id").fetchall()

    def request(self, number, quantity):
        return self.connection.execute(
            """INSERT INTO release_request (request_number, contract_id, sku, quantity_units,
                                             recipient_reference, registered_at)
               VALUES (?, 1, 'F-10', ?, 'Получатель А', ?)""", (number, quantity, RECEIVED_AT),
        ).lastrowid

    @unittest.skipUnless(find_spec("streamlit"), "Install requirements.txt to run Streamlit tests")
    def test_overlapping_sku_and_product_names_keep_the_selected_product(self):
        from streamlit.testing.v1 import AppTest

        catalog.add_product(self.connection, "M", "A · Фильтр")
        catalog.add_product(self.connection, "M · A", "Фильтр")
        self.enterContext(patch.dict("os.environ", WAREHOUSE_DB_PATH=str(self.path)))
        app = AppTest.from_file("app.py").run()
        for page in ("Заявки на выдачу", "Ввод начальных остатков", "Остатки и движения", "Приёмка"):
            with self.subTest(page=page):
                app.radio(key="page").set_value(page).run()
                field = next(box for box in app.selectbox if box.label == "Артикул")
                self.assertEqual(len(set(field.options)), len(field.options))
                field.set_value("M").run()
                self.assertEqual(next(box.value for box in app.selectbox if box.label == "Артикул"), "M")
        app.text_input(key="receipt_number").set_value("П-М")
        app.text_input(key="receipt_lot").set_value("М-01")
        app.date_input(key="receipt_date").set_value(date(2026, 11, 26))
        app.selectbox(key="receipt_inspection").set_value("accepted")
        app.selectbox(key="receipt_cell").set_value(1).run()
        app.checkbox(key="receipt_confirm_1").check()
        next(button for button in app.button if button.label == "Сохранить приёмку").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(queries.stock_by_contract(self.connection, 1, "M"), 1)
        self.assertEqual(queries.stock_by_contract(self.connection, 1, "M · A"), 0)

    @unittest.skipUnless(find_spec("streamlit"), "Install requirements.txt to run Streamlit tests")
    def test_matching_lot_and_cell_captions_open_and_move_the_selected_lot(self):
        from streamlit.testing.v1 import AppTest

        warehouse_setup.save_draft_cell(self.connection, None, "Я01 · партия X", "Основная", "Р01", 1, 4)
        warehouse_setup.confirm_cells(self.connection)
        self.receipt(lot_code="X · партия Y")
        self.receipt(number="П-20", lot_code="Y", cell_id=4)
        self.enterContext(patch.dict("os.environ", WAREHOUSE_DB_PATH=str(self.path)))
        app = AppTest.from_file("app.py").run()
        app.radio(key="page").set_value("Остатки и движения").run()
        app.selectbox(key="stock_history").set_value((1, 1)).run()
        self.assertIn("История партии X · партия Y", [item.value for item in app.subheader])
        app.radio(key="page").set_value("Перемещение").run()
        app.selectbox(key="transfer_source").set_value((1, 1)).run()
        app.text_input(key="transfer_number").set_value("М-01")
        app.selectbox(key="transfer_target").set_value(2)
        next(button for button in app.button if button.label == "Провести перемещение").click().run()
        self.assertFalse(app.exception)
        balances = self.connection.execute("SELECT lot_id, cell_id, quantity_units FROM stock_balance ORDER BY lot_id, cell_id")
        self.assertEqual(list(map(tuple, balances)), [(1, 1, 11), (1, 2, 1), (2, 4, 12)])

    @unittest.skipUnless(find_spec("streamlit"), "Install requirements.txt to run Streamlit tests")
    def test_reference_scenario_from_streamlit_to_fifo_and_ledger(self):
        from streamlit.testing.v1 import AppTest

        self.enterContext(patch.dict("os.environ", WAREHOUSE_DB_PATH=str(self.path)))
        app = AppTest.from_file("app.py", default_timeout=15).run()

        def click(label):
            next(button for button in app.button if button.label == label).click().run()
            self.assertFalse(app.exception)

        self.assertEqual(queries.total_stock(self.connection), 0)
        app.radio(key="page").set_value("Приёмка").run()
        for depositor, lot, cell, hour, units in ((2, "30", 1, 5, 20), (1, "10", 1, 6, 12), (1, "20", 3, 7, 5)):
            app.selectbox(key="Приёмка_depositor").set_value(depositor).run()
            app.text_input(key="receipt_number").set_value(f"П-{lot}")
            app.text_input(key="receipt_lot").set_value(lot)
            app.date_input(key="receipt_date").set_value(date(2026, 11, 26))
            app.time_input(key="receipt_time").set_value(time(hour))
            app.number_input(key="receipt_expected").set_value(units)
            app.number_input(key="receipt_actual").set_value(units)
            app.selectbox(key="receipt_inspection").set_value("accepted")
            app.selectbox(key="receipt_cell").set_value(cell).run()
            app.checkbox(key=f"receipt_confirm_{cell}").check()
            click("Сохранить приёмку")
            self.assertEqual([item.value for item in app.success], [f"Приёмка П-{lot} проведена. Размещено {units} шт."])

        before = self.movements()
        app.checkbox(key="receipt_confirm_3").check()
        click("Сохранить приёмку")
        self.assertTrue(app.success)
        self.assertEqual(self.movements(), before)
        self.assertEqual(queries.stock_by_depositor(self.connection, 1, "F-10"), 17)
        self.assertEqual(queries.stock_by_depositor(self.connection, 2, "F-10"), 20)

        lot_id = self.connection.execute("SELECT lot_id FROM lot WHERE lot_code = '10'").fetchone()[0]
        app.radio(key="page").set_value("Перемещение").run()
        app.selectbox(key="transfer_source").set_value((lot_id, 1)).run()
        app.text_input(key="transfer_number").set_value("М-01")
        app.selectbox(key="transfer_target").set_value(2)
        app.number_input(key="transfer_quantity").set_value(4)
        click("Провести перемещение")
        self.assertEqual([item.value for item in app.success], ["Перемещение М-01 проведено. Перенесено 4 шт."])
        after = self.breakdown()
        self.assertEqual(after, [("10", "Я01", 8, RECEIVED_AT), ("10", "Я02", 4, RECEIVED_AT),
                                 ("20", "Я03", 5, "2026-11-26T07:00:00Z")])
        self.assertEqual(queries.stock_by_depositor(self.connection, 1, "F-10"), 17)
        self.assertEqual(queries.stock_by_depositor(self.connection, 2, "F-10"), 20)
        after_movements = self.movements()
        self.assertEqual(len(after_movements), 5)
        click("Провести перемещение")
        self.assertTrue(app.success)
        self.assertEqual(self.movements(), after_movements)

        app.text_input(key="transfer_number").set_value("М-02")
        app.number_input(key="transfer_quantity").set_value(9)
        click("Провести перемещение")
        self.assertEqual([item.value for item in app.error], ["Запрошено 9 шт. В исходной ячейке доступно 8 шт."])
        self.assertEqual(self.breakdown(), after)
        self.assertEqual(self.movements(), after_movements)
        self.assertIsNone(self.connection.execute(
            "SELECT 1 FROM warehouse_document WHERE document_number = 'М-02'",
        ).fetchone())

        request_id = self.request("Р-01", 10)
        plan = plan_fifo(*queries.load_fifo_input(self.connection, request_id))
        self.assertEqual(plan, {"status": "ok", "lines": [
            {"lot_id": lot_id, "cell_id": 1, "quantity_units": 8},
            {"lot_id": lot_id, "cell_id": 2, "quantity_units": 2},
        ]})
        self.assertEqual(self.breakdown(), after)

        # The existing stage 9 posting layer lets us verify the rest of the reference scenario.
        self.connection.execute("BEGIN IMMEDIATE")
        with self.connection:
            issue = self.connection.execute(
                """INSERT INTO warehouse_document (document_number, document_type, request_id, created_at)
                   VALUES ('В-01', 'issue', ?, ?)""", (request_id, RECEIVED_AT),
            ).lastrowid
            self.connection.execute(
                """INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units)
                   VALUES (?, ?, 1, 'out', 8), (?, ?, 2, 'out', 2)""", (issue, lot_id, issue, lot_id),
            )
            post_document(self.connection, issue, RECEIVED_AT, recipient_verified_at=RECEIVED_AT)
        self.assertEqual(queries.stock_by_depositor(self.connection, 1, "F-10"), 7)
        self.assertEqual(queries.stock_by_depositor(self.connection, 2, "F-10"), 20)
        self.assertEqual(plan_fifo(*queries.load_fifo_input(self.connection, self.request("Р-02", 8))),
                         {"status": "insufficient_stock", "available_units": 7, "missing_units": 1})

    @unittest.skipUnless(find_spec("streamlit"), "Install requirements.txt to run Streamlit tests")
    def test_receipt_screen_displays_difference_and_requires_confirmed_address(self):
        from streamlit.testing.v1 import AppTest

        warehouse_setup.archive_cell(self.connection, 3)
        self.enterContext(patch.dict("os.environ", WAREHOUSE_DB_PATH=str(self.path)))
        app = AppTest.from_file("app.py", default_timeout=15).run()
        app.radio(key="page").set_value("Приёмка").run()
        self.assertEqual(app.selectbox(key="receipt_cell").options, ["Я01", "Я02"])
        app.text_input(key="receipt_number").set_value("П-10")
        app.text_input(key="receipt_lot").set_value("10")
        app.number_input(key="receipt_expected").set_value(12)
        app.number_input(key="receipt_actual").set_value(11)
        app.selectbox(key="receipt_inspection").set_value("accepted").run()
        self.assertEqual([item.value for item in app.warning], ["Ожидалось 12 шт., фактически 11 шт."])

        def submit():
            next(button for button in app.button if button.label == "Сохранить приёмку").click().run()
            self.assertFalse(app.exception)

        submit()
        self.assertEqual([item.value for item in app.error], ["Выберите активную ячейку."])
        app.selectbox(key="receipt_cell").set_value(1).run()
        submit()
        self.assertEqual([item.value for item in app.error], ["Подтвердите выбранную ячейку."])
        app.checkbox(key="receipt_confirm_1").check()
        submit()
        self.assertTrue(any("Укажите причину расхождения" in item.value for item in app.error))
        self.assertEqual(self.movements(), [])
        app.text_input(key="receipt_reason").set_value("Одна штука отсутствует")
        app.date_input(key="receipt_date").set_value(None)
        app.checkbox(key="receipt_confirm_1").check()
        submit()
        self.assertEqual([item.value for item in app.error], ["Укажите дату и время приёмки (UTC)."])
        self.assertEqual(self.movements(), [])
        app.date_input(key="receipt_date").set_value(date(2026, 11, 26))
        app.checkbox(key="receipt_confirm_1").check()
        submit()
        self.assertEqual([item.value for item in app.success], ["Приёмка П-10 проведена. Размещено 11 шт."])
        self.assertEqual(queries.total_stock(self.connection), 11)

    @unittest.skipUnless(find_spec("streamlit"), "Install requirements.txt to run Streamlit tests")
    def test_transfer_does_not_reuse_form_after_source_changes_or_is_emptied(self):
        from streamlit.testing.v1 import AppTest

        self.receipt()
        self.receipt(number="П-20", lot_code="20", cell_id=3, expected_units=5, actual_units=5)
        self.enterContext(patch.dict("os.environ", WAREHOUSE_DB_PATH=str(self.path)))
        app = AppTest.from_file("app.py", default_timeout=15).run()
        app.radio(key="page").set_value("Перемещение").run()
        self.assertIsNone(app.selectbox(key="transfer_source").value)
        app.selectbox(key="transfer_source").set_value((1, 1)).run()
        app.text_input(key="transfer_number").set_value("М-01")
        app.selectbox(key="transfer_target").set_value(2)
        app.number_input(key="transfer_quantity").set_value(12).run()
        app.selectbox(key="transfer_source").set_value((2, 3)).run()
        self.assertEqual(app.text_input(key="transfer_number").value, "")
        self.assertIsNone(app.selectbox(key="transfer_target").value)
        app.selectbox(key="transfer_source").set_value((1, 1)).run()
        app.text_input(key="transfer_number").set_value("М-01")
        app.selectbox(key="transfer_target").set_value(2)
        app.number_input(key="transfer_quantity").set_value(12)
        next(button for button in app.button if button.label == "Провести перемещение").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.success)
        self.assertIsNone(app.selectbox(key="transfer_source").value)
        self.assertFalse(any(button.label == "Провести перемещение" for button in app.button))
        self.assertEqual(self.breakdown(), [("10", "Я02", 12, RECEIVED_AT), ("20", "Я03", 5, RECEIVED_AT)])

    def test_receipt_discrepancy_requires_reason_and_posts_actual_quantity_once(self):
        with self.assertRaisesRegex(ValueError, r"Ожидалось 12 шт., фактически 11 шт."):
            self.receipt(actual_units=11)
        self.assertEqual(self.movements(), [])
        first = self.receipt(actual_units=11, difference_reason="Одна штука отсутствует")
        self.assertEqual(first.status, "posted")
        self.assertEqual(self.receipt(actual_units=11, difference_reason="Одна штука отсутствует"), first)
        self.assertEqual(len(self.movements()), 1)
        self.assertEqual(self.breakdown(), [("10", "Я01", 11, RECEIVED_AT)])
        self.assertEqual(tuple(self.connection.execute(
            "SELECT receipt_expected_units, observed_quantity_units, reason FROM lot JOIN discrepancy USING (lot_id)",
        ).fetchone()), (12, 11, "Одна штука отсутствует"))
        with self.assertRaisesRegex(ValueError, "Номер уже занят"):
            self.receipt()

    def test_opening_balance_is_idempotent_but_distinct_from_regular_receipt(self):
        data = dict(depositor_id=1, contract_id=1, sku="F-10", lot_code="10", received_at=RECEIVED_AT,
                    cell_id=1, quantity_units=12)
        first = post_opening_balance(self.connection, number="П-10", **data)
        self.assertEqual(post_opening_balance(self.connection, number="П-10", **data), first)
        with self.assertRaisesRegex(ValueError, "Номер уже занят"):
            self.receipt()
        self.receipt(number="П-20", lot_code="20")
        with self.assertRaisesRegex(ValueError, "Номер уже занят"):
            post_opening_balance(self.connection, number="П-20", **(data | {"lot_code": "20"}))
        self.assertEqual(len(self.movements()), 2)

    def test_operations_cannot_predate_contract(self):
        catalog.add_contract(self.connection, 1, "Будущий", date(2099, 1, 1))
        with self.assertRaisesRegex(ValueError, "раньше даты договора"):
            self.receipt(contract_id=3)
        with self.assertRaisesRegex(ValueError, "раньше даты договора"):
            register_request(self.connection, number="Р", depositor_id=1, contract_id=3, sku="F-10",
                             quantity_units=1, recipient="А")
        with self.assertRaisesRegex(ValueError, "раньше даты договора"):
            post_opening_balance(self.connection, number="НО", depositor_id=1, contract_id=1, sku="F-10",
                                 lot_code="Л", received_at="2026-10-31T23:59:59Z", cell_id=1, quantity_units=5)
        self.assertFalse(self.movements())
        self.assertFalse(queries.release_requests(self.connection))
        self.receipt(received_at="2026-11-01T00:00:00Z")

    def test_resolution_requires_active_address_and_cannot_post_twice(self):
        damaged = self.receipt(inspection_status="needs_review", condition_note="Упаковка",
                               actual_units=11, difference_reason="Недостача")
        warehouse_setup.archive_cell(self.connection, 1)
        with self.assertRaisesRegex(ValueError, "активную"):
            resolve_receipt(self.connection, damaged.document_id, accept=True, cell_id=1)
        self.assertFalse(self.movements())
        self.assertEqual(len(queries.pending_receipts(self.connection)), 1)
        resolve_receipt(self.connection, damaged.document_id, accept=True, cell_id=2)
        with self.assertRaisesRegex(ValueError, "уже разобрана"):
            resolve_receipt(self.connection, damaged.document_id, accept=True, cell_id=2)
        self.assertEqual(self.breakdown(), [("10", "Я02", 11, RECEIVED_AT)])
        self.assertFalse(queries.pending_receipts(self.connection))
        row = self.connection.execute("SELECT cell_id, reason, resolved_at FROM discrepancy").fetchone()
        self.assertEqual(row[:2], (1, "Недостача"))
        self.assertIsNotNone(row["resolved_at"])

    @unittest.skipUnless(find_spec("streamlit"), "Install requirements.txt to run Streamlit tests")
    def test_receipt_review_from_screen_and_zero_rejection(self):
        from streamlit.testing.v1 import AppTest

        damaged = self.receipt(inspection_status="needs_review", condition_note="Повреждение")
        zero = self.receipt(number="П-20", lot_code="20", actual_units=0, difference_reason="Нет товара")
        self.enterContext(patch.dict("os.environ", WAREHOUSE_DB_PATH=str(self.path)))
        app = AppTest.from_file("app.py", default_timeout=15).run()
        app.radio(key="page").set_value("Приёмка").run()
        app.selectbox(key=f"review_cell_{damaged.document_id}").set_value(2).run()
        app.button(key=f"accept_{damaged.document_id}").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(self.breakdown(), [("10", "Я02", 12, RECEIVED_AT)])
        self.assertFalse(any(b.key == f"accept_{zero.document_id}" for b in app.button))
        with self.assertRaisesRegex(ValueError, "нулевом"):
            resolve_receipt(self.connection, zero.document_id, accept=True, cell_id=1)
        app.button(key=f"reject_{zero.document_id}").click().run()
        self.assertFalse(app.exception)
        self.assertFalse(queries.pending_receipts(self.connection))
        self.assertEqual(len(self.movements()), 1)
        self.assertEqual(self.connection.execute(
            "SELECT status FROM warehouse_document WHERE document_id = ?", (zero.document_id,),
        ).fetchone()[0], "cancelled")

    def test_damaged_and_zero_receipts_preserve_inspection_without_fifo_stock(self):
        with self.assertRaisesRegex(ValueError, "Опишите повреждение"):
            self.receipt(inspection_status="needs_review")
        damaged = self.receipt(inspection_status="needs_review", condition_note="Повреждена упаковка")
        self.assertEqual(self.receipt(inspection_status="needs_review", condition_note="Повреждена упаковка"), damaged)
        zero = self.receipt(number="П-20", lot_code="20", actual_units=0, difference_reason="Товар не обнаружен")
        self.assertEqual((damaged.status, zero.status), ("needs_review", "needs_review"))
        self.assertEqual([tuple(row) for row in self.connection.execute(
            """SELECT lot_code, observed_quantity_units, cell_id, reason FROM lot JOIN discrepancy USING (lot_id)
               ORDER BY lot_id""",
        )], [("10", 12, 1, "Повреждена упаковка"), ("20", 0, 1, "Товар не обнаружен")])
        self.assertEqual(self.movements(), [])
        stock, request = queries.load_fifo_input(self.connection, self.request("Р-01", 1))
        self.assertEqual(stock, [])
        self.assertEqual(plan_fifo(stock, request), {"status": "insufficient_stock", "available_units": 0, "missing_units": 1})

    def test_wrong_contract_inactive_cells_and_missing_source_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Договор не принадлежит"):
            self.receipt(contract_id=2)
        warehouse_setup.archive_cell(self.connection, 3)
        with self.assertRaisesRegex(ValueError, "Выберите активную ячейку"):
            self.receipt(cell_id=3)
        self.assertEqual(self.movements(), [])
        self.receipt()
        for source, target, error in ((1, 1, "разные"), (1, 3, "активными"), (2, 1, "доступно 0")):
            with self.subTest(source=source, target=target), self.assertRaisesRegex(ValueError, error):
                transfer_stock(self.connection, number="М-01", lot_id=1, source_cell_id=source,
                               target_cell_id=target, quantity_units=1)
        self.assertEqual(self.breakdown(), [("10", "Я01", 12, RECEIVED_AT)])
        self.assertEqual(len(self.movements()), 1)

    @unittest.skipUnless(find_spec("streamlit"), "Install requirements.txt to run Streamlit tests")
    def test_archive_preserves_the_first_receipt_address_and_blocks_new_receipts(self):
        from streamlit.testing.v1 import AppTest

        self.receipt()
        transfer_stock(self.connection, number="М-01", lot_id=1, source_cell_id=1, target_cell_id=2, quantity_units=12)
        self.enterContext(patch.dict("os.environ", WAREHOUSE_DB_PATH=str(self.path)))
        app = AppTest.from_file("app.py", default_timeout=15).run()
        app.radio(key="page").set_value("Ячейки").run()
        app.selectbox(key="cell_card").set_value(1).run()
        next(button for button in app.button if button.label == "Архивировать ячейку").click().run()
        self.assertFalse(app.exception)
        self.assertIn("ID 1 · Архив", [item.value for item in app.caption])
        app.radio(key="page").set_value("Приёмка").run()
        self.assertEqual(app.selectbox(key="receipt_cell").options, ["Я02", "Я03"])
        with self.assertRaisesRegex(ValueError, "Выберите активную ячейку"):
            self.receipt(number="П-20", lot_code="20", cell_id=1)
        history = [(row["document_number"], row["label_code"], row["direction"], row["quantity_units"])
                   for row in queries.lot_history(self.connection, 1)]
        self.assertEqual(history, [("П-10", "Я01", "in", 12), ("М-01", "Я01", "out", 12), ("М-01", "Я02", "in", 12)])
        app.radio(key="page").set_value("Остатки и движения").run()
        app.selectbox(key="stock_history").set_value((1, 2)).run()
        app.segmented_control(key="stock_documents_1").set_value("receipt").run()
        self.assertIn("Приёмка П-10", [item.value for item in app.subheader])
        self.assertEqual(app.dataframe[-1].value.values.tolist(), [["Я01", "Основная · Р01 · ярус 1 · позиция 01", 12]])

    def test_failure_on_incoming_movement_rolls_back_both_sides_and_allows_retry(self):
        self.receipt()
        before = self.movements()
        self.connection.execute(
            """CREATE TEMP TRIGGER simulate_transfer_failure BEFORE INSERT ON stock_movement
               WHEN NEW.direction = 'in' AND EXISTS (
                   SELECT 1 FROM stock_movement WHERE document_id = NEW.document_id AND direction = 'out'
               )
               BEGIN SELECT RAISE(ABORT, 'simulated failure after outgoing movement'); END""",
        )
        command = dict(number="М-01", lot_id=1, source_cell_id=1, target_cell_id=2, quantity_units=4)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "after outgoing movement"):
            transfer_stock(self.connection, **command)
        self.assertEqual(self.movements(), before)
        self.assertIsNone(self.connection.execute(
            "SELECT 1 FROM warehouse_document WHERE document_number = 'М-01'",
        ).fetchone())
        self.assertEqual(self.breakdown(), [("10", "Я01", 12, RECEIVED_AT)])

        self.connection.execute("DROP TRIGGER simulate_transfer_failure")
        document_id = transfer_stock(self.connection, **command)
        self.assertEqual(transfer_stock(self.connection, **command), document_id)
        with self.assertRaisesRegex(ValueError, "Номер уже занят"):
            transfer_stock(self.connection, **(command | {"quantity_units": 3}))
        self.assertEqual(self.breakdown(), [("10", "Я01", 8, RECEIVED_AT), ("10", "Я02", 4, RECEIVED_AT)])
