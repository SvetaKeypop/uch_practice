import copy
import json
import unittest

from algorithms.fifo import plan_fifo
from algorithms.run_fifo_cases import FIXTURE_PATH


CASES = {
    case["case_id"]: case
    for case in json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))["cases"]
}


class FifoTests(unittest.TestCase):
    def test_shared_cases_and_input_preservation(self):
        for case_id, case in CASES.items():
            with self.subTest(case=case_id):
                inputs = copy.deepcopy(case["input"])
                self.assertEqual(plan_fifo(**inputs), case["expected"])
                self.assertEqual(inputs, case["input"])

    def test_movement_timestamp_would_change_result(self):
        case = CASES["moved_lot_keeps_receipt_priority"]
        inputs = copy.deepcopy(case["input"])
        self.assertEqual(plan_fifo(**inputs), case["expected"])

        moved_row = next(row for row in inputs["stock"] if row["lot_id"] == 10)
        moved_row["received_at"] = case["context"]["movement_occurred_at"]
        self.assertEqual(plan_fifo(**inputs), {
            "status": "ok",
            "lines": [{"lot_id": 20, "cell_id": 3, "quantity_units": 4}],
        })

    def test_request_error_precedence(self):
        request_without_quantity = {
            "depositor_id": 1,
            "contract_id": 101,
            "sku": "F-10",
            "selection_mode": "fefo",
        }
        request_with_quantity = {**request_without_quantity, "quantity_units": 1}
        checks = (
            ({**request_without_quantity, "extra": True}, "invalid_request"),
            ({**request_without_quantity, "selection_mode": ""}, "invalid_request"),
            (request_without_quantity, "invalid_quantity"),
            (request_with_quantity, "unsupported_mode"),
            ({**request_with_quantity, "selection_mode": "fifo"}, "invalid_snapshot"),
        )
        for request, status in checks:
            with self.subTest(request=request):
                self.assertEqual(plan_fifo(None, request), {"status": status})

    def test_quantities_must_be_positive_json_integers(self):
        request = CASES["empty_stock"]["input"]["request"]
        for token in ("true", '"1"', "1.0", "1e0", "2147483648"):
            with self.subTest(token=token):
                invalid_request = {**request, "quantity_units": json.loads(token)}
                self.assertEqual(plan_fifo([], invalid_request), {"status": "invalid_quantity"})

    def test_validates_rows_outside_the_requested_contract(self):
        valid_inputs = CASES["earliest_allowed_lot_split_cells"]["input"]
        for field, value in (
            ("lot_id", True),
            ("cell_id", "1"),
            ("quantity_units", 2_147_483_648),
            ("received_at", "2026-02-29T06:00:00Z"),
            ("received_at", "2026-11-26T24:00:00Z"),
            ("received_at", "2026-11-26T06:00:00+00:00"),
            ("received_at", "0000-01-01T00:00:00Z"),
            ("extra", True),
        ):
            with self.subTest(field=field, value=value):
                inputs = copy.deepcopy(valid_inputs)
                other_depositor = next(row for row in inputs["stock"] if row["depositor_id"] == 2)
                other_depositor[field] = value
                self.assertEqual(plan_fifo(**inputs), {"status": "invalid_snapshot"})

    def test_total_availability_can_exceed_the_per_row_limit(self):
        request = {**CASES["empty_stock"]["input"]["request"], "quantity_units": 2_147_483_647}
        stock = [
            {**request, "lot_id": 20, "cell_id": 1, "received_at": "9999-12-31T23:59:59Z"},
            {**request, "lot_id": 10, "cell_id": 1, "received_at": "0001-01-01T00:00:00Z"},
        ]
        self.assertEqual(plan_fifo(stock, request), {
            "status": "ok",
            "lines": [{"lot_id": 10, "cell_id": 1, "quantity_units": 2_147_483_647}],
        })
