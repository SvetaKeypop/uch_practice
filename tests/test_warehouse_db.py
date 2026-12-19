import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from algorithms.fifo import plan_fifo
from algorithms.run_fifo_cases import FIXTURE_PATH
from db import queries
from db.connection import connect
from db.init_db import SCHEMA_VERSION, create_database
from services.posting import post_document


AT = "2026-11-26T09:00:00Z"


class WarehouseDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))

    def database(self, kind="work"):
        path = create_database(self.directory / f"{kind}.sqlite3", kind=kind)
        return self.enterContext(closing(connect(path)))

    def add_receipt(self, connection, lot_id, contract_id, sku, quantity=5):
        connection.execute(
            """INSERT INTO warehouse_document (document_id, document_number, document_type, created_at)
               VALUES (?, ?, 'receipt', ?)""",
            (lot_id, f"P-{lot_id}", AT),
        )
        connection.execute(
            """INSERT INTO lot (lot_id, lot_code, contract_id, sku, receipt_document_id, received_at,
                               receipt_expected_units, inspection_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted')""",
            (lot_id, str(lot_id), contract_id, sku, lot_id, AT, quantity),
        )
        connection.execute(
            """INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units)
               VALUES (?, ?, 1, 'in', ?)""",
            (lot_id, lot_id, quantity),
        )
        post_document(connection, lot_id, AT)

    def test_work_database_is_empty_and_protected_from_recreation(self):
        path = self.directory / "work.sqlite3"
        create_database(path)
        demo = self.database("demo")
        with closing(connect(path, read_only=True)) as work:
            self.assertEqual(work.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(work.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(queries.count_active_cells(work), 0)
            self.assertEqual(queries.stock_by_depositor(work, 1, "F-10"), 0)
            for table in ("depositor", "contract", "product", "storage_cell", "lot", "release_request",
                          "warehouse_document", "stock_movement", "discrepancy"):
                self.assertEqual(work.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
        self.assertEqual(queries.count_active_cells(demo), 3)
        original = path.read_bytes()
        with self.assertRaises(FileExistsError):
            create_database(path, kind="demo")
        self.assertEqual(path.read_bytes(), original)

    def test_demo_reconciliation_matches_fifo_reference(self):
        cases = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))["cases"]
        expected = {case["case_id"]: case["expected"] for case in cases}
        before = self.database("demo-before-issue")
        after = self.database("demo")
        self.assertEqual(queries.count_active_cells(before), 3)
        self.assertEqual(queries.count_active_cells(after), 3)
        self.assertEqual(queries.stock_by_depositor(before, 1, "F-10"), 17)
        self.assertEqual(queries.stock_by_depositor(after, 1, "F-10"), 7)
        self.assertEqual(queries.stock_by_depositor(after, 2, "F-10"), 20)
        self.assertEqual(queries.stock_by_contract(after, 101, "F-10"), 7)
        self.assertEqual(plan_fifo(*queries.load_fifo_input(before, 1)), expected["earliest_allowed_lot_split_cells"])
        self.assertEqual(plan_fifo(*queries.load_fifo_input(after, 2)), expected["insufficient_after_issue"])

        self.assertEqual([(row["lot_id"], row["label_code"], row["quantity_units"])
                          for row in queries.stock_breakdown(after, 1, "F-10")], [(10, "Я02", 2), (20, "Я03", 5)])
        self.assertEqual([(row["lot_id"], row["quantity_units"]) for row in queries.cell_contents(after, 2)], [(10, 2)])
        history = queries.lot_history(after, 10)
        self.assertEqual([(row["document_number"], row["direction"], row["quantity_units"]) for row in history],
                         [("П-10", "in", 12), ("М-01", "out", 4), ("М-01", "in", 4), ("В-01", "out", 8),
                          ("В-01", "out", 2)])
        self.assertEqual((history[-1]["receipt_number"], history[-1]["request_number"]), ("П-10", "Р-01"))
        first = queries.request_reconciliation(after, 1)
        second = queries.request_reconciliation(after, 2)
        self.assertEqual((first["request_status"], second["request_status"]), ("fulfilled", "open"))
        self.assertEqual((first["requested_units"], first["issued_units"], first["difference_units"]), (10, 10, 0))
        self.assertEqual((second["requested_units"], second["issued_units"], second["difference_units"]), (8, 0, 8))
        discrepancy, = queries.picking_discrepancies(after, 1)
        self.assertEqual((discrepancy["reference_quantity_units"], discrepancy["observed_quantity_units"],
                          discrepancy["difference_units"]), (2, 1, 1))
        self.assertIsNotNone(discrepancy["resolved_at"])
        self.assertEqual(after.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_issue_posting_rejects_other_depositor_contract_and_sku(self):
        connection = self.database("demo")
        connection.execute("INSERT INTO contract VALUES (102, 1, 'A-02', '2026-11-01')")
        connection.execute("INSERT INTO product (sku, name) VALUES ('F-20', 'Filter F-20')")
        self.add_receipt(connection, 60, 102, "F-10")
        self.add_receipt(connection, 61, 101, "F-20")
        self.assertEqual(queries.stock_by_depositor(connection, 1, "F-10"), 12)
        self.assertEqual(plan_fifo(*queries.load_fifo_input(connection, 2)),
                         {"status": "insufficient_stock", "available_units": 7, "missing_units": 1})

        connection.execute(
            """INSERT INTO release_request (request_id, request_number, contract_id, sku, quantity_units,
                                             recipient_reference, registered_at)
               VALUES (3, 'R-03', 101, 'F-10', 1, 'Recipient A', ?)""",
            (AT,),
        )
        connection.execute(
            """INSERT INTO warehouse_document (document_id, document_number, document_type, created_at, request_id)
               VALUES (51, 'ISS-03', 'issue', ?, 3)""",
            (AT,),
        )
        for lot_id in (30, 60, 61):
            with self.subTest(lot_id=lot_id):
                connection.execute("DELETE FROM stock_movement WHERE document_id = 51")
                connection.execute(
                    """INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units)
                       VALUES (51, ?, 1, 'out', 1)""",
                    (lot_id,),
                )
                with self.assertRaisesRegex(sqlite3.IntegrityError, "issue_movement_does_not_match_request"):
                    post_document(connection, 51, AT, recipient_verified_at=AT)
                self.assertEqual(queries.request_reconciliation(connection, 3)["issued_units"], 0)

        self.assertEqual(connection.execute("SELECT status FROM warehouse_document WHERE document_id = 51").fetchone()[0],
                         "draft")
        self.assertEqual(queries.stock_by_depositor(connection, 2, "F-10"), 20)
        self.assertEqual(queries.stock_by_contract(connection, 102, "F-10"), 5)
        self.assertEqual(queries.stock_by_contract(connection, 101, "F-20"), 5)

    def test_posting_is_repeatable_and_posted_ledger_is_immutable(self):
        connection = self.database("demo-before-issue")
        connection.execute(
            """INSERT INTO warehouse_document (document_id, document_number, document_type, created_at, request_id)
               VALUES (50, 'ISS-01', 'issue', ?, 1)""",
            (AT,),
        )
        connection.execute(
            """INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units)
               VALUES (50, 10, 1, 'out', 8), (50, 10, 2, 'out', 2)""",
        )
        self.assertEqual(queries.stock_by_contract(connection, 101, "F-10"), 17)
        self.assertEqual(post_document(connection, 50, AT, recipient_verified_at=AT), 50)
        self.assertEqual(post_document(connection, 50, "2026-11-26T10:00:00Z"), 50)
        self.assertEqual(queries.stock_by_contract(connection, 101, "F-10"), 7)
        row = connection.execute("SELECT posted_at FROM warehouse_document WHERE document_id = 50").fetchone()
        self.assertEqual(row["posted_at"], AT)
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO warehouse_document (document_number, document_type, created_at, request_id)
                   VALUES ('another issue', 'issue', ?, 1)""",
                (AT,),
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "posted_movements_are_immutable"):
            connection.execute("DELETE FROM stock_movement WHERE document_id = 50")
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT OR REPLACE INTO warehouse_document
                   (document_id, document_number, document_type, created_at, request_id)
                   VALUES (50, 'new name', 'issue', ?, 1)""",
                (AT,),
            )
        self.assertEqual(queries.stock_by_contract(connection, 101, "F-10"), 7)

    def test_invalid_transfer_rolls_back_without_negative_stock(self):
        connection = self.database("demo")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "insufficient_stock_in_cell"):
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                connection.execute(
                    """INSERT INTO warehouse_document (document_id, document_number, document_type, created_at)
                       VALUES (55, 'M-02', 'transfer', ?)""",
                    (AT,),
                )
                connection.execute(
                    """INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units)
                       VALUES (55, 10, 2, 'out', 3), (55, 10, 3, 'in', 3)""",
                )
                post_document(connection, 55, AT)
        self.assertEqual(queries.stock_by_contract(connection, 101, "F-10"), 7)
        self.assertIsNone(connection.execute("SELECT 1 FROM warehouse_document WHERE document_id = 55").fetchone())

    def test_address_quantity_time_and_foreign_key_constraints(self):
        connection = self.database("demo")
        invalid = (
            "INSERT INTO storage_cell (label_code, zone, rack, tier, position) VALUES ('Я01', 'Z', 'R', 1, 9)",
            "INSERT INTO storage_cell (label_code, zone, rack, tier, position) VALUES ('NEW', 'Основная', 'Р01', 1, 1)",
            "UPDATE storage_cell SET status = 'archived' WHERE cell_id = 2",
            "UPDATE storage_cell SET label_code = 'NEW' WHERE cell_id = 1",
            "INSERT INTO contract VALUES (999, 999, 'bad FK', '2026-11-26')",
            "INSERT INTO contract VALUES (999, 1, 'bad date', '2026-02-29')",
            """INSERT INTO warehouse_document (document_number, document_type, created_at)
               VALUES ('bad timestamp', 'receipt', '2026-11-26T24:00:00Z')""",
            """INSERT INTO lot (lot_code, contract_id, sku, receipt_document_id, received_at,
                                receipt_expected_units, inspection_status)
               VALUES ('bad receipt', 101, 'F-10', 40, '2026-11-26T09:00:00Z', 1, 'accepted')""",
            "UPDATE release_request SET quantity_units = 1.5 WHERE request_id = 2",
            "UPDATE release_request SET quantity_units = 0 WHERE request_id = 2",
        )
        for statement in invalid:
            with self.subTest(statement=statement):
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement)
