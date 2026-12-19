import sqlite3
import unicodedata
from collections import defaultdict


def clean_text(value: str, label: str) -> str:
    text = unicodedata.normalize("NFKC", value).strip()
    if not text:
        raise ValueError(f"Заполните поле «{label}».")
    return text


def warehouse_name(connection: sqlite3.Connection) -> str:
    row = connection.execute("SELECT name FROM warehouse_settings WHERE setting_id = 1").fetchone()
    return row[0] if row is not None else ""


def save_warehouse_name(connection: sqlite3.Connection, name: str) -> None:
    connection.execute(
        """INSERT INTO warehouse_settings VALUES (1, ?)
           ON CONFLICT(setting_id) DO UPDATE SET name = excluded.name""",
        (clean_text(name, "Название склада"),),
    )


def draft_cells(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute("SELECT * FROM cell_setup_draft ORDER BY draft_id").fetchall()


def storage_cells(connection: sqlite3.Connection, *, active_only: bool = False) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT * FROM storage_cell WHERE NOT ? OR status = 'active'
           ORDER BY zone, rack, tier, position, cell_id""",
        (active_only,),
    ).fetchall()


def _draft_condition(draft_id, expected):
    if expected is None:
        return "draft_id = ?", (draft_id,)
    if expected["draft_id"] != draft_id:
        raise ValueError("Выбрана другая строка черновика.")
    return (
        "draft_id = ? AND (label_code, zone, rack, tier, position) = (?, ?, ?, ?, ?)",
        (draft_id, expected["label_code"], expected["zone"], expected["rack"], expected["tier"], expected["position"]),
    )


def save_draft_cell(connection, draft_id, label_code, zone, rack, tier, position, *, expected=None):
    fields = (clean_text(label_code, "Код этикетки"), clean_text(zone, "Зона"), clean_text(rack, "Стеллаж"),
              tier, position)
    if draft_id is None:
        connection.execute(
            "INSERT INTO cell_setup_draft (label_code, zone, rack, tier, position) VALUES (?, ?, ?, ?, ?)", fields,
        )
        return
    condition, params = _draft_condition(draft_id, expected)
    if not connection.execute(
        f"UPDATE cell_setup_draft SET label_code = ?, zone = ?, rack = ?, tier = ?, position = ? WHERE {condition}",
        (*fields, *params),
    ).rowcount:
        raise ValueError("Строка черновика изменилась. Сверьте актуальный адрес перед сохранением.")


def remove_draft_cell(connection, draft_id, *, expected=None):
    condition, params = _draft_condition(draft_id, expected)
    removed = connection.execute(f"DELETE FROM cell_setup_draft WHERE {condition}", params).rowcount
    if expected is not None and not removed:
        raise ValueError("Строка черновика изменилась. Сверьте актуальный адрес перед удалением.")


def draft_conflicts(drafts, cells) -> list[str]:
    by_code = defaultdict(list)
    by_address = defaultdict(list)
    for row in [*drafts, *cells]:
        is_draft = "draft_id" in row.keys()
        label = f"черновик №{row['draft_id']} ({row['label_code']})" if is_draft else f"ячейка {row['label_code']}"
        code, zone, rack = (clean_text(row[field], field).casefold() for field in ("label_code", "zone", "rack"))
        by_code[code].append((label, is_draft))
        by_address[(zone, rack, row["tier"], row["position"])].append((label, is_draft))
    return [
        f"{reason} совпадает у строк: {', '.join(label for label, _ in group)}."
        for reason, groups in (("Код этикетки", by_code), ("Полный адрес", by_address))
        for group in groups.values() if len(group) > 1 and any(is_draft for _, is_draft in group)
    ]


def confirm_cells(connection: sqlite3.Connection, *, expected=None) -> int:
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        drafts = [dict(row) for row in draft_cells(connection)]
        if expected is not None and (not expected or drafts != expected):
            raise ValueError("Черновики изменились. Сверьте обновлённый предпросмотр и подтвердите адреса заново.")
        if not drafts:
            return 0
        if not warehouse_name(connection):
            raise ValueError("Сначала сохраните название склада.")
        conflicts = draft_conflicts(drafts, storage_cells(connection))
        if conflicts:
            raise ValueError("\n".join(conflicts))
        connection.executemany(
            """INSERT INTO storage_cell (label_code, zone, rack, tier, position, status)
               VALUES (:label_code, :zone, :rack, :tier, :position, 'active')""",
            drafts,
        )
        connection.execute("DELETE FROM cell_setup_draft")
        return len(drafts)


def archive_cell(connection: sqlite3.Connection, cell_id: int) -> None:
    try:
        connection.execute("UPDATE storage_cell SET status = 'archived' WHERE cell_id = ? AND status = 'active'", (cell_id,))
    except sqlite3.IntegrityError as error:
        if str(error) == "cell_has_stock":
            raise ValueError("В ячейке есть остаток. Сначала освободите её.") from error
        raise
