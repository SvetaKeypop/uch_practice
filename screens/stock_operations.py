from datetime import UTC, datetime

import streamlit as st

from algorithms.fifo import MAX_INT
from db import queries
from services import warehouse_setup as setup
from services.stock_operations import receive_stock, resolve_receipt, transfer_stock

from .selection import distinct_labels, product_labels, select_active_cell, select_contract
from .warehouse_setup import apply_change, receipt_timestamp


def _show_pending_receipts(connection):
    rows = queries.pending_receipts(connection)
    if not rows:
        return
    with st.expander(f"Приёмки на разборе · {len(rows)}", expanded=True):
        labels = {r["document_id"]: f"{r['document_number']} · партия {r['lot_code']}" for r in rows}
        selected = st.selectbox("Документ на разборе", list(labels), format_func=labels.get, key="review_receipt")
        row = next(r for r in rows if r["document_id"] == selected)
        units = row["observed_quantity_units"]
        st.text(f"{row['depositor_name']} · {row['contract_number']} · {row['sku']} · {row['label_code']}")
        st.text(f"Ожидалось {row['receipt_expected_units']} шт., фактически {units} шт. · {row['reason']}")
        if row["condition_note"] and row["condition_note"] != row["reason"]:
            st.text(row["condition_note"])
        if units:
            cell = select_active_cell(connection, f"review_cell_{selected}")
            if st.button(f"После осмотра принять {units} шт.", key=f"accept_{selected}", disabled=cell is None):
                apply_change(lambda: resolve_receipt(connection, selected, accept=True, cell_id=cell),
                             f"Приёмка {row['document_number']} проведена. Размещено {units} шт.")
        if st.button("Отказать в приёмке", key=f"reject_{selected}"):
            apply_change(lambda: resolve_receipt(connection, selected, accept=False),
                         f"Приёмка {row['document_number']} отменена без изменения остатков.")
    st.subheader("Новая приёмка")


def show_receipt(connection):
    st.title("Приёмка")
    _show_pending_receipts(connection)
    if not setup.storage_cells(connection, active_only=True):
        st.info("Для приёмки нужен хотя бы один подтверждённый адрес.")
        st.button("Перейти к настройке", on_click=lambda: st.session_state.update(page="Настройка склада"))
        return

    depositor_id, contract_id = select_contract(connection, "Приёмка")
    if contract_id is None:
        return
    products = product_labels(connection)
    if not products:
        st.info("Добавьте товар в разделе «Справочники».")
        return

    number = st.text_input("Номер документа", key="receipt_number")
    sku = st.selectbox("Артикул", list(products), format_func=products.get, key="receipt_sku")
    lot_code = st.text_input("Код партии", key="receipt_lot")
    today = datetime.now(UTC)
    left, right = st.columns(2)
    received_on = left.date_input("Дата фактической приёмки (UTC)", value=today.date(), key="receipt_date")
    received_time = right.time_input(
        "Время фактической приёмки (UTC)", value=today.time().replace(second=0, microsecond=0),
        step=60, key="receipt_time",
    )
    expected_units = left.number_input("Ожидаемое количество, шт.", min_value=1, max_value=MAX_INT, key="receipt_expected")
    actual_units = right.number_input("Фактическое количество, шт.", min_value=0, max_value=MAX_INT,
                                      value=1, key="receipt_actual")
    reason = ""
    if expected_units != actual_units:
        st.warning(f"Ожидалось {expected_units} шт., фактически {actual_units} шт.")
        reason = st.text_input("Причина расхождения", key="receipt_reason")
    inspection_status = st.selectbox(
        "Внешнее состояние", ["accepted", "needs_review"], index=None,
        format_func={"accepted": "Годен", "needs_review": "Обнаружено повреждение"}.get, key="receipt_inspection",
        placeholder="Выберите результат осмотра",
    )
    condition_note = st.text_input("Замечание по состоянию", key="receipt_condition")
    cell_id = select_active_cell(connection, "receipt_cell")

    with st.form("receipt_confirmation", enter_to_submit=False, clear_on_submit=True):
        confirmed = st.checkbox("Подтверждаю выбранный адрес", key=f"receipt_confirm_{cell_id}", disabled=cell_id is None)
        if st.form_submit_button("Сохранить приёмку", type="primary"):
            if cell_id is None:
                st.error("Выберите активную ячейку.")
                return
            if not confirmed:
                st.error("Подтвердите выбранную ячейку.")
                return
            apply_change(
                lambda: receive_stock(
                    connection, number=number, depositor_id=depositor_id, contract_id=contract_id,
                    sku=sku, lot_code=lot_code, received_at=receipt_timestamp(received_on, received_time), cell_id=cell_id,
                    expected_units=expected_units, actual_units=actual_units, inspection_status=inspection_status,
                    condition_note=condition_note, difference_reason=reason,
                ),
                lambda result: f"Приёмка {number.strip()} проведена. Размещено {actual_units} шт."
                if result.status == "posted" else f"Приёмка {number.strip()} сохранена на разбор. Остаток прежний.",
            )


def reset_transfer_fields():
    for key in ("transfer_number", "transfer_target", "transfer_quantity"):
        st.session_state.pop(key, None)


def show_transfer(connection):
    st.title("Перемещение")
    stock = queries.inventory(connection, available_only=True)
    if not stock:
        st.info("Нет доступного товара для перемещения. Проверьте остатки и незавершённые пересчёты.")
        return
    sources = distinct_labels({
        (row["lot_id"], row["cell_id"]): (
            f"{row['label_code']} · партия {row['lot_code']} · {row['sku']} · "
            f"{row['depositor_name']} / {row['contract_number']} · {row['quantity_units']} шт."
        )
        for row in stock
    })
    source = st.selectbox(
        "Партия и исходная ячейка", list(sources), index=None, format_func=sources.get, key="transfer_source",
        on_change=reset_transfer_fields, placeholder="Выберите партию и ячейку",
    )
    if source is None:
        return
    lot_id, source_cell_id = source
    targets = {row["cell_id"]: row["label_code"] for row in setup.storage_cells(connection, active_only=True)
               if row["cell_id"] != source_cell_id}
    if not targets:
        st.info("Подтвердите ещё одну ячейку в разделе «Настройка склада».")
        return

    with st.form(f"transfer_{lot_id}_{source_cell_id}", enter_to_submit=False):
        number = st.text_input("Номер документа", key="transfer_number")
        target_cell_id = st.selectbox(
            "Целевая ячейка", list(targets), index=None, format_func=targets.get, key="transfer_target",
            placeholder="Выберите ячейку",
        )
        quantity_units = st.number_input("К перемещению, шт.", min_value=1, max_value=MAX_INT, key="transfer_quantity")
        if st.form_submit_button("Провести перемещение", type="primary"):
            if target_cell_id is None:
                st.error("Выберите целевую ячейку.")
                return
            apply_change(
                lambda: transfer_stock(
                    connection, number=number, lot_id=lot_id, source_cell_id=source_cell_id,
                    target_cell_id=target_cell_id, quantity_units=quantity_units,
                ),
                f"Перемещение {number.strip()} проведено. Перенесено {quantity_units} шт.",
            )
