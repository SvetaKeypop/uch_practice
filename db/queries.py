"""Read the posted ledger and prepare a snapshot for FIFO."""

import sqlite3


def count_active_cells(connection: sqlite3.Connection) -> int:
    return connection.execute("SELECT count(*) FROM storage_cell WHERE status = 'active'").fetchone()[0]


def warehouse_is_configured(connection: sqlite3.Connection) -> bool:
    return bool(connection.execute(
        "SELECT EXISTS (SELECT 1 FROM storage_cell WHERE status IN ('active', 'archived'))",
    ).fetchone()[0])


def total_stock(connection: sqlite3.Connection) -> int:
    return connection.execute("SELECT coalesce(sum(quantity_units), 0) FROM stock_balance").fetchone()[0]


def cell_contents(connection: sqlite3.Connection, cell_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT depositor_id, contract_id, contract_number, sku, lot_id, label_code, quantity_units,
                  lot_code, name AS depositor_name
           FROM stock_detail JOIN depositor USING (depositor_id)
           WHERE cell_id = ? ORDER BY depositor_id, contract_id, sku, lot_id""",
        (cell_id,),
    ).fetchall()


def stock_by_contract(connection: sqlite3.Connection, contract_id: int, sku: str) -> int:
    return connection.execute(
        "SELECT coalesce(sum(quantity_units), 0) FROM stock_detail WHERE contract_id = ? AND sku = ?",
        (contract_id, sku),
    ).fetchone()[0]


def stock_by_depositor(connection: sqlite3.Connection, depositor_id: int, sku: str) -> int:
    return connection.execute(
        "SELECT coalesce(sum(quantity_units), 0) FROM stock_detail WHERE depositor_id = ? AND sku = ?",
        (depositor_id, sku),
    ).fetchone()[0]


def stock_breakdown(connection: sqlite3.Connection, depositor_id: int, sku: str) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT contract_id, contract_number, sku, lot_id, lot_code, cell_id, label_code, received_at, quantity_units
           FROM stock_detail WHERE depositor_id = ? AND sku = ?
           ORDER BY contract_id, received_at, lot_id, cell_id""",
        (depositor_id, sku),
    ).fetchall()


# Keep disputed units in the ledger, but exclude them from physical operations.
PENDING_PICKS = """
    SELECT lot_id, cell_id FROM discrepancy WHERE check_type = 'picking' AND resolved_at IS NULL
"""
STOCK_WITH_REVIEW = f"""
    SELECT s.*, (s.lot_id, s.cell_id) IN ({PENDING_PICKS}) AS on_hold
    FROM stock_detail AS s
"""


def inventory(
    connection: sqlite3.Connection, *, depositor_id: int | None = None, contract_id: int | None = None,
    sku: str | None = None, cell_id: int | None = None, available_only: bool = False,
) -> list[sqlite3.Row]:
    return connection.execute(
        f"""SELECT s.*, p.name AS depositor_name, g.name AS product_name
           FROM ({STOCK_WITH_REVIEW}) AS s JOIN depositor AS p USING (depositor_id) JOIN product AS g USING (sku)
           WHERE (:depositor_id IS NULL OR s.depositor_id = :depositor_id)
             AND (:contract_id IS NULL OR s.contract_id = :contract_id)
             AND (:sku IS NULL OR s.sku = :sku)
             AND (:cell_id IS NULL OR s.cell_id = :cell_id)
             AND s.quantity_units > 0
             AND (NOT :available_only OR (s.cell_status = 'active' AND s.inspection_status = 'accepted' AND NOT s.on_hold))
           ORDER BY p.name, s.contract_number, s.sku, s.received_at, s.lot_id, s.cell_id""",
        {"depositor_id": depositor_id, "contract_id": contract_id, "sku": sku, "cell_id": cell_id,
         "available_only": available_only},
    ).fetchall()


def lot_origin(connection: sqlite3.Connection, lot_id: int) -> sqlite3.Row | None:
    return connection.execute(
        """SELECT l.lot_code, l.sku, l.received_at, l.receipt_document_id, g.name AS product_name,
                  c.contract_number, c.contract_date, p.name AS depositor_name, d.document_number AS receipt_number
           FROM lot AS l JOIN contract AS c USING (contract_id) JOIN depositor AS p USING (depositor_id)
           JOIN product AS g USING (sku) JOIN warehouse_document AS d ON d.document_id = l.receipt_document_id
           WHERE l.lot_id = ?""",
        (lot_id,),
    ).fetchone()


def receipt_positions(connection: sqlite3.Connection, lot_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT s.label_code, s.zone, s.rack, s.tier, s.position, m.quantity_units
           FROM stock_movement AS m JOIN lot AS l USING (lot_id) JOIN storage_cell AS s USING (cell_id)
           JOIN warehouse_document AS d ON d.document_id = l.receipt_document_id
           WHERE m.lot_id = ? AND m.document_id = d.document_id AND d.status = 'posted' AND m.direction = 'in'
           ORDER BY m.movement_id""",
        (lot_id,),
    ).fetchall()


def issued_positions(connection: sqlite3.Connection, document_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT m.lot_id, l.lot_code, m.cell_id, s.label_code, l.received_at, m.quantity_units
           FROM stock_movement AS m JOIN lot AS l USING (lot_id) JOIN storage_cell AS s USING (cell_id)
           JOIN warehouse_document AS d USING (document_id)
           WHERE m.document_id = ? AND d.document_type = 'issue' AND d.status = 'posted' AND m.direction = 'out'
           ORDER BY m.movement_id""",
        (document_id,),
    ).fetchall()


def lot_history(connection: sqlite3.Connection, lot_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT m.movement_id, d.document_id, d.document_number, d.document_type, d.posted_at,
                  m.cell_id, s.label_code, m.direction, m.quantity_units,
                  receipt.document_id AS receipt_document_id, receipt.document_number AS receipt_number,
                  r.request_number, r.recipient_reference
           FROM stock_movement AS m
           JOIN warehouse_document AS d USING (document_id)
           JOIN storage_cell AS s USING (cell_id)
           JOIN lot AS l USING (lot_id)
           JOIN warehouse_document AS receipt ON receipt.document_id = l.receipt_document_id
           LEFT JOIN release_request AS r ON r.request_id = d.request_id
           WHERE m.lot_id = ? AND d.status = 'posted'
           ORDER BY d.posted_at, d.document_id, m.movement_id""",
        (lot_id,),
    ).fetchall()


def request_reconciliation(connection: sqlite3.Connection, request_id: int) -> sqlite3.Row | None:
    return connection.execute(
        """WITH actual AS (
               SELECT coalesce(sum(m.quantity_units), 0) AS issued_units
               FROM warehouse_document AS d JOIN stock_movement AS m USING (document_id)
               WHERE d.request_id = :request_id AND d.status = 'posted' AND m.direction = 'out'
           )
           SELECT r.request_id, r.request_number, c.depositor_id, r.contract_id, c.contract_number,
                  p.name AS depositor_name, r.sku, g.name AS product_name, r.recipient_reference,
                  d.document_id, d.document_number,
                  d.recipient_verified_at,
                  CASE WHEN actual.issued_units > 0 THEN 'fulfilled' ELSE r.workflow_status END AS request_status,
                  r.quantity_units AS requested_units,
                  actual.issued_units, r.quantity_units - actual.issued_units AS difference_units
           FROM release_request AS r JOIN contract AS c USING (contract_id)
           JOIN depositor AS p USING (depositor_id) JOIN product AS g USING (sku) CROSS JOIN actual
           LEFT JOIN warehouse_document AS d ON d.request_id = r.request_id AND d.status = 'posted'
           WHERE r.request_id = :request_id""",
        {"request_id": request_id},
    ).fetchone()


def picking_discrepancies(connection: sqlite3.Connection, request_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT d.lot_id, l.lot_code, d.cell_id, s.label_code, d.reference_quantity_units, d.observed_quantity_units,
                  d.reference_quantity_units - d.observed_quantity_units AS difference_units,
                  d.reason, d.recorded_at, d.resolved_at, d.discrepancy_id
           FROM discrepancy AS d JOIN storage_cell AS s USING (cell_id) JOIN lot AS l USING (lot_id)
           WHERE d.request_id = ? ORDER BY d.recorded_at, d.discrepancy_id""",
        (request_id,),
    ).fetchall()


def release_requests(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT r.request_id, r.request_number, p.name AS depositor_name, c.contract_number, r.sku, r.quantity_units,
                  CASE WHEN d.document_id IS NOT NULL THEN 'fulfilled' ELSE r.workflow_status END AS request_status
           FROM release_request AS r JOIN contract AS c USING (contract_id) JOIN depositor AS p USING (depositor_id)
           LEFT JOIN warehouse_document AS d ON d.request_id = r.request_id AND d.status = 'posted'
           ORDER BY r.request_id DESC""",
    ).fetchall()


def fifo_snapshot(connection, request):
    """Keep display labels beside the strict, language-independent FIFO input."""
    order = {field: request[field] for field in ("depositor_id", "contract_id", "sku")}
    order["quantity_units"] = request["requested_units"]
    rows = connection.execute(
        f"""SELECT depositor_id, contract_id, sku, lot_id, cell_id, received_at, quantity_units, lot_code, label_code
            FROM ({STOCK_WITH_REVIEW})
            WHERE contract_id = :contract_id AND sku = :sku AND depositor_id = :depositor_id
              AND cell_status = 'active' AND inspection_status = 'accepted' AND quantity_units > 0 AND NOT on_hold""",
        order,
    )
    stock, labels = [], {}
    for row in rows:
        item = dict(row)
        labels[row["lot_id"], row["cell_id"]] = row
        del item["lot_code"], item["label_code"]
        stock.append(item)
    return stock, order, labels


def load_fifo_input(connection: sqlite3.Connection, request_id: int) -> tuple[list[dict], dict] | None:
    request = request_reconciliation(connection, request_id)
    if request is None:
        return None
    stock, order, _ = fifo_snapshot(connection, request)
    return stock, order


def pending_receipts(connection, document_id=None):
    return connection.execute(
        """SELECT d.document_id, d.document_number, l.lot_id, l.lot_code, l.sku, l.received_at,
                  l.condition_note, l.receipt_expected_units, l.contract_id, c.contract_number,
                  c.depositor_id, p.name AS depositor_name, x.discrepancy_id, x.observed_quantity_units,
                  x.reason, s.label_code
           FROM warehouse_document AS d
           JOIN lot AS l ON l.receipt_document_id = d.document_id
           JOIN contract AS c USING (contract_id)
           JOIN depositor AS p USING (depositor_id)
           JOIN discrepancy AS x ON x.lot_id = l.lot_id AND x.check_type = 'receipt'
           LEFT JOIN storage_cell AS s ON s.cell_id = x.cell_id
           WHERE d.status = 'needs_review' AND x.resolved_at IS NULL
             AND (:id IS NULL OR d.document_id = :id)
           ORDER BY d.document_id""",
        {"id": document_id},
    ).fetchall()
