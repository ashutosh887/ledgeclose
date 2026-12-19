"""Returns leg: every returned prepaid item against the refunds in oms/refund.

sales_report return lines (remark RTO or Reverse, payment_method PREPAID, deduplicated on
(sale_order_item_code, remark) keeping the latest updated_at) are matched to oms/refund rows on
item_uw_item_id = sale_order_item_code.

    return_not_refunded    pending  a prepaid item was returned and no refund row exists for it by the
                                    snapshot. The pack gives no refund deadline, so this is not "wrong":
                                    the evidence (return line, file, amount) is shown and it stays open.
    over_refund            wrong    completed refunds on an item add up to more than the item's sale.
    duplicate_refund       wrong    more than one completed refund for the same item.
    refund_without_return  wrong    a completed refund on an item that has a sale line and no return line.

Requested (blank event) and failed refunds count as "a refund exists" here: the gateway leg already
reports them as refund_requested (pending) and refund_failed (wrong), so they are not counted twice.
COD returns need no refund (the customer never paid) and are skipped.

Only orders with a finding are written (pending or wrong): an order whose returns are all refunded adds
nothing to the order count, so the other legs' totals do not change. The source entry gives the totals.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from ledgeclose.cash import HOP_COLUMNS, ORDER_COLUMNS, LegResult
from ledgeclose.cash.gateway import _channel, _rel

AMOUNT_TOL = 1.0
COMPLETED = ("REFUND_COMPLETED", "FRANCHISE_REFUND_COMPLETED")
SALES_COLS = ["display_order_code", "sale_order_item_code", "remark", "payment_method", "payment_gateway",
              "grand_total", "created", "nav_channel", "updated_at"]
REFUND_COLS = ["order_id", "item_uw_item_id", "refund_id", "refund_event_type", "event_created_at",
               "refund_method", "refund_amount", "item_refund_amount"]
_PART = re.compile(r"date_partition=(\d{4}-\d{2}-\d{2})")


def _q(p: Path) -> str:
    return str(p).replace("'", "''")


def load_lines(pack: Path) -> pd.DataFrame:
    """Prepaid sale and return lines, deduplicated."""
    folder = pack / "sales_report"
    files = sorted(folder.glob("*/*.csv")) if folder.exists() else []
    if not files:
        return pd.DataFrame(columns=SALES_COLS + ["file"])
    import duckdb

    con = duckdb.connect()
    have = set(con.sql(f"select * from read_csv('{_q(files[0])}', all_varchar=true, header=true) limit 0").columns)
    cols = ", ".join(f'"{c}"' if c in have else f'NULL as "{c}"' for c in SALES_COLS)
    df = con.sql(f"select {cols}, filename as file from read_csv('{_q(folder / '*' / '*.csv')}', all_varchar=true, "
                 "header=true, union_by_name=true, filename=true) "
                 "where upper(trim(payment_method)) = 'PREPAID'").df()
    con.close()
    df["file"] = _rel(df["file"], pack)
    df = df.sort_values("updated_at", kind="stable", na_position="first")
    df = df[~df.duplicated(subset=["sale_order_item_code", "remark"], keep="last")].sort_index().reset_index(drop=True)
    df["remark"] = df["remark"].astype("string").str.strip()
    df["amount"] = pd.to_numeric(df["grand_total"], errors="coerce")
    # sales_report clocks are IST although labelled "UTC"
    df["day"] = pd.to_datetime(df["created"].astype("string").str.replace(" UTC", "", regex=False), errors="coerce").dt.date
    part = df["file"].astype("string").str.extract(_PART)[0]
    df["line_date"] = part.fillna(df["day"].astype("string"))
    return df


def load_refunds(pack: Path) -> pd.DataFrame:
    folder = pack / "oms" / "refund"
    files = sorted(folder.glob("*/*.csv")) if folder.exists() else []
    if not files:
        return pd.DataFrame(columns=REFUND_COLS + ["file", "amount", "event", "event_date"])
    import duckdb

    con = duckdb.connect()
    have = set(con.sql(f"select * from read_csv('{_q(files[0])}', all_varchar=true, header=true) limit 0").columns)
    cols = ", ".join(f'"{c}"' if c in have else f'NULL as "{c}"' for c in REFUND_COLS)
    df = con.sql(f"select {cols}, filename as file from read_csv('{_q(folder / '*' / '*.csv')}', all_varchar=true, "
                 "header=true, union_by_name=true, filename=true)").df()
    con.close()
    df["file"] = _rel(df["file"], pack)
    df = df.drop_duplicates(subset=[c for c in REFUND_COLS])
    item_amt = pd.to_numeric(df["item_refund_amount"], errors="coerce")
    df["amount"] = item_amt.fillna(pd.to_numeric(df["refund_amount"], errors="coerce"))
    df["event"] = df["refund_event_type"].astype("string").str.strip().replace("", pd.NA)
    t = pd.to_datetime(df["event_created_at"].astype("string").str.replace(" UTC", "", regex=False), errors="coerce", utc=True)
    df["event_date"] = t.dt.tz_convert("Asia/Kolkata").dt.date
    df["item_uw_item_id"] = df["item_uw_item_id"].astype("string").str.strip()
    return df.reset_index(drop=True)


def _fmt(v) -> str:
    return "n/a" if v is None or (isinstance(v, float) and np.isnan(v)) else f"₹{v:,.2f}"


def check_items(lines: pd.DataFrame, refunds: pd.DataFrame, snapshot: date) -> pd.DataFrame:
    """One row per item with a finding: item, order, reason, status, return/sale facts, refunded amount."""
    lines = lines.copy()
    lines["sale_order_item_code"] = lines["sale_order_item_code"].astype("string").str.strip()
    rem = lines["remark"].str.lower()
    sale = lines[rem.eq("sale")].set_index("sale_order_item_code")
    ret = lines[rem.isin(["rto", "reverse"])]
    ret = ret.groupby("sale_order_item_code", sort=False).agg(
        order_id=("display_order_code", "first"), kind=("remark", "first"), return_date=("line_date", "max"),
        return_amount=("amount", lambda x: x.abs().sum(min_count=1)), gateway=("payment_gateway", "first"),
        nav=("nav_channel", "first"), ret_day=("day", "min"), return_file=("file", "first"))
    refunds = refunds[refunds["event_date"].isna() | (refunds["event_date"] <= snapshot)]
    any_ref = refunds.groupby("item_uw_item_id").agg(n=("event", "size"), file=("file", "first"),
                                                     refund_ids=("refund_id", lambda x: ";".join(map(str, x.dropna()))[:200]))
    done = refunds[refunds["event"].isin(COMPLETED)]
    comp = done.groupby("item_uw_item_id").agg(n_done=("event", "size"), refunded=("amount", "sum"),
                                               order_id=("order_id", "first"), file=("file", "first"),
                                               last=("event_date", "max"))
    rows = []
    sale_amt = sale["amount"] if len(sale) else pd.Series(dtype=float)
    sale_day = sale["day"] if len(sale) else pd.Series(dtype=object)
    for item, r in ret.iterrows():
        if item in any_ref.index:
            continue
        s_amt = sale_amt.get(item, np.nan)
        rows.append({"item": item, "order_id": r.order_id, "reason": "return_not_refunded", "status": "pending",
                     "gateway": r.gateway, "nav": r.nav, "day": sale_day.get(item, r.ret_day),
                     "due": r.return_amount if not np.isnan(r.return_amount) else s_amt, "refunded": 0.0,
                     "file": r.return_file, "line_date": r.return_date,
                     "detail": f"Prepaid item {item} returned ({r.kind}) on {r.return_date} for {_fmt(r.return_amount)}; "
                               f"no refund in oms/refund by {snapshot.isoformat()}. The pack gives no refund deadline, so it stays pending."})
    for item, c in comp.iterrows():
        returned = item in ret.index
        s_amt = sale_amt.get(item, np.nan)
        base = {"item": item, "order_id": ret.at[item, "order_id"] if returned else c.order_id,
                "gateway": ret.at[item, "gateway"] if returned else (sale.at[item, "payment_gateway"] if item in sale.index else ""),
                "nav": ret.at[item, "nav"] if returned else (sale.at[item, "nav_channel"] if item in sale.index else ""),
                "day": sale_day.get(item, c["last"]), "refunded": c.refunded, "file": c.file,
                "line_date": str(c["last"]) if pd.notna(c["last"]) else ""}
        cap = s_amt if not np.isnan(s_amt) else (ret.at[item, "return_amount"] if returned else np.nan)
        if not np.isnan(cap) and c.refunded - cap > AMOUNT_TOL:
            rows.append({**base, "reason": "over_refund", "status": "wrong", "due": cap,
                         "detail": f"Item {item} sold for {_fmt(cap)} but completed refunds add up to {_fmt(c.refunded)}."})
        if c.n_done > 1:
            rows.append({**base, "reason": "duplicate_refund", "status": "wrong", "due": cap,
                         "detail": f"Item {item} has {int(c.n_done)} completed refunds (total {_fmt(c.refunded)})."})
        if not returned and item in sale.index:
            rows.append({**base, "reason": "refund_without_return", "status": "wrong", "due": 0.0,
                         "detail": f"Item {item} refunded {_fmt(c.refunded)} but sales_report has no RTO or Reverse line for it."})
    return pd.DataFrame(rows, columns=["item", "order_id", "reason", "status", "gateway", "nav", "day", "due",
                                       "refunded", "file", "line_date", "detail"])


def reconcile(pack: Path, snapshot: date, bank: pd.DataFrame | None = None) -> LegResult:
    lines = load_lines(pack)
    refunds = load_refunds(pack)
    if not len(lines):
        res = LegResult(leg="returns")
        res.notes = ["returns: no prepaid sales_report lines in the pack"]
        return res
    items = check_items(lines, refunds, snapshot)
    n_ret = int(lines["remark"].str.lower().isin(["rto", "reverse"]).sum()) if len(lines) else 0
    res = LegResult(leg="returns")
    if len(items):
        rank = {"pending": 1, "wrong": 2}
        items["r"] = items["status"].map(rank)
        orders = []
        for oid, g in items.groupby("order_id", sort=False):
            g = g.sort_values("r", ascending=False)
            top = g.iloc[0]
            due = round(float(pd.to_numeric(g["due"], errors="coerce").fillna(0).sum()), 2)
            got = round(float(pd.to_numeric(g["refunded"], errors="coerce").fillna(0).sum()), 2)
            orders.append({"order_id": str(oid), "day": str(top.day) if pd.notna(top.day) else top.line_date,
                           "channel": top.nav, "leg": "returns", "source": str(top.gateway or "").strip().lower() or "refund",
                           "status": top.status, "reason": top.reason, "reasons": ";".join(dict.fromkeys(g["reason"])),
                           # expected = refund owed to the customer, actual = refund made (both money out of the bank)
                           "expected": due, "actual": got, "diff": round(got - due, 2), "due_date": "",
                           "detail": " ".join(g["detail"].head(3))})
        od = pd.DataFrame(orders)
        od["channel"] = _channel(od["channel"])
        res.orders = od[ORDER_COLUMNS]
        hops = []
        for r in items.itertuples(index=False):
            if r.reason == "return_not_refunded":
                hops.append({"order_id": str(r.order_id), "stage": "return", "source": "sales_report", "ref": r.item,
                             "date": r.line_date, "amount": r.due, "status": "ok", "file": r.file, "detail": "return line"})
                hops.append({"order_id": str(r.order_id), "stage": "refund", "source": "oms", "ref": r.item,
                             "date": "", "amount": np.nan, "status": "pending", "file": "",
                             "detail": "no refund row for this item"})
            else:
                hops.append({"order_id": str(r.order_id), "stage": "refund", "source": "oms", "ref": r.item,
                             "date": r.line_date, "amount": r.refunded, "status": "mismatch", "file": r.file,
                             "detail": r.reason})
        res.hops = pd.DataFrame(hops, columns=HOP_COLUMNS)
    counts = items["reason"].value_counts().to_dict() if len(items) else {}
    res.sources = [{"source": "oms_refund", "kind": "refunds", "expected": n_ret,
                    "received": n_ret - int(counts.get("return_not_refunded", 0)),
                    "matched_pct": round(100 * (1 - counts.get("return_not_refunded", 0) / n_ret), 2) if n_ret else None,
                    "missing_files": [], "late_files": [], "duplicates": 0}]
    res.notes = [f"returns: {n_ret} prepaid return lines checked against {len(refunds)} oms/refund rows; "
                 + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))]
    return res
