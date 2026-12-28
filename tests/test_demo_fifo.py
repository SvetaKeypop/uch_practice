import unittest

from algorithms.demo_fifo import pick_filters


class FilterPickingTests(unittest.TestCase):
    def test_exact_balance(self):
        self.assertEqual(pick_filters(17), {
            "status": "ok",
            "lines": [
                {"lot_id": 10, "cell_id": 1, "quantity_units": 8},
                {"lot_id": 10, "cell_id": 2, "quantity_units": 4},
                {"lot_id": 20, "cell_id": 3, "quantity_units": 5},
            ],
        })

    def test_other_contract_cannot_cover_shortage(self):
        self.assertEqual(pick_filters(18), {
            "status": "insufficient_stock",
            "available_units": 17,
            "missing_units": 1,
        })
