"""Synthetic labelled set for the India checks: GSTR-2B input tax credit gate and the MSME 45-day clock.

Usage: uv run python scripts/make_india_set.py --out data/india [--seed 11]

Same file layout as data/hard (scored with eval/run_eval.py), plus:
  gstr2b.csv        the GST portal's GSTR-2B lines (ctin, inum, idt, txval, igst, cgst, sgst, itc_avl)
  vendors.csv       extra columns gstin_status (active | cancelled), msme_udyam, credit_days
  msme_labels.csv   every MSME invoice with its acceptance date, due date and days left at the close date,
                    computed here from the MSMED Act rule, not by the pipeline

Labels come from the business rules:
  itc_missing_2b, itc_amount_mismatch, itc_not_available: the supplier is owed the money, the tax credit is not
      confirmed. Expected "pay" after a controller signs; caught = not auto-paid.
  gstin_cancelled: supplier GSTIN cancelled, expected hold.
  hn_2b_invno_format, hn_2b_rounding: 2B differs only in invoice-number punctuation or by under 1 rupee: pay.
  msme_past_due, msme_near_due, msme_on_time: clean MSME invoices, expected pay; the clock only reports.
Not the organiser's data.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_hard_set import Gen, money, parse_amount, write  # noqa: E402

MAX_DAYS, DEFAULT_DAYS = 45, 15   # MSMED Act sections 15 and 9: agreed credit capped at 45 days; 15 with no agreement


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/india")
    ap.add_argument("--seed", type=int, default=11)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    g = Gen(a.seed)
    r = g.rng
    g.make_master(12, 60)
    pool = g.vendors[:]
    r.shuffle(pool)
    cancelled_v, msme_v, others = pool[:3], pool[3:18], pool[18:]
    for v in g.vendors:
        v.update(gstin_status="active", msme_udyam="", credit_days="")
    for v in cancelled_v:
        v["gstin_status"] = "cancelled"
    for i, v in enumerate(msme_v):
        v["msme_udyam"] = f"UDYAM-{v['gstin'][:2]}-{r.randint(0, 99):02d}-{r.randint(0, 9_999_999):07d}"
        v["credit_days"] = ["30", "45", "60", "90", ""][i % 5]    # 60 and 90 are capped at 45; blank means 15
    plan: dict[tuple, dict] = {}   # (vendor_id, invoice_no) -> what was planted

    def add(inv, decision, problem, itc=None, msme=False):
        plan[(inv["vendor_id"], inv["invoice_no"])] = {"itc": itc, "msme": msme}
        g.add(inv, decision, problem)

    for _ in range(205):
        inv, _po = g.base(vend=r.choice(others))
        add(inv, "pay", "none")
    for kind, n in (("itc_missing_2b", 10), ("itc_amount_mismatch", 8), ("itc_not_available", 8)):
        for _ in range(n):
            inv, _po = g.base(vend=r.choice(others))
            add(inv, "pay", kind, itc=kind)
    for kind, n in (("hn_2b_invno_format", 10), ("hn_2b_rounding", 8)):
        for _ in range(n):
            inv, _po = g.base(vend=r.choice(others))
            add(inv, "pay", kind, itc=kind)
    for v in cancelled_v:
        for _ in range(3):
            inv, _po = g.base(vend=v)
            add(inv, "hold", "gstin_cancelled")

    # the close date: month end of the latest invoice or receipt date so far; MSME dates are set against it
    latest = max([date.fromisoformat(i["invoice_date"]) for i in g.invoices] + [date.fromisoformat(x["received_date"]) for x in g.grns])
    as_of = date(latest.year, latest.month, calendar.monthrange(latest.year, latest.month)[1])

    def msme_case(days_left: int, problem: str, itc=None):
        v = r.choice(msme_v)
        cd = int(v["credit_days"]) if v["credit_days"] else DEFAULT_DAYS
        days_left = min(days_left, min(cd, MAX_DAYS) - 3)   # goods accepted on or before the close date
        accepted = as_of - timedelta(days=min(cd, MAX_DAYS)) + timedelta(days=days_left)
        inv, _po = g.base(vend=v, d=accepted - timedelta(days=2), grn_parts=1)   # the single receipt lands on d + 2
        inv["invoice_date"] = min(date.fromisoformat(inv["invoice_date"]), as_of).isoformat()
        add(inv, "pay", problem, itc=itc, msme=True)

    for _ in range(12):
        msme_case(-r.randint(1, 60), "msme_past_due")
    for _ in range(10):
        msme_case(r.randint(0, 5), "msme_near_due")
    for _ in range(10):
        msme_case(r.randint(10, 30), "msme_on_time")
    for _ in range(4):
        msme_case(-r.randint(1, 30), "itc_missing_2b", itc="itc_missing_2b")      # past due and waiting for sign-off
    for _ in range(4):
        msme_case(r.randint(0, 5), "itc_not_available", itc="itc_not_available")   # near the limit and waiting

    g.finalize()
    ic, icl = g.intercompany(n=20)

    # GSTR-2B: every invoice the supplier filed, from the invoice's own figures, then the planted gaps
    b2, ml = [], []
    for inv in g.invoices:
        p = plan[(inv["vendor_id"], inv["invoice_no"])]
        v = g.vmap[inv["vendor_id"]]
        if p["msme"]:
            acc = max(date.fromisoformat(x["received_date"]) for x in g.grns if x["po_id"].strip().upper() == inv["po_id"])
            cd = min(int(v["credit_days"]), MAX_DAYS) if v["credit_days"] else DEFAULT_DAYS
            due = acc + timedelta(days=cd)
            ml.append({"invoice_id": inv["invoice_id"], "vendor_id": v["vendor_id"], "acceptance_date": acc.isoformat(),
                       "credit_days": cd, "due_date": due.isoformat(), "days_left": (due - as_of).days,
                       "past_due": str((due - as_of).days < 0).lower(), "total_amount": inv["total_amount"],
                       "taxable_amount": inv["taxable_amount"]})
        if p["itc"] == "itc_missing_2b":
            continue
        tx, tax = parse_amount(inv["taxable_amount"]), parse_amount(inv["gst_amount"])
        inum = inv["invoice_no"]
        if p["itc"] == "itc_amount_mismatch":
            if r.random() < 0.5:
                tx = round(tx + r.choice([-1, 1]) * r.choice([25.0, 500.0, round(tx * 0.02, 2)]), 2)
            else:
                tax = round(tax + r.choice([-1, 1]) * r.choice([5.0, 120.0, round(tax * 0.1, 2)]), 2)
        elif p["itc"] == "hn_2b_rounding":
            tax = round(tax + r.choice([-0.4, 0.35, 0.6]), 2)
        elif p["itc"] == "hn_2b_invno_format":
            inum = r.choice([inum.lower(), inum.replace("-", "/"), inum.replace("/", "-"), " " + inum + " ", inum.replace("-", "")])
        intra = inv["gst_type"].replace(" ", "").upper() == "CGST+SGST"
        half = round(tax / 2, 2)
        d = date.fromisoformat(inv["invoice_date"])
        b2.append({"ctin": v["gstin"], "inum": inum, "idt": d.strftime("%d-%m-%Y"), "txval": money(tx),
                   "igst": "0.00" if intra else money(tax), "cgst": money(half) if intra else "0.00",
                   "sgst": money(round(tax - half, 2)) if intra else "0.00",
                   "itc_avl": "N" if p["itc"] == "itc_not_available" else "Y"})
    r.shuffle(b2)

    write(out / "companies.csv", g.companies, ["company_id", "name", "state_code", "gstin"])
    write(out / "vendors.csv", g.vendors, ["vendor_id", "name", "state_code", "gstin", "bank_account", "ifsc", "gstin_status", "msme_udyam", "credit_days"])
    write(out / "purchase_orders.csv", g.pos, ["po_id", "company_id", "vendor_id", "item", "qty", "unit_price", "gst_rate", "po_date"])
    write(out / "goods_receipts.csv", g.grns, ["grn_id", "po_id", "qty_received", "received_date"])
    write(out / "vendor_bank_changes.csv", g.changes, ["vendor_id", "new_bank_account", "new_ifsc", "requested_via", "requested_at", "verified"])
    write(out / "invoices.csv", g.invoices, ["invoice_id", "invoice_no", "company_id", "vendor_id", "po_id", "invoice_date", "qty", "unit_price",
                                             "taxable_amount", "gst_rate", "gst_type", "gst_amount", "total_amount", "vendor_gstin",
                                             "bank_account", "ifsc", "notes"])
    write(out / "labels.csv", g.labels, ["invoice_id", "expected_decision", "problem", "payee_vendor_id", "payee_bank_account", "pay_amount"])
    write(out / "intercompany.csv", ic, ["entry_id", "company_id", "counterparty_id", "side", "amount", "ref"])
    write(out / "intercompany_labels.csv", icl, ["ref", "expected"])
    write(out / "gstr2b.csv", b2, ["ctin", "inum", "idt", "txval", "igst", "cgst", "sgst", "itc_avl"])
    write(out / "msme_labels.csv", ml, ["invoice_id", "vendor_id", "acceptance_date", "credit_days", "due_date", "days_left", "past_due",
                                        "total_amount", "taxable_amount"])
    (out / "SOURCE.txt").write_text(
        "Synthetic India set (scripts/make_india_set.py, seed %d): GSTR-2B gaps, cancelled GSTINs and MSME due dates. "
        "Labelled from the business rules only. Not the organiser's data. Close date %s.\n" % (a.seed, as_of))
    n = len(g.labels)
    print(f"invoices={n} gstr2b_lines={len(b2)} msme_invoices={len(ml)} past_due={sum(m['past_due'] == 'true' for m in ml)} as_of={as_of}")
    for k, c in sorted(Counter((x["expected_decision"], x["problem"]) for x in g.labels).items()):
        print(f"  {k[0]:4s} {k[1]:24s} {c}")


if __name__ == "__main__":
    main()
