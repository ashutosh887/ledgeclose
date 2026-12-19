"""Returns leg: prepaid returns against oms/refund on a tiny made-up pack."""
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from ledgeclose.cash import ORDER_COLUMNS, returns

SNAP = date(2027, 1, 31)


def _csv(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)


def _line(oid, item, remark, amt, day, pm="PREPAID", gw="juspay", upd="10:00:00"):
    return {"display_order_code": oid, "sale_order_item_code": item, "remark": remark, "payment_method": pm,
            "payment_gateway": gw, "grand_total": amt if remark == "Sale" else -amt, "created": f"{day} 09:00:00 UTC",
            "nav_channel": "WebDTC", "updated_at": f"{day} {upd} UTC"}


def _refund(oid, item, amt, event="REFUND_COMPLETED", rid="RF1", day="2026-07-10"):
    return {"order_id": oid, "item_uw_item_id": item, "refund_id": rid, "refund_event_type": event,
            "event_created_at": f"{day} 05:00:00 UTC", "refund_method": "payu", "refund_amount": amt, "item_refund_amount": amt}


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    p = tmp_path / "pack"
    _csv(p / "sales_report/date_partition=2026-07-01/data-000000000000.csv", [
        _line("A", "1", "Sale", 1000, "2026-07-01"),   # returned, refunded: fine
        _line("B", "2", "Sale", 500, "2026-07-01"),    # returned, no refund: pending
        _line("C", "3", "Sale", 800, "2026-07-01"),    # returned, refunded 1200: over refund
        _line("D", "4", "Sale", 300, "2026-07-01"),    # refunded, never returned: wrong
        _line("E", "5", "Sale", 700, "2026-07-01", pm="COD", gw="cashondelivery"),  # COD RTO: no refund due
        _line("F", "6", "Sale", 400, "2026-07-01"),    # returned, refund requested (blank event): gateway leg's case
        _line("G", "7", "Sale", 600, "2026-07-01"),    # returned, refunded twice
    ])
    rets = [_line("A", "1", "Reverse", 1000, "2026-07-05"), _line("B", "2", "Reverse", 500, "2026-07-05"),
            _line("C", "3", "Reverse", 800, "2026-07-05"), _line("E", "5", "RTO", 700, "2026-07-05", pm="COD", gw="cashondelivery"),
            _line("F", "6", "RTO", 400, "2026-07-05"), _line("G", "7", "Reverse", 600, "2026-07-05")]
    rets.append(dict(rets[1], updated_at="2026-07-05 11:00:00 UTC"))  # ERP re-emission: deduped
    _csv(p / "sales_report/date_partition=2026-07-05/data-000000000000.csv", rets)
    _csv(p / "oms/refund/date_partition=2026-07-10/data-000000000000.csv", [
        _refund("A", "1", 1000), _refund("C", "3", 1200, rid="RF3"), _refund("D", "4", 300, rid="RF4"),
        _refund("F", "6", 400, event="", rid="RF6"), _refund("G", "7", 600, rid="RF7a"), _refund("G", "7", 600, rid="RF7b")])
    return p


def test_findings(pack):
    res = returns.reconcile(pack, SNAP).check()
    od = res.orders.set_index("order_id")
    assert list(res.orders.columns) == ORDER_COLUMNS
    assert set(od.index) == {"B", "C", "D", "G"}
    assert od.at["B", "status"] == "pending" and od.at["B", "reason"] == "return_not_refunded"
    assert od.at["B", "expected"] == 500 and od.at["B", "actual"] == 0 and od.at["B", "due_date"] == ""
    assert "no refund deadline" in od.at["B", "detail"]
    assert od.at["C", "status"] == "wrong" and "over_refund" in od.at["C", "reasons"]
    assert od.at["D", "status"] == "wrong" and od.at["D", "reason"] == "refund_without_return"
    assert od.at["G", "status"] == "wrong" and "duplicate_refund" in od.at["G", "reasons"]
    assert od.at["B", "day"] == "2026-07-01"  # the sale's business day
    hops = res.hops[res.hops.order_id == "B"]
    assert set(hops.stage) == {"return", "refund"} and "sales_report" in set(hops.source)
    assert res.sources[0]["expected"] == 5 and res.sources[0]["received"] == 4  # 5 prepaid returns, 1 unrefunded


def test_refund_after_snapshot_does_not_count(pack):
    res = returns.reconcile(pack, date(2026, 7, 9)).check()
    od = res.orders.set_index("order_id")
    assert od.at["A", "reason"] == "return_not_refunded"  # refunded on 07-10, after this snapshot


def test_empty_pack(tmp_path):
    res = returns.reconcile(tmp_path, SNAP).check()
    assert len(res.orders) == 0


def test_close_runs_the_returns_leg():
    from ledgeclose.cash import close
    assert "returns" in close.LEGS


def test_fault_scoring_reason_expectation():
    import importlib.util
    spec = importlib.util.spec_from_file_location("cash_faults", Path(__file__).resolve().parents[1] / "eval" / "cash_faults.py")
    cf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cf)
    base = pd.DataFrame([{"order_id": "1", "status": "closed", "reasons": ""}, {"order_id": "2", "status": "closed", "reasons": ""}])
    planted = pd.DataFrame([{"order_id": "1", "status": "pending", "reasons": "return_not_refunded"},
                            {"order_id": "2", "status": "closed", "reasons": ""}])
    lab = pd.DataFrame([{"fault": "return_not_refunded", "order_id": "1", "file": "oms/refund/date_partition=x/data-000000000000.csv",
                         "expect": "return_not_refunded"}])
    r = cf.score(base, planted, lab)
    assert r["by_fault"]["return_not_refunded"]["caught"] == 1 and r["false_alarms"] == 0
