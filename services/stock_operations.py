import sqlite3
from dataclasses import dataclass

from db import queries

from .catalog import check_contract
from .posting import check_quantity, check_receipt_time, post_document, utc_now
from .warehouse_setup import clean_text


@dataclass(frozen=True)
class ReceiptResult:
    document_id: int
    status: str


def _create_document(connection, number, kind, now):
    return connection.execute(
        "INSERT INTO warehouse_document (document_number, document_type, created_at) VALUES (?, ?, ?)",
        (number, kind, now),
    ).lastrowid


def _add_movement(connection, document_id, lot_id, cell_id, direction, quantity_units):
    connection.execute(
        """INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units)
           VALUES (?, ?, ?, ?, ?)""",
        (document_id, lot_id, cell_id, direction, quantity_units),
    )


def _check_active_cell(connection, cell_id):
    if not connection.execute(
        "SELECT 1 FROM storage_cell WHERE cell_id = ? AND status = 'active'", (cell_id,),
    ).fetchone():
        raise ValueError("Выберите активную ячейку.")


def receive_stock(
    connection: sqlite3.Connection, *, number: str, depositor_id: int, contract_id: int,
    sku: str, lot_code: str, received_at: str, cell_id: int, expected_units: int, actual_units: int,
    inspection_status: str | None, condition_note: str = "", difference_reason: str = "",
    opening_balance: bool = False,
) -> ReceiptResult:
    """Record one inspected lot. Only positive, accepted quantities enter the ledger."""
    number = clean_text(number, "Номер документа")
    lot_code = clean_text(lot_code, "Код партии")
    sku = clean_text(sku, "Артикул")
    check_quantity(expected_units, "Ожидаемое количество")
    check_quantity(actual_units, "Фактическое количество", minimum=0)
    if inspection_status not in ("accepted", "needs_review"):
        raise ValueError("Укажите результат внешнего осмотра.")
    if opening_balance and (inspection_status != "accepted" or expected_units != actual_units):
        raise ValueError("Начальный остаток должен соответствовать проверенному факту.")
    condition_note = condition_note.strip() or None
    if inspection_status == "needs_review" and not condition_note:
        raise ValueError("Опишите повреждение товара.")
    reason = None
    if expected_units != actual_units:
        if not (reason := difference_reason.strip()):
            raise ValueError(f"Ожидалось {expected_units} шт., фактически {actual_units} шт. Укажите причину расхождения.")

    now = utc_now()
    check_receipt_time(received_at, now)
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        check_contract(connection, depositor_id, contract_id, received_at[:10])

        existing = connection.execute(
            """SELECT d.document_id, d.status, l.contract_id, l.sku, l.lot_code, l.received_at,
                      l.receipt_expected_units, l.inspection_status, l.condition_note,
                      coalesce(m.cell_id, x.cell_id), coalesce(m.quantity_units, x.observed_quantity_units),
                      CASE WHEN l.receipt_expected_units <> coalesce(m.quantity_units, x.observed_quantity_units)
                           THEN x.reason END,
                      o.document_id AS opening_id
               FROM warehouse_document AS d
               LEFT JOIN lot AS l ON l.receipt_document_id = d.document_id
               LEFT JOIN stock_movement AS m ON m.document_id = d.document_id AND m.lot_id = l.lot_id
               LEFT JOIN discrepancy AS x ON x.lot_id = l.lot_id AND x.check_type = 'receipt'
               LEFT JOIN opening_balance AS o ON o.document_id = d.document_id
               WHERE d.document_type = 'receipt' AND d.document_number = ?""",
            (number,),
        ).fetchall()
        if existing:
            row = existing[0]
            details = (contract_id, sku, lot_code, received_at, expected_units, inspection_status,
                       condition_note, cell_id, actual_units, reason)
            if (len(existing) == 1 and (row["opening_id"] is not None) == opening_balance
                    and row["status"] in ("posted", "needs_review")
                    and row[2:-1] == details):
                return ReceiptResult(row["document_id"], row["status"])
            raise ValueError("Номер уже занят документом с другими данными.")

        _check_active_cell(connection, cell_id)
        if not connection.execute("SELECT 1 FROM product WHERE sku = ?", (sku,)).fetchone():
            raise ValueError("Артикул отсутствует в справочнике товаров.")

        document_id = _create_document(connection, number, "receipt", now)
        if opening_balance:
            connection.execute("INSERT INTO opening_balance (document_id) VALUES (?)", (document_id,))
        lot_id = connection.execute(
            """INSERT INTO lot (lot_code, contract_id, sku, receipt_document_id, received_at,
                               receipt_expected_units, inspection_status, condition_note)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (lot_code, contract_id, sku, document_id, received_at, expected_units, inspection_status, condition_note),
        ).lastrowid
        needs_review = inspection_status == "needs_review" or actual_units == 0
        if reason or needs_review:
            connection.execute(
                """INSERT INTO discrepancy (check_type, lot_id, cell_id, observed_quantity_units, reason, recorded_at)
                   VALUES ('receipt', ?, ?, ?, ?, ?)""",
                (lot_id, cell_id, actual_units, reason or condition_note, now),
            )
        if needs_review:
            connection.execute("UPDATE warehouse_document SET status = 'needs_review' WHERE document_id = ?", (document_id,))
            return ReceiptResult(document_id, "needs_review")

        _add_movement(connection, document_id, lot_id, cell_id, "in", actual_units)
        return ReceiptResult(post_document(connection, document_id, now), "posted")


def resolve_receipt(connection, document_id: int, *, accept: bool, cell_id: int | None = None):
    """Resolve a single-lot receipt once, preserving the original inspection and count."""
    if type(document_id) is not int or type(accept) is not bool:
        raise ValueError("Выберите приёмку и решение по ней.")
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        pending = queries.pending_receipts(connection, document_id)
        if len(pending) != 1:
            raise ValueError("Приёмка уже разобрана или недоступна. Обновите список.")
        row = pending[0]
        now = utc_now()
        if accept:
            check_contract(connection, row["depositor_id"], row["contract_id"], row["received_at"][:10])
            units = row["observed_quantity_units"]
            if units == 0:
                raise ValueError("При нулевом количестве доступен только отказ в приёмке.")
            _check_active_cell(connection, cell_id)
            connection.execute("UPDATE lot SET inspection_status = 'accepted' WHERE lot_id = ?", (row["lot_id"],))
            connection.execute("UPDATE warehouse_document SET status = 'draft' WHERE document_id = ?", (document_id,))
            _add_movement(connection, document_id, row["lot_id"], cell_id, "in", units)
            post_document(connection, document_id, now)
        else:
            connection.execute("UPDATE warehouse_document SET status = 'cancelled' WHERE document_id = ?", (document_id,))
        connection.execute("UPDATE discrepancy SET resolved_at = ? WHERE discrepancy_id = ?",
                           (now, row["discrepancy_id"]))


def transfer_stock(
    connection: sqlite3.Connection, *, number: str, lot_id: int, source_cell_id: int,
    target_cell_id: int, quantity_units: int,
) -> int:
    """Post both sides of one transfer, or return the previously posted document ID."""
    number = clean_text(number, "Номер документа")
    check_quantity(quantity_units, "Количество к перемещению")
    if source_cell_id == target_cell_id:
        raise ValueError("Выберите разные исходную и целевую ячейки.")

    now = utc_now()
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        existing = connection.execute(
            """SELECT d.document_id, d.status, m.direction, m.lot_id, m.cell_id, m.quantity_units
               FROM warehouse_document AS d LEFT JOIN stock_movement AS m USING (document_id)
               WHERE d.document_type = 'transfer' AND d.document_number = ?""",
            (number,),
        ).fetchall()
        if existing:
            expected = {("out", lot_id, source_cell_id, quantity_units), ("in", lot_id, target_cell_id, quantity_units)}
            if len(existing) == 2 and existing[0]["status"] == "posted" and {row[2:] for row in existing} == expected:
                return existing[0]["document_id"]
            raise ValueError("Номер уже занят документом с другими данными.")

        active_cells = connection.execute(
            "SELECT count(*) FROM storage_cell WHERE cell_id IN (?, ?) AND status = 'active'",
            (source_cell_id, target_cell_id),
        ).fetchone()[0]
        if active_cells != 2:
            raise ValueError("Исходная и целевая ячейки должны быть активными.")
        if connection.execute(
            f"SELECT 1 FROM ({queries.PENDING_PICKS}) WHERE lot_id = ? AND cell_id IN (?, ?)",
            (lot_id, source_cell_id, target_cell_id),
        ).fetchone():
            raise ValueError("Партия в одной из ячеек на пересчёте. Перемещение временно недоступно.")
        balance = connection.execute(
            "SELECT quantity_units FROM stock_balance WHERE lot_id = ? AND cell_id = ?", (lot_id, source_cell_id),
        ).fetchone()
        available = balance["quantity_units"] if balance is not None else 0
        if quantity_units > available:
            raise ValueError(f"Запрошено {quantity_units} шт. В исходной ячейке доступно {available} шт.")

        document_id = _create_document(connection, number, "transfer", now)
        _add_movement(connection, document_id, lot_id, source_cell_id, "out", quantity_units)
        _add_movement(connection, document_id, lot_id, target_cell_id, "in", quantity_units)
        return post_document(connection, document_id, now)
