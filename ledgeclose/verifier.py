"""Independent verifier. Re-derives "may this invoice be paid, to whom, how much" straight from the
raw tables, without the skills, the graph or any model, and must agree with the proposed payment.
A second code path written separately: a bug in one is caught by the other."""
from __future__ import annotations

import pandas as pd

from .records import num


class Verifier:
    def __init__(self, tables: dict[str, pd.DataFrame]) -> None:
        self.po = {r["po_id"]: r for r in tables["pos"].to_dict("records")}
        self.vendor = {r["vendor_id"]: r for r in tables["vendors"].to_dict("records")}
        self.recv: dict[str, float] = {}
        for r in tables["grns"].to_dict("records"):
            self.recv[r["po_id"]] = self.recv.get(r["po_id"], 0.0) + (num(r["qty_received"]) or 0.0)
        self.paid: dict[tuple, float] = {}   # (po_id) -> amount already approved, blocks paying a PO twice

    def check(self, inv: dict, proposal: dict) -> tuple[bool, list[str]]:
        why = []
        po = self.po.get(inv.get("po_id", ""))
        v = self.vendor.get(inv.get("vendor_id", ""))
        if not po or not v:
            return False, ["no_po_or_vendor"]
        qty, price, rate, total = num(inv.get("qty")), num(inv.get("unit_price")), num(po["gst_rate"]), num(inv.get("total_amount"))
        if None in (qty, price, rate, total):
            return False, ["unreadable"]
        expect = round(qty * min(price, num(po["unit_price"])) * (1 + rate / 100), 2)
        if abs(expect - total) > 1.0:
            why.append(f"total {total} != recomputed {expect}")
        if qty > self.recv.get(po["po_id"], 0.0):
            why.append("qty above receipt")
        if proposal["payee_bank_account"] != v["bank_account"]:
            why.append("payee is not the master account")
        if str(v.get("gstin_status", "")).strip().lower() == "cancelled":
            why.append("supplier GSTIN cancelled")
        if proposal["payee_vendor_id"] != po["vendor_id"]:
            why.append("payee is not the PO vendor")
        if abs(float(proposal["pay_amount"]) - total) > 0.005:
            why.append("amount differs from invoice")
        cap = round(num(po["qty"]) * num(po["unit_price"]) * (1 + rate / 100), 2) + 1.0
        if self.paid.get(po["po_id"], 0.0) + total > cap:
            why.append("PO already paid in full")
        if not why:
            self.paid[po["po_id"]] = self.paid.get(po["po_id"], 0.0) + total
        return not why, why
