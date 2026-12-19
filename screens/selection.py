import streamlit as st

from services import catalog, warehouse_setup


def distinct_labels(labels):
    """Streamlit sends the formatted label back when the user selects an option."""
    if len(set(labels.values())) == len(labels):
        return labels
    return {key: label if key is None else f"ID {key!r} · {label}" for key, label in labels.items()}


def product_labels(connection):
    return distinct_labels({row["sku"]: f"{row['sku']} · {row['name']}" for row in catalog.products(connection)})


def select_depositor(connection, key, *, include_all=False):
    labels = {None: "Все поклажедатели"} if include_all else {}
    for row in catalog.depositors(connection):
        labels[row["depositor_id"]] = f"{row['name']} · ID {row['depositor_id']}"
    if not labels:
        st.info("Зарегистрируйте поклажедателя в разделе «Справочники».")
        return None
    return st.selectbox("Поклажедатель", list(labels), format_func=labels.get, key=key)


def select_contract(connection, key):
    depositor_id = select_depositor(connection, f"{key}_depositor")
    if depositor_id is None:
        return None, None
    numbers = {row["contract_id"]: row["contract_number"] for row in catalog.contracts(connection, depositor_id)}
    if not numbers:
        st.info("У выбранного поклажедателя пока нет договора.")
        return depositor_id, None
    contract_id = st.selectbox(
        "Договор", list(numbers), format_func=numbers.get, key=f"{key}_contract_{depositor_id}",
    )
    return depositor_id, contract_id


def select_active_cell(connection, key):
    cells = {row["cell_id"]: row["label_code"] for row in warehouse_setup.storage_cells(connection, active_only=True)}
    return st.selectbox("Активная ячейка", list(cells), index=None, format_func=cells.get,
                        placeholder="Выберите ячейку", key=key)
