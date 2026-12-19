import streamlit as st

from db import queries


def physical_address(row):
    return f"{row['zone']} · {row['rack']} · ярус {row['tier']} · позиция {row['position']:02}"


def show_lot_documents(connection, lot_id, *, key):
    origin = queries.lot_origin(connection, lot_id)
    labels = {"contract": f"Договор {origin['contract_number']}", "receipt": f"Приёмка {origin['receipt_number']}"}
    choice = st.segmented_control("Документы партии", list(labels), format_func=labels.get, key=key)
    if choice == "contract":
        with st.container(border=True):
            st.subheader(labels["contract"])
            st.text(f"Поклажедатель: {origin['depositor_name']}")
            st.text(f"Дата договора: {origin['contract_date']}")
    elif choice == "receipt":
        with st.container(border=True):
            st.subheader(labels["receipt"])
            st.text(f"Партия {origin['lot_code']} · {origin['sku']} · {origin['product_name']}")
            st.text(f"{origin['depositor_name']} · договор {origin['contract_number']}")
            st.text(f"Принято {origin['received_at'][:10]} в {origin['received_at'][11:19]} UTC")
            st.dataframe([
                {"Ячейка": row["label_code"], "Адрес размещения": physical_address(row), "Принято, шт.": row["quantity_units"]}
                for row in queries.receipt_positions(connection, lot_id)
            ], hide_index=True, width="stretch")
