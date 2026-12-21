"""COD leg on a tiny made-up pack (nothing here comes from the real pack)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from ledgeclose.cash import LegResult
from ledgeclose.cash.cod import reconcile, to_iso

SNAP = date(2026, 3, 20)

SALES_COLS = ["display_order_code", "sale_order_item_code", "grand_total", "shipping_charges", "store_credit",
              "remark", "nav_channel", "payment_method", "payment_gateway", "shipping_provider_code",
              "tracking_number", "invoice_date", "updated_at"]


def _sale(oid, item, amount, courier, awb, remark="Sale", method="COD", gw="cashondelivery", ship=0):
    return [oid, item, amount, ship, 0, remark, "WebDTC", method, gw, courier, awb, "2026-03-01 10:00:00 UTC",
            "2026-03-01 10:00:00 UTC"]


def _write(p: Path, header: list[str], rows: list[list]):
    p.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows, columns=header).to_csv(p, index=False)


@pytest.fixture()
def pack(tmp_path: Path) -> Path:
    # orders: 91 closed, 92 pending, 93 not remitted, 94 short-remitted, 95 no bank credit,
    #         96 remitted although RTO, 97 RTO with nothing remitted, 98 prepaid (ignored),
    #         81/82 a no-UTR courier paid by name + amount
    sales = [
        _sale("91", "1", 600, "ZIPPY", "ZP91", ship=40), _sale("91", "2", 360, "ZIPPY", "ZP91"),
        _sale("91", "2", 360, "ZIPPY", "ZP91"),   # repeated ERP line
        _sale("92", "3", 500, "ZIPPY", "ZP92"),
        _sale("93", "4", 700, "ZIPPY", "ZP93"),
        _sale("94", "5", 800, "ZIPPY", "ZP94"),
        _sale("95", "6", 900, "ZIPPY", "ZP95"),
        _sale("96", "7", 300, "ZIPPY", "ZP96"), _sale("96", "7", 300, "ZIPPY", "ZP96", remark="RTO"),
        _sale("97", "8", 400, "ZIPPY", "ZP97"), _sale("97", "8", 400, "ZIPPY", "ZP97", remark="RTO"),
        _sale("98", "9", 999, "", "", method="PREPAID", gw="juspay"),
        _sale("81", "10", 250, "SLOWCO", "SC81"), _sale("82", "11", 150, "SLOWCO", "SC82"),
    ]
    _write(tmp_path / "sales_report/date_partition=2026-03-01/data-000000000000.csv", SALES_COLS, sales)

    st_cols = ["partner", "awb", "order_id", "order_value", "delivered_at", "order_status", "payment_mode", "rto_date"]
    _write(tmp_path / "cod/fsr/fsr_delivery_status_2026-03.csv", st_cols, [
        ["ZIPPY", "ZP91", "91", "1000.00", "2026-03-03 11:00:00", "Delivered", "COD", ""],
        ["ZIPPY", "ZP92", "92", "500.00", "2026-03-19 11:00:00", "Delivered", "COD", ""],
        ["ZIPPY", "ZP93", "93", "700.00", "2026-03-02 11:00:00", "Delivered", "COD", ""],
        ["ZIPPY", "ZP94", "94", "800.00", "2026-03-03 11:00:00", "Delivered", "COD", ""],
        ["ZIPPY", "ZP95", "95", "900.00", "2026-03-04 11:00:00", "Delivered", "COD", ""],
        ["ZIPPY", "ZP96", "96", "300.00", "", "RTO", "COD", "2026-03-05 09:00:00"],
        ["ZIPPY", "ZP97", "97", "400.00", "", "RTO", "COD", "2026-03-05 09:00:00"],
        ["SLOWCO", "SC81", "81", "250.00", "2026-03-03 10:00:00", "Delivered", "COD", ""],
        ["SLOWCO", "SC82", "82", "150.00", "2026-03-03 10:00:00", "Delivered", "COD", ""],
    ])
    # ZIPPY: UTR layout, dd/mm/yyyy dates. U1 pays 91, 94 (₹10 short) and 96 (RTO); U2 never reaches the bank.
    rc = ["AWBNO", "AMOUNT", "UTR NO", "UTR DATE"]
    _write(tmp_path / "cod/zippy/remittance_ZIPPY_2026-03-05.csv", rc, [
        ["ZP91", "1000.00", "UTRZ1", "05/03/2026"],
        ["ZP94", "790.00", "UTRZ1", "05/03/2026"],
        ["ZP96", "300.00", "UTRZ1", "05/03/2026"],
    ])
    _write(tmp_path / "cod/zippy/remittance_ZIPPY_2026-03-06.csv", rc, [["ZP95", "900.00", "UTRZ2", "06/03/2026"]])
    # SLOWCO: no UTR, no date in rows (file date is the remittance date)
    _write(tmp_path / "cod/slowco/remittance_SLOWCO_2026-03-09.csv",
           ["Waybill Number", "Order Number", "Amount Payable", "Status"],
           [["SC81", "81", "250.00", "Delivered"], ["SC82", "82", "150.00", "Delivered"]])
    _write(tmp_path / "cod/partner_rules.csv",
           ["partner", "lag_days", "lag_basis", "remit_days", "remit_day_convention", "holiday_roll", "tolerance"],
           [["ZIPPY", "2", "CALENDAR_DAYS_FROM_DELIVERY", "DAILY", "MON0_SUN6", "NEXT_BANK_WORKING_DAY", "1.00"],
            ["SLOWCO", "6", "CALENDAR_DAYS_FROM_DELIVERY", "0", "MON0_SUN6", "NEXT_BANK_WORKING_DAY", "1.00"]])
    _write(tmp_path / "mdr/bank_holidays.csv", ["date", "weekday", "reason"], [["2026-03-08", "Sunday", "Sunday"]])
    return tmp_path


def _bank() -> pd.DataFrame:
    rows = []
    d = date(2026, 3, 1)
    while d <= date(2026, 3, 19):  # a statement every day: one fee debit each
        rows.append(dict(value_date=d, amount=1.0, debit_credit="D", reference="FEE", narration="charges",
                         account="ACC1", source_file=f"stmt_{d}.txt"))
        d += timedelta(days=1)
    rows.append(dict(value_date=date(2026, 3, 6), amount=2090.0, debit_credit="C", reference="UTRZ1",
                     narration="NEFT Cr-ZIPPY LOGISTICS", account="ACC1", source_file="stmt_2026-03-06.txt"))
    rows.append(dict(value_date=date(2026, 3, 10), amount=400.0, debit_credit="C", reference="REF77",
                     narration="NEFT Cr-X-SLOWCO COURIERS-ACME RETAIL", account="ACC1", source_file="stmt_2026-03-10.txt"))
    return pd.DataFrame(rows)


@pytest.fixture()
def result(pack, monkeypatch) -> LegResult:
    import ledgeclose.cash.cod as cod
    monkeypatch.setitem(cod.COURIER_NAMES, "slowco", r"SLOWCO")
    monkeypatch.setitem(cod.COURIER_NAMES, "zippy", r"ZIPPY")
    return reconcile(pack, SNAP, _bank()).check()


def _row(res: LegResult, oid: str) -> dict:
    o = res.orders[res.orders["order_id"] == oid]
    assert len(o) == 1, oid
    return o.iloc[0].to_dict()


def test_only_cod_orders(result):
    assert set(result.orders["order_id"]) == {"91", "92", "93", "94", "95", "96", "97", "81", "82"}
    assert (result.orders["leg"] == "cod").all()


def test_closed_with_shipping_and_deduped_line(result):
    r = _row(result, "91")
    assert (r["status"], r["reason"]) == ("closed", "")
    assert r["expected"] == pytest.approx(1000.0)  # 600 + 360 + 40 shipping, repeated line dropped
    hops = result.hops[result.hops["order_id"] == "91"]
    assert list(hops["stage"]) == ["sale", "delivery", "remittance", "bank"]
    assert hops.iloc[-1]["ref"] == "UTRZ1"


def test_pending_when_remittance_not_due(result):
    r = _row(result, "92")
    assert r["status"] == "pending"
    assert r["reason"] == "remittance_not_due"
    assert r["due_date"] == "2026-03-21"


def test_delivered_not_remitted(result):
    r = _row(result, "93")
    assert (r["status"], r["reason"]) == ("wrong", "delivered_not_remitted")


def test_cod_amount_mismatch(result):
    r = _row(result, "94")
    assert (r["status"], r["reason"]) == ("wrong", "cod_amount_mismatch")
    assert r["diff"] == pytest.approx(-10.0)


def test_remitted_no_bank_credit(result):
    r = _row(result, "95")
    assert (r["status"], r["reason"]) == ("wrong", "remitted_no_bank_credit")


def test_remitted_but_rto_and_rto_ok(result):
    r = _row(result, "96")
    assert (r["status"], r["reason"]) == ("wrong", "remitted_but_rto")
    r = _row(result, "97")
    assert (r["status"], r["reason"], r["expected"]) == ("closed", "", 0.0)


def test_batch_without_utr_matches_by_courier_and_amount(result):
    for oid in ("81", "82"):
        r = _row(result, oid)
        assert (r["status"], r["reason"]) == ("closed", ""), r["detail"]


def test_bank_credit_short_and_missing_statement(pack, monkeypatch):
    import ledgeclose.cash.cod as cod
    monkeypatch.setitem(cod.COURIER_NAMES, "slowco", r"SLOWCO")
    monkeypatch.setitem(cod.COURIER_NAMES, "zippy", r"ZIPPY")
    bank = _bank()
    bank.loc[bank["reference"] == "REF77", "amount"] = 390.0
    # no statement at all on 7 Mar: UTRZ2 (due 7 Mar) can't be proven missing
    bank = bank[bank["value_date"] != date(2026, 3, 7)]
    res = reconcile(pack, SNAP, bank).check()
    assert _row(res, "81")["reason"] == "bank_credit_short"
    r = _row(res, "95")
    assert (r["status"], r["reason"], r["due_date"]) == ("pending", "bank_statement_missing", "2026-03-07")


def test_duplicate_and_orphan_remittance(pack, monkeypatch):
    import ledgeclose.cash.cod as cod
    monkeypatch.setitem(cod.COURIER_NAMES, "zippy", r"ZIPPY")
    _write(pack / "cod/zippy/remittance_ZIPPY_2026-03-11.csv", ["AWBNO", "AMOUNT", "UTR NO", "UTR DATE"],
           [["ZP91", "1000.00", "UTRZ3", "11/03/2026"], ["ZP00", "123.00", "UTRZ3", "11/03/2026"],
            ["ZP00", "123.00", "UTRZ3", "11/03/2026"]])  # exact repeated row: deduped, counted
    res = reconcile(pack, SNAP, _bank()).check()
    assert _row(res, "91")["reason"] == "duplicate_remittance"
    assert _row(res, "ZP00")["reason"] == "remittance_no_sale"
    zippy = next(s for s in res.sources if s["name"] == "zippy")
    assert zippy["duplicates"] == 1


def test_inferred_cycle_is_noted(pack, monkeypatch):
    (pack / "cod/partner_rules.csv").unlink()
    res = reconcile(pack, SNAP, _bank()).check()
    assert any("assumed cycle" in n for n in res.notes)


def test_dates_to_ist():
    assert to_iso("05/03/2026") == "2026-03-05"
    assert to_iso("2026-03-05 20:00:00 UTC") == "2026-03-06"
    assert to_iso("2026-03-05 20:00:00") == "2026-03-05"
    assert to_iso("") == "" and to_iso(None) == ""
