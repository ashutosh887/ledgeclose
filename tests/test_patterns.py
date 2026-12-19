"""Cross-vendor fraud patterns and risk tiers on hand-made tiny closes (positive and negative per pattern)."""
import csv
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from ledgeclose import patterns, risk  # noqa: E402
from ledgeclose.pipeline import AUTO_PAY_LIMIT  # noqa: E402
from ledgeclose.records import load  # noqa: E402

COLS = {
    "companies.csv": ["company_id", "name", "state_code", "gstin"],
    "vendors.csv": ["vendor_id", "name", "state_code", "gstin", "bank_account", "ifsc"],
    "vendor_bank_changes.csv": ["vendor_id", "new_bank_account", "new_ifsc", "requested_via", "requested_at", "verified"],
    "purchase_orders.csv": ["po_id", "company_id", "vendor_id", "item", "qty", "unit_price", "gst_rate", "po_date"],
    "goods_receipts.csv": ["grn_id", "po_id", "qty_received", "received_date"],
    "invoices.csv": ["invoice_id", "invoice_no", "company_id", "vendor_id", "po_id", "invoice_date", "qty", "unit_price",
                     "taxable_amount", "gst_rate", "gst_type", "gst_amount", "total_amount", "vendor_gstin", "bank_account", "ifsc", "notes"],
}
ACCT = {"V1": "111111111111", "V2": "222222222222", "V3": "333333333333"}


def vendor(vid, acct=None):
    return {"vendor_id": vid, "name": vid, "state_code": "27", "gstin": "", "bank_account": acct or ACCT.get(vid, "999999999999"), "ifsc": "HDFC0000001"}


def po(pid, vid, date, item="lens blanks", cid="C1"):
    return {"po_id": pid, "company_id": cid, "vendor_id": vid, "item": item, "qty": "1", "unit_price": "1", "gst_rate": "18", "po_date": date}


def inv(iid, vid, pid, date, total, acct=None, cid="C1", no=None):
    return {"invoice_id": iid, "invoice_no": no or iid, "company_id": cid, "vendor_id": vid, "po_id": pid, "invoice_date": date,
            "qty": "1", "unit_price": "1", "taxable_amount": "1", "gst_rate": "18", "gst_type": "IGST", "gst_amount": "0",
            "total_amount": str(total), "vendor_gstin": "", "bank_account": acct or ACCT.get(vid, "999999999999"), "ifsc": "HDFC0000001", "notes": ""}


def close(tmp_path, vendors, pos=(), invoices=(), changes=()):
    rows = {"companies.csv": [{"company_id": "C1", "name": "C1", "state_code": "27", "gstin": ""}], "vendors.csv": list(vendors),
            "vendor_bank_changes.csv": list(changes), "purchase_orders.csv": list(pos), "goods_receipts.csv": [], "invoices.csv": list(invoices)}
    for f, rs in rows.items():
        with open(tmp_path / f, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=COLS[f]); w.writeheader(); w.writerows(rs)
    return load(tmp_path)


def codes(hits, iid):
    return [f.code for f in hits.get(iid, [])]


# ---- shared_bank_account ----

def test_shared_account_in_vendor_master_flags_every_invoice_into_it(tmp_path):
    c = close(tmp_path, [vendor("V1"), vendor("V2", ACCT["V1"]), vendor("V3")],
              [po("P1", "V1", "2026-11-01"), po("P2", "V2", "2026-11-01"), po("P3", "V3", "2026-11-01")],
              [inv("I1", "V1", "P1", "2026-11-03", 100), inv("I2", "V2", "P2", "2026-11-03", 100), inv("I3", "V3", "P3", "2026-11-03", 100)])
    hits = patterns.scan(c)
    assert codes(hits, "I1") == ["shared_bank_account"] and codes(hits, "I2") == ["shared_bank_account"]
    assert "I3" not in hits
    f = hits["I2"][0]
    assert not f.ok and f.skill == "pattern_shared_bank_account" and f.facts["vendors"] == ["V1", "V2"]
    assert "1111" in f.detail and "2 vendors" in f.detail


def test_shared_account_via_bank_change_request(tmp_path):
    c = close(tmp_path, [vendor("V1"), vendor("V2")], [po("P2", "V2", "2026-11-01")], [inv("I2", "V2", "P2", "2026-11-03", 100)],
              [{"vendor_id": "V2", "new_bank_account": ACCT["V1"], "new_ifsc": "X", "requested_via": "email", "requested_at": "2026-11-02", "verified": "false"}])
    assert codes(patterns.scan(c), "I2") == []  # V2 still pays into its own master account
    c2 = close(tmp_path, [vendor("V1"), vendor("V2", ACCT["V1"])], [po("P2", "V2", "2026-11-01")], [inv("I2", "V2", "P2", "2026-11-03", 100)],
               [{"vendor_id": "V2", "new_bank_account": ACCT["V1"], "new_ifsc": "X", "requested_via": "email", "requested_at": "2026-10-02", "verified": "true"}])
    assert codes(patterns.scan(c2), "I2") == ["shared_bank_account"]  # verified change moved V2 onto V1's account


def test_invoice_carrying_other_vendors_account_flags_only_that_invoice(tmp_path):
    c = close(tmp_path, [vendor("V1"), vendor("V2")], [po("P1", "V1", "2026-11-01"), po("P2", "V2", "2026-11-01")],
              [inv("I1", "V1", "P1", "2026-11-03", 100), inv("I2", "V2", "P2", "2026-11-03", 100, acct=ACCT["V1"])])
    hits = patterns.scan(c)
    assert codes(hits, "I2") == ["shared_bank_account"] and hits["I2"][0].facts["source"] == "invoice"
    assert "I1" not in hits  # V1's own invoice to its own account is not suspicious on that alone


def test_distinct_accounts_and_formatting_no_hit(tmp_path):
    spaced = " ".join(ACCT["V1"][i:i + 4] for i in range(0, 12, 4))
    c = close(tmp_path, [vendor("V1"), vendor("V2")], [po("P1", "V1", "2026-11-01")], [inv("I1", "V1", "P1", "2026-11-03", 100, acct=spaced)])
    assert patterns.scan(c) == {}


# ---- split_invoices ----

def _split_close(tmp_path, totals, inv_dates, po_dates, items=None, nos=None):
    n = len(totals)
    items = items or ["lens blanks"] * n
    pos = [po(f"P{i}", "V1", po_dates[i], items[i]) for i in range(n)]
    invs = [inv(f"I{i}", "V1", f"P{i}", inv_dates[i], totals[i], no=(nos[i] if nos else None)) for i in range(n)]
    return close(tmp_path, [vendor("V1")], pos, invs)


def test_split_under_limit_each_over_limit_together(tmp_path):
    half = AUTO_PAY_LIMIT * 0.6
    c = _split_close(tmp_path, [half, half], ["2026-11-03", "2026-11-08"], ["2026-11-01", "2026-11-04"])
    hits = patterns.scan(c)
    assert codes(hits, "I0") == ["split_invoices"] and codes(hits, "I1") == ["split_invoices"]
    f = hits["I0"][0]
    assert sorted(f.facts["invoices"]) == ["I0", "I1"] and f.facts["sum"] == round(2 * half, 2)


def test_split_negatives(tmp_path):
    half = AUTO_PAY_LIMIT * 0.6
    small = AUTO_PAY_LIMIT * 0.3
    # sum under the limit
    assert patterns.scan(_split_close(tmp_path, [small, small], ["2026-11-03", "2026-11-04"], ["2026-11-01", "2026-11-02"])) == {}
    # invoices 8+ days apart
    assert patterns.scan(_split_close(tmp_path, [half, half], ["2026-11-03", "2026-11-12"], ["2026-11-01", "2026-11-02"])) == {}
    # POs raised more than 7 days apart
    assert patterns.scan(_split_close(tmp_path, [half, half], ["2026-11-10", "2026-11-11"], ["2026-11-01", "2026-11-09"])) == {}
    # different items: two purchases, not one cut in pieces
    assert patterns.scan(_split_close(tmp_path, [half, half], ["2026-11-03", "2026-11-04"], ["2026-11-01", "2026-11-02"], ["lens blanks", "rent"])) == {}
    # one bill already above the limit goes to sign-off on its own
    assert patterns.scan(_split_close(tmp_path, [AUTO_PAY_LIMIT * 1.2, half], ["2026-11-03", "2026-11-04"], ["2026-11-01", "2026-11-02"])) == {}


def test_split_needs_distinct_pos(tmp_path):
    half = AUTO_PAY_LIMIT * 0.6
    c = close(tmp_path, [vendor("V1")], [po("P0", "V1", "2026-11-01")],
              [inv("I0", "V1", "P0", "2026-11-03", half), inv("I1", "V1", "P0", "2026-11-04", half)])
    assert patterns.scan(c) == {}  # two bills on one PO: partial deliveries / duplicate, other checks own that


# ---- new_vendor_fast_payment ----

def _history(n_days_old):
    return [po(f"H{i}", "V9", f"2026-10-{i + 1:02d}") for i in range(3)] + [po("HX", "V9", n_days_old)]


def test_new_vendor_fast_payment_positive(tmp_path):
    c = close(tmp_path, [vendor("V1"), vendor("V9")], _history("2026-10-05") + [po("P1", "V1", "2026-11-10")],
              [inv("I1", "V1", "P1", "2026-11-13", 100)])
    hits = patterns.scan(c)
    assert codes(hits, "I1") == ["new_vendor_fast_payment"]
    assert hits["I1"][0].facts["first_po"] == "2026-11-10"


def test_new_vendor_negatives(tmp_path):
    # slow first invoice (20 days after first PO)
    c = close(tmp_path, [vendor("V1"), vendor("V9")], _history("2026-10-05") + [po("P1", "V1", "2026-11-10")],
              [inv("I1", "V1", "P1", "2026-11-30", 100)])
    assert patterns.scan(c) == {}
    # vendor present since the start of the data window: may have history before the extract
    c = close(tmp_path, [vendor("V1"), vendor("V9")], _history("2026-10-05") + [po("P1", "V1", "2026-10-02")],
              [inv("I1", "V1", "P1", "2026-10-04", 100)])
    assert patterns.scan(c) == {}
    # earlier history: a bank-change request before the first PO
    c = close(tmp_path, [vendor("V1"), vendor("V9")], _history("2026-10-05") + [po("P1", "V1", "2026-11-10")],
              [inv("I1", "V1", "P1", "2026-11-13", 100)],
              [{"vendor_id": "V1", "new_bank_account": "444444444444", "new_ifsc": "X", "requested_via": "portal", "requested_at": "2026-10-03", "verified": "true"}])
    assert patterns.scan(c) == {}


# ---- risk.tier ----

def _plain(tmp_path, changes=()):
    return close(tmp_path, [vendor("V1")], [po("P1", "V1", "2026-11-01")],
                 [inv("I1", "V1", "P1", "2026-11-20", 100), inv("I2", "V1", "P1", "2026-11-25", 100, no="X2")], changes)


def test_tier_auto_when_nothing_and_no_memory(tmp_path):
    c = _plain(tmp_path)
    assert risk.tier(c.node("invoice", "I1"), c, [], None) == ("auto", [])
    assert risk.tier(c.node("invoice", "I1"), c, [], {"accounts_paid": [{"bank_account": ACCT["V1"]}]}) == ("auto", [])


def test_tier_first_payment_asks(tmp_path):
    c = _plain(tmp_path)
    assert risk.tier(c.node("invoice", "I1"), c, [], {"accounts_paid": [], "overrides": []}) == ("ask", ["first_payment_to_vendor"])


def test_tier_recent_verified_bank_change_asks_on_first_payment_only(tmp_path):
    ch = [{"vendor_id": "V1", "new_bank_account": ACCT["V1"], "new_ifsc": "X", "requested_via": "portal", "requested_at": "2026-11-05", "verified": "true"}]
    c = _plain(tmp_path, ch)
    assert risk.tier(c.node("invoice", "I1"), c, [], None) == ("ask", ["recent_verified_bank_change"])
    assert risk.tier(c.node("invoice", "I2"), c, [], None) == ("auto", [])  # I1 was the first into the new account
    paid = {"accounts_paid": [{"bank_account": ACCT["V1"]}]}
    assert risk.tier(c.node("invoice", "I1"), c, [], paid) == ("auto", [])  # memory: already paid there


def test_tier_old_or_unverified_bank_change_no_signal(tmp_path):
    old = [{"vendor_id": "V1", "new_bank_account": ACCT["V1"], "new_ifsc": "X", "requested_via": "portal", "requested_at": "2026-09-01", "verified": "true"}]
    c = _plain(tmp_path, old)
    assert risk.tier(c.node("invoice", "I1"), c, [], None) == ("auto", [])
    unv = [{"vendor_id": "V1", "new_bank_account": ACCT["V1"], "new_ifsc": "X", "requested_via": "email", "requested_at": "2026-11-05", "verified": "false"}]
    c = _plain(tmp_path, unv)
    assert risk.tier(c.node("invoice", "I1"), c, [], None) == ("auto", [])


def test_tier_patterns_ask_but_shared_account_holds(tmp_path):
    c = _plain(tmp_path)
    from ledgeclose.skills import Finding
    split = Finding("pattern_split_invoices", False, "split_invoices", "x")
    shared = Finding("pattern_shared_bank_account", False, "shared_bank_account", "y")
    i = c.node("invoice", "I1")
    assert risk.tier(i, c, [split], None) == ("ask", ["pattern_split_invoices"])
    assert risk.tier(i, c, [split, shared], None) == ("hold", ["pattern_shared_bank_account", "pattern_split_invoices"])


def test_practice_sets_report_runs():
    for d in ("data/standin", "data/hard"):
        p = REPO / d
        if not (p / "labels.csv").exists():
            continue
        rep = patterns.false_alarm_report(p)
        assert rep["invoices"] > 0 and set(rep) >= {"shared_bank_account", "split_invoices", "new_vendor_fast_payment"}
