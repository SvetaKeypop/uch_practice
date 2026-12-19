import sqlite3

from .stock_operations import receive_stock


def post_opening_balance(
    connection: sqlite3.Connection, *, number: str, depositor_id: int, contract_id: int,
    sku: str, lot_code: str, received_at: str, cell_id: int, quantity_units: int,
) -> int:
    """Post one lot in one cell. Repeating the same document returns its ID."""
    return receive_stock(
        connection, number=number, depositor_id=depositor_id, contract_id=contract_id,
        sku=sku, lot_code=lot_code, received_at=received_at, cell_id=cell_id,
        expected_units=quantity_units, actual_units=quantity_units,
        inspection_status="accepted", opening_balance=True,
    ).document_id
