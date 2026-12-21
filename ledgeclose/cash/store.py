"""Store leg of the order-to-cash close: store cash, franchise wallet, insurance partners.

    uv run python -m ledgeclose.cash.store [--pack data/close/<pack>] [--out out/cash] [--snapshot 2027-01-31]

Three sub-ledgers, one LegResult (leg='store'):

store-cash (COCO stores)
    sale (sales_report) -> POS cash line (cms_pos/cash_reco_order_lines, net_cash_amount)
    -> facility-day cash book (cash_reco_franchise_day: order_values_amount, pickups)
    -> cash pickup (cms_collected_N / deposited_N, cms_orders) -> bank credit on the
    store-cash account (":86: <CITY> CSH/...-DD/MM-LKHACK <facility digits>").
    A facility-day shortfall that matches no single order is put on every cash order of
    that day, and the detail says so.

franchise-wallet (FOFO stores)
    The ledger (cms_pos/wallet_transaction_report) must carry, per order:
      OTC          JIT_ORDER_DEDUCTION = product cost (cogs unit x (1 + tax_pc)) of the
                   paid lines; plus COLLECTION_REIMBURSEMENT = sale when the customer paid
                   the brand (card / UPI); nothing when the franchise kept the cash.
      DTC + cash   COLLECTION_DEDUCTION = sale (the franchise collected the brand's money).
      Bulk         BULK_ORDER_DEDUCTION total = sale.
    and the franchise must sit on a margin contract (franchise_master.facility_margin ->
    franchise_brand_margin) that has a rate for every brand it sold.

insurance:<vendor>
    insurance_orders (total_package_value) vs the sale, the vendor's CD statement
    (one policy line per order) and the vendor's monthly NEFT credit
    (expected_credit_reference = <VEN>-<yyyymm>, matched on vendor + month).

Blank is not zero: a blank amount stays NaN and is reported as missing evidence.
"""

from __future__ import annotations

import argparse
import re
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import HOP_COLUMNS, ORDER_COLUMNS, LegResult

TOL = 1.0                      # rupees
PICKUP_LAG_DAYS = 1            # cash is picked up the day after the business day
BANK_GRACE_WD = 2              # working days after the expected credit date before 'not banked'
BANK_MATCH_WINDOW_DAYS = 7     # fallback: same facility + amount, value date this close
WALLET_POST_DAYS = 1           # wallet entries post on the sale day; allow one day
INSURANCE_TERMS_DAYS = 30      # vendor credit for month M is due 30 days after M ends (no terms in vendor_rules)
INSURANCE_WINDOW_DAYS = 75     # a vendor credit counts for month M if it lands this soon after M ends
LATE_EXPORT_DAYS = 3           # a monthly export written more than this after month end is late

CASH_GATEWAYS = {"offlinecash", "storecash", "cash"}
INSURANCE_GATEWAYS = {"medibuddy", "visithealth", "visionsure"}

# primary-reason order: the first one present becomes `reason`
SEVERITY = [
    "pos_cash_no_sale", "cash_sale_missing_in_pos", "duplicate_line", "deleted_line_counted",
    "pos_amount_mismatch", "pos_day_total_mismatch", "cash_not_picked_up", "cash_short", "deposit_short",
    "approved_without_bank_evidence", "deposit_not_banked", "wallet_no_sale", "wallet_missing", "wallet_mismatch",
    "wallet_duplicate", "margin_not_per_contract", "insurance_not_credited",
    "insurance_batch_short", "insurance_amount_mismatch", "insurance_policy_missing", "sale_amount_blank",
    "bank_statement_missing", "awaiting_pickup", "awaiting_bank_credit", "awaiting_wallet",
    "awaiting_insurance_credit",
]
PENDING_REASONS = {"bank_statement_missing", "awaiting_pickup", "awaiting_bank_credit",
                   "awaiting_wallet", "awaiting_insurance_credit"}


# --------------------------------------------------------------------------- helpers

def _iso(d) -> str:
    if d is None or (isinstance(d, float) and np.isnan(d)) or d is pd.NaT:
        return ""
    try:
        if pd.isna(d):
            return ""
    except (TypeError, ValueError):
        pass
    return pd.Timestamp(d).date().isoformat()


def _money(s: pd.Series) -> pd.Series:
    """Rupee strings to float. Blank stays NaN (blank is not zero)."""
    return pd.to_numeric(s.astype("string").str.replace(",", "", regex=False).str.strip()
                         .replace("", pd.NA), errors="coerce")


def _fmt(v) -> str:
    if v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v)):
        return "blank"
    return f"₹{v:,.2f}"


def _rel(p: Path, root: Path) -> str:
    try:
        return str(p.relative_to(root))
    except ValueError:
        return str(p)


def _read(files: list[Path], root: Path, want: set[str] | None = None) -> pd.DataFrame:
    """Read CSVs as strings (blank stays ''), with the relative file name per row."""
    frames = []
    for f in files:
        try:
            df = pd.read_csv(f, dtype=str, keep_default_na=False,
                             usecols=(lambda c: c in want) if want else None)
        except pd.errors.EmptyDataError:
            continue
        df["_file"] = _rel(f, root)
        part = re.search(r"date_partition=(\d{4}-\d{2}-\d{2})", str(f))
        df["_part"] = part.group(1) if part else ""
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=sorted(want or []) + ["_file", "_part"])
    out = pd.concat(frames, ignore_index=True)
    for c in want or []:
        if c not in out.columns:
            out[c] = ""
    return out


def _dedupe(df: pd.DataFrame, key: list[str] | None = None) -> tuple[pd.DataFrame, int]:
    """Drop repeated rows (ignoring file / export metadata). Returns (rows, number dropped)."""
    if df.empty:
        return df, 0
    meta = {"_file", "_part", "export_run_id", "exported_at"}
    cols = key or [c for c in df.columns if c not in meta]
    n = len(df)
    df = df.drop_duplicates(subset=cols, keep="last")
    return df, n - len(df)


class Calendar:
    """Bank working days: Sundays plus mdr/bank_holidays.csv are off."""

    def __init__(self, holidays: set[date]):
        self.holidays = holidays

    @classmethod
    def load(cls, pack: Path) -> "Calendar":
        f = pack / "mdr" / "bank_holidays.csv"
        hol: set[date] = set()
        if f.exists():
            df = pd.read_csv(f, dtype=str)
            for v in df.iloc[:, 0]:
                try:
                    hol.add(date.fromisoformat(str(v).strip()[:10]))
                except ValueError:
                    pass
        return cls(hol)

    def working(self, d: date) -> bool:
        return d.weekday() != 6 and d not in self.holidays

    def on_or_after(self, d: date) -> date:
        while not self.working(d):
            d += timedelta(days=1)
        return d

    def add(self, d: date, n: int) -> date:
        d = self.on_or_after(d)
        while n > 0:
            d += timedelta(days=1)
            if self.working(d):
                n -= 1
        return d

    def span(self, a: date, b: date) -> list[date]:
        out, d = [], a
        while d <= b:
            if self.working(d):
                out.append(d)
            d += timedelta(days=1)
        return out


def _combine(reason_lists: list[list[str]]) -> tuple[list[str], list[str], list[str]]:
    """Reason lists -> (status, reason, reasons)."""
    rank = {r: i for i, r in enumerate(SEVERITY)}
    st, pr, al = [], [], []
    for rs in reason_lists:
        rs = sorted(dict.fromkeys(r for r in rs if r), key=lambda r: rank.get(r, len(rank)))
        wrong = [r for r in rs if r not in PENDING_REASONS]
        if wrong:
            st.append("wrong")
        elif rs:
            st.append("pending")
        else:
            st.append("closed")
        pr.append((wrong or rs or [""])[0])
        al.append(";".join(rs))
    return st, pr, al


def _channel(nav: pd.Series) -> pd.Series:
    s = nav.astype("string").fillna("")
    return s.str.extract(r"^(Web|COCO|FOFO|HEC)", flags=re.I)[0].fillna(s)


def _pack_months(pack: Path, sales_parts: pd.Series) -> list[str]:
    m = re.search(r"(\d{4})-(\d{2})-to-(\d{4})-(\d{2})", pack.name)
    if m:
        a = pd.Period(f"{m[1]}-{m[2]}", "M")
        b = pd.Period(f"{m[3]}-{m[4]}", "M")
    else:
        days = pd.to_datetime(sales_parts[sales_parts != ""], errors="coerce").dropna()
        if days.empty:
            return []
        per = days.dt.to_period("M").value_counts()
        full = sorted(p for p, n in per.items() if n >= 20) or sorted(per.index)
        a, b = full[0], full[-1]
    return [str(p) for p in pd.period_range(a, b, freq="M")]


def _monthly_source(name: str, files: list[Path], root: Path, months: list[str], df: pd.DataFrame,
                    dups: int, expected: float | None = None, received: float | None = None) -> dict:
    have = {}
    for f in files:
        m = re.search(r"(\d{4}-\d{2})(?:-\d{2})?\.csv$", f.name)
        if m:
            have[m.group(1)] = _rel(f, root)
    late = []
    if "exported_at" in df.columns and len(df):
        ex = df.groupby("_file")["exported_at"].max()
        for mon, rel in have.items():
            if rel in ex.index and ex[rel]:
                t = pd.to_datetime(ex[rel], errors="coerce", utc=True)
                end = pd.Period(mon, "M").end_time.tz_localize("Asia/Kolkata")
                if pd.notna(t) and (t - end).days > LATE_EXPORT_DAYS:
                    late.append({"file": rel, "exported_at": ex[rel], "days_after_month_end": int((t - end).days)})
    return {
        "source": name, "kind": "monthly", "files": sorted(have.values()),
        "months_expected": months, "missing": [m for m in months if m not in have],
        "late": late, "duplicate_rows": int(dups), "rows": int(len(df)),
        "expected_total": None if expected is None else round(float(expected), 2),
        "received_total": None if received is None else round(float(received), 2),
    }


# --------------------------------------------------------------------------- loaders

SALES_COLS = {"display_order_code", "sale_order_item_code", "nav_channel", "payment_gateway",
              "grand_total", "shipping_charges", "store_credit", "order_facility_code", "facility_code", "remark",
              "sku_code", "brand", "tax_pc", "updated_at", "created"}


def load_sales(pack: Path, snapshot: date) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Sale lines (deduped) and one row per order."""
    files = sorted((pack / "sales_report").glob("date_partition=*/*.csv"))
    files = [f for f in files if re.search(r"date_partition=(\d{4}-\d{2}-\d{2})", str(f))
             and re.search(r"date_partition=(\d{4}-\d{2}-\d{2})", str(f)).group(1) <= snapshot.isoformat()]
    s = _read(files, pack, SALES_COLS)
    s = s.sort_values(["updated_at", "_part"], kind="stable")
    # repeated ERP lines: same item + remark, keep the latest updated_at
    key = ["sale_order_item_code", "remark"] if s["sale_order_item_code"].ne("").all() else None
    s, dups = _dedupe(s, key)
    s["gt"] = _money(s["grand_total"])
    s["ship"] = _money(s["shipping_charges"]).fillna(0.0)   # shipping is often blank: no fee
    s["sc"] = _money(s["store_credit"]).fillna(0.0)
    s["amt"] = s["gt"] + s["ship"] - s["sc"]          # = OMS order total
    s["tax"] = _money(s["tax_pc"])
    rem = s["remark"].str.strip().str.lower()
    s["is_sale"] = rem.eq("sale") | rem.eq("")
    s["gw"] = s["payment_gateway"].str.strip().str.lower()
    s["day"] = s["_part"]
    sale = s[s["is_sale"]]
    g = sale.groupby("display_order_code", sort=False).agg(
        sale=("amt", lambda x: x.sum(min_count=len(x))),     # any blank line -> NaN
        sale_blank=("gt", lambda x: int(x.isna().sum())),
        day=("day", "min"), nav=("nav_channel", "first"), gw=("gw", "first"),
        facility=("order_facility_code", "first"), lines=("amt", "size"), file=("_file", "first"))
    ret = s[~s["is_sale"]].groupby("display_order_code").agg(ret_amount=("amt", "sum"), ret_lines=("amt", "size"),
                                                             ret_day=("day", "min"))
    g = g.join(ret, how="left")
    g["channel"] = _channel(g["nav"])
    g.index.name = "order_id"
    parts = sorted(set(s["_part"]))
    days = pd.date_range(parts[0], parts[-1]).strftime("%Y-%m-%d").tolist() if parts else []
    src = {"source": "sales_report", "kind": "daily", "files": len(files), "rows": int(len(s)),
           "duplicate_rows": int(dups), "missing": [d for d in days if d not in set(parts)], "late": []}
    return s, g, src


def bank_frame(bank: pd.DataFrame, snapshot: date) -> pd.DataFrame:
    if bank is None or len(bank) == 0:
        return pd.DataFrame(columns=["account", "vd", "ed", "dc", "amount", "reference", "narration",
                                     "source_file", "line_no"])
    b = pd.DataFrame({
        "account": bank.get("account", pd.Series("", index=bank.index)).astype(str),
        "vd": pd.to_datetime(bank["value_date"].astype(str), errors="coerce").dt.date,
        "ed": pd.to_datetime(bank.get("entry_date", bank["value_date"]).astype(str), errors="coerce").dt.date,
        "dc": bank.get("debit_credit", pd.Series("C", index=bank.index)).astype(str).str.upper().str[0],
        "amount": pd.to_numeric(bank["amount"].astype(str), errors="coerce"),
        "reference": bank.get("reference", pd.Series("", index=bank.index)).astype(str),
        "narration": bank.get("narration", pd.Series("", index=bank.index)).fillna("").astype(str),
        "source_file": bank.get("source_file", pd.Series("", index=bank.index)).astype(str),
        "line_no": bank.get("line_no", pd.Series(0, index=bank.index)),
    })
    return b[b["vd"].notna() & (b["vd"] <= snapshot)].reset_index(drop=True)


_CASH_NARR = re.compile(r"^\s*(?P<city>.*?)\s*CSH/(?P<kind>\w+)\s*-\s*(?P<dd>\d{2})/(?P<mm>\d{2})-\w*?\s*(?P<fac>\d{3,})")


def cash_bank_lines(b: pd.DataFrame, facilities: list[str]) -> pd.DataFrame:
    c = b[(b["dc"] == "C") & b["narration"].str.contains("CSH/", regex=False)].copy()
    if c.empty:
        return c.assign(facility="", ndate=None)
    m = c["narration"].str.extract(_CASH_NARR)
    c = c.join(m)
    by_suffix: dict[str, str] = {}
    for f in facilities:
        digits = re.sub(r"\D", "", f)
        if digits:
            by_suffix.setdefault(digits, f)
    c["facility"] = c["fac"].map(lambda d: by_suffix.get(str(d), "") if isinstance(d, str) else "")

    def nd(r):
        if not isinstance(r["dd"], str) or r["vd"] is None:
            return None
        y = r["vd"].year
        for yy in (y, y - 1):
            try:
                d = date(yy, int(r["mm"]), int(r["dd"]))
            except ValueError:
                return None
            if d <= r["vd"]:
                return d
        return None
    c["ndate"] = c.apply(nd, axis=1)
    return c


# --------------------------------------------------------------------------- store cash

def _store_cash(pack: Path, snapshot: date, cal: Calendar, sales: pd.DataFrame, orders: pd.DataFrame,
                b: pd.DataFrame, months: list[str], claimed: list | None = None
                ) -> tuple[pd.DataFrame, pd.DataFrame, list[dict], list[str]]:
    root = pack / "cms_pos"
    notes: list[str] = []
    f_lines = sorted((root / "cash_reco_order_lines").glob("*.csv"))
    f_day = sorted((root / "cash_reco_franchise_day").glob("*.csv"))
    f_cms = sorted((root / "cms_orders").glob("*.csv"))
    f_mc = sorted((root / "missing_credit_upload").glob("*.csv"))
    cl = _read(f_lines, pack)
    fd = _read(f_day, pack)
    co = _read(f_cms, pack)
    mc = _read(f_mc, pack)
    for df, cols in ((cl, ["business_date", "facility_code", "dealskart_order_id", "net_cash_amount",
                           "payable_amount", "is_deleted"]),
                     (fd, ["business_date", "facility_code", "order_values_amount", "pending_amount"]),
                     (co, ["cms_order_id", "facility_code", "amount", "status", "payment_ref_id"])):
        for c in cols:
            if c not in df.columns:
                df[c] = ""
    cl = cl[(cl["business_date"] <= snapshot.isoformat())]
    fd = fd[(fd["business_date"] <= snapshot.isoformat())]
    cl, cl_dups = _dedupe(cl)
    fd, fd_dups = _dedupe(fd)
    co, co_dups = _dedupe(co)
    fd = fd.drop_duplicates(["facility_code", "business_date"], keep="last")
    cl["nc"] = _money(cl["net_cash_amount"])
    cl["pa"] = _money(cl["payable_amount"])
    cl["deleted"] = cl["is_deleted"].str.strip().isin(["1", "true", "True", "TRUE", "Y", "y"])
    manual = set(mc.get("orderId", pd.Series(dtype=str)).astype(str).str.strip()) if len(mc) else set()

    # ---- orders in scope: COCO cash sales + every POS cash line
    o = orders
    cash_sale = o[o["gw"].isin(CASH_GATEWAYS) & o["channel"].eq("COCO")]
    live = cl[~cl["deleted"]]
    live_n = live.groupby("dealskart_order_id").size()
    first = live.drop_duplicates("dealskart_order_id", keep="first").set_index("dealskart_order_id")
    deleted = cl[cl["deleted"]].groupby("dealskart_order_id").agg(del_nc=("nc", "sum"), del_n=("nc", "size"))
    ids = pd.Index(cash_sale.index).union(pd.Index(cl["dealskart_order_id"].unique()))
    x = pd.DataFrame(index=ids)
    x.index.name = "order_id"
    x = x.join(o[["sale", "sale_blank", "day", "gw", "facility", "channel", "file"]], how="left")
    x = x.join(first[["business_date", "facility_code", "nc", "pa", "_file"]].rename(columns={"_file": "pos_file"}))
    x["pos_n"] = live_n.reindex(x.index).fillna(0).astype(int)
    x = x.join(deleted)
    x["del_n"] = x["del_n"].fillna(0).astype(int)
    # a deleted-only order keeps its facility/day for the day roll-up
    dl = cl[cl["deleted"]].drop_duplicates("dealskart_order_id").set_index("dealskart_order_id")
    x["business_date"] = x["business_date"].fillna(dl["business_date"].reindex(x.index))
    x["facility_code"] = x["facility_code"].fillna(dl["facility_code"].reindex(x.index))
    x["fac"] = x["facility_code"].fillna(x["facility"])
    x["bd"] = x["business_date"].fillna(x["day"])
    x["full_cash"] = x["gw"].isin(CASH_GATEWAYS)
    x["in_sales"] = x["sale"].notna() | x["sale_blank"].notna()

    rs: dict[str, list[str]] = {oid: [] for oid in x.index}
    det: dict[str, list[str]] = {oid: [] for oid in x.index}
    for oid, r in x.iterrows():
        if not r["in_sales"]:
            rs[oid].append("pos_cash_no_sale")
            det[oid].append(f"POS cash line {_fmt(r['nc'])} on {r['bd']} at {r['fac']} has no sale in sales_report")
            continue
        if r["sale_blank"] and r["sale_blank"] > 0:
            rs[oid].append("sale_amount_blank")
            det[oid].append(f"{int(r['sale_blank'])} sale line(s) have a blank amount")
        if r["pos_n"] == 0 and r["full_cash"]:
            rs[oid].append("cash_sale_missing_in_pos")
            extra = " (only a deleted POS line)" if r["del_n"] else ""
            det[oid].append(f"cash sale {_fmt(r['sale'])} on {r['day']} at {r['facility']} has no POS cash line{extra}")
            continue
        if r["pos_n"] > 1:
            rs[oid].append("duplicate_line")
            det[oid].append(f"{r['pos_n']} live POS cash lines for one order")
        if r["full_cash"]:
            if pd.notna(r["sale"]) and pd.notna(r["nc"]) and abs(r["nc"] - r["sale"]) > TOL:
                rs[oid].append("pos_amount_mismatch")
                det[oid].append(f"POS net cash {_fmt(r['nc'])} vs sale {_fmt(r['sale'])}")
        elif r["pos_n"] > 0:
            if pd.notna(r["sale"]) and pd.notna(r["pa"]) and abs(r["pa"] - r["sale"]) > TOL:
                rs[oid].append("pos_amount_mismatch")
                det[oid].append(f"POS payable {_fmt(r['pa'])} vs sale {_fmt(r['sale'])} (split tender, {r['gw']})")
        if r["pos_n"] > 0 and pd.isna(r["nc"]):
            det[oid].append("POS net cash is blank")

    # ---- facility-day book
    fd = fd.copy()
    fd["ov"] = _money(fd["order_values_amount"])
    fd["pend"] = _money(fd["pending_amount"])
    pick_cols = []
    for c in fd.columns:
        m = re.match(r"^(cms_collected|deposited)_(\d+)_(amount|cash_amount)$", c)
        if m:
            pick_cols.append((m.group(1), m.group(2)))
    picks = []
    for kind, n in pick_cols:
        p = f"{kind}_{n}_"
        amt = _money(fd[p + ("amount" if kind == "cms_collected" else "cash_amount")])
        if kind == "deposited" and p + "approved_amount" in fd.columns:
            appr = _money(fd[p + "approved_amount"])
            amt = appr.where(appr.notna(), amt)
        ref = fd.get(p + "cash_reco_id", pd.Series("", index=fd.index))
        txn = fd.get(p + "txcn_ref", fd.get(p + "order_id", pd.Series("", index=fd.index)))
        cdt = fd.get(p + "collection_date", pd.Series("", index=fd.index))
        picks.append(pd.DataFrame({"facility_code": fd["facility_code"], "business_date": fd["business_date"],
                                   "kind": kind, "amount": amt, "ref": ref, "ref2": txn,
                                   "cdate": cdt.str[:10], "file": fd["_file"]}))
    pk = pd.concat(picks, ignore_index=True) if picks else pd.DataFrame(
        columns=["facility_code", "business_date", "kind", "amount", "ref", "ref2", "cdate", "file"])
    pk = pk[pk["amount"].notna()]
    # cms_orders: status of the pickup order (Pending = nothing handed over)
    co_by_id = co.drop_duplicates("cms_order_id", keep="last").set_index("cms_order_id")
    co_by_ref = co[co["payment_ref_id"] != ""].drop_duplicates("payment_ref_id", keep="last").set_index("payment_ref_id")

    # bank: store-cash credits
    facs = sorted(set(fd["facility_code"]) | set(cl["facility_code"]))
    cb = cash_bank_lines(b, facs)
    cash_accounts = set(cb["account"])
    stmt_days = set(b.loc[b["account"].isin(cash_accounts), "vd"]) | set(b.loc[b["account"].isin(cash_accounts), "ed"])
    cb = cb.reset_index(drop=True)
    cb["used"] = False
    key_exact = {}
    for i, r in cb.iterrows():
        key_exact.setdefault((r["facility"], r["ndate"]), []).append(i)

    pk["bank_idx"] = -1
    pk["bank_how"] = ""
    for i, r in pk.iterrows():
        cd = pd.to_datetime(r["cdate"], errors="coerce")
        if pd.isna(cd):
            continue
        cd = cd.date()
        cand = [j for j in key_exact.get((r["facility_code"], cd), []) if not cb.at[j, "used"]]
        hit = [j for j in cand if abs(cb.at[j, "amount"] - r["amount"]) <= TOL]
        how = "exact"
        if not hit:
            # same facility and amount, value date shortly after the pickup (narration date differs)
            pool = cb[(cb["facility"] == r["facility_code"]) & (~cb["used"])
                      & ((cb["amount"] - r["amount"]).abs() <= TOL)]
            pool = pool[pool["vd"].map(lambda v: 0 <= (v - cd).days <= BANK_MATCH_WINDOW_DAYS)]
            hit = list(pool.index[:1])
            how = "amount+window"
        if not hit and cand:
            hit = cand[:1]
            how = "short"
        if hit:
            cb.at[hit[0], "used"] = True
            pk.at[i, "bank_idx"] = hit[0]
            pk.at[i, "bank_how"] = how
    if claimed is not None and len(cb):
        u = cb[cb["used"]]
        claimed += list(zip(u["source_file"].astype(str), u["line_no"].astype(int)))

    lines_sum = live.groupby(["facility_code", "business_date"])["nc"].sum(min_count=1)
    del_sum = cl[cl["deleted"]].groupby(["facility_code", "business_date"])["nc"].sum()
    days = {}
    fd_idx = fd.set_index(["facility_code", "business_date"])
    all_days = set(fd_idx.index) | set(zip(x["fac"], x["bd"]))
    for key in all_days:
        fac, bd = key
        if not isinstance(fac, str) or not isinstance(bd, str):
            continue
        row = fd_idx.loc[key] if key in fd_idx.index else None
        ov = row["ov"] if row is not None else np.nan
        pend = row["pend"] if row is not None else np.nan
        lsum = lines_sum.get(key, np.nan)
        dsum = del_sum.get(key, 0.0)
        p = pk[(pk["facility_code"] == fac) & (pk["business_date"] == bd)]
        collected = p["amount"].sum() if len(p) else np.nan
        bank_amt = cb.loc[p["bank_idx"][p["bank_idx"] >= 0], "amount"].sum() if len(p) else 0.0
        banked_all = len(p) > 0 and (p["bank_idx"] >= 0).all() and (p["bank_how"] != "short").all()
        due_pick = date.fromisoformat(bd) + timedelta(days=PICKUP_LAG_DAYS)
        d = {"ov": ov, "pend": pend, "lines": lsum, "collected": collected, "bank": bank_amt,
             "reasons": [], "detail": [], "attrib": None, "due": "", "picks": p, "row": row}
        cash_due = lsum if pd.notna(lsum) else ov
        if row is None:
            d["detail"].append(f"no cash-book row for {fac} on {bd}")
        else:
            if pd.notna(ov) and pd.notna(lsum) and abs(ov - lsum) > TOL:
                if dsum and abs(ov - (lsum + dsum)) <= TOL:
                    d["reasons"].append("deleted_line_counted")
                    d["attrib_deleted"] = True
                    d["detail"].append(f"cash book {_fmt(ov)} includes deleted POS lines {_fmt(dsum)}")
                else:
                    d["reasons"].append("pos_day_total_mismatch")
                    d["detail"].append(f"cash book {_fmt(ov)} vs POS lines {_fmt(lsum)}")
            elif pd.isna(ov):
                d["detail"].append("cash book order value is blank")
        if pd.isna(collected):
            st = ""
            cid = row["cms_collected_1_order_id"] if row is not None and "cms_collected_1_order_id" in row.index else ""
            if cid and cid in co_by_id.index:
                st = co_by_id.at[cid, "status"]
            elif row is not None:
                hit = co[(co["facility_code"] == fac) & (co["source_created_at"].str[:10] == bd)] if "source_created_at" in co.columns else co.iloc[0:0]
                if len(hit):
                    st = hit["status"].iloc[-1]
                    cid = hit["cms_order_id"].iloc[-1]
            if snapshot < due_pick:
                d["reasons"].append("awaiting_pickup")
                d["due"] = due_pick.isoformat()
                d["detail"].append(f"cash pickup due {due_pick}")
            elif pd.notna(cash_due) and cash_due > TOL:
                d["reasons"].append("cash_not_picked_up")
                d["detail"].append(f"no cash pickup recorded by {due_pick} for {_fmt(cash_due)} of cash sales"
                                   + (f" (CMS order {cid} {st})" if cid else ""))
        else:
            if pd.notna(cash_due) and cash_due - collected > TOL:
                short = cash_due - collected
                d["reasons"].append("cash_short")
                ords = x[(x["fac"] == fac) & (x["bd"] == bd) & (x["pos_n"] > 0)]
                m = ords[(ords["nc"] - short).abs() <= TOL]
                if len(m) == 1:
                    d["attrib"] = m.index[0]
                    d["detail"].append(f"picked up {_fmt(collected)} of {_fmt(cash_due)}; short {_fmt(short)} = order {m.index[0]}")
                else:
                    d["detail"].append(f"picked up {_fmt(collected)} of {_fmt(cash_due)}; short {_fmt(short)}, "
                                       f"not attributable to one order, so every cash order of the day carries it")
            # bank, per pickup
            for _, pr in p.iterrows():
                if pr["bank_idx"] >= 0:
                    bl = cb.loc[pr["bank_idx"]]
                    if pr["bank_how"] == "short":
                        d["reasons"].append("deposit_short")
                        d["detail"].append(f"pickup {pr['ref']} {_fmt(pr['amount'])} banked {_fmt(bl['amount'])} on {bl['vd']}")
                    continue
                cd = pd.to_datetime(pr["cdate"], errors="coerce")
                cd = cd.date() if pd.notna(cd) else due_pick
                exp = cal.on_or_after(cd)
                due = cal.add(exp, BANK_GRACE_WD)
                if snapshot < due:
                    d["reasons"].append("awaiting_bank_credit")
                    d["due"] = due.isoformat()
                    d["detail"].append(f"pickup {pr['ref']} {_fmt(pr['amount'])} on {cd}; bank credit due by {due}")
                    continue
                # the credit's value date is the pickup date (or the next working day): that statement must exist
                gaps = [w for w in [exp] if w not in stmt_days]
                if gaps:
                    d["reasons"].append("bank_statement_missing")
                    d["due"] = due.isoformat()
                    d["detail"].append(f"pickup {pr['ref']} {_fmt(pr['amount'])} on {cd} not in bank; no cash-account "
                                       f"statement for {', '.join(g.isoformat() for g in gaps)}")
                else:
                    d["reasons"].append("deposit_not_banked")
                    d["detail"].append(f"pickup {pr['ref']} {_fmt(pr['amount'])} on {cd} not credited by {due}")
            if pd.notna(pend) and pend > TOL:
                d["detail"].append(f"cash book still shows {_fmt(pend)} pending")
        days[key] = d

    # ---- roll the day up into its orders
    out, hops = [], []
    for oid, r in x.iterrows():
        key = (r["fac"], r["bd"])
        d = days.get(key)
        reasons = list(rs[oid])
        detail = list(det[oid])
        due = ""
        if d is not None and r["pos_n"] + r["del_n"] > 0:
            for rr in d["reasons"]:
                if rr == "cash_short" and d["attrib"] is not None and d["attrib"] != oid:
                    continue
                if rr == "deleted_line_counted" and r["del_n"] == 0:
                    continue
                reasons.append(rr)
            if d["reasons"] or d["detail"]:
                detail.append(f"{r['fac']} {r['bd']}: " + "; ".join(d["detail"]))
            due = d["due"]
        if oid in manual:
            if "deposit_not_banked" in reasons or "cash_not_picked_up" in reasons or "cash_short" in reasons:
                reasons.append("approved_without_bank_evidence")
                detail.append("missing_credit_upload says 'manually reconciled, approved by finance', "
                              "but no bank credit backs it, so it stays wrong")
            else:
                detail.append("listed in missing_credit_upload (manual finance approval)")
        expected = r["nc"] if r["pos_n"] > 0 else (r["sale"] if r["full_cash"] else np.nan)
        actual = np.nan
        if d is not None and pd.notna(expected):
            base = d["lines"] if pd.notna(d["lines"]) and d["lines"] > 0 else d["ov"]
            if d["bank"] and pd.notna(base) and base > 0:
                actual = round(expected * min(1.0, d["bank"] / base), 2) if d["bank"] < base - TOL else expected
        out.append({"order_id": oid, "day": r["bd"] if isinstance(r["bd"], str) else "",
                    "channel": r["channel"] if isinstance(r["channel"], str) else "COCO",
                    "source": "store-cash", "_reasons": reasons, "expected": expected, "actual": actual,
                    "due_date": due, "_detail": detail})
        # hops
        hops.append({"order_id": oid, "stage": "sale", "source": "sales_report", "ref": oid, "date": r["day"] or "",
                     "amount": r["sale"], "status": "ok" if r["in_sales"] else "missing",
                     "file": r["file"] if isinstance(r["file"], str) else "",
                     "detail": f"{r['gw']}" if isinstance(r["gw"], str) else "no sale"})
        hops.append({"order_id": oid, "stage": "payment", "source": "cms_pos", "ref": oid, "date": r["bd"] or "",
                     "amount": r["nc"],
                     "status": "duplicate" if r["pos_n"] > 1 else ("ok" if r["pos_n"] == 1 else "missing"),
                     "file": r["pos_file"] if isinstance(r["pos_file"], str) else "",
                     "detail": f"net cash of payable {_fmt(r['pa'])}" + (f"; {r['del_n']} deleted line(s)" if r["del_n"] else "")})
        if d is not None:
            p = d["picks"]
            cs = bool({"cash_short", "cash_not_picked_up"} & set(d["reasons"]))
            if len(p):
                for _, pr in p.iterrows():
                    hops.append({"order_id": oid, "stage": "cash_pickup", "source": "cms_pos",
                                 "ref": f"{pr['ref']}/{pr['ref2']}".strip("/"), "date": pr["cdate"],
                                 "amount": pr["amount"], "status": "mismatch" if cs else "ok", "file": pr["file"],
                                 "detail": f"day cash {_fmt(d['lines'])}, book {_fmt(d['ov'])}"})
                    if pr["bank_idx"] >= 0:
                        bl = cb.loc[pr["bank_idx"]]
                        hops.append({"order_id": oid, "stage": "bank", "source": "bank", "ref": bl["narration"][:60],
                                     "date": _iso(bl["vd"]), "amount": bl["amount"],
                                     "status": "mismatch" if pr["bank_how"] == "short" else "ok",
                                     "file": _bank_file(bl["source_file"]), "detail": f"match {pr['bank_how']}"})
                    else:
                        hops.append({"order_id": oid, "stage": "bank", "source": "bank", "ref": str(pr["ref"]),
                                     "date": "", "amount": np.nan,
                                     "status": "pending" if (set(d["reasons"]) & PENDING_REASONS) else "missing",
                                     "file": "", "detail": "no store-cash credit for this pickup"})
            else:
                hops.append({"order_id": oid, "stage": "cash_pickup", "source": "cms_pos", "ref": "", "date": "",
                             "amount": np.nan, "status": "pending" if "awaiting_pickup" in d["reasons"] else "missing",
                             "file": d["row"]["_file"] if d["row"] is not None else "",
                             "detail": f"no pickup; day cash {_fmt(d['lines'])}"})
    orders_df = pd.DataFrame(out)
    hops_df = pd.DataFrame(hops)

    # sources
    cash_bank_total = cb["amount"].sum() if len(cb) else 0.0
    orphan = cb[~cb["used"]]
    src = [
        _monthly_source("cms_pos/cash_reco_order_lines", f_lines, pack, months, cl, cl_dups,
                        expected=x.loc[x["full_cash"], "sale"].sum(), received=live["nc"].sum()),
        _monthly_source("cms_pos/cash_reco_franchise_day", f_day, pack, months, fd, fd_dups,
                        expected=fd["ov"].sum(), received=pk["amount"].sum()),
        _monthly_source("cms_pos/cms_orders", f_cms, pack, months, co, co_dups),
        _monthly_source("cms_pos/missing_credit_upload", f_mc, pack, months, mc, 0),
    ]
    acct_days = sorted(d for d in stmt_days if d)
    gaps = []
    if acct_days:
        gaps = [w.isoformat() for w in cal.span(acct_days[0], min(acct_days[-1], snapshot)) if w not in stmt_days]
    src.append({"source": "bank:store-cash", "kind": "statement", "accounts": sorted(cash_accounts),
                "rows": int(len(cb)), "matched": int(cb["used"].sum()), "unmatched_credits": int(len(orphan)),
                "unmatched_amount": round(float(orphan["amount"].sum()), 2),
                "missing": gaps, "late": [], "duplicate_rows": int(cb.duplicated(["account", "vd", "amount", "narration"]).sum()),
                "expected_total": round(float(pk["amount"].sum()), 2), "received_total": round(float(cash_bank_total), 2)})
    if len(orphan):
        notes.append(f"store-cash: {len(orphan)} cash credits ({_fmt(orphan['amount'].sum())}) matched no pickup")
    if manual:
        notes.append(f"store-cash: {len(manual)} orders in missing_credit_upload (manual finance approval); shown in detail, not used to close")
    return orders_df, hops_df, src, notes


# --------------------------------------------------------------------------- franchise wallet

def _cogs_units(pack: Path) -> tuple[dict, dict, dict]:
    files = sorted((pack / "cogs").glob("cogs_by_pid_facility_*.csv"))
    if not files:
        return {}, {}, {}
    cg = _read(files, pack, {"pid", "facility", "qty", "net_cogs"})
    cg["m"] = cg["_file"].str.extract(r"(\d{4}-\d{2})\.csv$")[0]
    cg["unit"] = _money(cg["net_cogs"]) / _money(cg["qty"]).replace(0, np.nan)
    cg = cg[cg["unit"].notna()]
    by_m = cg.groupby(["pid", "facility", "m"])["unit"].median().to_dict()
    by_f = cg.groupby(["pid", "facility"])["unit"].median().to_dict()
    by_p = cg.groupby("pid")["unit"].median().to_dict()
    return by_m, by_f, by_p


def _bank_file(sf: str) -> str:
    sf = str(sf)
    if sf.startswith("bank/"):
        return sf
    return f"bank/{sf}" if "/" in sf else f"bank/mt940/{sf}"


def _franchise_contract(pack: Path) -> tuple[dict, dict]:
    """facility -> margin id, (margin id, brand) -> rate %."""
    fm = _read(sorted((pack / "franchise" / "franchise_master").glob("**/*.csv")), pack)
    bm = _read(sorted((pack / "franchise" / "franchise_brand_margin").glob("**/*.csv")), pack)
    fac_mid: dict = {}
    if len(fm) and "facility_code" in fm.columns:
        fm = fm.sort_values([c for c in ("as_of", "_part") if c in fm.columns])
        fac_mid = fm.drop_duplicates("facility_code", keep="last").set_index("facility_code")["facility_margin"].to_dict()
    rates: dict = {}
    if len(bm):
        if "fld_status" in bm.columns:
            bm = bm[bm["fld_status"].isin(["1", ""])]
        bm = bm.sort_values([c for c in ("version", "as_of", "_part") if c in bm.columns])
        bm["rate"] = _money(bm["fld_margin_percentage"])
        bm = bm.drop_duplicates(["fld_margin_id", "fld_brand"], keep="last")
        rates = {(str(r.fld_margin_id), str(r.fld_brand).strip().lower()): r.rate for r in bm.itertuples()}
    return fac_mid, rates


def _wallet(pack: Path, snapshot: date, sales: pd.DataFrame, orders: pd.DataFrame
            ) -> tuple[pd.DataFrame, pd.DataFrame, list[dict], list[str]]:
    notes: list[str] = []
    files = sorted((pack / "cms_pos" / "wallet_transaction_report").glob("date_partition=*/*.csv"))
    w = _read(files, pack)
    for c in ("id", "created_date", "facility_code", "transaction_type_description", "Amount", "operation_type",
              "dealskart_order_id", "store_bulk_order_id", "payment_method"):
        if c not in w.columns:
            w[c] = ""
    w = w[w["created_date"].str[:10] <= snapshot.isoformat()]
    w, dups_full = _dedupe(w)
    n0 = len(w)
    w = w.drop_duplicates("id", keep="last") if w["id"].ne("").all() else w
    dups = dups_full + (n0 - len(w))
    w["amt"] = _money(w["Amount"])
    w["type"] = w["transaction_type_description"].str.strip().str.upper()
    w["sign"] = np.where(w["operation_type"].str.upper().str.startswith("D"), 1.0, -1.0)  # +: franchise pays
    w["oid"] = w["dealskart_order_id"].str.strip()
    order_types = {"JIT_ORDER_DEDUCTION", "COLLECTION_REIMBURSEMENT", "COLLECTION_DEDUCTION",
                   "BULK_ORDER_DEDUCTION", "CUSTOMER_ORDER_REFUND", "STORE_ORDER_REFUND", "BULK_ORDER_REFUND"}
    wo = w[w["type"].isin(order_types) & ~w["oid"].isin(["", "0"])]
    agg = wo.groupby(["oid", "type"]).agg(amt=("amt", lambda v: v.sum(min_count=1)), n=("amt", "size"),
                                         date=("created_date", "min"), file=("_file", "first"),
                                         fac=("facility_code", "first")).reset_index()
    A = {(r.oid, r.type): r for r in agg.itertuples()}

    by_m, by_f, by_p = _cogs_units(pack)
    fac_mid, rates = _franchise_contract(pack)

    o = orders[orders["channel"].eq("FOFO")]
    nav = o["nav"].str.upper()
    in_scope = o[nav.str.contains("OTC") | nav.str.contains("BULK") | (nav.str.contains("DTC") & o["gw"].isin(CASH_GATEWAYS))]
    ids = pd.Index(in_scope.index).union(pd.Index(wo["oid"].unique()))
    sl = sales[sales["is_sale"] & sales["display_order_code"].isin(ids)].copy()
    sl["month"] = sl["day"].str[:7]

    def unit(pid, fac, m):
        for k, d in (((pid, fac, m), by_m), ((pid, fac), by_f), (pid, by_p)):
            if k in d:
                return d[k]
        return np.nan
    paid = sl[sl["gt"] > 0]
    paid_units = [unit(p, f, m) for p, f, m in zip(paid["sku_code"], paid["order_facility_code"], paid["month"])]
    paid = paid.assign(cost=np.array(paid_units, dtype=float) * (1 + paid["tax"].fillna(0) / 100.0))
    jit_exp = paid.groupby("display_order_code")["cost"].agg(lambda v: v.sum() if v.notna().all() else np.nan)
    jit_blank = paid.groupby("display_order_code")["cost"].apply(lambda v: int(v.isna().sum()))
    sl["brand_l"] = sl["brand"].str.strip().str.lower()
    brands = sl.groupby("display_order_code").apply(
        lambda g: list(zip(g["brand_l"], g["amt"])), include_groups=False)
    ret = sales[~sales["is_sale"] & sales["display_order_code"].isin(ids)]

    fofo_facs = set(o["facility"].dropna())
    out, hops = [], []
    for oid in ids:
        r = o.loc[oid] if oid in o.index else (orders.loc[oid] if oid in orders.index else None)
        reasons, detail = [], []
        got = {t: A[(oid, t)] for t in order_types if (oid, t) in A}
        fac = (r["facility"] if r is not None else None) or (next(iter(got.values())).fac if got else "")
        day = r["day"] if r is not None else (min(g.date for g in got.values()) if got else "")
        if r is None or oid not in o.index:
            reasons.append("wallet_no_sale")
            detail.append(f"wallet entries {', '.join(sorted(got))} for an order not sold as FOFO in sales_report")
            exp_entries = {}
        else:
            navu = str(r["nav"]).upper()
            cash = r["gw"] in CASH_GATEWAYS
            exp_entries = {}
            if "OTC" in navu:
                exp_entries["JIT_ORDER_DEDUCTION"] = jit_exp.get(oid, np.nan)
                if not cash:
                    exp_entries["COLLECTION_REIMBURSEMENT"] = r["sale"]
            elif "BULK" in navu:
                exp_entries["BULK_ORDER_DEDUCTION"] = r["sale"]
            elif "DTC" in navu and cash:
                exp_entries["COLLECTION_DEDUCTION"] = r["sale"]
            if jit_blank.get(oid, 0):
                detail.append(f"{int(jit_blank[oid])} line(s) without a cogs unit cost; JIT not checkable")
        due = (date.fromisoformat(day) + timedelta(days=WALLET_POST_DAYS)) if day else snapshot
        for t, e in exp_entries.items():
            g = got.get(t)
            if g is None:
                if snapshot < due:
                    reasons.append("awaiting_wallet")
                else:
                    reasons.append("wallet_missing")
                    detail.append(f"no {t} (expected {_fmt(e)})")
                continue
            if t != "BULK_ORDER_DEDUCTION" and g.n > 1:
                reasons.append("wallet_duplicate")
                detail.append(f"{g.n} {t} entries")
            if pd.notna(e) and pd.notna(g.amt) and abs(g.amt - e) > TOL:
                reasons.append("wallet_mismatch")
                detail.append(f"{t} {_fmt(g.amt)} vs expected {_fmt(e)}")
            elif pd.isna(g.amt):
                detail.append(f"{t} amount blank")
        # entries that should not be there
        ret_amt = r["ret_amount"] if r is not None and "ret_amount" in r.index else np.nan
        for t, g in got.items():
            if t in exp_entries:
                continue
            if t in ("CUSTOMER_ORDER_REFUND", "STORE_ORDER_REFUND", "BULK_ORDER_REFUND"):
                if r is not None and pd.isna(ret_amt):
                    reasons.append("wallet_mismatch")
                    detail.append(f"{t} {_fmt(g.amt)} with no return in sales_report")
                continue
            if r is not None and oid in o.index:
                reasons.append("wallet_mismatch")
                detail.append(f"unexpected {t} {_fmt(g.amt)} for a {r['nav']} {r['gw']} order")
        # margin contract
        franchise_margin = np.nan
        if r is not None and oid in o.index:
            mid = str(fac_mid.get(fac, "")).strip()
            items = [(b_, a) for b_, a in brands.get(oid, []) if not (b_ == "free" and (a or 0) == 0)]
            have_contract = any(k[0] == mid for k in rates) if mid else False
            if not mid or not have_contract:
                reasons.append("margin_not_per_contract")
                detail.append(f"{fac} maps to margin id '{mid or 'blank'}', which has no brand margin rates")
            else:
                miss = sorted({b_ for b_, _ in items if (mid, b_) not in rates})
                if miss:
                    reasons.append("margin_not_per_contract")
                    detail.append(f"margin id {mid} has no rate for {', '.join(miss)}")
                franchise_margin = sum((a or 0) * rates.get((mid, b_), np.nan) / 100.0 for b_, a in items
                                       if (mid, b_) in rates)
        # net wallet movement (franchise pays the brand +)
        sign = {"JIT_ORDER_DEDUCTION": 1, "COLLECTION_DEDUCTION": 1, "BULK_ORDER_DEDUCTION": 1,
                "COLLECTION_REIMBURSEMENT": -1, "CUSTOMER_ORDER_REFUND": 1, "STORE_ORDER_REFUND": -1,
                "BULK_ORDER_REFUND": -1}
        exp_net = sum(sign[t] * e for t, e in exp_entries.items()) if exp_entries else np.nan
        sale_types = set(exp_entries) | {t for t in got if not t.endswith("REFUND")}
        act_vals = [sign[t] * got[t].amt for t in sale_types if t in got]
        act_net = float(np.nansum(act_vals)) if act_vals else np.nan
        if pd.notna(franchise_margin) and r is not None and pd.notna(r["sale"]):
            detail.append(f"contract margin {_fmt(franchise_margin)} on sale {_fmt(r['sale'])}")
        out.append({"order_id": oid, "day": day or "", "channel": "FOFO", "source": "franchise-wallet",
                    "_reasons": reasons, "expected": exp_net, "actual": act_net,
                    "due_date": due.isoformat() if "awaiting_wallet" in reasons else "", "_detail": detail})
        if r is not None:
            hops.append({"order_id": oid, "stage": "sale", "source": "sales_report", "ref": oid, "date": r["day"],
                         "amount": r["sale"], "status": "ok", "file": r["file"], "detail": f"{r['nav']} {r['gw']}"})
        for t in sorted(set(exp_entries) | set(got)):
            g = got.get(t)
            e = exp_entries.get(t, np.nan)
            if g is None:
                stt = "pending" if snapshot < due else "missing"
            elif t not in exp_entries and not t.endswith("REFUND"):
                stt = "mismatch"
            elif g.n > 1 and t != "BULK_ORDER_DEDUCTION":
                stt = "duplicate"
            elif pd.notna(e) and pd.notna(g.amt) and abs(g.amt - e) > TOL:
                stt = "mismatch"
            else:
                stt = "ok"
            hops.append({"order_id": oid, "stage": "settlement", "source": "franchise_wallet", "ref": t,
                         "date": g.date if g is not None else "", "amount": g.amt if g is not None else np.nan,
                         "status": stt, "file": g.file if g is not None else "",
                         "detail": f"expected {_fmt(e)}" if t in exp_entries else "refund / other"})
    parts = sorted(set(w["_part"]))
    days = pd.date_range(parts[0], parts[-1]).strftime("%Y-%m-%d").tolist() if parts else []
    src = [{"source": "cms_pos/wallet_transaction_report", "kind": "daily", "files": len(files), "rows": int(len(w)),
            "duplicate_rows": int(dups), "missing": [d for d in days if d not in set(parts)], "late": [],
            "expected_total": None, "received_total": round(float((wo["amt"] * wo["sign"]).sum()), 2)},
           {"source": "franchise/franchise_master+brand_margin", "kind": "master",
            "facilities": len(fac_mid), "margin_ids": sorted({k[0] for k in rates}),
            "fofo_without_contract": sorted(f for f, m in fac_mid.items() if f in fofo_facs
                                            and not any(k[0] == str(m) for k in rates)),
            "missing": [], "late": [], "duplicate_rows": 0}]
    if len(ret):
        notes.append("franchise-wallet: refunds are checked only for existence of a return; refund amounts are shown, not scored")
    return pd.DataFrame(out), pd.DataFrame(hops), src, notes


# --------------------------------------------------------------------------- insurance

def _vkey(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def _insurance(pack: Path, snapshot: date, cal: Calendar, orders: pd.DataFrame, b: pd.DataFrame,
               months: list[str], claimed: list | None = None) -> tuple[pd.DataFrame, pd.DataFrame, list[dict], list[str]]:
    notes: list[str] = []
    root = pack / "insurance"
    f_io = sorted(root.glob("insurance_orders_*.csv"))
    f_cd = sorted(root.glob("cd_report_*.csv"))
    io = _read(f_io, pack)
    cd = _read(f_cd, pack)
    if io.empty:
        return pd.DataFrame(), pd.DataFrame(), [], notes
    for c in ("order_id", "insurance_vendor", "order_date", "total_package_value", "expected_credit_reference"):
        if c not in io.columns:
            io[c] = ""
    io = io[io["order_date"].str[:10] <= snapshot.isoformat()]
    io, io_dups = _dedupe(io)
    n0 = len(io)
    io = io.drop_duplicates("order_id", keep="last")
    io_dups += n0 - len(io)
    io["pkg"] = _money(io["total_package_value"])
    io["src_file"] = io["_file"]
    io["vk"] = io["insurance_vendor"].map(_vkey)
    io["ym"] = io["expected_credit_reference"].str.extract(r"(\d{6})\s*$")[0]
    io["ym"] = io["ym"].fillna(io["order_date"].str[:7].str.replace("-", "", regex=False))
    cd, cd_dups = _dedupe(cd, [c for c in cd.columns if c not in ("_file", "_part", "sr_no")]) if len(cd) else (cd, 0)
    if len(cd):
        cd["oid"] = cd.get("proposal_no", pd.Series("", index=cd.index)).str.extract(r"(\d+)\s*$")[0]
        cd_by = cd.groupby("oid").agg(n=("oid", "size"), amount=("amount", lambda v: _money(v).sum()),
                                      date=("transaction_date", "first"), file=("_file", "first"))
    else:
        cd_by = pd.DataFrame(columns=["n", "amount", "date", "file"])

    # vendor credits in the bank
    ib = b[(b["dc"] == "C")].copy()
    vendors = sorted(set(io["vk"]))
    ib["vk"] = ""
    for v in vendors:
        hit = ib["narration"].map(_vkey).str.contains(v, regex=False)
        ib.loc[hit & ib["vk"].eq(""), "vk"] = v
    ib = ib[ib["vk"] != ""].sort_values("vd").reset_index(drop=True)
    ib["used"] = False

    batches = io.groupby(["vk", "ym"]).agg(total=("pkg", lambda v: v.sum(min_count=1)), n=("pkg", "size"),
                                           vendor=("insurance_vendor", "first")).reset_index().sort_values(["vk", "ym"])
    bat = {}
    for r in batches.itertuples():
        try:
            mend = pd.Period(f"{r.ym[:4]}-{r.ym[4:]}", "M").end_time.date()
        except Exception:
            continue
        cand = ib[(ib["vk"] == r.vk) & (~ib["used"])
                  & ib["vd"].map(lambda d: 0 < (d - mend).days <= INSURANCE_WINDOW_DAYS)]
        due = cal.on_or_after(mend + timedelta(days=INSURANCE_TERMS_DAYS))
        info = {"total": r.total, "n": r.n, "due": due, "credit": None, "reasons": [], "detail": "", "attrib": None}
        if len(cand):
            j = (cand["amount"] - r.total).abs().idxmin() if pd.notna(r.total) else cand.index[0]
            ib.at[j, "used"] = True
            cr = ib.loc[j]
            info["credit"] = cr
            diff = cr["amount"] - r.total if pd.notna(r.total) else np.nan
            if pd.isna(diff):
                info["detail"] = f"credit {_fmt(cr['amount'])} on {cr['vd']}; batch has blank package values"
            elif abs(diff) > TOL:
                grp = io[(io["vk"] == r.vk) & (io["ym"] == r.ym)]
                one = grp[(grp["pkg"] + diff).abs() <= TOL] if diff < 0 else grp.iloc[0:0]
                if len(one) == 1:
                    info["attrib"] = one["order_id"].iloc[0]
                    info["reasons"] = ["insurance_not_credited"]
                    info["detail"] = (f"credit {_fmt(cr['amount'])} on {cr['vd']} vs batch {_fmt(r.total)}; "
                                      f"short {_fmt(-diff)} = order {info['attrib']}")
                else:
                    info["reasons"] = ["insurance_amount_mismatch"]
                    info["batch_level"] = {"vendor": r.vendor, "ym": r.ym, "n": int(r.n)}
                    info["detail"] = (f"{r.vendor} {r.ym}: credit {_fmt(cr['amount'])} ({cr['reference']}, {cr['vd']}) vs "
                                      f"{r.n} orders {_fmt(r.total)}, diff {_fmt(diff)}; not attributable to one order, "
                                      f"so it is reported once as a batch exception"
                                      + (" (a flat recurring gap; may be an undocumented vendor fee)"
                                         if abs(round(diff) - diff) < 0.005 and diff < 0 else ""))
            else:
                info["detail"] = f"{r.vendor} {r.ym} credited {_fmt(cr['amount'])} ({cr['reference']}) on {cr['vd']}"
        elif snapshot < due:
            info["reasons"] = ["awaiting_insurance_credit"]
            info["detail"] = f"{r.vendor} {r.ym} credit of {_fmt(r.total)} due by {due}"
        else:
            info["reasons"] = ["insurance_not_credited"]
            info["detail"] = f"{r.vendor} {r.ym}: no credit of {_fmt(r.total)} by {due}"
        bat[(r.vk, r.ym)] = info

    out, hops = [], []
    for r in io.itertuples():
        oid = r.order_id
        s = orders.loc[oid] if oid in orders.index else None
        reasons, detail = [], []
        if s is None:
            detail.append("no sale in sales_report")
        elif pd.notna(s["sale"]) and pd.notna(r.pkg) and abs(s["sale"] - r.pkg) > TOL:
            reasons.append("insurance_amount_mismatch")
            detail.append(f"package {_fmt(r.pkg)} vs sale {_fmt(s['sale'])}")
        if pd.isna(r.pkg):
            reasons.append("insurance_amount_mismatch")
            detail.append("package value blank")
        has_cd = oid in cd_by.index
        if len(cd) and not has_cd:
            reasons.append("insurance_policy_missing")
            detail.append("no policy line in the vendor CD statement")
        info = bat.get((r.vk, r.ym))
        actual = np.nan
        due = ""
        if info is not None:
            for rr in info["reasons"]:
                if info["attrib"] is not None and info["attrib"] != oid:
                    continue
                if info.get("batch_level"):
                    continue  # a batch-level gap is one exception row (below), not one per order
                reasons.append(rr)
            if info.get("batch_level"):
                actual = r.pkg  # the order's own amount matches; the batch gap is carried by the batch row
            elif info["credit"] is not None and pd.notna(info["total"]) and info["total"]:
                ratio = info["credit"]["amount"] / info["total"]
                actual = r.pkg if abs(ratio - 1) * info["total"] <= TOL else round(r.pkg * ratio, 2)
                if info["attrib"] == oid:
                    actual = 0.0
            if info["detail"]:
                detail.append(info["detail"])
            if "awaiting_insurance_credit" in info["reasons"]:
                due = info["due"].isoformat()
        vslug = re.sub(r"[^a-z0-9]", "", str(r.insurance_vendor).lower())
        out.append({"order_id": oid, "day": (s["day"] if s is not None else r.order_date[:10]),
                    "channel": s["channel"] if s is not None else "Web", "source": f"insurance:{vslug}",
                    "_reasons": reasons, "expected": r.pkg, "actual": actual, "due_date": due, "_detail": detail})
        hops.append({"order_id": oid, "stage": "sale", "source": "sales_report", "ref": oid,
                     "date": s["day"] if s is not None else "", "amount": s["sale"] if s is not None else np.nan,
                     "status": "ok" if s is not None else "missing", "file": s["file"] if s is not None else "",
                     "detail": s["gw"] if s is not None else ""})
        hops.append({"order_id": oid, "stage": "order", "source": f"insurance:{vslug}", "ref": r.expected_credit_reference,
                     "date": r.order_date[:10], "amount": r.pkg, "status": "ok" if "package" not in " ".join(detail) else "mismatch",
                     "file": r.src_file, "detail": f"benefit {getattr(r, 'insurance_benefit_discount', '')}"})
        if len(cd):
            c = cd_by.loc[oid] if has_cd else None
            hops.append({"order_id": oid, "stage": "payment", "source": "cd_report", "ref": f"PROP{oid}",
                         "date": c["date"] if c is not None else "", "amount": c["amount"] if c is not None else np.nan,
                         "status": "ok" if c is not None else "missing", "file": c["file"] if c is not None else "",
                         "detail": "policy premium debit" if c is not None else "no policy line"})
        cr = info["credit"] if info is not None else None
        hops.append({"order_id": oid, "stage": "bank", "source": "bank",
                     "ref": cr["reference"] if cr is not None else r.expected_credit_reference,
                     "date": _iso(cr["vd"]) if cr is not None else "", "amount": cr["amount"] if cr is not None else np.nan,
                     "status": ("pending" if info is not None and "awaiting_insurance_credit" in info["reasons"]
                                else "missing" if cr is None
                                else "mismatch" if info["reasons"] else "ok"),
                     "file": _bank_file(cr["source_file"]) if cr is not None else "",
                     "detail": f"batch {r.ym} total {_fmt(info['total'])}" if info is not None else ""})
    for (vk, ym), info in bat.items():
        bl = info.get("batch_level")
        if not bl:
            continue
        cr = info["credit"]
        vslug = re.sub(r"[^a-z0-9]", "", str(bl["vendor"]).lower())
        bid = f"BATCH-{vslug.upper()}-{ym}"
        out.append({"order_id": bid, "day": _iso(cr["vd"]), "channel": "Web", "source": f"insurance:{vslug}",
                    "_reasons": ["insurance_batch_short"], "expected": info["total"], "actual": cr["amount"], "due_date": "",
                    "_detail": [info["detail"]]})
        hops.append({"order_id": bid, "stage": "bank", "source": "bank", "ref": cr["reference"], "date": _iso(cr["vd"]),
                     "amount": cr["amount"], "status": "mismatch", "file": _bank_file(cr["source_file"]),
                     "detail": f"{bl['n']} orders, batch total {_fmt(info['total'])}"})
    src = [_monthly_source("insurance/insurance_orders", f_io, pack, months, io, io_dups,
                           expected=io["pkg"].sum(), received=float(ib.loc[ib["used"], "amount"].sum())),
           _monthly_source("insurance/cd_report", f_cd, pack, months, cd, cd_dups)]
    if claimed is not None and len(ib):
        u = ib[ib["used"]]
        claimed += list(zip(u["source_file"].astype(str), u["line_no"].astype(int)))
    if (~ib["used"]).any():
        notes.append(f"insurance: {int((~ib['used']).sum())} vendor credits matched no month batch")
    notes.append("insurance: vendor credits equal gross package value; commissions in vendor_rules are not netted "
                 "in the bank and are not checked here")
    return pd.DataFrame(out), pd.DataFrame(hops), src, notes


# --------------------------------------------------------------------------- leg

def _finish(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=ORDER_COLUMNS)
    st, pr, al = _combine(df["_reasons"].tolist())
    df = df.assign(status=st, reason=pr, reasons=al, leg="store")
    df["expected"] = pd.to_numeric(df["expected"], errors="coerce").round(2)
    df["actual"] = pd.to_numeric(df["actual"], errors="coerce").round(2)
    df["diff"] = (df["actual"] - df["expected"]).round(2)
    df["detail"] = [
        (f"{s}: " if s != "closed" else "closed: ") + ("; ".join(d) if d else "every hop present and amounts agree")
        for s, d in zip(df["status"], df["_detail"])]
    df["day"] = df["day"].fillna("").astype(str).str[:10]
    return df[ORDER_COLUMNS]


def reconcile(pack: Path, snapshot: date, bank: pd.DataFrame) -> LegResult:
    pack = Path(pack)
    res = LegResult(leg="store")
    cal = Calendar.load(pack)
    sales, orders, s_src = load_sales(pack, snapshot)
    months = _pack_months(pack, sales["_part"])
    b = bank_frame(bank, snapshot)
    res.sources.append(s_src)
    parts = []
    hop_parts = []
    claimed: list = []
    for fn in (lambda: _store_cash(pack, snapshot, cal, sales, orders, b, months, claimed),
               lambda: _wallet(pack, snapshot, sales, orders),
               lambda: _insurance(pack, snapshot, cal, orders, b, months, claimed)):
        o, h, src, notes = fn()
        parts.append(_finish(o) if len(o) else pd.DataFrame(columns=ORDER_COLUMNS))
        hop_parts.append(h if len(h) else pd.DataFrame(columns=HOP_COLUMNS))
        res.sources += src
        res.notes += notes
    res.claimed = sorted(set(claimed))
    res.orders = pd.concat([p for p in parts if len(p)] or [pd.DataFrame(columns=ORDER_COLUMNS)], ignore_index=True)
    hd = pd.concat([h for h in hop_parts if len(h)] or [pd.DataFrame(columns=HOP_COLUMNS)], ignore_index=True)
    for c in HOP_COLUMNS:
        if c not in hd.columns:
            hd[c] = ""
    hd["amount"] = pd.to_numeric(hd["amount"], errors="coerce").round(2)
    hd["date"] = hd["date"].fillna("").astype(str).str[:10]
    res.hops = hd[HOP_COLUMNS]
    res.notes.append("store: sale day is the sales_report date partition; it equals the POS business_date "
                     "for every cash order, while 'created' (labelled UTC) would shift late-evening sales a day if converted to IST")
    return res.check()


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    from .close import DEFAULT_SNAPSHOT, find_pack, load_bank

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pack", default="data/close")
    ap.add_argument("--out", default="out/cash")
    ap.add_argument("--snapshot", default=DEFAULT_SNAPSHOT.isoformat())
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    pack = find_pack(a.pack)
    bank = load_bank(pack)
    res = reconcile(pack, date.fromisoformat(a.snapshot), bank)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    res.orders.to_csv(out / "store_orders.csv", index=False)
    res.hops.to_csv(out / "store_hops.csv", index=False)
    secs = time.perf_counter() - t0
    o = res.orders
    print(f"store leg: {len(o)} orders, {len(res.hops)} hops in {secs:.1f}s -> {out}")
    if len(o):
        print(o.groupby(["source", "status"]).size().unstack(fill_value=0).to_string())
        w = o[o["status"] != "closed"]
        if len(w):
            print(w.groupby(["source", "status", "reason"]).size().to_string())
    for n in res.notes:
        print("note:", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
