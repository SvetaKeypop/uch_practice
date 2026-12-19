import argparse
import json
from contextlib import closing
from pathlib import Path

from algorithms.fifo import plan_fifo

from . import queries
from .connection import connect


def main():
    parser = argparse.ArgumentParser(description="Read the warehouse ledger and reconcile a release request.")
    parser.add_argument("database", type=Path)
    parser.add_argument("--request", type=int, default=1, help="Release request ID (default: 1)")
    parser.add_argument("--cell", type=int, default=2, help="Storage cell ID (default: 2)")
    parser.add_argument("--lot", type=int, default=10, help="Lot ID (default: 10)")
    args = parser.parse_args()

    with closing(connect(args.database, read_only=True)) as connection:
        connection.execute("BEGIN")
        request = queries.request_reconciliation(connection, args.request)
        report = {
            "active_cells": queries.count_active_cells(connection),
            "cell_contents": [dict(row) for row in queries.cell_contents(connection, args.cell)],
            "lot_history": [dict(row) for row in queries.lot_history(connection, args.lot)],
            "request": dict(request) if request is not None else None,
        }
        if request is not None:
            report["depositor_stock_units"] = queries.stock_by_depositor(
                connection, request["depositor_id"], request["sku"],
            )
            report["contract_stock_units"] = queries.stock_by_contract(
                connection, request["contract_id"], request["sku"],
            )
            report["stock_breakdown"] = [
                dict(row) for row in queries.stock_breakdown(connection, request["depositor_id"], request["sku"])
            ]
            report["picking_discrepancies"] = [dict(row) for row in queries.picking_discrepancies(connection, args.request)]
            if request["request_status"] == "open":
                stock, fifo_request = queries.load_fifo_input(connection, args.request)
                report["fifo_preview"] = plan_fifo(stock, fifo_request)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
