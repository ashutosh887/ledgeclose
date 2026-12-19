import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ledgeclose import pipeline  # noqa: E402
from ledgeclose.close import close_books  # noqa: E402
from ledgeclose.records import load  # noqa: E402


def _rows(p: Path) -> list[dict]:
    return pd.read_csv(p, dtype=str, keep_default_na=False).to_dict("records") if p.stat().st_size else []


@pytest.fixture(scope="module")
def run150(tmp_path_factory):
    old = os.environ.get("LEDGECLOSE_OFFLINE")
    os.environ["LEDGECLOSE_OFFLINE"] = "1"
    try:
        tmp = tmp_path_factory.mktemp("close")
        data, out = tmp / "data", tmp / "out"
        subprocess.run([sys.executable, str(ROOT / "scripts/make_practice.py"), "--out", str(data), "--invoices", "150"],
                       check=True, capture_output=True)
        meta = pipeline.run(data, out, tmp / "traces")
        c = load(data)
        args = (c, _rows(out / "decisions.csv"), _rows(out / "exceptions.csv"),
                json.loads((out / "intercompany.json").read_text()), meta, out)
        return c, args, close_books(*args)
    finally:
        if old is None:
            os.environ.pop("LEDGECLOSE_OFFLINE", None)
        else:
            os.environ["LEDGECLOSE_OFFLINE"] = old


def test_every_company_balances(run150):
    c, args, res = run150
    out = args[-1]
    tb = pd.read_csv(out / "trial_balance.csv")
    assert res["trial_balance_ok"] is True
    assert len(tb) == len(c.tables["companies"])
    assert (tb["debits_paise"] == tb["credits_paise"]).all()
    assert tb["balanced"].all()
    assert res["ic_clearing_net_paise"] == 0


def test_ap_journal_entries_balance(run150):
    _, args, _ = run150
    j = pd.read_csv(args[-1] / "ap_journal.csv")
    assert len(j) > 0
    g = j.groupby("entry_id")[["debit_paise", "credit_paise"]].sum()
    assert (g["debit_paise"] == g["credit_paise"]).all()
    assert set(j["account"]) >= {"Inventory/Expense", "Accounts payable", "Bank"}


def test_accruals_non_negative(run150):
    _, args, res = run150
    a = pd.read_csv(args[-1] / "accruals.csv")
    assert res["accruals_total"] >= 0
    if len(a):
        assert (a["amount_paise"] > 0).all()
        assert a["reverse"].all()
        assert int(a["amount_paise"].sum()) == res["accruals_total"]


def test_hash_reproducible(run150):
    _, args, res = run150
    again = close_books(*args)
    assert again["exception_list_sha256"] == res["exception_list_sha256"]
    assert len(res["exception_list_sha256"]) == 64
    md = (args[-1] / "exception_list.md").read_text()
    assert res["exception_list_sha256"] in md
    assert "Controller sign-off:" in md
    assert args[4]["policy_hash"] in md


def test_checklist_one_row_per_company(run150):
    c, args, res = run150
    ck = pd.read_csv(args[-1] / "close_checklist.csv")
    companies = set(c.tables["companies"]["company_id"])
    assert set(res["checklist"]) == companies
    assert ck.groupby("company_id")["company_status"].nunique().eq(1).all()
    assert set(ck["company_id"]) == companies
    assert res["companies_closed"] + res["companies_pending_signoff"] + res["companies_blocked"] <= res["companies"]
    tl = json.loads((args[-1] / "timeline.json").read_text())
    assert len(tl["companies"]) == len(companies)
    assert tl["all_companies_balanced_s"] is not None


def _w(p: Path, rows: list[dict]) -> None:
    with open(p, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def test_grni_received_10_invoiced_6(tmp_path):
    d = tmp_path / "d"
    d.mkdir()
    _w(d / "companies.csv", [{"company_id": "C01", "name": "A", "state_code": "29", "gstin": "29ABCDE1234F1Z5"}])
    _w(d / "vendors.csv", [{"vendor_id": "V1", "name": "S", "state_code": "29", "gstin": "29ABCDE1234F1Z6", "bank_account": "111", "ifsc": "HDFC0000001"}])
    _w(d / "purchase_orders.csv", [{"po_id": "PO1", "company_id": "C01", "vendor_id": "V1", "item": "frames", "qty": "10", "unit_price": "1250.50", "gst_rate": "18", "po_date": "2026-11-01"}])
    _w(d / "goods_receipts.csv", [{"grn_id": "G1", "po_id": "PO1", "qty_received": "7", "received_date": "2026-11-02"},
                                  {"grn_id": "G2", "po_id": "PO1", "qty_received": "3", "received_date": "2026-11-05"}])
    _w(d / "invoices.csv", [{"invoice_id": "I1", "invoice_no": "B1", "company_id": "C01", "vendor_id": "V1", "po_id": "PO1",
                             "invoice_date": "2026-11-06", "qty": "6", "unit_price": "1250.50", "taxable_amount": "7503.00",
                             "gst_rate": "18", "gst_type": "CGST+SGST", "gst_amount": "1350.54", "total_amount": "8853.54",
                             "vendor_gstin": "29ABCDE1234F1Z6", "bank_account": "111", "ifsc": "HDFC0000001", "notes": ""}])
    c = load(d)
    decisions = [{"invoice_id": "I1", "decision": "pay", "payee_vendor_id": "V1", "payee_bank_account": "111", "pay_amount": "8853.54", "reasons": ""}]
    out = tmp_path / "out"
    res = close_books(c, decisions, [], {"pairs": [], "eliminations": [], "exceptions": []}, {"run_id": "t", "policy_hash": "p"}, out)
    a = pd.read_csv(out / "accruals.csv")
    assert len(a) == 1
    assert a.loc[0, "accrual_qty"] == 4
    assert res["accruals_total"] == 4 * 125050
    assert a.loc[0, "reversal_date"] == "2026-12-01"
    assert res["trial_balance_ok"] is True
    assert res["companies_closed"] == 1
    j = pd.read_csv(out / "ap_journal.csv")
    assert j.loc[j.account == "Input CGST", "debit_paise"].sum() == 67527
    assert j.loc[j.account == "Input SGST", "debit_paise"].sum() == 67527
    assert j.loc[j.account == "Bank", "credit_paise"].sum() == 885354

    # a held (price) invoice still counts as invoiced; a held duplicate does not
    decisions[0] = {**decisions[0], "decision": "hold", "pay_amount": "", "reasons": "price_above_po"}
    assert close_books(c, decisions, [], {}, {}, out)["accruals_total"] == 4 * 125050
    decisions[0] = {**decisions[0], "reasons": "duplicate"}
    res = close_books(c, decisions, [], {}, {}, out)
    assert res["accruals_total"] == 10 * 125050
    assert res["companies_pending_signoff"] == 1
