import sqlite3
from datetime import UTC, datetime

from algorithms.fifo import MAX_INT


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def check_receipt_time(received_at: str, now: str) -> None:
    try:
        receipt_time = datetime.fromisoformat(received_at)
        canonical_time = receipt_time.isoformat(timespec="seconds").replace("+00:00", "Z")
    except (TypeError, ValueError) as error:
        raise ValueError("Укажите корректные дату и время приёмки в UTC.") from error
    if receipt_time.utcoffset() != UTC.utcoffset(None) or canonical_time != received_at:
        raise ValueError("Укажите дату и время приёмки в формате YYYY-MM-DDTHH:mm:ssZ.")
    if received_at > now:
        raise ValueError("Фактическое время приёмки должно быть не позже текущего времени UTC.")


def check_quantity(value: int, label: str, *, minimum: int = 1) -> None:
    if type(value) is not int or not minimum <= value <= MAX_INT:
        raise ValueError(f"{label}: укажите целое число от {minimum} до {MAX_INT} шт.")


def post_document(
    connection: sqlite3.Connection,
    document_id: int,
    posted_at: str,
    *,
    recipient_verified_at: str | None = None,
) -> int:
    """Post prepared movements. A caller may include this write in its own transaction."""
    connection.execute(
        """UPDATE warehouse_document
           SET status = 'posted', posted_at = ?,
               recipient_verified_at = coalesce(?, recipient_verified_at)
           WHERE document_id = ? AND status = 'draft'""",
        (posted_at, recipient_verified_at, document_id),
    )
    posted = connection.execute(
        "SELECT 1 FROM warehouse_document WHERE document_id = ? AND status = 'posted'",
        (document_id,),
    ).fetchone()
    if posted is None:
        raise ValueError(f"Document {document_id} must be a draft or already posted")
    return document_id
