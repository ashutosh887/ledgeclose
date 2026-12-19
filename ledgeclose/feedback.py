"""Post-deploy loop: each controller override becomes a labelled regression case.

An override says the agent's decision on an invoice was wrong ("this hold should have paid", or
"this payment should have been held, reason X"). We copy that invoice and every record it touches
(PO, goods receipts, vendor, company, bank changes, the earlier invoice it may duplicate) into a
regression data folder with the human's label. `make eval` scores every regression folder, so a fix
for one case can never silently break another.

Usage: uv run python -m ledgeclose.feedback --data data/standin --invoice INV00042 --label hold --problem bank_change --by controller
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import pandas as pd

from .records import FILES

REG = Path("data/regressions")  # git-ignored: cases built from real data never leave the machine


def add_case(data: Path, invoice_id: str, label: str, problem: str, by: str, note: str = "") -> Path:
    t = {k: pd.read_csv(data / f, dtype=str, keep_default_na=False) if (data / f).exists() else pd.DataFrame() for k, f in FILES.items()}
    inv = t["invoices"][t["invoices"].invoice_id == invoice_id]
    if inv.empty:
        raise SystemExit(f"{invoice_id} not in {data}")
    r = inv.iloc[0]
    # keep every earlier invoice from the same vendor so duplicate checks have their history
    hist = t["invoices"][(t["invoices"].vendor_id == r.vendor_id) & (t["invoices"].invoice_id <= invoice_id)]
    pos = t["pos"][t["pos"].po_id.isin(hist.po_id)]
    sub = {"invoices": hist, "pos": pos, "grns": t["grns"][t["grns"].po_id.isin(pos.po_id)],
           "vendors": t["vendors"][t["vendors"].vendor_id == r.vendor_id],
           "companies": t["companies"][t["companies"].company_id.isin(set(hist.company_id) | set(pos.company_id))],
           "bank_changes": t["bank_changes"][t["bank_changes"].vendor_id == r.vendor_id] if len(t["bank_changes"]) else t["bank_changes"],
           "ic": t["ic"].iloc[0:0]}
    out = REG / f"{invoice_id}-{time.strftime('%Y%m%d%H%M%S')}"
    out.mkdir(parents=True, exist_ok=True)
    for k, df in sub.items():
        if len(df.columns):
            df.to_csv(out / FILES[k], index=False)
    # earlier invoices keep the agent's own decision as label only if the human did not dispute them;
    # we score just the overridden invoice, so the others are labelled "context" and skipped by the scorer
    labels = [{"invoice_id": i, "expected_decision": "context", "problem": "context", "payee_vendor_id": "", "payee_bank_account": "", "pay_amount": ""}
              for i in hist.invoice_id if i != invoice_id]
    vend = sub["vendors"].iloc[0]
    labels.append({"invoice_id": invoice_id, "expected_decision": label, "problem": problem,
                   "payee_vendor_id": r.vendor_id if label == "pay" else "", "payee_bank_account": vend.bank_account if label == "pay" else "",
                   "pay_amount": r.total_amount if label == "pay" else ""})
    pd.DataFrame(labels).to_csv(out / "labels.csv", index=False)
    (out / "override.json").write_text(json.dumps({"invoice_id": invoice_id, "label": label, "problem": problem, "by": by, "note": note,
                                                   "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": str(data)}, indent=1))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--invoice", required=True)
    ap.add_argument("--label", choices=["pay", "hold"], required=True)
    ap.add_argument("--problem", default="human_override")
    ap.add_argument("--by", default="controller")
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    print(add_case(Path(a.data), a.invoice, a.label, a.problem, a.by, a.note))
