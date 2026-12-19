import streamlit as st

from db import queries
from services import catalog, warehouse_setup

from .navigation import STOCK_PAGE
from .records import show_lot_documents
from .selection import distinct_labels, product_labels, select_depositor


def show_inventory(connection):
    st.title(STOCK_PAGE)
    products = {None: "Все артикулы", **product_labels(connection)}
    cells = {None: "Все ячейки"}
    cells.update((row["cell_id"], row["label_code"]) for row in warehouse_setup.storage_cells(connection))
    cells = distinct_labels(cells)
    owner_col, contract_col, product_col, cell_col = st.columns(4)
    with owner_col:
        depositor_id = select_depositor(connection, "stock_depositor", include_all=True)
    contracts = {None: "Все договоры"}
    if depositor_id is not None:
        for row in catalog.contracts(connection, depositor_id):
            contracts[row["contract_id"]] = f"№ {row['contract_number']}"
    if st.session_state.get("stock_contract") not in contracts:
        st.session_state["stock_contract"] = None
    contract_id = contract_col.selectbox("Договор", list(contracts), format_func=contracts.get,
                                         key="stock_contract", disabled=depositor_id is None)
    sku = product_col.selectbox("Артикул", list(products), format_func=products.get, key="stock_sku")
    cell_id = cell_col.selectbox("Ячейка", list(cells), format_func=cells.get, key="stock_cell")
    rows = queries.inventory(connection, depositor_id=depositor_id, contract_id=contract_id, sku=sku, cell_id=cell_id)
    if not rows:
        st.info("По выбранным условиям остатка нет.")
        return

    st.metric("Остаток по фильтрам, шт.", sum(row["quantity_units"] for row in rows))
    held = sum(row["quantity_units"] for row in rows if row["on_hold"])
    if held:
        st.warning(f"На пересчёте {held} шт. Они входят в остаток, но временно недоступны для отбора.")
    st.dataframe([
        {"Поклажедатель": row["depositor_name"], "Договор": row["contract_number"], "Артикул": row["sku"],
         "Товар": row["product_name"], "Партия": row["lot_code"], "Ячейка": row["label_code"],
         "Остаток, шт.": row["quantity_units"],
         "Статус": "На пересчёте" if row["on_hold"] else "Доступно"}
        for row in rows
    ], hide_index=True, width="stretch", column_config={"Товар": st.column_config.TextColumn(width="large")})

    labels = distinct_labels({
        (row["lot_id"], row["cell_id"]): f"{row['label_code']} · партия {row['lot_code']} · {row['contract_number']}"
        for row in rows
    })
    selected = st.selectbox("Открыть историю партии из строки остатков", list(labels), index=None,
                            format_func=labels.get, placeholder="Выберите строку", key="stock_history")
    if selected is None:
        return
    lot_id, _ = selected
    origin = queries.lot_origin(connection, lot_id)
    st.subheader(f"История партии {origin['lot_code']}")
    st.text(f"{origin['sku']} · {origin['product_name']}")
    st.dataframe([
        {"Документ": row["document_number"], "Проведён (UTC)": row["posted_at"], "Ячейка": row["label_code"],
         "Движение": "Приход" if row["direction"] == "in" else "Расход", "Количество, шт.": row["quantity_units"]}
        for row in queries.lot_history(connection, lot_id)
    ], hide_index=True, width="stretch")
    show_lot_documents(connection, lot_id, key=f"stock_documents_{lot_id}")
