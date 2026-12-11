from __future__ import annotations

import streamlit as st

from auth import session
from components import feedback, layout, tables
from utils import data
from utils.constants import CUSTOMER
from utils.format import label, money, when

PAGE_SIZE = 20


def render() -> None:
    session.require(CUSTOMER)
    layout.header("My Payments", "Payment methods are masked")
    api = session.api()
    page = tables.current_page("payments_page")
    payments = feedback.load(lambda: data.cached(
        ("payments", page), lambda: api.my_payments(page=page, page_size=PAGE_SIZE).data
    ))
    if payments is None:
        return
    if not payments["items"]:
        layout.empty("There are no payment records on your account.", ":material/payments:")
        return
    tables.table([
        {
            "Payment ID": p["transaction_reference"],
            "Order": p["order_number"],
            "Date": when(p["transaction_date"]),
            "Amount": money(p["amount"], p["currency"]),
            "Method": p["method"],
            "Status": label(p["outcome"]),
        }
        for p in payments["items"]
    ], status_columns=["Status"])
    tables.pager(payments["total"], PAGE_SIZE, "payments_page")
    st.caption("Something wrong with a payment? Ask in AI Support Chat or open a support ticket.")
