import sqlite3
from collections import defaultdict
from datetime import UTC, datetime, time

import streamlit as st

from db import queries
from services import catalog, warehouse_setup as setup
from services.opening_stock import post_opening_balance

from .navigation import ISSUES_PAGE, SETUP_PAGE
from .records import physical_address
from .selection import product_labels, select_active_cell, select_contract, select_depositor


STATUS = {"draft": "Черновик", "active": "Активна", "archived": "Архив"}


def apply_change(action, message):
    try:
        result = action()
    except ValueError as error:
        st.error(str(error))
    except sqlite3.IntegrityError as error:
        if "UNIQUE constraint failed" in str(error):
            st.error("Такой номер или код уже используется. Проверьте данные.")
        else:
            st.error("Проверьте выбранные записи, дату и количество. Сохранение отменено.")
    else:
        st.session_state["notice"] = message(result) if callable(message) else message
        st.rerun()


def show_totals(connection):
    active, stock = st.columns(2)
    active.metric("Активные ячейки", queries.count_active_cells(connection))
    stock.metric("Остаток, шт.", queries.total_stock(connection))


def show_setup(connection):
    st.title(SETUP_PAGE)
    name = setup.warehouse_name(connection)
    show_totals(connection)
    with st.form("warehouse_name"):
        new_name = st.text_input("Название склада", value=name, key="warehouse_name_input")
        if st.form_submit_button("Сохранить название"):
            apply_change(lambda: setup.save_warehouse_name(connection, new_name), "Название сохранено.")

    drafts = [dict(row) for row in setup.draft_cells(connection)]
    cells = setup.storage_cells(connection)
    conflicts = setup.draft_conflicts(drafts, cells)
    if drafts or cells:
        st.subheader("Предпросмотр адресов")
        groups = defaultdict(list)
        for row in [*cells, *drafts]:
            groups[(row["zone"], row["rack"], row["tier"])].append(row)
        for (zone, rack, tier), rows in sorted(groups.items()):
            with st.expander(f"{zone} · {rack} · ярус {tier} — мест: {len(rows)}", expanded=True):
                st.dataframe([
                    {"Позиция": f"{row['position']:02}", "Этикетка": row["label_code"],
                     "Статус": "Черновик" if "draft_id" in row.keys() else STATUS[row["status"]],
                     "Черновик №": row["draft_id"] if "draft_id" in row.keys() else None}
                    for row in sorted(rows, key=lambda row: row["position"])
                ], hide_index=True, width="stretch", column_config=None if drafts else {"Черновик №": None})
    for conflict in conflicts:
        st.error(conflict)
    # Callback arguments belong to the preview the user saw, before this click's rerun.
    if st.button("Подтвердить адреса", type="primary", disabled=not drafts or bool(conflicts) or not name,
                 on_click=st.session_state.update, kwargs={"drafts_to_confirm": drafts}):
        expected = st.session_state.pop("drafts_to_confirm", [])

        def confirm_addresses():
            first_confirmation = not queries.warehouse_is_configured(connection)
            setup.confirm_cells(connection, expected=expected)
            st.session_state.pop("editing_draft", None)
            if first_confirmation:
                st.session_state["next_page"] = ISSUES_PAGE

        apply_change(confirm_addresses, "Адреса подтверждены.")

    _show_draft_form(connection, drafts)


def _show_draft_form(connection, drafts):
    by_id = {row["draft_id"]: row for row in drafts}
    draft_id = st.selectbox(
        "Строка черновика", [None, *by_id], key="draft_to_edit",
        format_func=lambda value: "Новое место" if value is None else f"Черновик №{value}",
    )
    chosen = by_id.get(draft_id)
    previous = st.session_state.get("editing_draft")
    if previous and previous["draft_id"] not in by_id:
        st.warning("Выбранная строка больше не входит в черновик.")
    if chosen is not None and chosen != previous:
        st.session_state.update({
            f"label_{draft_id}": chosen["label_code"], f"zone_{draft_id}": chosen["zone"],
            f"rack_{draft_id}": chosen["rack"], f"tier_{draft_id}": chosen["tier"],
            f"position_{draft_id}": chosen["position"],
        })
    st.session_state["editing_draft"] = chosen
    with st.form(f"address_{draft_id}", clear_on_submit=draft_id is None):
        first, second, third = st.columns(3)
        label_code = first.text_input("Код этикетки", key=f"label_{draft_id}")
        zone = second.text_input("Зона", key=f"zone_{draft_id}")
        rack = third.text_input("Стеллаж", key=f"rack_{draft_id}")
        left, right = st.columns(2)
        tier = left.number_input("Ярус", min_value=1, step=1, key=f"tier_{draft_id}")
        position = right.number_input("Позиция", min_value=1, step=1, key=f"position_{draft_id}")
        save = st.form_submit_button("Сохранить черновик")
        delete = draft_id is not None and st.form_submit_button("Удалить строку")

    if not (save or delete):
        return
    if draft_id is not None and previous != chosen:
        st.error("Строка черновика изменилась. Сверьте актуальный адрес и повторите действие.")
        return
    if save:
        apply_change(lambda: setup.save_draft_cell(connection, draft_id, label_code, zone, rack, tier, position,
                                                   expected=chosen),
                     "Строка черновика сохранена.")
    else:
        def remove_row():
            setup.remove_draft_cell(connection, draft_id, expected=chosen)
            st.session_state.pop("editing_draft", None)

        apply_change(remove_row, "Строка удалена.")


def show_cells(connection, *, read_only=False):
    cells = {row["cell_id"]: row for row in setup.storage_cells(connection)}
    if not cells:
        st.info("Ячейки появятся после подтверждения адресов.")
        return
    cell_id = st.selectbox("Ячейка", list(cells), format_func=lambda value: cells[value]["label_code"],
                           key="demo_cell_card" if read_only else "cell_card")
    cell = cells[cell_id]
    st.subheader(cell["label_code"])
    st.write(physical_address(cell))
    st.caption(f"ID {cell_id} · {STATUS[cell['status']]}")
    contents = queries.cell_contents(connection, cell_id)
    if contents:
        st.dataframe([
            {"Поклажедатель": row["depositor_name"], "Договор": row["contract_number"],
             "Артикул": row["sku"], "Партия": row["lot_code"], "Остаток, шт.": row["quantity_units"]}
            for row in contents
        ], hide_index=True, width="stretch")
    else:
        st.info("Ячейка пуста.")
    if not read_only and not contents and cell["status"] == "active" and st.button("Архивировать ячейку"):
        apply_change(lambda: setup.archive_cell(connection, cell_id), "Ячейка в архиве.")


def show_catalog(connection):
    st.title("Справочники")
    with st.form("new_depositor", clear_on_submit=True):
        name = st.text_input("Имя или название поклажедателя", key="new_depositor_name")
        if st.form_submit_button("Зарегистрировать поклажедателя"):
            apply_change(lambda: catalog.add_depositor(connection, name), "Поклажедатель зарегистрирован.")
    depositor_id = select_depositor(connection, "catalog_depositor")
    if depositor_id is not None:
        with st.form("new_contract", clear_on_submit=True):
            number = st.text_input("Номер договора", key="new_contract_number")
            signed_on = st.date_input("Дата договора", key="new_contract_date")
            if st.form_submit_button("Зарегистрировать договор"):
                if signed_on is None:
                    st.error("Укажите дату договора.")
                else:
                    apply_change(lambda: catalog.add_contract(connection, depositor_id, number, signed_on), "Договор зарегистрирован.")
    with st.form("new_product", clear_on_submit=True):
        sku = st.text_input("Артикул", key="new_sku")
        name = st.text_input("Наименование товара", key="new_product_name")
        if st.form_submit_button("Добавить товар"):
            apply_change(lambda: catalog.add_product(connection, sku, name), "Товар добавлен.")


def receipt_timestamp(received_on, received_time):
    if received_on is None or received_time is None:
        raise ValueError("Укажите дату и время приёмки (UTC).")
    return datetime.combine(received_on, received_time, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def show_opening_balance(connection):
    st.title("Ввод начальных остатков")
    show_totals(connection)
    if not queries.count_active_cells(connection):
        st.info("Сначала подтвердите адреса в разделе «Настройка склада».")
        return
    depositor_id, contract_id = select_contract(connection, "opening")
    products = product_labels(connection)
    if not products:
        st.info("Добавьте товар в разделе «Справочники».")
    if contract_id is None or not products:
        return
    with st.form("opening_balance", enter_to_submit=False):
        number = st.text_input("Номер документа", key="opening_number")
        sku = st.selectbox("Артикул", list(products), format_func=products.get)
        lot_code = st.text_input("Код партии", key="opening_lot")
        first, second = st.columns(2)
        received_on = first.date_input("Дата исходной приёмки (UTC)", key="opening_date")
        received_time = second.time_input("Время исходной приёмки (UTC)", value=time(0), key="opening_time")
        cell_id = select_active_cell(connection, "opening_cell")
        quantity = st.number_input("Фактическое количество, шт.", min_value=1, max_value=2147483647, step=1)
        if st.form_submit_button("Провести начальные остатки", type="primary"):
            if cell_id is None:
                st.error("Выберите активную ячейку.")
                return
            apply_change(
                lambda: post_opening_balance(
                    connection, number=number, depositor_id=depositor_id, contract_id=contract_id,
                    sku=sku, lot_code=lot_code, received_at=receipt_timestamp(received_on, received_time),
                    cell_id=cell_id, quantity_units=quantity,
                ),
                "Документ проведён.",
            )
