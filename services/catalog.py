import sqlite3
from datetime import date

from .warehouse_setup import clean_text


def depositors(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute("SELECT depositor_id, name FROM depositor ORDER BY name, depositor_id").fetchall()


def contracts(connection: sqlite3.Connection, depositor_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM contract WHERE depositor_id = ? ORDER BY contract_number, contract_id", (depositor_id,),
    ).fetchall()


def products(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute("SELECT sku, name FROM product ORDER BY sku").fetchall()


def add_depositor(connection: sqlite3.Connection, name: str) -> None:
    connection.execute("INSERT INTO depositor (name) VALUES (?)", (clean_text(name, "Поклажедатель"),))


def add_contract(connection: sqlite3.Connection, depositor_id: int, number: str, signed_on: date) -> None:
    connection.execute(
        "INSERT INTO contract (depositor_id, contract_number, contract_date) VALUES (?, ?, ?)",
        (depositor_id, clean_text(number, "Номер договора"), signed_on.isoformat()),
    )


def add_product(connection: sqlite3.Connection, sku: str, name: str) -> None:
    connection.execute(
        "INSERT INTO product (sku, name) VALUES (?, ?)",
        (clean_text(sku, "Артикул"), clean_text(name, "Наименование товара")),
    )


def check_contract(connection, depositor_id, contract_id, operation_date):
    contract = connection.execute(
        "SELECT contract_date FROM contract WHERE contract_id = ? AND depositor_id = ?",
        (contract_id, depositor_id),
    ).fetchone()
    if contract is None:
        raise ValueError("Договор не принадлежит выбранному поклажедателю.")
    if operation_date < contract["contract_date"]:
        raise ValueError("Дата операции не может быть раньше даты договора.")
