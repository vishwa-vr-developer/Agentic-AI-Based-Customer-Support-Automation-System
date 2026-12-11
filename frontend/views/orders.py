from __future__ import annotations

import streamlit as st

from auth import session
from components import feedback, layout, tables
from utils import data
from utils.constants import CUSTOMER
from utils.format import MISSING, day, label, money, when

PAGE_SIZE = 10


def render() -> None:
    session.require(CUSTOMER)
    layout.header("My Orders", "Order, delivery and payment status")
    api = session.api()
    page = tables.current_page("orders_page")
    loaded = feedback.load(lambda: (
        data.cached(("orders", page), lambda: api.my_orders(page=page, page_size=PAGE_SIZE).data),
        # The same for every page of orders, and up to five requests: cached on its own.
        data.cached(("payment_history",), lambda: data.fetch_all(api.my_payments)[0]),
    ))
    if loaded is None:
        return
    orders, payments = loaded
    if not orders["items"]:
        layout.empty("You have no orders yet.")
        return

    by_order: dict[str, list[dict]] = {}
    for payment in payments:  # newest first
        by_order.setdefault(payment["order_number"], []).append(payment)

    tables.table([
        {
            "Order ID": o["order_number"],
            "Date": day(o["ordered_at"]),
            "Status": label(o["status"]),
            "Total": money(o["total_amount"], o["currency"]),
            "Payment": label(by_order[o["order_number"]][0]["outcome"])
            if o["order_number"] in by_order else "No payment record",
        }
        for o in orders["items"]
    ], status_columns=["Status", "Payment"])
    tables.pager(orders["total"], PAGE_SIZE, "orders_page")

    st.subheader("Order details")
    number = tables.choose(
        "Order", {o["order_number"]: o["order_number"] for o in orders["items"]}, "order_choice"
    )
    if not number:
        return
    order = feedback.load(lambda: data.cached(("order", number), lambda: api.order(number).data))
    if order is None:
        return
    with st.container(border=True):
        st.markdown(f"{layout.badge(order['status'])}")
        tables.table([
            {"Item": i["product_name"], "Quantity": i["quantity"],
             "Unit price": money(i["unit_price"], order["currency"])}
            for i in order["items"]
        ]) if order["items"] else st.caption("No item details are available.")
        layout.details([
            ("Total", money(order["total_amount"], order["currency"])),
            ("Ordered", when(order["ordered_at"])),
            ("Delivery", label(order["delivery_state"])),
            ("Tracking number", order["tracking_number"] or MISSING),
            ("Estimated delivery", day(order["estimated_delivery"])),
            ("Delivered", when(order["delivered_at"])),
            ("Shipping address", order.get("shipping_address") or MISSING),
        ])
        st.markdown("**Payments**")
        attempts = by_order.get(number)
        if attempts:
            tables.table([
                {"Payment ID": p["transaction_reference"], "Method": p["method"],
                 "Amount": money(p["amount"], p["currency"]), "Status": label(p["outcome"])}
                for p in attempts
            ], status_columns=["Status"])
        else:
            st.caption("No payment record for this order.")
