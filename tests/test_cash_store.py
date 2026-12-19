"""Store leg (store cash, franchise wallet, insurance) on a tiny made-up pack."""

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from ledgeclose.cash import ORDER_COLUMNS
from ledgeclose.cash import store

SNAP = date(2026, 8, 31)


def _csv(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)


def _sale(oid, day, nav, gw, amt, fac, sku="P1", brand="Lenskart", item=None, remark="Sale"):
    return {"display_order_code": oid, "sale_order_item_code": item or f"9{oid}", "nav_channel": nav,
            "payment_gateway": gw, "grand_total": amt, "shipping_charges": 0, "store_credit": 0,
            "order_facility_code": fac, "facility_code": fac, "remark": remark, "sku_code": sku,
            "brand": brand, "tax_pc": 18, "updated_at": f"{day} 10:00:00 UTC", "created": f"{day} 09:00:00 UTC"}


@pytest.fixture
def pack(tmp_path: Path) -> tuple[Path, pd.DataFrame]:
    p = tmp_path / "pack"
    sales = {
        "2026-07-01": [_sale("1001", "2026-07-01", "COCOOTC", "offlinecash", 500, "HKC001"),
                       _sale("2001", "2026-07-01", "FOFOOTC", "offlinecard", 1000, "HKF001"),
                       _sale("2002", "2026-07-01", "FOFOOTC", "offlinecard", 1000, "HKF001", item="92002"),
                       _sale("2003", "2026-07-01", "FOFOOTC", "storecash", 1000, "HKF001", item="92003"),
                       _sale("3001", "2026-07-01", "WebDTC", "medibuddy", 500, "HKW2"),
                       _sale("3002", "2026-07-01", "WebDTC", "medibuddy", 500, "HKW2"),
                       _sale("3003", "2026-07-01", "WebDTC", "visionsure", 700, "HKW2")],
        "2026-07-03": [_sale("1002", "2026-07-03", "COCOOTC", "offlinecash", 300, "HKC002"),
                       _sale("1003", "2026-07-03", "COCOOTC", "offlinecash", 200, "HKC002")],
        "2026-07-06": [_sale("1004", "2026-07-06", "COCOOTC", "offlinecash", 700, "HKC001")],
        "2026-07-08": [_sale("1006", "2026-07-08", "COCOOTC", "offlinecash", 250, "HKC002")],
        "2026-08-05": [_sale("3004", "2026-08-05", "WebDTC", "medibuddy", 400, "HKW2")],
        "2026-08-30": [_sale("1005", "2026-08-30", "COCOOTC", "offlinecash", 100, "HKC001")],
    }
    # one repeated ERP line: must be deduped, not double counted
    sales["2026-07-01"].append(dict(sales["2026-07-01"][0]))
    for d, rows in sales.items():
        _csv(p / "sales_report" / f"date_partition={d}" / "data-000000000000.csv", rows)

    lines = [("2026-07-01", "HKC001", "1001", 500), ("2026-07-03", "HKC002", "1002", 300),
             ("2026-07-03", "HKC002", "1003", 200), ("2026-07-06", "HKC001", "1004", 700),
             ("2026-07-08", "HKC002", "1006", 250), ("2026-08-30", "HKC001", "1005", 100)]
    _csv(p / "cms_pos/cash_reco_order_lines/cash_reco_order_lines_2026-07.csv",
         [{"business_date": d, "facility_code": f, "dealskart_order_id": o, "payment_method": "offlinecash",
           "payable_amount": a, "net_cash_amount": a, "is_deleted": 0} for d, f, o, a in lines])
    days = [  # facility, day, cash book, pickup amount ('' = none), pickup date, ref
        ("HKC001", "2026-07-01", 500, 500, "2026-07-02", "701"),
        ("HKC002", "2026-07-03", 500, 400, "2026-07-04", "702"),
        ("HKC001", "2026-07-06", 700, 700, "2026-07-07", "703"),
        ("HKC002", "2026-07-08", 250, "", "", ""),
        ("HKC001", "2026-08-30", 100, 100, "2026-08-31", "704"),
    ]
    _csv(p / "cms_pos/cash_reco_franchise_day/cash_reco_franchise_day_2026-07.csv",
         [{"business_date": d, "facility_code": f, "order_values_amount": ov, "order_count": 0,
           "collected_amount": "0.00", "pending_amount": 0, "cms_collected_1_cash_reco_id": ref,
           "cms_collected_1_amount": amt, "cms_collected_1_order_id": f"CMS{ref}" if ref else "",
           "cms_collected_1_collection_date": cd} for f, d, ov, amt, cd, ref in days])
    _csv(p / "cms_pos/cms_orders/cms_orders_2026-07.csv",
         [{"cms_order_id": f"CMS{ref}", "facility_code": f, "amount": ov, "status": "Success" if ref else "Pending",
           "payment_ref_id": ref, "source_created_at": f"{d}T22:00:00"} for f, d, ov, amt, cd, ref in days])
    _csv(p / "cms_pos/missing_credit_upload/missing_credit_2026-07.csv",
         [{"orderId": "1004", "remarks": "Manually reconciling as approved by finance team"}])

    w = [("2001", "JIT_ORDER_DEDUCTION", 118.0, "DEBIT"), ("2001", "COLLECTION_REIMBURSEMENT", 1000, "CREDIT"),
         ("2002", "JIT_ORDER_DEDUCTION", 118.0, "DEBIT"), ("2002", "COLLECTION_REIMBURSEMENT", 900, "CREDIT")]
    _csv(p / "cms_pos/wallet_transaction_report/date_partition=2026-07-01/data-000000000000.csv",
         [{"id": i, "created_date": "2026-07-01", "facility_code": "HKF001", "transaction_type_description": t,
           "Amount": a, "operation_type": op, "dealskart_order_id": o, "store_bulk_order_id": 0,
           "payment_method": "offlinecard"} for i, (o, t, a, op) in enumerate(w)])
    _csv(p / "franchise/franchise_master/date_partition=2026-07-01/data-000000000000.csv",
         [{"facility_code": "HKF001", "facility_margin": 9, "as_of": "2026-07-01"}])
    _csv(p / "franchise/franchise_brand_margin/date_partition=2026-07-01/data-000000000000.csv",
         [{"fld_margin_id": 9, "fld_brand": "lenskart", "fld_margin_percentage": 28, "fld_status": 1, "version": 1}])
    _csv(p / "cogs/cogs_by_pid_facility_2026-07.csv",
         [{"pid": "P1", "facility": "HKF001", "qty": 2, "net_cogs": 200}])

    _csv(p / "insurance/insurance_orders_2026-07.csv",
         [{"order_id": o, "insurance_vendor": v, "order_date": "2026-07-01", "total_package_value": a,
           "expected_credit_reference": ref} for o, v, a, ref in
          [("3001", "MediBuddy", 500, "MED-202607"), ("3002", "MediBuddy", 500, "MED-202607"),
           ("3003", "Vision Sure", 700, "VIS-202607")]])
    _csv(p / "insurance/insurance_orders_2026-08.csv",
         [{"order_id": "3004", "insurance_vendor": "MediBuddy", "order_date": "2026-08-05",
           "total_package_value": 400, "expected_credit_reference": "MED-202608"}])
    _csv(p / "insurance/cd_report_2026-07.csv",
         [{"sr_no": i, "transaction_date": "2026-07-05", "amount": 299, "proposal_no": f"PROP{o}"}
          for i, o in enumerate(["3001", "3002", "3003", "3004"])])
    _csv(p / "mdr/bank_holidays.csv", [{"date": "2026-08-15", "weekday": "Saturday", "reason": "Holiday"}])

    def bl(acct, vd, amt, narr, dc="C"):
        return {"account": acct, "value_date": vd, "entry_date": vd, "debit_credit": dc, "amount": amt,
                "reference": "OTHERS", "narration": narr, "source_file": f"{acct}_{vd}.swt1", "line_no": 1}
    bank = pd.DataFrame([
        bl("3003", "2026-07-02", 500.0, "TESTCITY CSH/CASH  -02/07-LKHACK   001OTHERS"),
        bl("3003", "2026-07-04", 400.0, "TESTCITY CSH/CASH  -04/07-LKHACK   002OTHERS"),
        bl("3003", "2026-07-07", 1000.0, "CASH MANAGEMENT SERVICES 1OTHERS", dc="D"),
        bl("2002", "2026-08-16", 1000.0, "NEFT Cr-T1-MEDIBUDDY-LENSKART SOLUTIONS LTD"),
    ])
    return p, bank


def _by_id(res):
    return res.orders.set_index("order_id")


def test_contract_and_dedupe(pack):
    p, bank = pack
    res = store.reconcile(p, SNAP, bank)
    assert list(res.orders.columns) == ORDER_COLUMNS
    assert set(res.orders["leg"]) == {"store"}
    o = _by_id(res)
    assert o.loc["1001", "expected"] == 500.0          # repeated ERP line not double counted
    assert next(s for s in res.sources if s["source"] == "sales_report")["duplicate_rows"] == 1
    assert {"sale", "payment", "cash_pickup", "bank"} <= set(res.hops.loc[res.hops["order_id"] == "1001", "stage"])


def test_store_cash_statuses(pack):
    p, bank = pack
    o = _by_id(store.reconcile(p, SNAP, bank))
    assert o.loc["1001", "status"] == "closed" and o.loc["1001", "source"] == "store-cash"
    # short ₹100 matches no single order: both orders of the day carry it
    for oid in ("1002", "1003"):
        assert o.loc[oid, "status"] == "wrong" and o.loc[oid, "reason"] == "cash_short"
        assert "not attributable" in o.loc[oid, "detail"]
    # picked up, statement for the pickup day exists, no credit; finance approval does not close it
    assert o.loc["1004", "status"] == "wrong"
    assert "deposit_not_banked" in o.loc["1004", "reasons"]
    assert "approved_without_bank_evidence" in o.loc["1004", "reasons"]
    assert o.loc["1006", "reason"] == "cash_not_picked_up"
    # picked up on the snapshot day: the bank credit is not due yet
    assert o.loc["1005", "status"] == "pending" and o.loc["1005", "due_date"] > SNAP.isoformat()


def test_wallet_statuses(pack):
    p, bank = pack
    o = _by_id(store.reconcile(p, SNAP, bank))
    assert o.loc["2001", "status"] == "closed" and o.loc["2001", "source"] == "franchise-wallet"
    assert o.loc["2002", "reason"] == "wallet_mismatch"
    assert o.loc["2003", "reason"] == "wallet_missing"


def test_insurance_statuses(pack):
    p, bank = pack
    o = _by_id(store.reconcile(p, SNAP, bank))
    assert o.loc["3001", "status"] == "closed" and o.loc["3001", "source"] == "insurance:medibuddy"
    assert o.loc["3003", "reason"] == "insurance_not_credited"
    assert o.loc["3004", "status"] == "pending"


def test_blank_bank_and_missing_folders(tmp_path: Path):
    p = tmp_path / "empty"
    _csv(p / "sales_report/date_partition=2026-07-01/data-000000000000.csv",
         [_sale("1", "2026-07-01", "WebDTC", "juspay", 100, "HKW2")])
    res = store.reconcile(p, SNAP, pd.DataFrame())
    assert res.orders.empty
