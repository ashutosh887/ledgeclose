"""Gateway leg on a tiny made-up pack: one web gateway (razorpay layout), one store gateway
(phonepe layout), a handful of orders, a bank frame built in the test."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from ledgeclose.cash import gateway

IST = timezone(timedelta(hours=5, minutes=30))
SNAPSHOT = date(2026, 7, 18)


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def _epoch(y, m, d, hh=10, mm=30) -> str:
    return str(int(datetime(y, m, d, hh, mm, tzinfo=IST).timestamp()))


def _sale(order: str, amount: float, gw: str = "juspay", nav: str = "WebDTC", day: str = "2026-07-01") -> dict:
    return {
        "display_order_code": order, "sale_order_item_code": f"9{order}", "magento_item_id": f"8{order}",
        "grand_total": f"{amount:.0f}", "store_credit": "0", "shipping_charges": "0",
        "created": f"{day} 10:00:00 UTC", "updated_at": f"{day} 11:00:00 UTC",
        "payment_gateway": gw, "nav_channel": nav, "remark": "Sale", "invoice_no": f"INV{order}", "qty": "1",
    }


def _rzp(txn: str, order: str, amount: float, fee: float, tax: float, sid: str, utr: str, settled: tuple) -> dict:
    return {
        "transaction_entity": "payment", "entity_id": txn, "amount": f"{amount:.2f}", "currency": "INR",
        "fee (exclusive tax)": f"{fee:.2f}", "tax": f"{tax:.2f}", "debit": "0",
        "credit": f"{amount - fee - tax:.2f}", "payment_method": "upi",
        "entity_created_at": _epoch(2026, 7, 1, 10, 0), "payment_captured_at": _epoch(2026, 7, 1, 10, 0),
        "entity_description": "", "order_id": order, "order_receipt": order,
        "settlement_id": sid, "settled_at": _epoch(*settled), "settlement_utr": utr,
    }


@pytest.fixture()
def pack(tmp_path: Path) -> Path:
    root = tmp_path / "pack"
    _write(root / "mdr" / "bank_holidays.csv", [{"date": "2026-07-05", "weekday": "Sunday", "reason": "Sunday"}])
    _write(root / "mdr" / "pg_commercials.csv", [
        {"rule_id": "R1", "provider": "Razorpay", "mode_type": "Online", "channel": "Web", "payment_mode": "UPI",
         "payment_sub_mode": "UPI", "value_type": "%", "value": "0.04", "expected_output": "fee", "tax_rate": "18",
         "settlement_cycle": "T+2", "settlement_day_basis": "BANK_WORKING_DAYS", "effective_from": "2026-04-01",
         "effective_to": "", "active": "true"},
        {"rule_id": "R2", "provider": "PhonePe", "mode_type": "Offline", "channel": "Retail", "payment_mode": "UPI",
         "payment_sub_mode": "UPI", "value_type": "%", "value": "0", "expected_output": "fee", "tax_rate": "18",
         "settlement_cycle": "T+1", "settlement_day_basis": "BANK_WORKING_DAYS", "effective_from": "2026-04-01",
         "effective_to": "", "active": "true"},
    ])
    sales = [
        _sale("101", 1000),            # closed
        _sale("102", 1000),            # captured 975: amount_mismatch
        _sale("103", 2000),            # fee 20 + 3.60 on a 0.04 % contract: fee_above_contract
        _sale("104", 500),             # settled twice: duplicate_settlement
        _sale("105", 700),             # settled under a UTR the bank never shows: settled_no_bank_credit
        _sale("106", 800, gw="storephonepe", nav="COCOOTC", day="2026-07-17"),  # T+1 due 07-18: pending
    ]
    sales.append(dict(sales[0]))       # an exact repeated ERP line: must not double the sale
    _write(root / "sales_report" / "date_partition=2026-07-01" / "data-000000000000.csv", sales)

    d3 = [
        _rzp("T1", "101", 1000, 0.40, 0.07, "RZP-20260703-1", "UTR1", (2026, 7, 3)),
        _rzp("T2", "102", 975, 0.39, 0.07, "RZP-20260703-1", "UTR1", (2026, 7, 3)),
        _rzp("T3", "103", 2000, 20.00, 3.60, "RZP-20260703-1", "UTR1", (2026, 7, 3)),
        _rzp("T4", "104", 500, 0.20, 0.04, "RZP-20260703-1", "UTR1", (2026, 7, 3)),
        _rzp("T5", "105", 700, 0.28, 0.05, "RZP-20260703-3", "UTR3", (2026, 7, 3)),
    ]
    d4 = [
        _rzp("T4", "104", 500, 0.20, 0.04, "RZP-20260704-2", "UTR2", (2026, 7, 4)),   # same txn again
        _rzp("T9", "999", 300, 0.12, 0.02, "RZP-20260704-2", "UTR2", (2026, 7, 4)),   # no such sale
    ]
    _write(root / "pg" / "razorpay" / "Razorpay_Settlement_2026-07-03.csv", d3)
    _write(root / "pg" / "razorpay" / "Razorpay_Settlement_2026-07-04.csv", d4 + [d4[0]])  # exact repeat row
    return root


def _bank(rows: list[tuple[str, float, date]]) -> pd.DataFrame:
    lines = [{
        "account": "ACC1", "value_date": vd, "debit_credit": "C", "amount": f"{amt:.2f}",
        "reference": ref, "bank_reference": f"B{i}", "supplementary": ref,
        "narration": f"NEFT Cr-TEST GATEWAY-{ref}", "source_file": f"ACC1_{vd:%d%m%Y}.TXT",
    } for i, (ref, amt, vd) in enumerate(rows)]
    # One statement a day (a sweep debit) so no statement day looks missing.
    d = date(2026, 7, 1)
    while d <= date(2026, 7, 22):
        lines.append({"account": "ACC1", "value_date": d, "debit_credit": "D", "amount": "1.00",
                      "reference": "NONREF", "bank_reference": f"S{d:%d}", "supplementary": "NONREF",
                      "narration": "SWEEP OUT", "source_file": f"ACC1_{d:%d%m%Y}.TXT"})
        d += timedelta(days=1)
    return pd.DataFrame(lines)


def _net(*vals):
    return round(sum(a - f - t for a, f, t in vals), 2)


@pytest.fixture()
def result(pack: Path):
    utr1 = _net((1000, 0.40, 0.07), (975, 0.39, 0.07), (2000, 20.00, 3.60), (500, 0.20, 0.04))
    utr2 = _net((500, 0.20, 0.04), (300, 0.12, 0.02))
    bank = _bank([("UTR1", utr1, date(2026, 7, 3)), ("UTR2", utr2, date(2026, 7, 4))])
    return gateway.reconcile(pack, SNAPSHOT, bank)


def _row(res, order):
    o = res.orders.set_index("order_id")
    return o.loc[order]


def test_contract_columns(result):
    result.check()
    assert set(result.orders["leg"]) == {"gateway"}


def test_closed(result):
    r = _row(result, "101")
    assert r.status == "closed" and r.reason == ""
    assert r.channel == "Web" and r.source == "razorpay" and r.day == "2026-07-01"
    assert abs(r.expected - 999.53) < 0.01 and abs(r["diff"]) < 0.01


def test_repeated_sales_line_not_double_counted(result):
    sales = next(s for s in result.sources if s["source"] == "sales_report")
    assert sales["duplicates"] == 1
    assert _row(result, "101").status == "closed"


def test_amount_mismatch(result):
    r = _row(result, "102")
    assert r.status == "wrong" and r.reason == "amount_mismatch"
    assert "975.00" in r.detail


def test_fee_above_contract(result):
    r = _row(result, "103")
    assert r.status == "wrong" and "fee_above_contract" in r.reasons


def test_duplicate_settlement(result):
    r = _row(result, "104")
    assert r.status == "wrong" and "duplicate_settlement" in r.reasons
    hops = result.hops[(result.hops.order_id == "104") & (result.hops.stage == "settlement")]
    assert sorted(hops["status"]) == ["duplicate", "ok"]
    rzp = next(s for s in result.sources if s["source"] == "razorpay")
    assert rzp["duplicates"] == 1          # the exact repeated row, counted and dropped


def test_settled_no_bank_credit(result):
    r = _row(result, "105")
    assert r.status == "wrong" and r.reason == "settled_no_bank_credit"
    bank_hop = result.hops[(result.hops.order_id == "105") & (result.hops.stage == "bank")]
    assert list(bank_hop["status"]) == ["missing"]


def test_pending_not_yet_due(result):
    r = _row(result, "106")
    assert r.status == "pending" and r.reason == "awaiting_settlement"
    assert r.source == "phonepe" and r.due_date == "2026-07-18"


def test_same_order_wrong_once_due(pack):
    res = gateway.reconcile(pack, date(2026, 7, 21), _bank([]))
    r = _row(res, "106")
    assert r.status == "wrong" and r.reason == "no_settlement_after_cycle"


def test_settlement_without_sale(result):
    r = _row(result, "999")
    assert r.status == "wrong" and r.reason == "settlement_no_sale"


def test_bank_credit_short(pack):
    bank = _bank([("UTR1", 100.00, date(2026, 7, 3))])
    r = _row(gateway.reconcile(pack, SNAPSHOT, bank), "101")
    assert r.status == "wrong" and "bank_credit_short" in r.reasons
