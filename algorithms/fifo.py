"""Procedural FIFO planning for a snapshot of available stock."""

import re
from datetime import datetime
from operator import itemgetter


MAX_INT = 2_147_483_647
MATCH_FIELDS = ("depositor_id", "contract_id", "sku")
REQUEST_FIELDS = {*MATCH_FIELDS, "quantity_units", "selection_mode"}
STOCK_INTEGER_FIELDS = ("depositor_id", "contract_id", "lot_id", "cell_id", "quantity_units")
STOCK_FIELDS = {*STOCK_INTEGER_FIELDS, "sku", "received_at"}
RECEIPT_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def _is_positive_int(value):
    return type(value) is int and 1 <= value <= MAX_INT


def _is_nonempty_string(value):
    return isinstance(value, str) and bool(value)


def _valid_stock_row(row):
    if not isinstance(row, dict) or row.keys() != STOCK_FIELDS:
        return False
    if not all(_is_positive_int(row[field]) for field in STOCK_INTEGER_FIELDS):
        return False
    if not _is_nonempty_string(row["sku"]):
        return False

    timestamp = row["received_at"]
    if not isinstance(timestamp, str) or not RECEIPT_TIMESTAMP.fullmatch(timestamp):
        return False
    try:
        datetime.fromisoformat(timestamp)
    except ValueError:
        return False
    return True


def _build_pick_lines(candidates, remaining_units):
    # Fixed-width UTC timestamps sort chronologically as strings.
    candidates.sort(key=itemgetter("received_at", "lot_id", "cell_id"))
    lines = []
    for row in candidates:
        picked_units = min(remaining_units, row["quantity_units"])
        lines.append({
            "lot_id": row["lot_id"],
            "cell_id": row["cell_id"],
            "quantity_units": picked_units,
        })
        remaining_units -= picked_units
        if remaining_units == 0:
            break
    return lines


def plan_fifo(stock, request):
    """Return an ordered pick plan or a status without modifying either input."""
    if not isinstance(request, dict) or not request.keys() <= REQUEST_FIELDS:
        return {"status": "invalid_request"}
    mode = request.get("selection_mode", "fifo")
    if (
        not _is_positive_int(request.get("depositor_id"))
        or not _is_positive_int(request.get("contract_id"))
        or not _is_nonempty_string(request.get("sku"))
        or not _is_nonempty_string(mode)
    ):
        return {"status": "invalid_request"}
    requested_units = request.get("quantity_units")
    if not _is_positive_int(requested_units):
        return {"status": "invalid_quantity"}
    if mode != "fifo":
        return {"status": "unsupported_mode"}
    if not isinstance(stock, list):
        return {"status": "invalid_snapshot"}

    return _plan_stock(stock, request, validate_rows=True)


def _plan_stock(stock, request, *, validate_rows=False):
    requested_units = request["quantity_units"]
    candidates = []
    available_units = 0
    for row in stock:
        if validate_rows and not _valid_stock_row(row):
            return {"status": "invalid_snapshot"}
        if all(row[field] == request[field] for field in MATCH_FIELDS):
            candidates.append(row)
            available_units += row["quantity_units"]

    if available_units < requested_units:
        return {
            "status": "insufficient_stock",
            "available_units": available_units,
            "missing_units": requested_units - available_units,
        }
    return {"status": "ok", "lines": _build_pick_lines(candidates, requested_units)}
