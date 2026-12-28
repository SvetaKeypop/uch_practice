"""Подбор фильтров F-10 без базы данных: python -m algorithms.demo_fifo 10."""

import argparse
import json

from .fifo import plan_fifo
from .run_fifo_cases import FIXTURE_PATH


def pick_filters(quantity):
    cases = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))["cases"]
    inputs = next(case["input"] for case in cases
                  if case["case_id"] == "earliest_allowed_lot_split_cells")
    request = {**inputs["request"], "quantity_units": quantity}
    return plan_fifo(inputs["stock"], request)


def main():
    parser = argparse.ArgumentParser(description="Отбор F-10 по договору 101")
    parser.add_argument("quantity", type=int, nargs="?", default=10)
    args = parser.parse_args()
    result = pick_filters(args.quantity)
    if result["status"] == "invalid_quantity":
        parser.error("Укажите целое количество от 1 до 2147483647.")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
