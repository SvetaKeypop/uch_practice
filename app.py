import os
import sqlite3
from contextlib import closing
from pathlib import Path

import streamlit as st

from db.connection import connect
from db.init_db import DATA_DIR, create_database, upgrade_schema
from db.queries import warehouse_is_configured
from screens import inventory, issues, stock_operations
from screens import warehouse_setup as screen
from screens.navigation import ISSUES_PAGE, SETUP_PAGE, STOCK_PAGE
from services.warehouse_setup import warehouse_name


def open_database(path, kind):
    if not path.exists():
        try:
            create_database(path, kind=kind)
        except FileExistsError:
            pass


def show_demo():
    st.title("Демонстрационная база")
    if st.button("Открыть демобазу"):
        path = DATA_DIR / "demo.sqlite3"
        open_database(path, "demo")
        st.session_state["demo_open"] = True
    if st.session_state.get("demo_open"):
        with closing(connect(DATA_DIR / "demo.sqlite3", read_only=True)) as demo:
            screen.show_totals(demo)
            screen.show_cells(demo, read_only=True)


def render(connection):
    default_page = ISSUES_PAGE if warehouse_is_configured(connection) else SETUP_PAGE
    st.session_state.setdefault("page", default_page)
    if next_page := st.session_state.pop("next_page", None):
        st.session_state["page"] = next_page
    with st.sidebar:
        st.header(warehouse_name(connection) or "Склад")
        page = st.radio("Раздел", (
            ISSUES_PAGE, "Приёмка", "Перемещение", STOCK_PAGE, "Ячейки", SETUP_PAGE, "Справочники",
            "Ввод начальных остатков", "Демобаза",
        ), key="page")
    if page != ISSUES_PAGE:
        st.session_state.pop("issue_preview", None)
        st.session_state.pop("issue_changed_plan", None)
    if notice := st.session_state.pop("notice", None):
        st.success(notice)

    if page == SETUP_PAGE:
        screen.show_setup(connection)
    elif page == "Ячейки":
        st.title("Ячейки")
        screen.show_cells(connection)
    elif page == "Справочники":
        screen.show_catalog(connection)
    elif page == "Ввод начальных остатков":
        screen.show_opening_balance(connection)
    elif page == "Приёмка":
        stock_operations.show_receipt(connection)
    elif page == "Перемещение":
        stock_operations.show_transfer(connection)
    elif page == ISSUES_PAGE:
        issues.show_issues(connection)
    elif page == STOCK_PAGE:
        inventory.show_inventory(connection)
    elif page == "Демобаза":
        show_demo()


st.set_page_config(page_title="Складская логистика", layout="wide")
path = Path(os.environ.get("WAREHOUSE_DB_PATH", DATA_DIR / "warehouse.sqlite3"))
try:
    open_database(path, "work")
    with closing(connect(path)) as connection:
        upgrade_schema(connection)
        render(connection)
except (OSError, sqlite3.Error, ValueError) as error:
    st.error(f"Не удалось открыть склад: {error}")
