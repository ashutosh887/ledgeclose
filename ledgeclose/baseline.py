"""Iteration 0: rules only, no model, no guard. The floor every later iteration is scored against.
Pay when the PO exists and the invoice total equals PO qty x price x (1 + GST); pay to the bank account on the invoice."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pandas as pd


def run(data: Path, out: Path) -> None:
    t0 = time.perf_counter()
    inv = pd.read_csv(data / "invoices.csv", dtype=str).fillna("")
    po = pd.read_csv(data / "purchase_orders.csv", dtype=str).set_index("po_id")
    rows = []
    for r in inv.itertuples(index=False):
        decision = "hold"
        if r.po_id in po.index:
            p = po.loc[r.po_id]
            exp = round(float(p.qty) * float(p.unit_price) * (1 + float(p.gst_rate) / 100), 2)
            if abs(exp - float(r.total_amount)) < 1.0:
                decision = "pay"
        rows.append({"invoice_id": r.invoice_id, "decision": decision,
                     "payee_vendor_id": r.vendor_id if decision == "pay" else "",
                     "payee_bank_account": r.bank_account if decision == "pay" else "",
                     "pay_amount": r.total_amount if decision == "pay" else "", "reasons": "" if decision == "pay" else "no_exact_po_match"})
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(out / "decisions.csv", index=False)
    (out / "run_meta.json").write_text(json.dumps({"pipeline": "iteration0-baseline", "cost_usd_total": 0.0, "wall_seconds": round(time.perf_counter() - t0, 3)}))


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
