import sqlite3

import streamlit as st

from algorithms.fifo import MAX_INT
from db import queries
from services import issues

from .navigation import ISSUES_PAGE, STOCK_PAGE
from .records import show_lot_documents
from .selection import distinct_labels, product_labels, select_contract
from .warehouse_setup import apply_change


REQUEST_STATUS = {
    "open": ("К подбору", "Открыть для отбора"),
    "needs_review": ("На разборе", "Открыть разбор"),
    "fulfilled": ("Исполнена", "Открыть выдачу"),
    "cancelled": ("Отменена", "Посмотреть заявку"),
}


def _select_request(request_id=None):
    st.session_state["issue_request"] = request_id
    st.session_state.pop("issue_preview", None)
    st.session_state.pop("issue_changed_plan", None)


def _select_registered_request(connection, **data):
    _select_request(issues.register_request(connection, **data))


def _show_registration(connection, *, expanded):
    with st.expander("Новое распоряжение", expanded=expanded):
        depositor_id, contract_id = select_contract(connection, "Выдача")
        if contract_id is None:
            return
        products = product_labels(connection)
        if not products:
            st.info("Добавьте товар в разделе «Справочники».")
            return
        with st.form("register_issue_request", enter_to_submit=False):
            number = st.text_input("Номер распоряжения", key="issue_request_number")
            recipient = st.text_input("Получатель по распоряжению", key="issue_recipient")
            sku = st.selectbox("Артикул", list(products), format_func=products.get)
            quantity = st.number_input("Запрошено, шт.", min_value=1, max_value=MAX_INT, key="issue_requested_units")
            if st.form_submit_button("Сохранить распоряжение"):
                apply_change(
                    lambda: _select_registered_request(
                        connection, number=number, depositor_id=depositor_id, contract_id=contract_id,
                        recipient=recipient, sku=sku, quantity_units=quantity,
                    ),
                    "Распоряжение сохранено.",
                )


def _set_preview(preview):
    st.session_state["issue_preview"] = preview
    st.session_state["issue_preview_version"] = st.session_state.get("issue_preview_version", 0) + 1


def _show_review(connection, request_id):
    st.warning("Требуется пересчёт. Расход по заявке не проведён.")
    rows = [row for row in queries.picking_discrepancies(connection, request_id) if row["resolved_at"] is None]
    if rows:
        st.dataframe([
            {"Партия": row["lot_code"], "Ячейка": row["label_code"], "К выдаче, шт.": row["reference_quantity_units"],
             "Собрано, шт.": row["observed_quantity_units"], "Недобор, шт.": row["difference_units"], "Причина": row["reason"]}
            for row in rows
        ], hide_index=True, width="stretch")
    st.caption("До пересчёта указанные партии в этих ячейках недоступны для выдачи и перемещения. Снимайте блокировку только после подтверждения учётного остатка.")
    if st.button("Пересчёт выполнен", key="finish_pick_review", disabled=not rows,
                 on_click=st.session_state.update, kwargs={"reviewed_ids": tuple(row["discrepancy_id"] for row in rows)}):
        reviewed_ids = st.session_state.pop("reviewed_ids", ())
        apply_change(lambda: issues.finish_pick_review(connection, request_id, reviewed_ids),
                     "Пересчёт отмечен. Сформируйте новый лист отбора.")


def _show_confirmation(connection, preview):
    st.subheader("Лист отбора FIFO")
    st.dataframe([
        {"Партия": line.lot_code, "Приёмка (UTC)": line.received_at, "Ячейка": line.cell_code,
         "К выдаче, шт.": line.quantity_units}
        for line in preview.lines
    ], hide_index=True, width="stretch")

    version = st.session_state["issue_preview_version"]
    with st.form(f"issue_confirmation_{version}", enter_to_submit=False):
        observed = tuple(
            st.number_input(f"{line.cell_code} · партия {line.lot_code} · Собрано, шт.",
                            min_value=0, max_value=line.quantity_units, value=None, step=1,
                            key=f"issue_actual_{version}_{index}")
            for index, line in enumerate(preview.lines)
        )
        reason = st.text_input("Причина недобора", help="Заполните, если собрали меньше, чем указано в листе.")
        st.write(f"Получатель по распоряжению: {preview.recipient}")
        st.caption("При передаче сверьте имя и полномочия получателя по распоряжению и предъявленным документам.")
        recipient_verified = st.checkbox("Получатель по распоряжению сверён", key=f"issue_verified_{version}")
        submitted = st.form_submit_button("Провести выдачу", type="primary")

    if not submitted:
        labels = distinct_labels({index: f"{line.cell_code} · партия {line.lot_code} · {line.quantity_units} шт."
                                  for index, line in enumerate(preview.lines)})
        selected = st.selectbox("Документы по строке отбора", list(labels), index=None, format_func=labels.get,
                                placeholder="Выберите строку", key=f"pick_source_{version}")
        if selected is not None:
            show_lot_documents(connection, preview.lines[selected].lot_id, key=f"pick_documents_{version}_{selected}")
        return
    try:
        result = issues.confirm_issue(connection, preview, observed_units=observed,
                                      recipient_verified=recipient_verified, discrepancy_reason=reason)
    except ValueError as error:
        st.error(str(error))
        return
    except sqlite3.IntegrityError:
        st.error("Проведение отменено. Проверьте данные заявки и журнала движений.")
        return

    _set_preview(result.preview)
    if result.plan_changed:
        st.session_state["issue_changed_plan"] = preview.request_id
    st.rerun()


def _show_request_list(connection):
    requests = queries.release_requests(connection)
    if requests:
        widths = [1, 2, 1.6, 1.3, 1.9]
        for column, title in zip(st.columns(widths), ("Номер", "Клиент и договор", "Артикул и объём", "Статус", "Действие"), strict=True):
            column.markdown(f"**{title}**")
        for row in requests:
            number, owner, product, status, action = st.columns(widths, vertical_alignment="center")
            name, label = REQUEST_STATUS[row["request_status"]]
            number.text(row["request_number"])
            owner.text(f"{row['depositor_name']} · {row['contract_number']}")
            product.text(f"{row['sku']} · {row['quantity_units']} шт.")
            status.text(name)
            request_id = row["request_id"]
            action.button(label, key=f"open_issue_{request_id}", on_click=_select_request, args=(request_id,), width="stretch")
    else:
        st.info("Распоряжений на выдачу пока нет.")
    _show_registration(connection, expanded=not requests)


def _show_issued(connection, record):
    st.success(f"Выдача {record['document_number']} проведена. Выдано {record['issued_units']} шт.")
    rows = queries.issued_positions(connection, record["document_id"])
    st.dataframe([
        {"Партия": row["lot_code"], "Приёмка (UTC)": row["received_at"], "Ячейка": row["label_code"],
         "Выдано, шт.": row["quantity_units"]}
        for row in rows
    ], hide_index=True, width="stretch")
    labels = distinct_labels({index: f"{row['label_code']} · партия {row['lot_code']} · {row['quantity_units']} шт."
                              for index, row in enumerate(rows)})
    selected = st.selectbox("Строка выдачи", list(labels), index=None, format_func=labels.get,
                            placeholder="Выберите строку", key=f"issued_row_{record['request_id']}")
    if selected is not None:
        show_lot_documents(connection, rows[selected]["lot_id"], key=f"issued_documents_{record['request_id']}_{selected}")


def _open_stock_for_request(depositor_id, contract_id, sku):
    st.session_state["next_page"] = STOCK_PAGE
    st.session_state.update(stock_depositor=depositor_id, stock_contract=contract_id, stock_sku=sku, stock_cell=None)


def show_issues(connection):
    st.title(ISSUES_PAGE)
    request_id = st.session_state.get("issue_request")
    if request_id is None:
        _show_request_list(connection)
        return
    st.button("К списку заявок", on_click=_select_request, key="issue_back")
    record = queries.request_reconciliation(connection, request_id)
    if record is None:
        st.info("Распоряжение больше не доступно.")
        return
    st.subheader(f"Распоряжение {record['request_number']}")
    st.text(f"{record['depositor_name']} · договор {record['contract_number']}")
    st.text(f"{record['sku']} · {record['product_name']}")
    st.text(f"Запрошено {record['requested_units']} шт. · Получатель: {record['recipient_reference']}")
    status = record["request_status"]
    if status == "fulfilled":
        _show_issued(connection, record)
        return
    if status == "needs_review":
        _show_review(connection, request_id)
        return
    if status == "cancelled":
        st.info("Распоряжение отменено.")
        return

    if st.button("Подобрать FIFO", key="issue_plan"):
        _set_preview(issues.preview_issue(connection, request_id))
    preview = st.session_state.get("issue_preview")
    if not preview or preview.request_id != request_id:
        return
    if st.session_state.pop("issue_changed_plan", None) == request_id:
        st.warning("План FIFO изменился. Сверьте обновлённые строки и подтвердите сборку заново.")
    if preview.status == "insufficient_stock":
        st.error(f"Запрошено {preview.requested_units} шт., доступно {preview.available_units} шт., "
                 f"не хватает {preview.missing_units} шт.")
        st.caption("Проверьте остатки по договору. Товар на пересчёте временно недоступен.")
        st.button("Открыть остатки", on_click=_open_stock_for_request,
                  args=(record["depositor_id"], record["contract_id"], record["sku"]))
    elif preview.status == "ready":
        _show_confirmation(connection, preview)
