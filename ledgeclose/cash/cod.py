"""COD leg of the order-to-cash close.

For every cash-on-delivery order in sales_report, follow the money:

    sale (sales_report, summed per order)
      -> delivery status (cod/fsr or any status file: delivered / rto / lost / in transit)
      -> courier remittance (per AWB, with UTR or batch ref and remittance date)
      -> bank credit (MT940: UTR in reference/narration, or courier name + batch total + date)

One bank credit pays for many AWBs, so the bank hop is checked per remittance batch
(sum of the batch's AWBs vs the credit) and the batch result is copied to its orders.

Courier files are told apart by their header, not their file name, so a new courier
folder with one of the known layouts works without code changes:

    status files      partner/awb/order_status (cod/fsr)
    remittance detail an AWB column + an amount column (+ UTR / payment date when present)
    batch summary     NEFT AMT / AWB Count / Payment Date (Blue Dart)

Remittance cycle per courier from cod/partner_rules.csv (or mdr/*partner_rules*.csv):
delivery + lag_days, then the next remittance weekday, rolled to the next bank working
day (mdr/bank_holidays.csv; Sundays always closed). Without rules the cycle is inferred
as the median delivery->remittance days and the assumption goes into LegResult.notes.
The bank credit is due on the next bank working day after the remittance date.

    uv run python -m ledgeclose.cash.cod [--pack DIR] [--snapshot 2027-01-31] [--out out/cash]
"""

from __future__ import annotations

import argparse
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from . import HOP_COLUMNS, ORDER_COLUMNS, LegResult

TOL = 1.0                   # rupees
BANK_WINDOW_DAYS = 10       # a credit counts for a batch if it lands 0..10 days after the remittance date
STALE_TRANSIT_DAYS = 30     # sale older than this with no delivery status is wrong, not pending
# A remittance whose expected bank-credit date falls on a working day with no statement in the
# pack cannot be proven either way. True: pending (chase the statement). False: wrong.
MISSING_STATEMENT_IS_PENDING = True

COURIER_NAMES = {           # courier key -> regex on the bank narration
    "bluedart": r"BLUE\s*DART",
    "delhivery": r"DELHIVERY",
    "shadowfax": r"SHADOW\s*FAX",
    "velocity": r"VELOCITY",
    "ecomexpress": r"ECOM\s*EXPRESS",
    "xpressbees": r"XPRESS\s*BEES",
    "dtdc": r"\bDTDC\b",
}

AWB_COLS = ["AwbNo", "AWB No", "Waybill Number", "Waybill", "AWB", "AWBNO", "awb", "awb_no", "tracking_number"]
ORDER_COLS = ["CustOrderRefNo", "Order Number", "client_order_id", "order_id", "Order ID", "Order Id", "Reference No"]
AMOUNT_COLS = ["CustPayAmt", "Amount Payable", "COD Amount", "AMOUNT", "Amount", "amount", "Remitted Amount"]
COLLECTED_COLS = ["COD Amount", "CustPayAmt", "Collected Amount"]
UTR_COLS = ["UTR", "UTR NO", "UTR No", "utr", "UTR Number", "Bank Reference"]
REMIT_DATE_COLS = ["Date of Payment", "UTR DATE", "UTR Date", "Payment Date", "Remittance Date", "remittance_date"]
DELIVERED_COLS = ["DeliveryDt", "Delivery Date", "delivered_at", "Delivered Date"]
STATUS_COLS = ["Status", "Order Status", "order_status"]

WRONG_ORDER = [
    "remittance_no_sale", "remitted_but_rto", "duplicate_remittance", "cod_amount_mismatch",
    "delivered_not_remitted", "cod_lost", "no_delivery_status", "bank_credit_short",
    "bank_credit_excess", "remitted_no_bank_credit", "remitted_late",
]
PENDING_ORDER = ["in_transit", "remittance_not_due", "bank_credit_not_due", "bank_statement_missing"]


# ---------------------------------------------------------------- dates

_DATE_FORMATS = [
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S",
    "%d/%m/%Y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y", "%d-%m-%Y %H:%M:%S",
    "%d-%b-%Y", "%d %b %Y", "%Y/%m/%d", "%d.%m.%Y", "%Y%m%d",
]
_IST = timedelta(hours=5, minutes=30)


def to_iso(value) -> str:
    """One date-ish value -> IST ISO date, '' when blank or unreadable.

    Times stamped UTC (' UTC', 'Z', '+00:00') move to IST; anything else is taken as IST
    already (courier portals write local time)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()
    if not s or s.lower() in {"nan", "nat", "none", "null"}:
        return ""
    utc = False
    for suf in (" UTC", "UTC", "Z", "+00:00", "+0000"):
        if s.endswith(suf):
            s, utc = s[: -len(suf)].strip(), True
            break
    s = re.sub(r"\.\d+$", "", s)
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if utc:
            dt = dt + _IST
        return dt.date().isoformat()
    return ""


def iso_series(s: pd.Series) -> pd.Series:
    uniq = {v: to_iso(v) for v in pd.unique(s.astype(object))}
    return s.astype(object).map(uniq).fillna("")


def money(s: pd.Series) -> pd.Series:
    """Blank stays NaN (blank is not zero)."""
    t = s.astype(str).str.replace(",", "", regex=False).str.replace("₹", "", regex=False).str.strip()
    t = t.where(~t.str.lower().isin({"", "nan", "none", "null"}))
    return pd.to_numeric(t, errors="coerce")


def _file_date(path: Path) -> str:
    m = re.findall(r"(\d{4}-\d{2}-\d{2})", path.name)
    if m:
        return m[-1]
    m = re.findall(r"(\d{2})(\d{2})(\d{4})", path.name)
    if m:
        d, mo, y = m[-1]
        return to_iso(f"{d}/{mo}/{y}")
    return ""


def _pick(cols, options) -> str | None:
    low = {c.lower().strip(): c for c in cols}
    for o in options:
        if o in cols:
            return o
        if o.lower() in low:
            return low[o.lower()]
    return None


# ---------------------------------------------------------------- calendar

class Calendar:
    def __init__(self, holidays: set[str]):
        self.holidays = holidays

    def working(self, d: date) -> bool:
        return d.weekday() != 6 and d.isoformat() not in self.holidays

    def roll(self, d: date) -> date:
        while not self.working(d):
            d += timedelta(days=1)
        return d

    def next_working_after(self, d: date) -> date:
        return self.roll(d + timedelta(days=1))


def _load_calendar(pack: Path) -> Calendar:
    hol: set[str] = set()
    for p in list((pack / "mdr").glob("*holiday*.csv")) if (pack / "mdr").exists() else []:
        df = pd.read_csv(p, dtype=str, keep_default_na=False)
        col = _pick(df.columns, ["date", "Date", "holiday_date"])
        if col:
            hol |= {d for d in iso_series(df[col]) if d}
    return Calendar(hol)


class Cycle:
    """Remittance due date for one courier."""

    def __init__(self, lag_days: int, weekdays: set[int] | None, cal: Calendar, source: str):
        self.lag, self.weekdays, self.cal, self.source = lag_days, weekdays, cal, source

    def due(self, delivered: date) -> date:
        d = delivered + timedelta(days=self.lag)
        if self.weekdays:
            while d.weekday() not in self.weekdays:
                d += timedelta(days=1)
        return self.cal.roll(d)

    def describe(self) -> str:
        days = "daily" if not self.weekdays else "on " + ",".join(
            "Mon Tue Wed Thu Fri Sat Sun".split()[w] for w in sorted(self.weekdays))
        return f"delivery + {self.lag} calendar days, remitted {days}, rolled to next bank working day ({self.source})"


def _load_rules(pack: Path) -> dict[str, dict]:
    paths = list((pack / "cod").glob("*partner_rules*.csv")) + (
        list((pack / "mdr").glob("*partner_rules*.csv")) + list((pack / "mdr").glob("*cod*cycle*.csv"))
        if (pack / "mdr").exists() else [])
    out = {}
    for p in paths:
        df = pd.read_csv(p, dtype=str, keep_default_na=False)
        for r in df.to_dict("records"):
            key = re.sub(r"[^a-z]", "", str(r.get("partner", "")).lower())
            if key:
                out[key] = {**r, "_file": str(p.relative_to(pack))}
    return out


def _cycle_from_rule(rule: dict, cal: Calendar) -> Cycle | None:
    try:
        lag = int(float(rule.get("lag_days", "")))
    except ValueError:
        return None
    rd = str(rule.get("remit_days", "")).strip().upper()
    if rd in ("", "DAILY", "ALL"):
        wd = None
    else:
        wd = {int(x) for x in re.findall(r"\d", rd)}
        if str(rule.get("remit_day_convention", "MON0_SUN6")).upper().startswith("SUN0"):
            wd = {(x - 1) % 7 for x in wd}
    return Cycle(lag, wd, cal, rule["_file"])


# ---------------------------------------------------------------- loading

def _read_csv(p: Path) -> pd.DataFrame:
    return pd.read_csv(p, dtype=str, keep_default_na=False, encoding_errors="replace")


def _cod_methods(pack: Path) -> set[str]:
    p = pack / "mdr" / "payment_method_buckets.csv"
    out = {"cod", "cashondelivery"}
    if p.exists():
        df = _read_csv(p)
        if {"payment_method", "bucket"} <= set(df.columns):
            out |= set(df.loc[df["bucket"].str.upper() == "COD", "payment_method"].str.lower())
    return out


def load_sales(pack: Path) -> tuple[pd.DataFrame, dict, set[str]]:
    """COD sale lines from sales_report, de-duplicated. Returns (lines, source, all order ids)."""
    import duckdb

    folder = pack / "sales_report"
    files = sorted(folder.rglob("*.csv")) if folder.exists() else []
    src = {"name": "sales_report", "kind": "sale", "files": len(files), "rows": 0, "duplicates": 0,
           "missing_files": [], "late_files": [], "expected_total": None, "received_total": None}
    if not files:
        return pd.DataFrame(), src, set()
    glob = str(folder / "**" / "*.csv")
    con = duckdb.connect()
    con.execute(f"create view s as select * from read_csv('{glob}', all_varchar=true, filename=true, union_by_name=true, header=true)")
    have = {r[0] for r in con.execute("describe s").fetchall()}
    want = ["display_order_code", "order_id", "sale_order_item_code", "grand_total", "remark",
            "nav_channel", "payment_method", "payment_gateway", "shipping_provider_code",
            "shipping_provider_name", "tracking_number", "shipping_charges", "store_credit", "updated_at", "shipping_package_id", "invoice_date", "created"]
    sel = ", ".join(f'"{c}"' if c in have else f"NULL::varchar as \"{c}\"" for c in want)
    methods = ", ".join(f"'{m}'" for m in sorted(_cod_methods(pack)))
    oid_cols = [c for c in ("display_order_code", "order_id") if c in have]
    if not oid_cols:
        raise ValueError("sales_report has neither display_order_code nor order_id")
    oid = "coalesce(" + ", ".join(f"nullif({c}, '')" for c in oid_cols) + ")" if len(oid_cols) > 1 else oid_cols[0]
    pm = "lower(coalesce(payment_method, ''))" if "payment_method" in have else "''"
    pg = "lower(coalesce(payment_gateway, ''))" if "payment_gateway" in have else "''"
    all_ids = {r[0] for r in con.execute(f"select distinct {oid} from s").fetchall() if r[0]}
    df = con.execute(
        f"select {sel}, filename from s where {pm} in ({methods}) or {pg} in ({methods})").df()
    df = df.fillna("")
    df["order_id"] = df["display_order_code"].where(df["display_order_code"] != "", df["order_id"])
    df["file"] = df["filename"].map(lambda f: str(Path(f).relative_to(pack)) if str(f).startswith(str(pack)) else str(f))
    src["rows"] = len(df)
    key = ["order_id", "sale_order_item_code", "remark"]
    has_item = df["sale_order_item_code"] != ""
    dup = (df[has_item].duplicated(key)).sum() + df[~has_item].drop(columns=["filename", "file"]).duplicated().sum()
    src["duplicates"] = int(dup)
    df = df.sort_values("updated_at", ascending=False, kind="stable")  # keep the latest re-emission
    has_item = df["sale_order_item_code"] != ""
    df = pd.concat([df[has_item].drop_duplicates(key), df[~has_item].drop_duplicates(
        subset=[c for c in df.columns if c not in ("filename", "file")])])
    return df, src, all_ids


def _partition_day(f: str) -> str:
    m = re.search(r"date_partition=(\d{4}-\d{2}-\d{2})", f)
    return m[1] if m else ""


def _channel(nav: str) -> str:
    n = (nav or "").upper()
    for c in ("COCO", "FOFO"):
        if n.startswith(c):
            return c
    return "Web" if n.startswith("WEB") or not n else nav


def sale_orders(lines: pd.DataFrame) -> pd.DataFrame:
    if lines.empty:
        return pd.DataFrame(columns=["order_id", "day", "channel", "courier", "awb", "sale", "sale_blank", "rto_in_sales", "file"])
    rem = lines["remark"].str.strip().str.lower()
    fwd = lines[~rem.isin({"rto", "return", "reverse", "refund", "cancel", "cancelled"})].copy()
    rto_ids = set(lines.loc[rem.eq("rto"), "order_id"])
    # cash to collect = sum(grand_total) + shipping_charges - store_credit, both order-level
    # (taken as the max over the order's lines, so a value repeated on every line counts once)
    fwd["amt"] = money(fwd["grand_total"])
    fwd["ship"] = money(fwd["shipping_charges"]).fillna(0.0)
    fwd["sc"] = money(fwd["store_credit"]).fillna(0.0)
    fwd["pday"] = fwd["filename"].map(_partition_day)
    fwd["iday"] = iso_series(fwd["invoice_date"])
    g = fwd.groupby("order_id", sort=False)
    out = pd.DataFrame({
        "sale": g["amt"].sum(min_count=1) + g["ship"].max() - g["sc"].max(),
        "sale_blank": g["amt"].apply(lambda s: bool(s.isna().any())),
        "pday": g["pday"].min(),
        "iday": g["iday"].min(),
        "nav": g["nav_channel"].first(),
        "courier": g["shipping_provider_code"].first(),
        "courier_name": g["shipping_provider_name"].first(),
        "awb": g["tracking_number"].first(),
        "file": g["file"].first(),
    }).reset_index()
    out["day"] = out["pday"].where(out["pday"] != "", out["iday"])
    out["channel"] = out["nav"].map(_channel)
    out["courier"] = out["courier"].where(out["courier"] != "", out["courier_name"]).map(_courier_key)
    out["rto_in_sales"] = out["order_id"].isin(rto_ids)
    return out[["order_id", "day", "channel", "courier", "awb", "sale", "sale_blank", "rto_in_sales", "file"]]


def _courier_key(s: str) -> str:
    return re.sub(r"[^a-z]", "", str(s or "").lower())


def _norm_status(s: str) -> str:
    t = str(s or "").strip().lower()
    if not t:
        return ""
    if "rto" in t or "return" in t:
        return "rto"
    if "lost" in t or "damage" in t or "missing" in t:
        return "lost"
    if t.startswith("deliver") or t == "dlvd":
        return "delivered"
    if "cancel" in t:
        return "cancelled"
    return "in_transit"


def load_cod_files(pack: Path) -> dict:
    """Classify every CSV under cod/ by its header."""
    cod = pack / "cod"
    status, remit, summary = [], [], []
    files_by_courier: dict[str, list[str]] = defaultdict(list)
    dups: dict[str, int] = defaultdict(int)
    rows_by_courier: dict[str, int] = defaultdict(int)
    if not cod.exists():
        return {"status": pd.DataFrame(), "remit": pd.DataFrame(), "summary": pd.DataFrame(),
                "files": files_by_courier, "dups": dups, "rows": rows_by_courier}
    for p in sorted(cod.rglob("*.csv")):
        if "partner_rules" in p.name or "rules" in p.name.lower():
            continue
        df = _read_csv(p)
        rel = str(p.relative_to(pack))
        folder = _courier_key(p.parent.name) if p.parent != cod else _courier_key(p.stem.split("_")[0])
        cols = list(df.columns)
        n0 = len(df)
        df = df.drop_duplicates()
        ndup = n0 - len(df)
        fdate = _file_date(p)
        if _pick(cols, ["order_status"]) and _pick(cols, ["awb"]) and not _pick(cols, UTR_COLS):
            pc = _pick(cols, ["partner", "courier", "shipping_provider"])
            st = pd.DataFrame({
                "courier": df[pc].map(_courier_key) if pc else folder,
                "awb": df[_pick(cols, ["awb"])].str.strip(),
                "order_id": df[_pick(cols, ORDER_COLS)].str.strip() if _pick(cols, ORDER_COLS) else "",
                "order_value": money(df[_pick(cols, ["order_value", "cod_amount", "COD Amount"])]) if _pick(cols, ["order_value", "cod_amount", "COD Amount"]) else float("nan"),
                "status": df[_pick(cols, ["order_status"])].map(_norm_status),
                "raw_status": df[_pick(cols, ["order_status"])],
                "delivered": iso_series(df[_pick(cols, DELIVERED_COLS)]) if _pick(cols, DELIVERED_COLS) else "",
                "rto_date": iso_series(df[_pick(cols, ["rto_date", "RTO Date"])]) if _pick(cols, ["rto_date", "RTO Date"]) else "",
                "file": rel, "fdate": fdate,
            })
            status.append(st)
            for c in st["courier"].unique():
                files_by_courier[f"{c}:status"].append(rel)
                dups[f"{c}:status"] += ndup if c == st["courier"].iloc[0] else 0
                rows_by_courier[f"{c}:status"] += int((st["courier"] == c).sum())
            continue
        if _pick(cols, ["NEFT AMT", "AWB Count"]) and not _pick(cols, AWB_COLS):
            dc = _pick(cols, ["Payment Date", "Remittance Date"])
            summary.append(pd.DataFrame({
                "courier": folder,
                "vendor": df[_pick(cols, ["Vendor Code"])] if _pick(cols, ["Vendor Code"]) else "",
                "neft_amt": money(df[_pick(cols, ["NEFT AMT", "Amount"])]),
                "awb_count": pd.to_numeric(df[_pick(cols, ["AWB Count"])], errors="coerce") if _pick(cols, ["AWB Count"]) else float("nan"),
                "pay_date": iso_series(df[dc]) if dc else fdate,
                "fdate": fdate, "file": rel,
            }))
            files_by_courier[f"{folder}:summary"].append(rel)
            dups[f"{folder}:summary"] += ndup
            rows_by_courier[f"{folder}:summary"] += len(df)
            continue
        awb_c = _pick(cols, AWB_COLS)
        amt_c = _pick(cols, AMOUNT_COLS)
        if not (awb_c and amt_c):
            continue
        ord_c, utr_c, rd_c = _pick(cols, ORDER_COLS), _pick(cols, UTR_COLS), _pick(cols, REMIT_DATE_COLS)
        dl_c, st_c, col_c = _pick(cols, DELIVERED_COLS), _pick(cols, STATUS_COLS), _pick(cols, COLLECTED_COLS)
        r = pd.DataFrame({
            "courier": folder,
            "awb": df[awb_c].str.strip(),
            "order_id": df[ord_c].str.strip() if ord_c else "",
            "amount": money(df[amt_c]),
            "collected": money(df[col_c]) if col_c else float("nan"),
            "utr": df[utr_c].str.strip() if utr_c else "",
            "remit_date": iso_series(df[rd_c]) if rd_c else "",
            "delivered": iso_series(df[dl_c]) if dl_c else "",
            "rstatus": df[st_c].map(_norm_status) if st_c else "",
            "file": rel, "fdate": fdate,
        })
        remit.append(r)
        files_by_courier[f"{folder}:remittance"].append(rel)
        dups[f"{folder}:remittance"] += ndup
        rows_by_courier[f"{folder}:remittance"] += len(df)
    cat = lambda xs: pd.concat(xs, ignore_index=True) if xs else pd.DataFrame()
    return {"status": cat(status), "remit": cat(remit), "summary": cat(summary),
            "files": files_by_courier, "dups": dups, "rows": rows_by_courier}


# ---------------------------------------------------------------- batches and bank

def build_batches(remit: pd.DataFrame, summary: pd.DataFrame) -> pd.DataFrame:
    """One row per remittance batch: courier, batch_ref, utr, remit_date, total, awbs."""
    if remit.empty:
        return pd.DataFrame(columns=["courier", "batch", "utr", "remit_date", "total", "awbs", "summary_amt", "summary_count", "files"])
    sm = {}
    if not summary.empty:
        for r in summary.to_dict("records"):
            sm[(r["courier"], r["fdate"])] = r
    # remittance date: row value, else the matching batch summary's payment date, else the file date
    def rdate(row):
        if row["remit_date"]:
            return row["remit_date"]
        s = sm.get((row["courier"], row["fdate"]))
        if s is not None and s["pay_date"]:
            return s["pay_date"]
        return row["fdate"]
    remit["remit_date"] = [rdate(r) for r in remit[["remit_date", "courier", "fdate"]].to_dict("records")]
    remit["batch"] = [u if u else f"{c}:{f or d}" for u, c, f, d in
                      zip(remit["utr"], remit["courier"], remit["fdate"], remit["remit_date"])]
    g = remit.groupby(["courier", "batch"], sort=False)
    b = g.agg(utr=("utr", "first"), remit_date=("remit_date", "min"), total=("amount", "sum"),
              awbs=("awb", "count"), files=("file", lambda s: ";".join(sorted(set(s)))),
              fdate=("fdate", "first")).reset_index()
    b["summary_amt"] = [sm.get((c, f), {}).get("neft_amt", float("nan")) for c, f in zip(b["courier"], b["fdate"])]
    b["summary_count"] = [sm.get((c, f), {}).get("awb_count", float("nan")) for c, f in zip(b["courier"], b["fdate"])]
    return b


def _bank_credits(bank: pd.DataFrame) -> pd.DataFrame:
    if bank is None or len(bank) == 0:
        return pd.DataFrame(columns=["value_date", "amount", "reference", "narration", "source_file", "courier", "account", "idx"])
    b = bank.copy()
    if "debit_credit" in b.columns:
        b = b[b["debit_credit"].astype(str).str.upper().str.startswith("C")]
    b["amount"] = pd.to_numeric(b["amount"].astype(str), errors="coerce")
    b["value_date"] = b["value_date"].map(to_iso)
    for c in ("reference", "narration", "source_file", "account", "supplementary"):
        if c not in b.columns:
            b[c] = ""
        b[c] = b[c].fillna("").astype(str)
    text = (b["narration"] + " " + b["supplementary"]).str.upper()
    b["courier"] = ""
    for k, rx in COURIER_NAMES.items():
        b.loc[text.str.contains(rx, regex=True) & (b["courier"] == ""), "courier"] = k
    b["idx"] = range(len(b))
    return b.reset_index(drop=True)


def match_bank(batches: pd.DataFrame, credits: pd.DataFrame, couriers: set[str]) -> dict:
    """batch key -> credit row (dict) or None. UTR first, then courier + amount + date, then courier + date."""
    used: set[int] = set()
    res: dict[tuple, dict | None] = {}
    if batches.empty:
        return res
    by_ref = defaultdict(list)
    for r in credits.to_dict("records"):
        if r["reference"]:
            by_ref[r["reference"].strip()].append(r)
    narr = credits[["idx", "narration"]].to_dict("records")
    rows = batches.to_dict("records")
    # 1. UTR / reference
    for b in rows:
        k = (b["courier"], b["batch"])
        if b["utr"]:
            cands = [c for c in by_ref.get(b["utr"], []) if c["idx"] not in used]
            if not cands:
                hits = [c["idx"] for c in narr if b["utr"] in c["narration"] and c["idx"] not in used]
                cands = credits[credits["idx"].isin(hits)].to_dict("records")
            if cands:
                c = min(cands, key=lambda c: abs(c["amount"] - b["total"]))
                used.add(c["idx"])
                res[k] = c
    # 2/3. courier name + amount within tolerance + nearest date in window; then nearest date only
    pool = defaultdict(list)
    for c in credits.to_dict("records"):
        if c["courier"]:
            pool[c["courier"]].append(c)
    for exact in (True, False):
        pairs = []
        for b in rows:
            k = (b["courier"], b["batch"])
            if k in res or b["utr"] and not exact and _utr_banked_elsewhere(b, by_ref):
                continue
            try:
                d0 = date.fromisoformat(b["remit_date"])
            except ValueError:
                continue
            for c in pool.get(b["courier"], []):
                if c["idx"] in used or not c["value_date"]:
                    continue
                lag = (date.fromisoformat(c["value_date"]) - d0).days
                if not (0 <= lag <= BANK_WINDOW_DAYS):
                    continue
                if exact and abs(c["amount"] - b["total"]) > TOL:
                    continue
                if not exact and b["utr"]:
                    continue  # a UTR batch only matches its own UTR or an exact amount
                pairs.append((lag, abs(c["amount"] - b["total"]), k, c))
        pairs.sort(key=lambda x: (x[0], x[1]))
        for lag, _, k, c in pairs:
            if k in res or c["idx"] in used:
                continue
            res[k] = c
            used.add(c["idx"])
    res["_used"] = used  # type: ignore[assignment]
    return res


def _utr_banked_elsewhere(b, by_ref) -> bool:
    return bool(by_ref.get(b["utr"]))


# ---------------------------------------------------------------- reconcile

def _hop(order_id, stage, source, ref, d, amount, status, file, detail):
    return {"order_id": order_id, "stage": stage, "source": source, "ref": ref, "date": d,
            "amount": amount, "status": status, "file": file, "detail": detail}


def _fmt(x) -> str:
    return "blank" if x is None or pd.isna(x) else f"₹{x:,.2f}"


def reconcile(pack: Path, snapshot: date, bank: pd.DataFrame) -> LegResult:
    pack = Path(pack)
    snap = snapshot.isoformat()
    notes: list[str] = []
    cal = _load_calendar(pack)
    rules = _load_rules(pack)

    lines, sale_src, all_sale_ids = load_sales(pack)
    sales = sale_orders(lines)
    cod = load_cod_files(pack)
    status, remit, summary = cod["status"], cod["remit"], cod["summary"]

    # delivery status: latest row per AWB (later file wins)
    st_by_awb: dict[str, dict] = {}
    st_by_order: dict[str, dict] = {}
    if not status.empty:
        status = status.sort_values(["fdate", "file"])
        for r in status.to_dict("records"):
            if r["awb"]:
                st_by_awb[r["awb"]] = r
            if r["order_id"]:
                st_by_order[r["order_id"]] = r

    batches = build_batches(remit, summary) if not remit.empty else build_batches(pd.DataFrame(), summary)
    # remittance rows per AWB / order
    rm_by_awb: dict[str, list[dict]] = defaultdict(list)
    rm_by_order: dict[str, list[dict]] = defaultdict(list)
    if not remit.empty:
        remit["rid"] = range(len(remit))
        for r in remit.to_dict("records"):
            if r["awb"]:
                rm_by_awb[r["awb"]].append(r)
            if r["order_id"]:
                rm_by_order[r["order_id"]].append(r)
    claimed: set[int] = set()
    batch_total = {(b["courier"], b["batch"]): b["total"] for b in batches.to_dict("records")}

    # cycles
    couriers = set(sales["courier"]) | (set(remit["courier"]) if not remit.empty else set())
    couriers.discard("")
    cycles: dict[str, Cycle] = {}
    for c in sorted(couriers):
        rule = rules.get(c)
        cyc = _cycle_from_rule(rule, cal) if rule else None
        if cyc is None:
            lags = []
            if not remit.empty:
                rr = remit[remit["courier"] == c]
                for awb, rd, dl in zip(rr["awb"], rr["remit_date"], rr["delivered"]):
                    dl = dl or (st_by_awb.get(awb) or {}).get("delivered", "")
                    if rd and dl:
                        lags.append((date.fromisoformat(rd) - date.fromisoformat(dl)).days)
            lag = int(pd.Series(lags).median()) if lags else 7
            cyc = Cycle(lag, None, cal, "inferred")
            notes.append(f"{c}: no remittance rule found; assumed cycle = delivery + {lag} days "
                         f"(median delivery->remittance over {len(lags)} AWBs{'' if lags else ', none seen: default 7'}).")
        else:
            notes.append(f"{c}: remittance cycle {cyc.describe()}.")
        cycles[c] = cyc

    # bank
    credits = _bank_credits(bank)
    raw_file = credits["source_file"].copy()
    if len(credits):
        fix = {f: (f if (pack / f).exists() or not (pack / "bank" / f).exists() else f"bank/{f}")
               for f in credits["source_file"].unique()}
        credits["source_file"] = credits["source_file"].map(fix)
    bmatch = match_bank(batches, credits, couriers)
    used = bmatch.pop("_used", set())
    cod_accounts = set(credits.loc[credits["idx"].isin(used), "account"]) if len(credits) else set()
    if bank is not None and len(bank) and "value_date" in bank.columns:
        bk = bank if not cod_accounts or "account" not in bank.columns else bank[bank["account"].astype(str).isin(cod_accounts)]
        covered = {to_iso(v) for v in bk["value_date"]}
    else:
        covered = set()
    covered.discard("")
    bank_last = max(covered) if covered else ""
    bank_first = min(covered) if covered else ""

    def statement_missing(d: str) -> bool:
        return bool(covered) and bank_first <= d <= bank_last and d not in covered

    # per-batch bank verdict
    bverdict: dict[tuple, dict] = {}
    for b in batches.to_dict("records"):
        k = (b["courier"], b["batch"])
        c = bmatch.get(k)
        rd = b["remit_date"]
        try:
            due = cal.next_working_after(date.fromisoformat(rd)).isoformat()
        except ValueError:
            due = ""
        v = {"credit": c, "due": due, "reason": "", "kind": ""}
        if c is not None:
            diff = c["amount"] - b["total"]
            if diff < -TOL:
                v.update(reason="bank_credit_short", kind="wrong")
            elif diff > TOL:
                v.update(reason="bank_credit_excess", kind="wrong")
        else:
            if due and due > snap:
                v.update(reason="bank_credit_not_due", kind="pending")
            elif due and (statement_missing(due) or due > bank_last) and MISSING_STATEMENT_IS_PENDING:
                v.update(reason="bank_statement_missing", kind="pending")
            else:
                v.update(reason="remitted_no_bank_credit", kind="wrong")
        bverdict[k] = v

    orders, hops = [], []
    late_files: set[str] = set()
    sale_awbs = set(sales["awb"]) - {""}

    for s in sales.to_dict("records"):
        oid, awb, courier = s["order_id"], s["awb"], s["courier"]
        st = st_by_awb.get(awb) or st_by_order.get(oid)
        if not courier and st:
            courier = st["courier"]
        # AWB first; the courier's order reference when the AWB is blank or differs
        rms = list(rm_by_awb.get(awb, [])) if awb else []
        if not rms:
            rms = [r for r in rm_by_order.get(oid, []) if not r["awb"] or r["awb"] not in sale_awbs]
        claimed.update(r["rid"] for r in rms)
        reasons: list[str] = []
        due_date = ""
        late_note = ""
        sale = s["sale"]
        hops.append(_hop(oid, "sale", "sales_report", oid, s["day"], sale,
                         "ok" if not s["sale_blank"] else "mismatch", s["file"],
                         f"COD sale via {courier or 'unknown courier'}, AWB {awb or 'blank'}"
                         + ("; a line has a blank grand_total" if s["sale_blank"] else "")))
        # delivery
        dstatus = st["status"] if st else ("rto" if s["rto_in_sales"] else "")
        ddate = (st["delivered"] if dstatus == "delivered" else st["rto_date"]) if st else ""
        if st:
            hops.append(_hop(oid, "delivery", st["courier"] or "fsr", st["awb"], ddate, st["order_value"],
                             "ok" if dstatus in ("delivered", "rto") else ("mismatch" if dstatus == "lost" else "pending"),
                             st["file"], f"status {st['raw_status']}"))
        elif dstatus == "rto":
            hops.append(_hop(oid, "delivery", "sales_report", awb, "", float("nan"), "ok", s["file"],
                             "RTO line in sales_report; no courier status row"))
        else:
            hops.append(_hop(oid, "delivery", courier or "fsr", awb, "", float("nan"), "missing", "",
                             "no delivery status row"))
        collected = st["order_value"] if st else float("nan")
        # remittances (distinct batches)
        batches_seen = []
        remitted = 0.0
        for r in rms:
            bk = (r["courier"], r["batch"])
            dup = bk in batches_seen or len({x["batch"] for x in rms}) > 1
            batches_seen.append(bk)
            remitted += 0 if pd.isna(r["amount"]) else r["amount"]
            hops.append(_hop(oid, "remittance", r["courier"], r["utr"] or r["batch"], r["remit_date"], r["amount"],
                             "duplicate" if dup else ("mismatch" if not pd.isna(sale) and not pd.isna(r["amount"]) and abs(r["amount"] - sale) > TOL else "ok"),
                             r["file"], f"AWB {r['awb']} in batch {r['batch']}"))
        remitted_amt = remitted if rms else float("nan")
        cyc = cycles.get(courier)
        expected = sale if dstatus != "rto" else 0.0

        if dstatus == "rto" or dstatus == "cancelled":
            if rms:
                reasons.append("remitted_but_rto")
        elif dstatus == "lost":
            if not rms:
                reasons.append("cod_lost")
        elif dstatus == "delivered":
            if not rms:
                try:
                    due = cyc.due(date.fromisoformat(ddate)).isoformat() if cyc and ddate else ""
                except ValueError:
                    due = ""
                if due and due > snap:
                    reasons.append("remittance_not_due")
                    due_date = due
                else:
                    reasons.append("delivered_not_remitted")
                hops.append(_hop(oid, "remittance", courier, awb, due, float("nan"),
                                 "pending" if due and due > snap else "missing", "",
                                 f"no remittance row; due {due or 'unknown'} under the {courier} cycle"))
            elif cyc and ddate:
                due = cyc.due(date.fromisoformat(ddate)).isoformat()
                first = min(r["remit_date"] for r in rms if r["remit_date"]) if any(r["remit_date"] for r in rms) else ""
                if first and first > due:
                    reasons.append("remitted_late")
                    late_files.update(r["file"] for r in rms if r["remit_date"] == first)
                    late_note = f"remitted {(date.fromisoformat(first) - date.fromisoformat(due)).days} days after the {due} due date"
        else:  # in transit / no status
            if not rms:
                age = (snapshot - date.fromisoformat(s["day"])).days if s["day"] else 0
                if st is None and age > STALE_TRANSIT_DAYS:
                    reasons.append("no_delivery_status")
                else:
                    reasons.append("in_transit")
        if len({r["batch"] for r in rms}) > 1:
            reasons.append("duplicate_remittance")
        if dstatus != "rto" and not pd.isna(sale):
            amts = [r["amount"] for r in rms if not pd.isna(r["amount"])]
            bad_remit = any(abs(a - sale) > TOL for a in amts) or any(pd.isna(r["amount"]) for r in rms)
            bad_coll = not pd.isna(collected) and abs(collected - sale) > TOL
            if bad_remit or (bad_coll and dstatus == "delivered"):
                reasons.append("cod_amount_mismatch")
        # bank hop per distinct batch
        for bk in dict.fromkeys(batches_seen):
            v = bverdict.get(bk)
            if not v:
                continue
            c = v["credit"]
            btot = batch_total[bk]
            if c is not None:
                hops.append(_hop(oid, "bank", "bank", c["reference"], c["value_date"], c["amount"],
                                 "mismatch" if v["kind"] == "wrong" else "ok", c["source_file"],
                                 f"credit {_fmt(c['amount'])} for batch {bk[1]} total {_fmt(btot)}"))
            else:
                hops.append(_hop(oid, "bank", "bank", bk[1], v["due"], float("nan"),
                                 "pending" if v["kind"] == "pending" else "missing", "",
                                 f"no credit for batch {bk[1]} total {_fmt(btot)}; due {v['due']}"))
            if v["reason"]:
                reasons.append(v["reason"])
                if v["kind"] == "pending" and not due_date:
                    due_date = v["due"]
        orders.append(_order_row(oid, s["day"], s["channel"], courier, reasons, expected, remitted_amt,
                                 due_date, sale, collected, dstatus, ddate, rms, awb, late_note))

    # orphan remittances: AWB/order not among COD sales
    if not remit.empty:
        orphan = remit[~remit["rid"].isin(claimed) & ~remit["awb"].isin(sale_awbs)]
        for (oid_key), g in orphan.groupby(orphan["order_id"].where(orphan["order_id"] != "", orphan["awb"])):
            g = g.to_dict("records")
            oid = g[0]["order_id"] or g[0]["awb"]
            amt = sum(0 if pd.isna(r["amount"]) else r["amount"] for r in g)
            in_sales = oid in all_sale_ids
            for r in g:
                hops.append(_hop(oid, "remittance", r["courier"], r["utr"] or r["batch"], r["remit_date"], r["amount"],
                                 "mismatch", r["file"], f"AWB {r['awb']} remitted but no COD sale"))
            detail = (f"{g[0]['courier']} remitted {_fmt(amt)} for AWB {g[0]['awb']} / order {g[0]['order_id'] or 'blank'} "
                      + ("which sales_report holds as a prepaid order." if in_sales else "with no sale in sales_report."))
            orders.append({"order_id": oid, "day": g[0]["remit_date"], "channel": "Web", "leg": "cod",
                           "source": g[0]["courier"], "status": "wrong", "reason": "remittance_no_sale",
                           "reasons": "remittance_no_sale", "expected": 0.0, "actual": amt, "diff": amt,
                           "due_date": "", "detail": detail})

    od = pd.DataFrame(orders, columns=ORDER_COLUMNS)
    hd = pd.DataFrame(hops, columns=HOP_COLUMNS)

    # unmatched courier credits in the bank
    unmatched = credits[(credits["courier"] != "") & ~credits["idx"].isin(used)] if len(credits) else credits
    sources = _sources(pack, cod, sales, remit, batches, bverdict, cycles, snap, sale_src, credits, used, cal, late_files,
                       covered, unmatched, od)
    if MISSING_STATEMENT_IS_PENDING:
        notes.append("A remittance whose bank credit would land on a working day with no statement in the pack "
                     "is pending (bank_statement_missing), not wrong.")
    notes.append(f"Bank credit expected on the next bank working day after the remittance date; matched by UTR, "
                 f"else courier name in the narration + batch total within ₹{TOL:.0f} + value date 0-{BANK_WINDOW_DAYS} days after.")
    notes.append("Business day = sales_report date_partition of the forward sale line (invoice date in IST when absent).")
    if len(unmatched):
        notes.append(f"{len(unmatched)} courier credits in the bank matched no remittance batch "
                     f"(₹{unmatched['amount'].sum():,.2f}).")
    claimed = []
    if len(credits) and "line_no" in credits.columns:
        m = credits["idx"].isin(used)
        claimed = sorted(set(zip(raw_file[m].astype(str), credits.loc[m, "line_no"].astype(int))))
    return LegResult(leg="cod", orders=od, hops=hd, sources=sources, notes=notes, claimed=claimed)


def _order_row(oid, day, channel, courier, reasons, expected, actual, due_date, sale, collected, dstatus, ddate, rms, awb, late_note=""):
    reasons = list(dict.fromkeys(reasons))
    wrong = [r for r in WRONG_ORDER if r in reasons]
    pend = [r for r in PENDING_ORDER if r in reasons]
    status = "wrong" if wrong else ("pending" if pend else "closed")
    ordered = wrong + pend
    reason = ordered[0] if ordered else ""
    if status != "pending":
        due_date = ""
    exp = 0.0 if dstatus == "rto" else expected
    act = actual
    if dstatus == "rto" and (act is None or pd.isna(act)):
        act = 0.0
    diff = (act - exp) if not (pd.isna(act) or pd.isna(exp)) else float("nan")
    utrs = ", ".join(dict.fromkeys(r["utr"] or r["batch"] for r in rms)) or "none"
    parts = [f"Sale {_fmt(sale)}", f"{dstatus or 'no status'}{' ' + ddate if ddate else ''}"]
    if not pd.isna(collected):
        parts.append(f"courier order value {_fmt(collected)}")
    parts.append(f"remitted {_fmt(actual)} ({len(rms)} row{'s' if len(rms) != 1 else ''}; {utrs})")
    if late_note:
        parts.append(late_note)
    if due_date:
        parts.append(f"next evidence due {due_date}")
    detail = f"{courier or 'courier?'} AWB {awb or 'blank'}: " + "; ".join(parts) + "."
    return {"order_id": oid, "day": day, "channel": channel, "leg": "cod", "source": courier or "unknown",
            "status": status, "reason": reason, "reasons": ";".join(ordered), "expected": exp, "actual": act,
            "diff": diff, "due_date": due_date, "detail": detail}


def _sources(pack, cod, sales, remit, batches, bverdict, cycles, snap, sale_src, credits, used, cal, late_files,
             covered, unmatched, od):
    out = [sale_src]
    files, dups, rows = cod["files"], cod["dups"], cod["rows"]
    st = cod["status"]
    if not st.empty:
        out.append({"name": "fsr", "kind": "delivery_status", "files": len(set(st["file"])), "rows": len(st),
                    "duplicates": int(sum(v for k, v in dups.items() if k.endswith(":status"))),
                    "missing_files": [], "late_files": [], "expected_total": None, "received_total": None,
                    "awbs_without_status": int((~sales["awb"].isin(set(st["awb"]))).sum())})
    for c in sorted(set(sales["courier"]) | (set(remit["courier"]) if not remit.empty else set())):
        if not c:
            continue
        cyc = cycles.get(c)
        rr = remit[remit["courier"] == c] if not remit.empty else remit
        cb = batches[batches["courier"] == c] if not batches.empty else batches
        co = od[od["source"] == c]
        exp = float(co["expected"].sum(skipna=True))
        # scheduled remittance dates (from due dates of delivered orders) vs dates files arrived
        sched = set()
        if cyc is not None and not st.empty:
            for d in st.loc[(st["courier"] == c) & (st["status"] == "delivered"), "delivered"].unique():
                if d:
                    dd = cyc.due(date.fromisoformat(d)).isoformat()
                    if dd <= snap:
                        sched.add(dd)
        got = set(cb["remit_date"]) if len(cb) else set()
        bank_ok = sum(1 for b in cb.to_dict("records") if bverdict.get((c, b["batch"]), {}).get("credit") is not None)
        sm_mis = []
        if len(cb):
            for b in cb.to_dict("records"):
                if not pd.isna(b["summary_amt"]) and abs(b["summary_amt"] - b["total"]) > TOL:
                    sm_mis.append(b["batch"])
        out.append({
            "name": c, "kind": "cod_remittance",
            "files": len(files.get(f"{c}:remittance", [])) + len(files.get(f"{c}:summary", [])),
            "rows": rows.get(f"{c}:remittance", 0),
            "duplicates": int(dups.get(f"{c}:remittance", 0) + dups.get(f"{c}:summary", 0)),
            "duplicate_awbs_across_batches": int(rr.groupby("awb")["batch"].nunique().gt(1).sum()) if len(rr) else 0,
            "expected_total": round(exp, 2),
            "received_total": round(float(rr["amount"].sum(skipna=True)), 2) if len(rr) else 0.0,
            "batches": len(cb), "batches_with_bank_credit": bank_ok,
            "missing_files": sorted(sched - got),
            # files carrying at least one AWB remitted after its cycle due date
            "late_files": sorted(f for f in late_files if f in set(rr["file"])) if len(rr) else [],
            # remittance dates that are not a scheduled cycle date for any delivered AWB
            "off_cycle_dates": sorted(got - sched),
            "summary_detail_mismatch": sm_mis,
            "cycle": cyc.describe() if cyc else "",
        })
    cc = credits[credits["courier"] != ""] if len(credits) else credits
    gaps = []
    if covered:
        d, last = date.fromisoformat(min(covered)), date.fromisoformat(max(covered))
        while d <= last:
            if cal.working(d) and d.isoformat() not in covered:
                gaps.append(d.isoformat())
            d += timedelta(days=1)
    out.append({"name": "bank_mt940_cod", "kind": "bank", "files": int(cc["source_file"].nunique()) if len(cc) else 0,
                "rows": len(cc), "duplicates": int(cc.duplicated(["reference", "amount", "value_date"]).sum()) if len(cc) else 0,
                "expected_total": round(float(batches["total"].sum()), 2) if len(batches) else 0.0,
                "received_total": round(float(cc.loc[cc["idx"].isin(used), "amount"].sum()), 2) if len(cc) else 0.0,
                "courier_credits_unmatched": len(unmatched),
                "missing_files": [g for g in gaps], "late_files": []})
    return out


# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    from .close import DEFAULT_SNAPSHOT, find_pack, load_bank

    ap = argparse.ArgumentParser(description="COD leg of the order-to-cash close")
    ap.add_argument("--pack", default="data/close")
    ap.add_argument("--snapshot", default=DEFAULT_SNAPSHOT.isoformat())
    ap.add_argument("--out", default="out/cash")
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    pack = find_pack(a.pack)
    bank = load_bank(pack)
    res = reconcile(pack, date.fromisoformat(a.snapshot), bank).check()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    res.orders.to_csv(out / "cod_orders.csv", index=False)
    res.hops.to_csv(out / "cod_hops.csv", index=False)
    dt = time.perf_counter() - t0
    print(f"cod: {len(res.orders)} orders, {len(res.hops)} hops in {dt:.1f}s -> {out}/cod_orders.csv, cod_hops.csv")
    print(res.orders.groupby(["source", "status", "reason"]).size().to_string())
    for n in res.notes:
        print("note:", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
