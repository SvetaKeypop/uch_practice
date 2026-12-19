import os
import unittest
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from db.connection import connect
from db.init_db import SCHEMA_VERSION, SQL_DIR, create_database, upgrade_schema
from db.queries import lot_history, stock_by_depositor
from services import warehouse_setup as setup
from services.opening_stock import post_opening_balance
from services.posting import post_document


class SetupMigrationTests(unittest.TestCase):
    def test_draft_writes_check_the_seen_row_in_the_database(self):
        with TemporaryDirectory() as directory:
            path = create_database(Path(directory) / "drafts.sqlite3")
            with closing(connect(path)) as editor, closing(connect(path)) as other:
                setup.save_draft_cell(editor, None, "Я01", "Основная", "Р01", 1, 1)
                seen = dict(setup.draft_cells(editor)[0])
                draft_id = seen["draft_id"]
                setup.save_draft_cell(other, draft_id, "Я02", "Основная", "Р01", 1, 2)

                with self.assertRaisesRegex(ValueError, "изменилась"):
                    setup.save_draft_cell(editor, draft_id, "Я01", "Основная", "Р02", 1, 1, expected=seen)
                with self.assertRaisesRegex(ValueError, "изменилась"):
                    setup.remove_draft_cell(editor, draft_id, expected=seen)
                row, = setup.draft_cells(other)
                self.assertEqual((row["label_code"], row["rack"], row["position"]), ("Я02", "Р01", 2))

    def test_opening_stock_rejects_boolean_and_float_without_writing_documents(self):
        with TemporaryDirectory() as directory:
            path = create_database(Path(directory) / "opening.sqlite3", kind="demo-before-issue")
            with closing(connect(path)) as connection:
                for quantity in (True, 2.0):
                    with self.subTest(quantity=quantity), self.assertRaisesRegex(ValueError, "целое число"):
                        post_opening_balance(
                            connection, number="НО-ТЕСТ", depositor_id=1, contract_id=101, sku="F-10", lot_code="ТЕСТ",
                            received_at="2026-11-26T06:00:00Z", cell_id=1, quantity_units=quantity,
                        )
                self.assertEqual(connection.execute("SELECT count(*) FROM opening_balance").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT count(*) FROM stock_movement").fetchone()[0], 5)

    def test_upgrade_preserves_stage_nine_demo(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "existing.sqlite3"
            path.touch()
            with closing(connect(path)) as connection:
                for file in ("schema.sql", "demo_stock.sql", "demo_issue.sql"):
                    connection.executescript((SQL_DIR / file).read_text(encoding="utf-8"))
                connection.execute("PRAGMA user_version = 1")
                original = connection.execute("SELECT * FROM stock_movement").fetchall()
                upgrade_schema(connection)
                upgrade_schema(connection)
                self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
                self.assertEqual(connection.execute("SELECT * FROM stock_movement").fetchall(), original)
                self.assertEqual(stock_by_depositor(connection, 1, "F-10"), 7)
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_conflict_transaction_and_archive_preserve_history(self):
        with TemporaryDirectory() as directory:
            path = create_database(Path(directory) / "demo.sqlite3", kind="demo")
            with closing(connect(path)) as connection:
                setup.save_warehouse_name(connection, "Склад")
                setup.save_draft_cell(connection, None, "Я04", "Основная", "Р01", 1, 4)
                setup.save_draft_cell(connection, None, "Я05", "Основная", "Р01", 1, 4)
                with self.assertRaisesRegex(ValueError, "Полный адрес"):
                    setup.confirm_cells(connection)
                self.assertEqual(len(setup.storage_cells(connection)), 3)
                self.assertEqual(len(setup.draft_cells(connection)), 2)
                setup.remove_draft_cell(connection, 2)
                self.assertEqual(setup.confirm_cells(connection), 1)
                self.assertEqual(setup.confirm_cells(connection), 0)

                at = "2026-11-26T10:00:00Z"
                connection.execute(
                    """INSERT INTO warehouse_document (document_id, document_number, document_type, created_at)
                       VALUES (60, 'М-02', 'transfer', ?)""", (at,),
                )
                connection.execute(
                    """INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units)
                       VALUES (60, 10, 2, 'out', 2), (60, 10, 4, 'in', 2)""",
                )
                post_document(connection, 60, at)
                setup.archive_cell(connection, 2)
                with self.assertRaisesRegex(ValueError, "В ячейке есть остаток"):
                    setup.archive_cell(connection, 4)
                self.assertEqual(tuple(connection.execute(
                    "SELECT cell_id, label_code, status FROM storage_cell WHERE cell_id = 2",
                ).fetchone()), (2, "Я02", "archived"))
                self.assertTrue(any(row["cell_id"] == 2 and row["label_code"] == "Я02"
                                    for row in lot_history(connection, 10)))


@unittest.skipUnless(find_spec("streamlit"), "Install requirements.txt to run Streamlit tests")
class SetupScreenTests(unittest.TestCase):
    def setUp(self):
        from streamlit.testing.v1 import AppTest

        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.work = self.directory / "work.sqlite3"
        self.enterContext(patch.dict(os.environ, WAREHOUSE_DB_PATH=str(self.work)))
        self.enterContext(patch("db.init_db.DATA_DIR", self.directory))
        self.open_app = lambda: AppTest.from_file("app.py", default_timeout=15).run()
        self.app = self.open_app()

    def button(self, title):
        return next(button for button in self.app.button if button.label == title)

    def click(self, title):
        self.button(title).click().run()
        self.assertFalse(self.app.exception)

    def page(self, title):
        self.app.radio(key="page").set_value(title).run()
        self.assertFalse(self.app.exception)

    def save_name(self):
        self.app.text_input(key="warehouse_name_input").set_value("Учебный склад")
        self.click("Сохранить название")

    def add_cell(self, label, position):
        self.app.run()
        for key, value in (("label_None", label), ("zone_None", "Основная"), ("rack_None", "Р01")):
            self.app.text_input(key=key).set_value(value)
        self.app.number_input(key="position_None").set_value(position)
        self.click("Сохранить черновик")

    def metrics(self):
        return [item.value for item in self.app.metric]

    def test_duplicate_depositor_names_select_the_intended_id_in_forms_and_inventory(self):
        with closing(connect(self.work)) as connection:
            connection.executemany("INSERT INTO depositor (name) VALUES (?)", [("Иванов",), ("Иванов",)])
            self.page("Справочники")
            for owner in (2, 1):
                self.app.selectbox(key="catalog_depositor").set_value(owner).run()
                self.app.text_input(key="new_contract_number").set_value(f"Д-{owner}")
                self.click("Зарегистрировать договор")
            contracts = connection.execute("SELECT depositor_id, contract_number FROM contract ORDER BY depositor_id")
            self.assertEqual(list(map(tuple, contracts)), [(1, "Д-1"), (2, "Д-2")])
        self.page("Остатки и движения")
        for owner in (2, 1):
            self.app.selectbox(key="stock_depositor").set_value(owner).run()
            self.assertEqual(self.app.selectbox(key="stock_depositor").value, owner)

    def test_confirm_cells_checks_the_list_and_contents_shown_before_the_click(self):
        self.save_name()
        self.add_cell("Я01", 1)
        with closing(connect(self.work)) as other:
            setup.save_draft_cell(other, None, "Я02", "Основная", "Р01", 1, 2)
            self.click("Подтвердить адреса")
            self.assertIn("Черновики изменились", self.app.error[0].value)
            self.assertEqual(setup.storage_cells(other), [])
            self.assertEqual(list(self.app.dataframe[0].value["Этикетка"]), ["Я01", "Я02"])

            setup.save_draft_cell(other, 2, "Я03", "Основная", "Р01", 1, 3)
            self.click("Подтвердить адреса")
            self.assertIn("Черновики изменились", self.app.error[0].value)
            self.assertEqual(setup.storage_cells(other), [])
            self.assertEqual(list(self.app.dataframe[0].value["Этикетка"]), ["Я01", "Я03"])
            self.click("Подтвердить адреса")
            self.assertEqual([row["label_code"] for row in setup.storage_cells(other)], ["Я01", "Я03"])
            self.assertEqual(setup.draft_cells(other), [])

    def test_stale_draft_edit_and_delete_show_the_current_row_for_retry(self):
        self.add_cell("Я01", 1)
        self.app.selectbox(key="draft_to_edit").set_value(1).run()
        self.app.text_input(key="rack_1").set_value("Р02")
        with closing(connect(self.work)) as other:
            setup.save_draft_cell(other, 1, "Я02", "Основная", "Р01", 1, 2)
            self.click("Сохранить черновик")
            self.assertIn("Строка черновика изменилась", self.app.error[0].value)
            self.assertEqual(self.app.text_input(key="label_1").value, "Я02")
            self.assertEqual(self.app.number_input(key="position_1").value, 2)
            self.assertEqual(self.app.text_input(key="rack_1").value, "Р01")
            self.assertEqual(setup.draft_cells(other)[0]["position"], 2)
            self.app.text_input(key="rack_1").set_value("Р02")
            self.click("Сохранить черновик")
            row, = setup.draft_cells(other)
            self.assertEqual((row["label_code"], row["position"], row["rack"]), ("Я02", 2, "Р02"))

            setup.save_draft_cell(other, 1, "Я03", "Основная", "Р02", 1, 3)
            self.click("Удалить строку")
            self.assertIn("Строка черновика изменилась", self.app.error[0].value)
            self.assertEqual(setup.draft_cells(other)[0]["label_code"], "Я03")
            self.click("Удалить строку")
            self.assertEqual(setup.draft_cells(other), [])

    def test_empty_work_setup_conflicts_restart_fourth_cell_and_demo_isolation(self):
        self.assertEqual(self.metrics(), ["0", "0"])
        self.page("Приёмка")
        self.click("Перейти к настройке")
        self.save_name()
        self.add_cell("Я01", 1)
        self.add_cell("Я02", 2)
        self.add_cell("я02", 2)
        self.app = self.open_app()
        self.assertEqual(self.metrics(), ["0", "0"])
        self.assertEqual(len(self.app.error), 2)
        self.assertTrue(all("№2" in item.value and "№3" in item.value for item in self.app.error))
        self.assertTrue(self.button("Подтвердить адреса").disabled)
        self.app.selectbox(key="draft_to_edit").set_value(3).run()
        self.app.text_input(key="label_3").set_value("Я03")
        self.app.number_input(key="position_3").set_value(3)
        self.click("Сохранить черновик")
        self.click("Подтвердить адреса")
        self.assertEqual(self.app.radio(key="page").value, "Заявки на выдачу")
        self.assertTrue(any("Распоряжений на выдачу пока нет" in message.value for message in self.app.info))
        self.app = self.open_app()
        self.assertEqual(self.app.radio(key="page").value, "Заявки на выдачу")
        self.page("Настройка склада")
        self.assertEqual(self.metrics(), ["3", "0"])
        self.assertEqual(list(self.app.dataframe[0].value["Этикетка"]), ["Я01", "Я02", "Я03"])
        self.assertTrue(self.button("Подтвердить адреса").disabled)
        self.add_cell("Я04", 4)
        self.click("Подтвердить адреса")
        self.assertEqual(self.metrics(), ["4", "0"])
        with closing(connect(self.work)) as connection:
            ids = dict(connection.execute("SELECT label_code, cell_id FROM storage_cell").fetchall())
        self.page("Ячейки")
        self.app.selectbox(key="cell_card").set_value(ids["Я04"]).run()
        self.click("Архивировать ячейку")
        self.assertTrue(any(f"ID {ids['Я04']} · Архив" == item.value for item in self.app.caption))
        self.page("Демобаза")
        self.click("Открыть демобазу")
        self.assertEqual(self.metrics(), ["3", "27"])
        self.app.selectbox(key="demo_cell_card").set_value(3).run()
        self.page("Ячейки")
        self.assertEqual(self.app.selectbox(key="cell_card").value, 1)
        self.page("Настройка склада")
        self.assertEqual(self.metrics(), ["3", "0"])

    def test_contract_choices_and_idempotent_opening_stock(self):
        from datetime import date

        self.save_name()
        self.add_cell("Я01", 1)
        self.click("Подтвердить адреса")
        self.page("Справочники")
        for name, number, depositor_id in (("А", "А-01", 1), ("Б", "Б-01", 2)):
            self.app.text_input(key="new_depositor_name").set_value(name)
            self.click("Зарегистрировать поклажедателя")
            self.app.selectbox(key="catalog_depositor").set_value(depositor_id).run()
            self.app.text_input(key="new_contract_number").set_value(number)
            self.app.date_input(key="new_contract_date").set_value(date(2026, 9, 1))
            self.click("Зарегистрировать договор")
        self.app.text_input(key="new_sku").set_value("F-10")
        self.app.text_input(key="new_product_name").set_value("Фильтр")
        self.click("Добавить товар")
        for page, prefix in (("Приёмка", "Приёмка"), ("Заявки на выдачу", "Выдача")):
            self.page(page)
            self.assertEqual(self.app.selectbox(key=f"{prefix}_contract_1").options, ["А-01"])
            self.app.selectbox(key=f"{prefix}_depositor").set_value(2).run()
            self.assertEqual(self.app.selectbox(key=f"{prefix}_contract_2").options, ["Б-01"])
        self.page("Ввод начальных остатков")
        self.app.text_input(key="opening_number").set_value("НО-01")
        self.app.text_input(key="opening_lot").set_value("П-01")
        self.app.date_input(key="opening_date").set_value(date(2026, 9, 1))
        self.app.selectbox(key="opening_cell").set_value(1)
        quantity = next(field for field in self.app.number_input if field.label.startswith("Фактическое"))
        quantity.set_value(12)
        self.click("Провести начальные остатки")
        self.app.run()
        self.click("Провести начальные остатки")
        self.assertTrue(any(item.value == "Документ проведён." for item in self.app.success))
        self.assertEqual(self.metrics(), ["1", "12"])
        with closing(connect(self.work)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM opening_balance").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM stock_movement").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT received_at FROM lot").fetchone()[0], "2026-09-01T00:00:00Z")
        self.page("Ячейки")
        self.assertEqual(self.app.dataframe[0].value[["Поклажедатель", "Договор", "Партия"]].values.tolist(),
                         [["А", "А-01", "П-01"]])
        self.assertFalse(any(button.label == "Архивировать ячейку" for button in self.app.button))

    def test_missing_dates_and_archived_opening_cell_are_rejected(self):
        from datetime import date

        self.save_name()
        self.add_cell("Я01", 1)
        self.add_cell("Я02", 2)
        self.click("Подтвердить адреса")
        self.page("Справочники")
        self.app.text_input(key="new_depositor_name").set_value("А")
        self.click("Зарегистрировать поклажедателя")
        self.app.text_input(key="new_contract_number").set_value("А-01")
        self.app.date_input(key="new_contract_date").set_value(None)
        self.click("Зарегистрировать договор")
        self.assertEqual([item.value for item in self.app.error], ["Укажите дату договора."])
        self.app.text_input(key="new_contract_number").set_value("А-01")
        self.app.date_input(key="new_contract_date").set_value(date(2026, 9, 1))
        self.click("Зарегистрировать договор")
        self.app.text_input(key="new_sku").set_value("F-10")
        self.app.text_input(key="new_product_name").set_value("Фильтр")
        self.click("Добавить товар")

        self.page("Ввод начальных остатков")
        self.app.text_input(key="opening_number").set_value("НО-01")
        self.app.text_input(key="opening_lot").set_value("П-01")
        self.app.selectbox(key="opening_cell").set_value(2)
        self.app.date_input(key="opening_date").set_value(None)
        self.click("Провести начальные остатки")
        self.assertEqual([item.value for item in self.app.error], ["Укажите дату и время приёмки (UTC)."])
        self.app.date_input(key="opening_date").set_value(date(2026, 9, 1))
        with closing(connect(self.work)) as connection:
            setup.archive_cell(connection, 2)
            self.click("Провести начальные остатки")
            self.assertEqual([item.value for item in self.app.error], ["Выберите активную ячейку."])
            self.assertIsNone(self.app.selectbox(key="opening_cell").value)
            self.assertEqual(connection.execute("SELECT count(*) FROM stock_movement").fetchone()[0], 0)
