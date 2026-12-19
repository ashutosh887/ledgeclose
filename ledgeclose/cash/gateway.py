"""Gateway leg of the order-to-cash close: prepaid orders paid through a payment gateway.

Covers the web gateways behind juspay (razorpay, payu, plural, easebuzz, cred) and the
store gateways (pinelabs card/UPI terminals, razorpay_pos terminals, phonepe store UPI).

Per order the chain is

    sale (sales_report lines summed per display_order_code)
      -> gateway settlement row(s) (each provider's layout normalised to one shape)
      -> bank line (MT940 reference / narration carries the settlement UTR, the
         settlement id, or for store terminals the terminal id and settle date).

One bank credit pays many transactions, so settlement rows are grouped by the key the
bank shows (the "bank key") and the group's net is compared to the bank amount.

Every number and every reason code is computed here, in code. Nothing is guessed: an
order with no evidence yet is `pending` with the date the evidence is due.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from ledgeclose.cash import HOP_COLUMNS, ORDER_COLUMNS, LegResult

LEG = "gateway"
AMOUNT_TOL = 1.0          # rupees: sale vs captured gross, settlement group vs bank line
FEE_TOL_ABS = 0.5         # rupees
FEE_TOL_PCT = 0.005       # 0.5 % of the contract fee
BANK_GRACE_WD = 2         # working days after the settlement date for the bank line

# sales_report payment_gateway values that belong to this leg, and the provider they
# imply when the OMS payment feed has no row for the order.
SALES_GATEWAYS = {
    "juspay": None,               # web: the PG behind juspay comes from OMS / settlement
    "offlinecard": "pinelabs",
    "storephonepe": "phonepe",
    "ezetapcard": "razorpay_pos",
}
OMS_GATEWAY = {
    "RAZORPAY": "razorpay", "PAYU": "payu", "PLURAL": "plural", "EASEBUZZ": "easebuzz",
    "CRED": "cred", "PHONEPE": "phonepe", "PINELAB": "pinelabs", "RAZORPAY_POS": "razorpay_pos",
}
# pg_commercials.provider -> our provider code
COMMERCIALS_PROVIDER = {
    "Razorpay": "razorpay", "PayU": "payu", "Plural": "plural", "Easebuzz": "easebuzz",
    "CRED": "cred", "PhonePe": "phonepe", "Pine Labs": "pinelabs", "Razorpay POS": "razorpay_pos",
}
PROVIDERS = list(OMS_GATEWAY.values())

NORM_COLUMNS = [
    "provider", "type", "txn_id", "orig_txn_id", "order_id", "mode", "gross", "fee", "tax",
    "net", "settlement_id", "settlement_date", "txn_date", "utr", "bank_key", "file",
]


# --------------------------------------------------------------------------- helpers

def _col(df: pd.DataFrame, name: str) -> pd.Series:
    """Column as stripped strings; blank -> NA (a blank is missing, not zero)."""
    if name not in df.columns:
        return pd.Series(pd.NA, index=df.index, dtype="object")
    s = df[name].astype("string").str.strip()
    return s.mask(s == "", pd.NA)


def _eq(s: pd.Series, v: str) -> np.ndarray:
    return s.eq(v).fillna(False).to_numpy(dtype=bool)


def _num(df: pd.DataFrame, name: str) -> pd.Series:
    return pd.to_numeric(_col(df, name), errors="coerce").astype(float)


def _ist_naive(s: pd.Series, fmt: str | None = None, dayfirst: bool = False) -> pd.Series:
    return pd.to_datetime(s, format=fmt, dayfirst=dayfirst, errors="coerce")


def _utc_to_ist(dt: pd.Series) -> pd.Series:
    if dt.dt.tz is None:
        dt = dt.dt.tz_localize("UTC")
    return dt.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)


def _epoch_ist(s: pd.Series) -> pd.Series:
    v = pd.to_numeric(s, errors="coerce")
    return _utc_to_ist(pd.to_datetime(v, unit="s", utc=True, errors="coerce"))


def _iso_utc_ist(s: pd.Series) -> pd.Series:
    return _utc_to_ist(pd.to_datetime(s, utc=True, errors="coerce", format="ISO8601"))


def _mode(s: pd.Series) -> pd.Series:
    u = s.astype("string").str.upper().fillna("")
    out = pd.Series("", index=s.index, dtype="object")
    out[u.str.contains("UPI")] = "UPI"
    out[u.str.contains("NET") | (u == "NB")] = "NETBANKING"
    out[u.str.contains("CARD") | u.isin(["CREDIT", "DEBIT", "CC", "DC"])] = "CARD"
    return out


def _order_from_ref(s: pd.Series) -> pd.Series:
    """'PA-5000000008-1' / 'CR-5000006144-0' -> '5000000008'."""
    return s.astype("string").str.extract(r"^[A-Z]{2}-(\d+)-\d+$")[0]


def _read_csvs(files: list[Path], root: Path) -> pd.DataFrame:
    frames = []
    for f in files:
        try:
            df = pd.read_csv(f, dtype=str, keep_default_na=False)
        except pd.errors.EmptyDataError:
            continue
        df["_file"] = str(f.relative_to(root))
        df["_file_date"] = _file_date(f.name)
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=["_file", "_file_date"])
    return pd.concat(frames, ignore_index=True)


_FILE_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def _file_date(name: str) -> date | None:
    m = _FILE_DATE.search(name)
    return date.fromisoformat(m[1]) if m else None


# --------------------------------------------------------------------------- calendar

class Calendar:
    """Bank working days from mdr/bank_holidays.csv (Sundays always off)."""

    def __init__(self, holidays: set[date]):
        self.holidays = holidays

    @classmethod
    def load(cls, pack: Path) -> "Calendar":
        f = pack / "mdr" / "bank_holidays.csv"
        hol: set[date] = set()
        if f.exists():
            df = pd.read_csv(f, dtype=str, keep_default_na=False)
            for v in df.get("date", []):
                try:
                    hol.add(date.fromisoformat(v.strip()))
                except ValueError:
                    pass
        return cls(hol)

    def working(self, d: date) -> bool:
        return d.weekday() != 6 and d not in self.holidays

    def add(self, d: date, n: int) -> date:
        cur = d
        while n > 0:
            cur += timedelta(days=1)
            if self.working(cur):
                n -= 1
        return cur

    def add_series(self, days: pd.Series, n: pd.Series) -> pd.Series:
        cache: dict[tuple[date, int], date] = {}
        out = []
        for d, k in zip(days, n):
            if d is None or pd.isna(d):
                out.append(None)
                continue
            key = (d, int(k))
            if key not in cache:
                cache[key] = self.add(d, int(k))
            out.append(cache[key])
        return pd.Series(out, index=days.index, dtype="object")

    def wd_between(self, a: date, b: date) -> int:
        """Working days after a up to and including b (0 when b <= a)."""
        n, cur = 0, a
        while cur < b:
            cur += timedelta(days=1)
            if self.working(cur):
                n += 1
        return n


# --------------------------------------------------------------------------- providers

def _norm_razorpay(r: pd.DataFrame) -> pd.DataFrame:
    ent = _col(r, "transaction_entity").str.lower()
    amount = _num(r, "amount")
    return pd.DataFrame({
        "type": np.where(_eq(ent, "refund"), "refund", "payment"),
        "txn_id": _col(r, "entity_id"),
        "orig_txn_id": _col(r, "entity_description").str.extract(r"Refund of (\S+)")[0],
        "order_id": _col(r, "order_id").fillna(_col(r, "order_receipt")),
        "mode": _mode(_col(r, "payment_method")),
        "gross": amount,
        "fee": _num(r, "fee (exclusive tax)"),
        "tax": _num(r, "tax"),
        "net": _num(r, "credit").fillna(0) - _num(r, "debit").fillna(0),
        "settlement_id": _col(r, "settlement_id"),
        "settlement_dt": _epoch_ist(_col(r, "settled_at")),
        "txn_dt": _epoch_ist(_col(r, "payment_captured_at").fillna(_col(r, "entity_created_at"))),
        "utr": _col(r, "settlement_utr"),
    })


def _norm_payu(r: pd.DataFrame) -> pd.DataFrame:
    act = _col(r, "Requested Action").str.lower()
    ok = _col(r, "Status1").str.upper().fillna("SUCCESS").eq("SUCCESS")
    df = pd.DataFrame({
        "type": np.where(_eq(act, "refund"), "refund", "payment"),
        "txn_id": _col(r, "PayU ID"),
        "orig_txn_id": np.where(_eq(act, "refund"), _col(r, "Recon Ref Number"), pd.NA),
        "order_id": _col(r, "UDF 1").fillna(_order_from_ref(_col(r, "Merchant Txn ID"))),
        "mode": _mode(_col(r, "Payment Type1")),
        "gross": _num(r, "Amount"),
        "fee": _num(r, "Payment Processing Fee"),
        "tax": _num(r, "Service Tax"),
        "net": _num(r, "Net Amount"),
        "settlement_id": _col(r, "Merchant UTR"),
        "settlement_dt": _ist_naive(_col(r, "Settlement Date"), "%Y-%m-%d %H:%M:%S"),
        "txn_dt": _ist_naive(_col(r, "SucceedOn").fillna(_col(r, "AddedOn")), "%Y-%m-%d %H:%M:%S"),
        "utr": _col(r, "Merchant UTR"),
    })
    return df[ok.fillna(False).to_numpy(bool)]


def _norm_plural(r: pd.DataFrame) -> pd.DataFrame:
    t = _col(r, "Trxn type").str.upper()
    return pd.DataFrame({
        "type": np.where(_eq(t, "REFUND"), "refund", "payment"),
        "txn_id": _col(r, "Transaction Id"),
        "orig_txn_id": pd.NA,
        "order_id": _col(r, "Order Id").fillna(_col(r, "UDF1")).fillna(_order_from_ref(_col(r, "Merchant Order ID"))),
        "mode": _mode(_col(r, "Instrument Type")),
        "gross": _num(r, "Gross Txn Amount"),
        "fee": _num(r, "Total Fee(1+2+3+4+additional fees)"),
        "tax": _num(r, "Total Taxes(A+B+C)"),
        "net": _num(r, "Paid to Merchant A/c"),
        "settlement_id": _col(r, "UTR No"),
        "settlement_dt": _ist_naive(_col(r, "Settlement Date"), "%d-%m-%Y"),
        "txn_dt": _ist_naive(_col(r, "Txn Date"), "%Y-%m-%d %H:%M:%S"),
        "utr": _col(r, "UTR No").fillna(_col(r, "NEFT No")),
    })


def _norm_easebuzz(r: pd.DataFrame) -> pd.DataFrame:
    t = _col(r, "Transaction Type").str.lower()
    st = _col(r, "Transaction Status").str.lower()
    keep = st.isin(["success", "refunded"]) & _col(r, "Settlement ID").notna()
    df = pd.DataFrame({
        "type": np.where(_eq(t, "refund"), "refund", "payment"),
        "txn_id": np.where(_eq(t, "refund"), _col(r, "EBZ Refund ID"), _col(r, "Easebuzz ID")),
        "orig_txn_id": np.where(_eq(t, "refund"), _col(r, "Easebuzz ID"), pd.NA),
        "alt_id": _col(r, "Merchant Refund ID"),
        "order_id": _col(r, "UDF1").fillna(_order_from_ref(_col(r, "Merchant Transaction ID"))),
        "mode": _mode(_col(r, "Card Type")),
        "gross": _num(r, "Amount"),
        "fee": _num(r, "Service Charge"),
        "tax": _num(r, "GST"),
        "net": _num(r, "Settlement Amount"),
        "settlement_id": _col(r, "Settlement ID"),
        "settlement_dt": _ist_naive(_col(r, "Settlement Date"), "%Y-%m-%d %H:%M:%S"),
        "txn_dt": _ist_naive(_col(r, "Date of Transaction"), "%Y-%m-%d %H:%M:%S"),
        # Easebuzz rows carry no UTR: the bank narration carries the settlement id.
        "utr": pd.NA,
    })
    return df[keep.fillna(False).to_numpy(bool)]


def _norm_cred(r: pd.DataFrame) -> pd.DataFrame:
    t = _col(r, "Entity_Type").str.lower()
    keep = _col(r, "Entity_State").str.lower().fillna("completed").eq("completed")
    return pd.DataFrame({
        "type": np.where(_eq(t, "refund"), "refund", "payment"),
        "txn_id": _col(r, "entity_id").fillna(_col(r, "tracking_id")),
        "orig_txn_id": np.where(_eq(t, "refund"), _col(r, "tracking_id"), pd.NA),
        "alt_id": _col(r, "Merchant_Refund_Id"),
        "order_id": _order_from_ref(_col(r, "Merchant_Order_Id")),
        "mode": _mode(_col(r, "payment_method_1")),
        "gross": _num(r, "Amount"),
        "fee": _num(r, "CRED_REVENUE_SHARE"),
        "tax": _num(r, "tax"),
        "net": _num(r, "CREDIT").fillna(0) - _num(r, "DEBIT").fillna(0),
        "settlement_id": _col(r, "Settlement_Id"),
        "settlement_dt": _iso_utc_ist(_col(r, "Settlement_Time")),
        "txn_dt": _iso_utc_ist(_col(r, "Entity_Created_At")),
        "utr": _col(r, "Settlement_utr"),
    })[keep.fillna(False).to_numpy(bool)]


def _norm_phonepe(r: pd.DataFrame) -> pd.DataFrame:
    t = _col(r, "PaymentType").str.upper()
    amount = _num(r, "Amount")
    fee = _num(r, "Fee")
    tax = _num(r, "IGST").fillna(0) + _num(r, "CGST").fillna(0) + _num(r, "SGST").fillna(0)
    return pd.DataFrame({
        "type": np.where(_eq(t, "REFUND"), "refund", "payment"),
        "txn_id": _col(r, "MerchantReferenceId").fillna(_col(r, "PhonePeReferenceId")),
        "orig_txn_id": _col(r, "OriginalMerchantReferenceId"),
        "order_id": _col(r, "MerchantOrderId"),
        "mode": "UPI",
        "gross": amount.abs(),
        "fee": fee,
        "tax": tax,
        "net": amount - fee.fillna(0) - tax,
        "settlement_id": _col(r, "BankReferenceNo"),
        "settlement_dt": _ist_naive(_col(r, "SettlementDate"), "%Y-%m-%d %H:%M:%S"),
        "txn_dt": _ist_naive(_col(r, "TransactionDate"), "%Y-%m-%d %H:%M:%S"),
        "utr": _col(r, "BankReferenceNo"),
    })


def _pos_key(tid: pd.Series, settle: pd.Series) -> pd.Series:
    return tid.astype("string") + "|" + settle.dt.strftime("%d/%m/%y")


def _norm_pinelabs(r: pd.DataFrame) -> pd.DataFrame:
    debit = _col(r, "DEBITCREDIT_TYPE").str.upper().eq("DEBIT")
    settle = _ist_naive(_col(r, "SETTLE DATE"), "%Y-%m-%d %H:%M:%S")
    tax = _num(r, "SERV TAX")
    tax = tax.fillna(_num(r, "CGST AMT").fillna(0) + _num(r, "SGST AMT").fillna(0) + _num(r, "IGST AMT").fillna(0))
    df = pd.DataFrame({
        "type": np.where(debit.fillna(False).to_numpy(bool), "refund", "payment"),
        "txn_id": _col(r, "TRAN_ID"),
        "orig_txn_id": np.where(debit.fillna(False).to_numpy(bool), _col(r, "MERCHANT_TRACKID"), pd.NA),
        "order_id": _col(r, "dealskart_order_id").fillna(_col(r, "UDF1")),
        "mode": _mode(_col(r, "CARD_TYPE")),
        "gross": _num(r, "DOMESTIC AMT").fillna(0) + _num(r, "INTNL AMT").fillna(0),
        "fee": _num(r, "MSF"),
        "tax": tax,
        "net": _num(r, "Net Amount"),
        "settlement_id": _col(r, "BAT NBR"),
        "settlement_dt": settle,
        "txn_dt": _ist_naive(_col(r, "TRANS DATE"), "%Y-%m-%d %H:%M:%S"),
        "utr": pd.NA,
    })
    df["bank_key"] = _pos_key(_col(r, "TERMINAL NUMBER"), settle)
    return df


def _norm_razorpay_pos(r: pd.DataFrame) -> pd.DataFrame:
    st = _col(r, "txn_status").str.lower()
    refund = st.eq("refunded") | _col(r, "debitcredit_type").str.upper().eq("DEBIT")
    settle = _ist_naive(_col(r, "settle_date"), "%Y-%m-%d %H:%M:%S")
    keep = _col(r, "settlement_status").str.lower().fillna("settled").eq("settled")
    tax = _num(r, "cgst_amt").fillna(0) + _num(r, "sgst_amt").fillna(0) + _num(r, "igst_amt").fillna(0)
    df = pd.DataFrame({
        "type": np.where(refund.fillna(False).to_numpy(bool), "refund", "payment"),
        "txn_id": _col(r, "txn_id"),
        "orig_txn_id": _col(r, "orig_txn_id"),
        "order_id": _col(r, "lenskart_order_id"),
        "mode": _mode(_col(r, "payment_mode")),
        "gross": _num(r, "gross_amt"),
        "fee": _num(r, "mdr_amt"),
        "tax": tax,
        "net": _num(r, "net_amount"),
        "settlement_id": _col(r, "bat_nbr").fillna(_col(r, "batch_number")),
        "settlement_dt": settle,
        "txn_dt": _ist_naive(_col(r, "txn_dt"), "%Y-%m-%d %H:%M:%S"),
        "utr": pd.NA,
    })
    df["bank_key"] = _pos_key(_col(r, "tid"), settle)
    return df[keep.fillna(False).to_numpy(bool)]


@dataclass
class ProviderSpec:
    name: str
    folder: str
    patterns: tuple[str, ...]
    normalise: Callable[[pd.DataFrame], pd.DataFrame]
    bank_by: str = "utr"          # utr | settlement_id | pos


SPECS = [
    ProviderSpec("razorpay", "razorpay", ("Razorpay_Settlement_*.csv",), _norm_razorpay),
    ProviderSpec("payu", "payu", ("PayU_Settlement_*.csv",), _norm_payu),
    ProviderSpec("plural", "plural", ("Plural_Settlement_*.csv",), _norm_plural),
    ProviderSpec("easebuzz", "easebuzz", ("Easebuzz_Settlement_*.csv", "EASEBUZZ_Refund_*.csv"), _norm_easebuzz, "settlement_id"),
    # CRED_Refund_* repeats the refund rows already in CRED_Settlement_* (same ids): not read.
    ProviderSpec("cred", "cred", ("CRED_Settlement_*.csv",), _norm_cred),
    ProviderSpec("phonepe", "phonepe", ("PhonePeSettlement_*.csv",), _norm_phonepe),
    ProviderSpec("pinelabs", "pinelabs", ("PineLabs_TxnDetail_*.csv",), _norm_pinelabs, "pos"),
    ProviderSpec("razorpay_pos", "razorpay_pos", ("Razorpay POS Recon Reports*.csv",), _norm_razorpay_pos, "pos"),
]


def load_settlements(pack: Path, cal: Calendar) -> tuple[pd.DataFrame, list[dict]]:
    """All providers' settlement rows in one shape, plus per-provider feed facts."""
    frames, sources = [], []
    for spec in SPECS:
        folder = pack / "pg" / spec.folder
        files = sorted({f for pat in spec.patterns for f in folder.glob(pat)}) if folder.exists() else []
        raw = _read_csvs(files, pack)
        src = {"source": spec.name, "kind": "gateway_settlement", "files": len(files),
               "rows": int(len(raw)), "duplicates": 0, "missing_files": [], "late_files": [],
               "first_file": None, "last_file": None}
        if raw.empty:
            src["notes"] = "no files"
            sources.append(src)
            continue
        content = [c for c in raw.columns if not c.startswith("_")]
        # an exact copy inside one file is a feed duplicate; the same row in a later file is a second settlement
        dup = raw.duplicated(subset=content + ["_file"], keep="first")
        src["duplicates"] = int(dup.sum())
        raw = raw[~dup].reset_index(drop=True)
        df = spec.normalise(raw)
        # The normaliser keeps raw's index on the rows it keeps: carry the file over.
        df["file"] = raw.loc[df.index, "_file"].values
        df["file_date"] = raw.loc[df.index, "_file_date"].values
        df = df.reset_index(drop=True)
        df["provider"] = spec.name
        df["settlement_date"] = df["settlement_dt"].dt.date
        df["txn_date"] = df["txn_dt"].dt.date
        if "bank_key" not in df.columns:
            df["bank_key"] = df["utr"] if spec.bank_by == "utr" else df["settlement_id"]
        df["bank_key"] = df["bank_key"].fillna(df["settlement_id"])
        # Repeated transaction ids (after exact-row de-dup) are counted per (provider, txn, type).
        frames.append(df)

        fdates = sorted({d for d in raw["_file_date"] if d is not None})
        if fdates:
            src["first_file"], src["last_file"] = fdates[0].isoformat(), fdates[-1].isoformat()
            have = set(fdates)
            cur, missing = fdates[0], []
            while cur < fdates[-1]:
                cur += timedelta(days=1)
                if cal.working(cur) and cur not in have:
                    missing.append(cur.isoformat())
            src["missing_files"] = missing
            # Late: the file is dated more than one working day after the settlement
            # dates it carries.
            late = []
            per_file = df.groupby("file").agg(fd=("file_date", "first"), sd=("settlement_date", "max"))
            for f, row in per_file.iterrows():
                if row.fd is None or row.sd is None or pd.isna(row.sd):
                    continue
                lag = cal.wd_between(row.sd, row.fd)
                if lag > 1:
                    late.append({"file": f, "file_date": row.fd.isoformat(),
                                 "settlement_date": row.sd.isoformat(), "working_days_late": lag})
            src["late_files"] = late
        sources.append(src)
    if not frames:
        return pd.DataFrame(columns=NORM_COLUMNS), sources
    out = pd.concat(frames, ignore_index=True)
    for c in ("txn_id", "order_id", "settlement_id", "utr", "bank_key", "orig_txn_id"):
        out[c] = out[c].astype("string")
    return out, sources


# --------------------------------------------------------------------------- contracts

def load_commercials(pack: Path) -> pd.DataFrame:
    f = pack / "mdr" / "pg_commercials.csv"
    if not f.exists():
        return pd.DataFrame(columns=["provider", "mode", "channel", "rate", "tax_rate", "cycle", "from", "to"])
    c = pd.read_csv(f, dtype=str, keep_default_na=False)
    out = pd.DataFrame({
        "rule_id": c["rule_id"],
        "provider": c["provider"].str.strip().map(COMMERCIALS_PROVIDER),
        "mode": _mode(c["payment_mode"]),
        "channel": c["channel"].str.strip(),
        "value_type": c["value_type"].str.strip(),
        "rate": pd.to_numeric(c["value"], errors="coerce"),
        "tax_rate": pd.to_numeric(c["tax_rate"], errors="coerce").fillna(18.0),
        "cycle": c["settlement_cycle"].str.extract(r"T\+(\d+)")[0].astype(float),
        "from": pd.to_datetime(c["effective_from"].replace("", pd.NA), errors="coerce").dt.date,
        "to": pd.to_datetime(c["effective_to"].replace("", pd.NA), errors="coerce").dt.date,
        "active": c.get("active", pd.Series("true", index=c.index)).str.lower().ne("false"),
    })
    return out[out["provider"].notna() & out["active"]].reset_index(drop=True)


def attach_rule(df: pd.DataFrame, rules: pd.DataFrame, provider: str, mode: str, day: str) -> pd.DataFrame:
    """Add rule_id, rate, value_type, tax_rate, cycle for each row (rule effective on `day`)."""
    out = df.copy()
    for c in ("rule_id", "value_type", "rate", "tax_rate", "cycle"):
        out[c] = pd.NA if c in ("rule_id", "value_type") else np.nan
    if out.empty or rules.empty:
        return out
    m = out[[provider, mode, day]].reset_index().merge(
        rules, left_on=[provider, mode], right_on=["provider", "mode"], how="inner", suffixes=("", "_r"))
    def ordinal(s: pd.Series, default: int) -> np.ndarray:
        return np.array([x.toordinal() if isinstance(x, date) and x is not pd.NaT else default for x in s], dtype=np.int64)

    d = ordinal(m[day], -1)
    ok = (d >= 0) & (ordinal(m["from"], 0) <= d) & (d <= ordinal(m["to"], 10**7))
    m = m[ok].drop_duplicates("index", keep="last").set_index("index")
    for c in ("rule_id", "value_type", "rate", "tax_rate", "cycle"):
        out.loc[m.index, c] = m[c]
    return out


# --------------------------------------------------------------------------- sales / oms

SALES_COLS = ["display_order_code", "sale_order_item_code", "magento_item_id", "grand_total",
              "store_credit", "shipping_charges", "created", "updated_at", "payment_gateway", "nav_channel",
              "remark", "invoice_no", "qty"]


def _rel(paths: pd.Series, pack: Path) -> pd.Series:
    root = pack.resolve()

    def rel(p: str) -> str:
        # feeds may be symlinked into the pack (a planted-fault copy links the large ones): fall back to the path
        # from the feed folder name down, so the evidence still names the file
        if not p:
            return ""
        q = Path(p)
        for base in (root, pack):
            try:
                return str(q.relative_to(base))
            except ValueError:
                pass
        try:
            return str(q.resolve().relative_to(root))
        except ValueError:
            parts = q.parts
            for feed in ("sales_report", "oms", "pg", "bank", "cod", "cms_pos", "mdr"):
                if feed in parts:
                    return str(Path(*parts[parts.index(feed):]))
            return q.name

    uniq = {p: rel(p) for p in paths.dropna().unique()}
    return paths.map(uniq).fillna("")


def load_sales(pack: Path) -> tuple[pd.DataFrame, dict]:
    """Prepaid gateway sales lines (deduplicated) from sales_report, via duckdb."""
    folder = pack / "sales_report"
    files = sorted(folder.glob("*/*.csv")) if folder.exists() else []
    src = {"source": "sales_report", "kind": "sales", "files": len(files), "rows": 0, "duplicates": 0,
           "missing_files": [], "late_files": []}
    if not files:
        return pd.DataFrame(columns=SALES_COLS + ["file"]), src
    gw = ",".join(f"'{g}'" for g in SALES_GATEWAYS)
    try:
        import duckdb

        con = duckdb.connect()
        glob = str(folder / "*" / "*.csv").replace("'", "''")
        first = str(files[0]).replace("'", "''")
        have = set(con.sql(f"select * from read_csv('{first}', all_varchar=true, header=true) limit 0").columns)
        cols = ", ".join(f'"{c}"' if c in have else f"NULL as \"{c}\"" for c in SALES_COLS)
        df = con.sql(
            f"select {cols}, filename as file from read_csv('{glob}', all_varchar=true, header=true, "
            f"union_by_name=true, filename=true) where lower(trim(payment_gateway)) in ({gw})"
        ).df()
        con.close()
    except ImportError:  # pragma: no cover - duckdb is a dependency
        parts = []
        for f in files:
            d = pd.read_csv(f, dtype=str, keep_default_na=False, usecols=lambda c: c in SALES_COLS)
            d["file"] = str(f)
            parts.append(d[d["payment_gateway"].str.strip().str.lower().isin(SALES_GATEWAYS)])
        df = pd.concat(parts, ignore_index=True)
    df["file"] = _rel(df["file"], pack)
    src["rows"] = int(len(df))
    # A line is (sale_order_item_code, remark). The ERP re-sends lines (exact copies, or
    # copies with a newer updated_at): keep the latest one.
    exact = df.duplicated(subset=SALES_COLS, keep="first")
    df = df.sort_values("updated_at", kind="stable", na_position="first")
    dup = df.duplicated(subset=["sale_order_item_code", "remark"], keep="last")
    src["duplicates"] = int(dup.sum())
    src["exact_duplicates"] = int(exact.sum())
    src["re_emitted"] = int(dup.sum() - exact.sum())
    df = df[~dup].sort_index().reset_index(drop=True)
    return df, src


def load_oms_payments(pack: Path) -> pd.DataFrame:
    """order_id -> provider and payment mode from the OMS payment feed."""
    folder = pack / "oms" / "payment"
    cols = ["order_id", "oms_provider", "oms_mode", "oms_status", "oms_amount", "oms_legs"]
    files = sorted(folder.glob("*/*.csv")) if folder.exists() else []
    if not files:
        return pd.DataFrame(columns=cols)
    import duckdb

    con = duckdb.connect()
    glob = str(folder / "*" / "*.csv").replace("'", "''")
    df = con.sql(
        "select orderId as order_id, "
        "json_extract_string(paymentGatewayInfo, '$.gatewayName') as gw, "
        "json_extract_string(paymentGatewayInfo, '$.paymentMethod') as pm, "
        "json_extract_string(paymentStatus, '$.status') as st, "
        "json_extract_string(amount, '$.total') as amt, updatedAt "
        f"from read_csv('{glob}', all_varchar=true, header=true, union_by_name=true)"
    ).df()
    con.close()
    df["oms_provider"] = df["gw"].str.upper().map(OMS_GATEWAY)
    df = df[df["oms_provider"].notna()].copy()
    df["oms_mode"] = _mode(df["pm"])
    df["oms_status"] = df["st"]
    df["oms_amount"] = pd.to_numeric(df["amt"], errors="coerce")
    # A split payment is several gateway legs (web: UPI 60 % + card 40 % on one PG;
    # store: PG 60 % + cash 40 %, the cash leg is not ours). Sum the gateway legs.
    g = df.groupby("order_id", sort=False).agg(
        oms_provider=("oms_provider", "first"), oms_mode=("oms_mode", "first"),
        oms_status=("oms_status", "first"), oms_amount=("oms_amount", lambda x: x.sum(min_count=1)),
        oms_legs=("oms_amount", "size"))
    return g.reset_index()


def load_oms_refunds(pack: Path) -> pd.DataFrame:
    """One row per OMS refund (item level) for source-refunded gateway orders."""
    folder = pack / "oms" / "refund"
    cols = ["order_id", "refund_id", "pg_txn_id", "event", "event_at", "requested_at", "method", "amount", "file"]
    files = sorted(folder.glob("*/*.csv")) if folder.exists() else []
    if not files:
        return pd.DataFrame(columns=cols)
    import duckdb

    con = duckdb.connect()
    glob = str(folder / "*" / "*.csv").replace("'", "''")
    df = con.sql(
        "select order_id, refund_id, pg_txn_id, refund_event_type as event, event_created_at as event_at, "
        "refund_requested_at as requested_at, refund_method as method, refund_amount as amount, "
        "refund_target, filename as file "
        f"from read_csv('{glob}', all_varchar=true, header=true, union_by_name=true, filename=true)"
    ).df()
    con.close()
    df = df.drop_duplicates()
    m = df["method"].astype("string").str.strip().str.lower().replace({"pinelab": "pinelabs", "": pd.NA})
    df["method"] = m
    # Keep gateway refunds, and requests with no method yet (blank = no outcome).
    df = df[m.isin(PROVIDERS).fillna(False) | m.isna()].copy()
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    # OMS clocks are real UTC.
    for c in ("event_at", "requested_at"):
        t = pd.to_datetime(df[c].astype("string").str.replace(" UTC", "", regex=False), errors="coerce", utc=True)
        df[c] = t.dt.tz_convert("Asia/Kolkata").dt.date
    df["event"] = df["event"].astype("string").str.strip().replace("", pd.NA)
    df["file"] = _rel(df["file"], pack)
    return df[cols].reset_index(drop=True)


def _channel(nav: pd.Series) -> pd.Series:
    s = nav.astype("string").fillna("")
    out = s.str.extract(r"^(Web|COCO|FOFO|HEC)", flags=re.I)[0]
    return out.fillna(s)


def build_orders(sales: pd.DataFrame) -> pd.DataFrame:
    """One row per order: sale amount, store credit, returns, day, channel."""
    s = sales.copy()
    s["amt"] = pd.to_numeric(s["grand_total"], errors="coerce")
    s["sc"] = pd.to_numeric(s["store_credit"], errors="coerce").fillna(0.0)
    rem = s["remark"].astype("string").str.strip().str.lower().fillna("sale")
    s["is_sale"] = rem.eq("sale")
    # sales_report clocks are IST although labelled "UTC" (same instant as OMS + 5:30).
    created = pd.to_datetime(s["created"].astype("string").str.replace(" UTC", "", regex=False), errors="coerce")
    s["day"] = created.dt.date
    s["ship"] = pd.to_numeric(s["shipping_charges"], errors="coerce").fillna(0.0)
    sale = s[s["is_sale"]]
    ret = s[~s["is_sale"]]
    g = sale.groupby("display_order_code", sort=False).agg(
        sale_amount=("amt", lambda x: x.sum(min_count=1)),
        sale_blank=("amt", lambda x: int(x.isna().sum())),
        store_credit=("sc", "sum"),
        shipping=("ship", "max"),
        day=("day", "min"),
        channel_raw=("nav_channel", "first"),
        sales_gateway=("payment_gateway", "first"),
        lines=("amt", "size"),
        sale_file=("file", "first"),
    )
    r = ret.groupby("display_order_code").agg(return_amount=("amt", "sum"), return_lines=("amt", "size"))
    g = g.join(r, how="left")
    g["return_amount"] = g["return_amount"].fillna(0.0)
    g["return_lines"] = g["return_lines"].fillna(0).astype(int)
    g["channel"] = _channel(g["channel_raw"])
    g["sales_gateway"] = g["sales_gateway"].str.strip().str.lower()
    # Order total as OMS has it: lines + shipping (once per order) - store credit.
    g["order_total"] = (g["sale_amount"] + g["shipping"] - g["store_credit"]).round(2)
    g.index.name = "order_id"
    # Orders whose only lines are returns (sale before the window) keep their returns.
    only_ret = r.index.difference(g.index)
    if len(only_ret):
        x = ret[ret["display_order_code"].isin(only_ret)].groupby("display_order_code").agg(
            day=("day", "min"), channel_raw=("nav_channel", "first"),
            sales_gateway=("payment_gateway", "first"), sale_file=("file", "first"))
        x = x.join(r)
        x["channel"] = _channel(x["channel_raw"])
        x["sales_gateway"] = x["sales_gateway"].str.strip().str.lower()
        x["sale_amount"] = np.nan
        x.index.name = "order_id"
        g = pd.concat([g, x])
    return g.reset_index()


# --------------------------------------------------------------------------- bank

_SETTLE_ID = re.compile(r"\b([A-Z][A-Z_]+-\d{8}-\d+)\b")
_POS_CREDIT = re.compile(r"^(HK\d{6})TERMINAL.*SETTL\.\s*(\d{2}/\d{2}/\d{2})")
_POS_VOUCHER = re.compile(r"Cr\.Voucher Processed\s*-\s*(HK\d{6})\s*-\s*(\d{2})(\d{2})(\d{2})")


def bank_keys(bank: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Explode bank lines into (key, signed amount, value_date, file, ref) rows.

    Keys: the :61: reference / supplementary when it is a real reference, any
    settlement id written in the narration, and for store terminals
    'TID|dd/mm/yy' from 'HKxxxxxxTERMINAL 1 CARDS SETTL. dd/mm/yy'.
    """
    cols = ["key", "signed", "value_date", "bank_file", "bank_ref", "account", "narration", "src_file", "line_no"]
    if bank is None or len(bank) == 0:
        return pd.DataFrame(columns=cols), 0
    b = bank.copy()
    ident = [c for c in ("account", "value_date", "debit_credit", "amount", "reference", "bank_reference", "narration") if c in b.columns]
    dup = b.duplicated(subset=ident, keep="first")
    ndup = int(dup.sum())
    b = b[~dup]
    amt = pd.to_numeric(b["amount"].astype(str), errors="coerce").astype(float)
    dc = b["debit_credit"].astype(str).str.upper().str[-1]
    b = b.assign(signed=np.where(_eq(dc, "D"), -amt, amt))
    rows = []
    if "line_no" not in b.columns:
        b = b.assign(line_no=-1)
    for rec in b[["reference", "supplementary", "narration", "signed", "value_date", "source_file", "account", "line_no"]].itertuples(index=False):
        ref, sup, narr = str(rec.reference or ""), str(rec.supplementary or ""), str(rec.narration or "")
        keys = set()
        for k in (ref.strip(), sup.strip()):
            if k and k.upper() not in ("NONREF", "OTHERS") and " " not in k:
                keys.add(k)
        keys.update(_SETTLE_ID.findall(narr))
        m = _POS_CREDIT.match(narr)
        if m:
            keys.add(f"{m[1]}|{m[2]}")
        m = _POS_VOUCHER.search(narr)
        if m:
            keys.add(f"VOUCHER|{m[1]}|{m[2]}/{m[3]}/{m[4]}")
        vd = rec.value_date
        if isinstance(vd, str):
            vd = date.fromisoformat(vd)
        for k in keys:
            rows.append((k, rec.signed, vd, "bank/mt940/" + str(rec.source_file), ref if ref not in ("NONREF", "OTHERS") else narr[:40], rec.account, narr,
                         str(rec.source_file), int(rec.line_no) if pd.notna(rec.line_no) else -1))
    return pd.DataFrame(rows, columns=cols), ndup


_STMT_DATE = re.compile(r"_(\d{2})(\d{2})(\d{4})\.[A-Za-z0-9]+$")


def bank_statement_gaps(bank: pd.DataFrame, cal: Calendar) -> tuple[set[date], date | None]:
    """Working days with no statement file, per account, between its first and last file."""
    if bank is None or len(bank) == 0 or "source_file" not in bank.columns:
        return set(), None
    missing: set[date] = set()
    last = None
    for acct, files in bank.groupby("account")["source_file"]:
        days = set()
        for f in files.unique():
            m = _STMT_DATE.search(str(f))
            if m:
                days.add(date(int(m[3]), int(m[2]), int(m[1])))
        if not days:
            days = {d if isinstance(d, date) else date.fromisoformat(str(d)) for d in bank.loc[bank["account"] == acct, "value_date"]}
        lo, hi = min(days), max(days)
        last = hi if last is None else max(last, hi)
        cur = lo
        while cur < hi:
            cur += timedelta(days=1)
            if cal.working(cur) and cur not in days:
                missing.add(cur)
    return missing, last


# --------------------------------------------------------------------------- reconcile

def reconcile(pack: Path, snapshot: date, bank: pd.DataFrame) -> LegResult:
    t0 = time.perf_counter()
    pack = Path(pack)
    res = LegResult(leg=LEG)
    cal = Calendar.load(pack)
    rules = load_commercials(pack)

    st, sources = load_settlements(pack, cal)
    sales, sales_src = load_sales(pack)
    oms = load_oms_payments(pack)
    oms_ref = load_oms_refunds(pack)
    orders = build_orders(sales)
    timing = {"load_s": round(time.perf_counter() - t0, 2)}

    # Only rows dated on or before the snapshot exist for us.
    st = st[st["settlement_date"].isna() | (st["settlement_date"] <= snapshot)].reset_index(drop=True)
    orders = orders[orders["day"].isna() | (orders["day"] <= snapshot)].reset_index(drop=True)

    # Evidence files that never arrived: a missing day is "pending", not "wrong".
    pg_missing = {x["source"]: {date.fromisoformat(d) for d in x["missing_files"]} for x in sources}
    pg_last = {x["source"]: date.fromisoformat(x["last_file"]) if x.get("last_file") else None for x in sources}
    bank_missing, bank_last = bank_statement_gaps(bank, cal)

    def file_missing(provider: str, d) -> bool:
        if d is None or pd.isna(d):
            return False
        last = pg_last.get(provider)
        return d in pg_missing.get(provider, set()) or (last is not None and d > last)

    # ---- provider, mode and expected capture per order
    orders = orders.merge(oms, on="order_id", how="left")
    implied = orders["sales_gateway"].map(SALES_GATEWAYS)
    pay_first = (st[st["type"] == "payment"].sort_values("txn_date")
                 .drop_duplicates("order_id")[["order_id", "provider", "mode"]]
                 .rename(columns={"provider": "st_provider", "mode": "st_mode"}))
    orders = orders.merge(pay_first, on="order_id", how="left")
    orders["provider"] = orders["st_provider"].fillna(orders["oms_provider"]).fillna(implied)
    orders["mode"] = orders["st_mode"].fillna(orders["oms_mode"]).fillna("")
    # What the gateway should have captured: the OMS gateway legs (a store split pays
    # only part by card/UPI); without OMS, the sales order total.
    orders["expected_gross"] = orders["oms_amount"].where(orders["oms_amount"].notna(), orders["order_total"])
    sc_only = orders["sale_amount"].notna() & (orders["expected_gross"] <= AMOUNT_TOL) & orders["st_provider"].isna()
    if sc_only.any():
        res.notes.append(f"{int(sc_only.sum())} orders fully paid by store credit (no gateway leg): left out.")
    orders = orders[~sc_only].reset_index(drop=True)
    no_prov = orders["provider"].isna()
    if no_prov.any():
        res.notes.append(f"{int(no_prov.sum())} juspay orders with no gateway named in OMS or any settlement file.")
    orders["provider"] = orders["provider"].fillna("unknown")

    # ---- fee check per settlement row (payments only)
    st = attach_rule(st, rules, "provider", "mode", "txn_date")
    is_pay = st["type"] == "payment"
    pct = st["value_type"].fillna("%").eq("%")
    exp_fee = np.where(pct, st["gross"] * st["rate"] / 100.0, st["rate"])
    st["exp_fee"] = np.round(exp_fee, 2)
    st["exp_tax"] = np.round(st["exp_fee"] * st["tax_rate"] / 100.0, 2)
    st["act_fee"] = (st["fee"].fillna(0) + st["tax"].fillna(0)).round(2)
    exp_total = st["exp_fee"] + st["exp_tax"]
    tol = np.maximum(FEE_TOL_ABS, FEE_TOL_PCT * exp_total.fillna(0))
    st["fee_over"] = is_pay & st["rate"].notna() & ((st["act_fee"] - exp_total) > tol)
    no_rule = is_pay & st["rate"].isna()
    if no_rule.any():
        res.notes.append(f"{int(no_rule.sum())} payment rows with no contract rule for provider/mode/date: fee not checked.")

    # ---- duplicate settlement: same transaction settled more than once
    st["dup_n"] = st.groupby(["provider", "type", "txn_id"])["txn_id"].transform("size")
    st["dup_rank"] = st.groupby(["provider", "type", "txn_id"]).cumcount()

    # ---- settlement group (bank key) vs bank line
    bk, bank_dups = bank_keys(bank)
    bsum = bk.groupby("key").agg(bank_amount=("signed", "sum"), bank_lines=("signed", "size"),
                                 value_date=("value_date", "min"), bank_file=("bank_file", "first"),
                                 bank_ref=("bank_ref", "first"))
    grp = st.groupby(["provider", "bank_key"], dropna=False).agg(
        net_sum=("net", "sum"), txns=("net", "size"), settle_date=("settlement_date", "max")).reset_index()
    grp = grp.merge(bsum, left_on="bank_key", right_index=True, how="left")
    # Store terminals: a net-negative terminal day is a "Cr.Voucher Processed" debit.
    pos = grp["provider"].isin(["pinelabs", "razorpay_pos"])
    if pos.any():
        vkey = "VOUCHER|" + grp.loc[pos, "bank_key"].astype(str)
        v = bsum.reindex(vkey.values)
        vam = pd.Series(v["bank_amount"].values, index=vkey.index)
        has_v = vam.notna()
        grp.loc[vam.index[has_v], "bank_amount"] = grp.loc[vam.index[has_v], "bank_amount"].fillna(0) + vam[has_v]
    used_keys = set(grp.loc[grp["bank_amount"].notna(), "bank_key"].dropna().astype(str))
    if pos.any():
        used_keys |= {"VOUCHER|" + str(k) for k in grp.loc[pos, "bank_key"].dropna()}
    claimed_rows = bk[bk["key"].isin(used_keys)]
    res.claimed = sorted(set(zip(claimed_rows["src_file"], claimed_rows["line_no"].astype(int))))
    grp["bank_due"] = cal.add_series(grp["settle_date"], pd.Series(BANK_GRACE_WD, index=grp.index))
    grp["bank_diff"] = (grp["bank_amount"] - grp["net_sum"]).round(2)
    found = grp["bank_amount"].notna()
    nothing_due = ~found & (grp["net_sum"].abs() <= AMOUNT_TOL)   # refunds cancel the day's captures

    def stmt_gap(a, b) -> bool:
        if a is None or pd.isna(a) or b is None:
            return False
        if bank_last is not None and b > bank_last:
            return True
        return any(a <= d <= b for d in bank_missing)

    gap = pd.Series([stmt_gap(a, b) for a, b in zip(grp["settle_date"], grp["bank_due"])], index=grp.index)
    overdue_b = grp["bank_due"].map(lambda d: d is not None and snapshot > d)
    grp["gstatus"] = np.select(
        [found & (grp["bank_diff"].abs() <= AMOUNT_TOL), nothing_due, found, ~found & gap, ~found & overdue_b],
        ["ok", "ok", "short", "stmt_missing", "missing"], default="pending")
    st = st.merge(grp[["provider", "bank_key", "gstatus", "bank_amount", "bank_diff", "net_sum", "txns",
                       "bank_due", "value_date", "bank_file", "bank_ref"]],
                  on=["provider", "bank_key"], how="left")
    # A short credit: if one transaction's net explains the gap, only that row is short.
    st["short_row"] = False
    short = st["gstatus"] == "short"
    if short.any():
        sh = st[short]
        explain = (sh["net"] + sh["bank_diff"]).abs() <= AMOUNT_TOL
        cnt = explain.groupby([sh["provider"], sh["bank_key"]]).transform("sum")
        pin = explain & (cnt == 1)
        anyp = pin.groupby([sh["provider"], sh["bank_key"]]).transform("any")
        st.loc[sh.index, "short_row"] = np.where(anyp, pin, True)

    # ---- per order aggregates
    pay = st[st["type"] == "payment"]
    pay_u = pay.drop_duplicates(["provider", "txn_id"])
    agg = pay_u.groupby("order_id").agg(gross=("gross", "sum"), fee_tax=("act_fee", "sum"),
                                        settled_net=("net", "sum"), n_pay=("txn_id", "size"))
    gs = pay.groupby("order_id")["gstatus"]
    agg["dup"] = pay.groupby("order_id")["dup_n"].max() > 1
    agg["fee_over"] = pay.groupby("order_id")["fee_over"].any()
    agg["no_bank"] = gs.apply(lambda s: (s == "missing").any())
    agg["bank_pending"] = gs.apply(lambda s: (s == "pending").any())
    agg["stmt_missing"] = gs.apply(lambda s: (s == "stmt_missing").any())
    agg["short"] = pay.groupby("order_id")["short_row"].any()
    agg["bank_due"] = pay.groupby("order_id")["bank_due"].max()
    agg["banked_net"] = pay_u[pay_u["gstatus"] == "ok"].groupby("order_id")["net"].sum()
    ref = st[st["type"] == "refund"].drop_duplicates(["provider", "txn_id"])
    ragg = ref.groupby("order_id").agg(refund_gross=("gross", "sum"), refund_net=("net", "sum"),
                                       n_ref=("txn_id", "size"))

    # ---- OMS refunds vs PG refund rows
    pg_ref_ids = set(ref["txn_id"].dropna()) | set(ref.get("alt_id", pd.Series(dtype=str)).dropna())
    r = oms_ref.copy()
    prov_of = orders.drop_duplicates("order_id").set_index("order_id")["provider"]
    r["method"] = r["method"].fillna(r["order_id"].map(prov_of))
    r = r[r["order_id"].isin(prov_of.index)].copy()
    r["in_pg"] = r["pg_txn_id"].isin(pg_ref_ids) | r["refund_id"].isin(pg_ref_ids)
    maxcyc = rules.groupby("provider")["cycle"].max()
    # A refund settles on the order's mode cycle counted from the refund event.
    mode_of = orders.drop_duplicates("order_id").set_index("order_id")["mode"]
    r["mode"] = r["order_id"].map(mode_of).fillna("")
    r = attach_rule(r, rules, "method", "mode", "event_at")
    r["pg_due"] = cal.add_series(r["event_at"], r["cycle"].fillna(r["method"].map(maxcyc)).fillna(3))

    def refund_gap(row) -> bool:
        if row.event_at is None or pd.isna(row.event_at):
            return False
        d, end = row.event_at, row.pg_due
        while d <= end:
            if file_missing(row.method, d):
                return True
            d += timedelta(days=1)
        return False

    done = r["event"].eq("REFUND_COMPLETED").fillna(False)
    r["cat"] = np.select(
        [r["event"].eq("REFUND_FAILED").fillna(False), r["event"].isna(), done & r["in_pg"]],
        ["refund_failed", "refund_requested", "ok"], default="")
    miss = done & ~r["in_pg"]
    if miss.any():
        g2 = pd.Series([refund_gap(x) for x in r[miss].itertuples(index=False)], index=r[miss].index)
        r.loc[miss, "cat"] = np.where(g2, "refund_settlement_file_missing", "refund_not_in_settlement")
    r.loc[r["cat"] == "", "cat"] = "ok"
    self_ref = {"refund_counts": r["cat"].value_counts().to_dict()}
    rc = r[r["cat"] != "ok"].groupby("order_id")["cat"].apply(lambda s: set(s))
    res.notes.append(f"OMS refunds on gateway methods: {self_ref['refund_counts']}")

    o = orders.merge(agg, left_on="order_id", right_index=True, how="left") \
              .merge(ragg, left_on="order_id", right_index=True, how="left")
    for c in ("dup", "fee_over", "no_bank", "bank_pending", "stmt_missing", "short"):
        o[c] = o[c].fillna(False).astype(bool)
    o["n_pay"] = o["n_pay"].fillna(0).astype(int)
    o["n_ref"] = o["n_ref"].fillna(0).astype(int)
    rset = o["order_id"].map(rc)
    rhas = lambda code: rset.map(lambda x: isinstance(x, set) and code in x).astype(bool)  # noqa: E731

    # Settlement due date for orders with no settlement row.
    o = attach_rule(o, rules, "provider", "mode", "day")
    o["cycle"] = o["cycle"].fillna(o["provider"].map(maxcyc)).fillna(3)
    o["settle_due"] = cal.add_series(o["day"], o["cycle"])

    has_sale = o["sale_amount"].notna()
    # A split payment with fewer settled legs than OMS legs is a leg still to settle,
    # not an amount mismatch.
    partial = (has_sale & (o["n_pay"] > 0) & (o["n_pay"] < o["oms_legs"].fillna(1))
               & (o["gross"] < o["expected_gross"] - AMOUNT_TOL))
    unsettled = has_sale & ((o["n_pay"] == 0) | partial)
    # The unsettled leg of a split may be on a slower mode: give it the provider's longest cycle.
    if partial.any():
        o.loc[partial, "cycle"] = o.loc[partial, "provider"].map(maxcyc).fillna(o.loc[partial, "cycle"])
        o.loc[partial, "settle_due"] = cal.add_series(o.loc[partial, "day"], o.loc[partial, "cycle"])
    amount_bad = has_sale & (o["n_pay"] > 0) & ~partial & ((o["gross"] - o["expected_gross"]).abs() > AMOUNT_TOL)
    refund_bad = (o["n_ref"] > 0) & (o["refund_gross"].fillna(0) - o["return_amount"].fillna(0) > AMOUNT_TOL)
    past_due = unsettled & o["settle_due"].map(lambda d: d is not None and snapshot > d)
    file_gap = past_due & pd.Series([file_missing(p, d) for p, d in zip(o["provider"], o["settle_due"])], index=o.index)
    overdue = past_due & ~file_gap
    o["unsettled"] = unsettled

    flags = [
        ("amount_mismatch", amount_bad),
        ("duplicate_settlement", o["dup"]),
        ("fee_above_contract", o["fee_over"]),
        ("bank_credit_short", o["short"]),
        ("settled_no_bank_credit", o["no_bank"]),
        ("no_settlement_after_cycle", overdue),
        ("refund_without_return", refund_bad),
        ("refund_failed", rhas("refund_failed")),
        ("refund_not_in_settlement", rhas("refund_not_in_settlement")),
    ]
    pend_flags = [
        ("awaiting_settlement", unsettled & ~past_due),
        ("settlement_file_missing", file_gap),
        ("awaiting_bank_credit", o["bank_pending"]),
        ("bank_statement_missing", o["stmt_missing"]),
        ("refund_requested", rhas("refund_requested")),
        ("refund_settlement_file_missing", rhas("refund_settlement_file_missing")),
    ]

    def join(fl):
        out = pd.Series([""] * len(o), index=o.index, dtype="object")
        for code, m in fl:
            m = m.fillna(False).astype(bool)
            out = out.where(~m, out.where(out == "", out + ";") + code)
        return out

    reasons, preasons = join(flags), join(pend_flags)
    wrong = reasons != ""
    pending = ~wrong & (preasons != "")
    o["status"] = np.where(wrong, "wrong", np.where(pending, "pending", "closed"))
    o["reasons"] = np.where(wrong, reasons, np.where(pending, preasons, ""))
    o["reason"] = pd.Series(o["reasons"], index=o.index).str.split(";").str[0]
    due = np.where(unsettled, o["settle_due"], o["bank_due"])
    o["due_date"] = [d.isoformat() if (s == "pending" and isinstance(d, date)) else ""
                     for d, s in zip(due, o["status"])]

    fee_known = o["fee_tax"].fillna(0)
    o["expected"] = (o["expected_gross"].fillna(0) - o["return_amount"].where(o["n_ref"] > 0, 0) - fee_known).round(2)
    o["actual"] = (o["banked_net"] + o["refund_net"].fillna(0)).where(o["banked_net"].notna()).round(2)
    o["diff"] = (o["actual"] - o["expected"]).round(2)
    o["detail"] = [_detail(r) for r in o[[
        "status", "reason", "provider", "expected_gross", "gross", "fee_tax", "n_pay", "settle_due",
        "bank_due", "refund_gross", "return_amount", "sale_amount"]].itertuples(index=False)]

    # ---- orphan settlements (settlement for an order with no gateway sale)
    known = set(orders["order_id"])
    orph = pay_u[~pay_u["order_id"].isin(known)]
    orph_rows = pd.DataFrame()
    if len(orph):
        og = orph.groupby(["order_id", "provider"]).agg(
            gross=("gross", "sum"), net=("net", "sum"), day=("txn_date", "min"),
            okbank=("gstatus", lambda s: (s == "ok").all())).reset_index()
        orph_rows = pd.DataFrame({
            "order_id": og["order_id"].astype(str),
            "day": og["day"].map(lambda d: d.isoformat() if d is not None and not pd.isna(d) else ""),
            "channel": np.where(og["provider"].isin(["pinelabs", "razorpay_pos", "phonepe"]), "", "Web"),
            "leg": LEG, "source": og["provider"], "status": "wrong",
            "reason": "settlement_no_sale", "reasons": "settlement_no_sale",
            "expected": 0.0, "actual": og["net"].round(2), "diff": og["net"].round(2), "due_date": "",
            "detail": [f"{p} settled ₹{g:,.2f} gross for order {i} but sales_report has no prepaid gateway sale for it."
                       for i, p, g in zip(og["order_id"], og["provider"], og["gross"])],
        })

    out = pd.DataFrame({
        "order_id": o["order_id"].astype(str),
        "day": o["day"].map(lambda d: d.isoformat() if d is not None and not pd.isna(d) else ""),
        "channel": o["channel"].fillna(""),
        "leg": LEG,
        "source": o["provider"],
        "status": o["status"],
        "reason": np.where(o["status"] == "closed", "", o["reason"]),
        "reasons": np.where(o["status"] == "closed", "", o["reasons"]),
        "expected": o["expected"],
        "actual": o["actual"],
        "diff": o["diff"],
        "due_date": o["due_date"],
        "detail": o["detail"],
    })
    if len(orph_rows):
        out = pd.concat([out, orph_rows], ignore_index=True)
    res.orders = out[ORDER_COLUMNS].reset_index(drop=True)
    hops = _hops(o, st, orph, snapshot)
    rr = r[r["order_id"].isin(set(o["order_id"]))]
    if len(rr):
        rhop = pd.DataFrame({
            "order_id": rr["order_id"].astype(str), "stage": "order", "source": "oms_refund",
            "ref": rr["pg_txn_id"].fillna(rr["refund_id"]).fillna("").astype(str),
            "date": rr["event_at"].map(_iso).where(rr["event_at"].notna(), rr["requested_at"].map(_iso)),
            "amount": -rr["amount"],
            "status": rr["cat"].map({"ok": "ok", "refund_failed": "mismatch", "refund_requested": "pending",
                                     "refund_settlement_file_missing": "pending",
                                     "refund_not_in_settlement": "missing"}).fillna("ok"),
            "file": rr["file"],
            "detail": "OMS refund " + rr["event"].fillna("requested, no outcome").astype(str)
                      + " via " + rr["method"].fillna("").astype(str) + "; " + rr["cat"],
        })
        hops = pd.concat([hops, rhop], ignore_index=True)
    res.hops = hops[HOP_COLUMNS]

    # ---- sources
    for s in sources:
        p = s["source"]
        po = o[o["provider"] == p]
        sg = grp[grp["provider"] == p]
        s.update({
            "orders": int(len(po)),
            "expected_gross": round(float(po["expected_gross"].sum()), 2),
            "settled_gross": round(float(st.loc[(st["provider"] == p) & (st["type"] == "payment"), "gross"].sum()), 2),
            "settled_net": round(float(sg["net_sum"].sum()), 2),
            "bank_received": round(float(sg["bank_amount"].sum()), 2),
            "settlement_groups": int(len(sg)),
            "groups_matched": int((sg["gstatus"] == "ok").sum()),
            "groups_short": int((sg["gstatus"] == "short").sum()),
            "groups_missing": int((sg["gstatus"] == "missing").sum()),
            "groups_pending": int((sg["gstatus"] == "pending").sum()),
            "groups_statement_missing": int((sg["gstatus"] == "stmt_missing").sum()),
        })
    sources.append(sales_src)
    sources.append({"source": "bank_mt940", "kind": "bank", "rows": int(len(bank)) if bank is not None else 0,
                    "duplicates": bank_dups, "files": int(bank["source_file"].nunique()) if bank is not None and len(bank) else 0,
                    "missing_files": sorted(d.isoformat() for d in bank_missing),
                    "last_file": bank_last.isoformat() if bank_last else None, "late_files": []})
    res.sources = sources
    timing["total_s"] = round(time.perf_counter() - t0, 2)
    res.notes.append(f"timing {timing}")
    return res.check()


def _fmt(v) -> str:
    return "n/a" if v is None or pd.isna(v) else f"₹{v:,.2f}"


def _detail(r) -> str:
    st_, reason, prov = r.status, r.reason, r.provider
    if pd.isna(r.sale_amount):
        return f"Return lines only in sales_report (sale before the window); {prov} refund {_fmt(r.refund_gross)}."
    if st_ == "closed":
        return (f"{prov} captured {_fmt(r.gross)} (expected {_fmt(r.expected_gross)}), fee {_fmt(r.fee_tax)}, "
                f"settlement credited at the bank.")
    msg = {
        "awaiting_settlement": f"{prov} capture {_fmt(r.expected_gross)}: settlement not due until {r.settle_due}.",
        "settlement_file_missing": f"{prov} capture {_fmt(r.expected_gross)} due to settle on {r.settle_due}, "
                                   f"but the {prov} file for that day never arrived.",
        "awaiting_bank_credit": f"{prov} settled {_fmt(r.gross)}; bank credit not due until {r.bank_due}.",
        "bank_statement_missing": f"{prov} settled {_fmt(r.gross)}; the bank statement for the credit day "
                                  f"(by {r.bank_due}) is missing.",
        "refund_requested": "Refund requested in OMS with no outcome yet.",
        "refund_settlement_file_missing": f"Refund completed in OMS; the {prov} file that should carry it never arrived.",
        "amount_mismatch": f"Expected capture {_fmt(r.expected_gross)} but {prov} captured {_fmt(r.gross)} "
                           f"(diff {_fmt((r.gross or 0) - (r.expected_gross or 0))}).",
        "duplicate_settlement": f"{prov} settled the same transaction more than once (gross {_fmt(r.gross)}).",
        "fee_above_contract": f"{prov} charged {_fmt(r.fee_tax)} fee incl. tax, above the contract rate.",
        "bank_credit_short": f"The bank line for the {prov} settlement holding this order does not equal the sum of its nets.",
        "settled_no_bank_credit": f"{prov} settled {_fmt(r.gross)} but no bank line by {r.bank_due}.",
        "no_settlement_after_cycle": f"{prov} capture {_fmt(r.expected_gross)} not settled by {r.settle_due} "
                                     f"(contract cycle) although the {prov} file for that day arrived.",
        "refund_without_return": f"{prov} refunded {_fmt(r.refund_gross)} but sales_report shows returns of {_fmt(r.return_amount)}.",
        "refund_failed": "Refund failed in OMS: the customer has not been refunded.",
        "refund_not_in_settlement": f"Refund completed in OMS but no {prov} refund row carries it.",
    }
    return msg.get(reason, reason)


def _iso(d) -> str:
    return d.isoformat() if d is not None and not pd.isna(d) else ""


def _hops(o: pd.DataFrame, st: pd.DataFrame, orph: pd.DataFrame, snapshot: date) -> pd.DataFrame:
    parts = []
    # sale hop
    parts.append(pd.DataFrame({
        "order_id": o["order_id"].astype(str), "stage": "sale", "source": "sales_report",
        "ref": o["order_id"].astype(str), "date": o["day"].map(_iso), "amount": o["expected_gross"],
        "status": np.where(o["sale_amount"].isna(), "missing", "ok"), "file": o["sale_file"].fillna(""),
        "detail": [f"{int(n) if not pd.isna(n) else 0} sale lines, {ch}; store credit {sc:,.2f}; returns {ra:,.2f}"
                   for n, ch, sc, ra in zip(o["lines"], o["channel_raw"].fillna(""), o["store_credit"].fillna(0), o["return_amount"].fillna(0))],
    }))
    # oms payment hop
    om = o[o["oms_provider"].notna()]
    parts.append(pd.DataFrame({
        "order_id": om["order_id"].astype(str), "stage": "payment", "source": "oms",
        "ref": om["oms_provider"] + ":" + om["oms_mode"].fillna(""), "date": om["day"].map(_iso),
        "amount": om["oms_amount"],
        "status": "ok", "file": "oms/payment", "detail": "OMS payment status " + om["oms_status"].fillna(""),
    }))
    # settlement hops
    s = st.copy()
    s_status = np.select(
        [s["dup_rank"] > 0, s["fee_over"], s["short_row"]],
        ["duplicate", "mismatch", "mismatch"], default="ok")
    parts.append(pd.DataFrame({
        "order_id": s["order_id"].astype(str), "stage": "settlement", "source": s["provider"],
        "ref": s["txn_id"].astype(str), "date": s["settlement_date"].map(_iso),
        "amount": np.where(s["type"] == "refund", -s["gross"], s["gross"]), "status": s_status, "file": s["file"],
        "detail": [f"{t} {sid}; fee {f:,.2f} + tax {x:,.2f} (contract {ef:,.2f} + {et:,.2f}); net {n:,.2f}"
                   for t, sid, f, x, ef, et, n in zip(s["type"], s["settlement_id"].fillna(""), s["fee"].fillna(0),
                                                       s["tax"].fillna(0), s["exp_fee"].fillna(0), s["exp_tax"].fillna(0), s["net"].fillna(0))],
    }))
    # bank hop, one per (order, bank key)
    b = s.drop_duplicates(["order_id", "provider", "bank_key"])
    bstat = b["gstatus"].map({"ok": "ok", "short": "mismatch", "missing": "missing", "pending": "pending",
                              "stmt_missing": "pending"}).fillna("missing")
    parts.append(pd.DataFrame({
        "order_id": b["order_id"].astype(str), "stage": "bank", "source": "bank",
        "ref": b["bank_key"].astype(str), "date": [_iso(v) if not pd.isna(v) else _iso(d) for v, d in zip(b["value_date"], b["bank_due"])],
        "amount": b["bank_amount"], "status": bstat.values, "file": b["bank_file"].fillna(""),
        "detail": [f"bank line pays {int(n)} txns, settlement nets sum {ns:,.2f}, bank {_fmt(ba)}"
                   + ("" if not isinstance(due, date) or g != "pending" else f", due {due}")
                   for n, ns, ba, g, due in zip(b["txns"].fillna(0), b["net_sum"].fillna(0), b["bank_amount"], b["gstatus"], b["bank_due"])],
    }))
    # missing settlement hop for unsettled orders
    un = o[o["unsettled"]]
    parts.append(pd.DataFrame({
        "order_id": un["order_id"].astype(str), "stage": "settlement", "source": un["provider"],
        "ref": "", "date": un["settle_due"].map(_iso), "amount": np.nan,
        "status": np.where(un["settle_due"].map(lambda d: d is not None and snapshot > d), "missing", "pending"),
        "file": "", "detail": np.where(un["n_pay"] > 0, "split payment leg not settled", "no settlement row")
        + "; due by contract cycle T+" + un["cycle"].astype(int).astype(str),
    }))
    return pd.concat([p for p in parts if len(p)], ignore_index=True)


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    import argparse

    from ledgeclose import mt940

    ap = argparse.ArgumentParser(description="Gateway leg of the order-to-cash close")
    ap.add_argument("pack", nargs="?", default="data/close/lenskart-0-day-close-2026-07-to-2026-12")
    ap.add_argument("--snapshot", default="2027-01-31")
    ap.add_argument("--out", default="out/cash")
    a = ap.parse_args(argv)
    pack = Path(a.pack)
    t0 = time.perf_counter()
    bank = pd.DataFrame(list(mt940.rows(mt940.parse_dir(pack / "bank" / "mt940"))))
    res = reconcile(pack, date.fromisoformat(a.snapshot), bank)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    res.orders.to_csv(out / "gateway_orders.csv", index=False)
    res.hops.to_csv(out / "gateway_hops.csv", index=False)
    o = res.orders
    print(f"{len(o)} orders in {time.perf_counter() - t0:.1f}s -> {out}/gateway_orders.csv, gateway_hops.csv")
    print(o.groupby(["source", "status"]).size().unstack(fill_value=0).to_string())
    print(o[o.status != "closed"].groupby(["source", "reason"]).size().unstack(fill_value=0).to_string())
    for n in res.notes:
        print("note:", n)
    for s in res.sources:
        print("source:", {k: (v if not isinstance(v, list) else (len(v), v[:5])) for k, v in s.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
