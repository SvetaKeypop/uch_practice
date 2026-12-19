import sqlite3
from dataclasses import dataclass

from algorithms.fifo import plan_fifo
from db import queries

from .catalog import check_contract
from .posting import check_quantity, post_document, utc_now
from .warehouse_setup import clean_text


@dataclass(frozen=True)
class PickLine:
    lot_id: int
    lot_code: str
    cell_id: int
    cell_code: str
    received_at: str
    quantity_units: int


@dataclass(frozen=True)
class IssuePreview:
    request_id: int
    status: str
    requested_units: int
    recipient: str
    lines: tuple[PickLine, ...] = ()
    available_units: int | None = None
    missing_units: int | None = None
    review_revision: int = 0
    document_id: int | None = None
    document_number: str | None = None


@dataclass(frozen=True)
class Confirmation:
    preview: IssuePreview
    plan_changed: bool = False


def register_request(
    connection: sqlite3.Connection, *, number: str, depositor_id: int, contract_id: int,
    sku: str, quantity_units: int, recipient: str,
) -> int:
    """Save a customer order without reserving stock."""
    number = clean_text(number, "Номер распоряжения")
    sku = clean_text(sku, "Артикул")
    recipient = clean_text(recipient, "Получатель по распоряжению")
    check_quantity(quantity_units, "Запрошенное количество")

    now = utc_now()
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        check_contract(connection, depositor_id, contract_id, now[:10])
        if not connection.execute("SELECT 1 FROM product WHERE sku = ?", (sku,)).fetchone():
            raise ValueError("Артикул отсутствует в справочнике товаров.")
        row = connection.execute(
            """INSERT INTO release_request (request_number, contract_id, sku, quantity_units, recipient_reference, registered_at)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (contract_id, request_number) DO NOTHING
               RETURNING request_id""",
            (number, contract_id, sku, quantity_units, recipient, now),
        ).fetchone()
        if row is not None:
            return row["request_id"]
        previous = connection.execute(
            """SELECT request_id, sku, quantity_units, recipient_reference FROM release_request
               WHERE contract_id = ? AND request_number = ?""",
            (contract_id, number),
        ).fetchone()
        if previous[1:] == (sku, quantity_units, recipient):
            return previous["request_id"]
        raise ValueError("По этому договору уже есть распоряжение с таким номером и другими данными.")


def _preview(connection: sqlite3.Connection, request_id: int) -> IssuePreview:
    request = queries.request_reconciliation(connection, request_id)
    if request is None:
        raise ValueError("Распоряжение не найдено.")
    fields = dict(request_id=request_id, requested_units=request["requested_units"], recipient=request["recipient_reference"])
    if request["request_status"] != "open":
        return IssuePreview(status=request["request_status"], **fields,
                            document_id=request["document_id"], document_number=request["document_number"])

    stock, fifo_request, details = queries.fifo_snapshot(connection, request)
    plan = plan_fifo(stock, fifo_request)
    if plan["status"] == "insufficient_stock":
        return IssuePreview(status="insufficient_stock", **fields,
                            available_units=plan["available_units"], missing_units=plan["missing_units"])
    if plan["status"] != "ok":
        raise ValueError("Проверьте данные распоряжения и остатки. Расчёт FIFO отклонён.")

    # A recount requires a fresh confirmation, even when it yields the same lines.
    revision = connection.execute(
        "SELECT coalesce(max(discrepancy_id), 0) FROM discrepancy WHERE request_id = ?", (request_id,),
    ).fetchone()[0]
    lines = []
    for line in plan["lines"]:
        row = details[line["lot_id"], line["cell_id"]]
        lines.append(PickLine(line["lot_id"], row["lot_code"], line["cell_id"], row["label_code"],
                              row["received_at"], line["quantity_units"]))
    return IssuePreview(status="ready", **fields, lines=tuple(lines), review_revision=revision)


def preview_issue(connection: sqlite3.Connection, request_id: int) -> IssuePreview:
    """Read one consistent snapshot for the displayed pick list."""
    connection.execute("BEGIN")
    with connection:
        return _preview(connection, request_id)


def confirm_issue(
    connection: sqlite3.Connection, expected: IssuePreview, *, observed_units: tuple[int | None, ...],
    recipient_verified: bool, discrepancy_reason: str = "",
) -> Confirmation:
    """Replan under the write lock and apply at most one confirmed issue per request."""
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        current = _preview(connection, expected.request_id)
        if current.status != "ready":
            return Confirmation(current)
        if current != expected:
            return Confirmation(current, plan_changed=True)

        if len(observed_units) != len(current.lines) or any(
            type(quantity) is not int or not 0 <= quantity <= line.quantity_units
            for line, quantity in zip(current.lines, observed_units)
        ):
            raise ValueError("Укажите фактическое количество от нуля до количества к выдаче в каждой строке.")
        short = [(line, actual) for line, actual in zip(current.lines, observed_units)
                 if actual < line.quantity_units]
        now = utc_now()
        if short:
            reason = clean_text(discrepancy_reason, "Причина недобора")
            connection.executemany(
                """INSERT INTO discrepancy (check_type, lot_id, cell_id, request_id, reference_quantity_units,
                                             observed_quantity_units, reason, recorded_at)
                   VALUES ('picking', ?, ?, ?, ?, ?, ?, ?)""",
                [(line.lot_id, line.cell_id, current.request_id, line.quantity_units, actual, reason, now)
                 for line, actual in short],
            )
            connection.execute("UPDATE release_request SET workflow_status = 'needs_review' WHERE request_id = ?",
                               (current.request_id,))
            return Confirmation(_preview(connection, current.request_id))

        if recipient_verified is not True:
            raise ValueError("Подтвердите сверку получателя по распоряжению.")

        document = connection.execute(
            "SELECT document_id, status FROM warehouse_document WHERE request_id = ?", (current.request_id,),
        ).fetchone()
        if document is None:
            base_number = f"В-{current.request_id:02d}"
            number = base_number
            suffix = 2
            while connection.execute(
                "SELECT 1 FROM warehouse_document WHERE document_type = 'issue' AND document_number = ?", (number,),
            ).fetchone():
                number = f"{base_number}-{suffix}"
                suffix += 1
            document_id = connection.execute(
                """INSERT INTO warehouse_document (document_number, document_type, request_id, created_at)
                   VALUES (?, 'issue', ?, ?)""",
                (number, current.request_id, now),
            ).lastrowid
        else:
            if document["status"] != "draft":
                raise ValueError("У распоряжения уже есть документ выдачи, который требует разбора.")
            document_id = document["document_id"]
            connection.execute("DELETE FROM stock_movement WHERE document_id = ?", (document_id,))
        connection.executemany(
            """INSERT INTO stock_movement (document_id, lot_id, cell_id, direction, quantity_units)
               VALUES (?, ?, ?, 'out', ?)""",
            [(document_id, line.lot_id, line.cell_id, line.quantity_units) for line in current.lines],
        )
        post_document(connection, document_id, now, recipient_verified_at=now)
        return Confirmation(_preview(connection, current.request_id))


def finish_pick_review(connection: sqlite3.Connection, request_id: int, reviewed_ids: tuple[int, ...]) -> None:
    """Record a physical recount and allow a fresh plan without adjusting stock."""
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        unresolved = connection.execute(
            """SELECT discrepancy_id FROM discrepancy
               WHERE request_id = ? AND check_type = 'picking' AND resolved_at IS NULL""",
            (request_id,),
        )
        if not reviewed_ids or set(reviewed_ids) != {row[0] for row in unresolved}:
            raise ValueError("Расхождения изменились. Сверьте текущие строки и подтвердите пересчёт заново.")
        if not connection.execute(
            "UPDATE release_request SET workflow_status = 'open' WHERE request_id = ? AND workflow_status = 'needs_review'",
            (request_id,),
        ).rowcount:
            raise ValueError("Распоряжение больше не находится на разборе.")
        connection.execute(
            """UPDATE discrepancy SET resolved_at = ?
               WHERE request_id = ? AND check_type = 'picking' AND resolved_at IS NULL""",
            (utc_now(), request_id),
        )
