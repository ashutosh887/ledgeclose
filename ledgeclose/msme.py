"""MSME 45-day payment clock (MSMED Act sections 15 and 16, Income Tax Act section 43B(h)).

Acts only when vendors.csv carries an msme_udyam column with a value for the vendor. Optional credit_days is
the agreed credit period. Due date = acceptance date + min(credit_days, MSME_MAX_DAYS); with no agreed period
the Act's default (MSME_DEFAULT_DAYS, 15) applies. Acceptance date = the latest goods receipt on the PO, or
the invoice date when there is none.

The clock never changes pay versus hold. It ranks the sign-off queue (fewest days left first) and, at close,
reports what is past due: dues whose tax deduction is lost under 43B(h) if still unpaid at the year end, and
the interest owed to the supplier under section 16 (3x the RBI bank rate, compounded monthly), in integer paise.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from .records import Close, num
from .rules import RULES

MAX_DAYS = int(RULES.get("MSME_MAX_DAYS", 45))
DEFAULT_DAYS = int(RULES.get("MSME_DEFAULT_DAYS", 15))
BANK_RATE = Decimal(str(RULES.get("RBI_BANK_RATE", 0.065)))
MULTIPLE = Decimal(str(RULES.get("MSME_INTEREST_MULTIPLE", 3)))


def _date(s) -> date | None:
    try:
        return date.fromisoformat(str(s).strip()[:10])
    except ValueError:
        return None


def active(c: Close) -> bool:
    v = c.tables.get("vendors")
    return v is not None and "msme_udyam" in v.columns and bool((v["msme_udyam"].astype(str).str.strip() != "").any())


def acceptance_date(c: Close, inv: dict) -> date | None:
    got = [d for g in c.neighbours("po", inv.get("po_id", ""), "received") if (d := _date(g.get("received_date")))]
    return max(got) if got else _date(inv.get("invoice_date"))


def clock(c: Close, inv: dict, as_of: date) -> dict | None:
    """None for a vendor that is not MSME-registered; else the due date and days left at as_of."""
    v = c.node("vendor", inv.get("vendor_id", "")) or {}
    if not str(v.get("msme_udyam", "")).strip():
        return None
    acc = acceptance_date(c, inv)
    if acc is None:
        return {"udyam": v["msme_udyam"], "acceptance_date": None, "due_date": None, "days_left": None}
    cd = num(v.get("credit_days"))
    days = min(int(cd), MAX_DAYS) if cd is not None and cd >= 0 else DEFAULT_DAYS
    due = acc + timedelta(days=days)
    return {"udyam": v["msme_udyam"], "acceptance_date": acc.isoformat(), "credit_days": days, "due_date": due.isoformat(),
            "days_left": (due - as_of).days}


def interest_paise(principal_paise: int, days_overdue: int) -> int:
    """Section 16: compound interest with monthly rests at MULTIPLE x bank rate. Whole 30-day months compound;
    the remaining days accrue simple interest on the compounded balance."""
    if days_overdue <= 0 or principal_paise <= 0:
        return 0
    m = BANK_RATE * MULTIPLE / 12
    months, rest = divmod(days_overdue, 30)
    bal = Decimal(principal_paise) * (1 + m) ** months * (1 + m * Decimal(rest) / 30)
    return int((bal - Decimal(principal_paise)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def exposure(c: Close, invoices: list[dict], decisions: list[dict], clocks: dict[str, dict], as_of: date) -> dict:
    """Past-due MSME dues at close. Unpaid (hold or ask in this run): the tax deduction is lost under 43B(h)
    unless paid before the year end. Interest is owed on every past-due invoice, paid now or not."""
    dec = {d["invoice_id"]: d["decision"] for d in decisions if d}
    by_id = {i.get("invoice_id"): i for i in invoices}
    out = {"as_of": as_of.isoformat(), "msme_invoices": len(clocks), "past_due": 0, "past_due_paid_now": 0,
           "unpaid_past_due": 0, "unpaid_past_due_paise": 0, "deduction_at_risk_paise": 0, "interest_paise": 0,
           "due_within_7_days": 0, "interest_rate_pa": float(BANK_RATE * MULTIPLE)}
    for iid, k in clocks.items():
        dl = k.get("days_left")
        if dl is None:
            continue
        if 0 <= dl <= 7 and dec.get(iid) != "pay":
            out["due_within_7_days"] += 1
        if dl >= 0:
            continue
        inv = by_id.get(iid, {})
        total = int(round((num(inv.get("total_amount")) or 0.0) * 100))
        out["past_due"] += 1
        out["interest_paise"] += interest_paise(total, -dl)
        if dec.get(iid) == "pay":
            out["past_due_paid_now"] += 1
        else:
            out["unpaid_past_due"] += 1
            out["unpaid_past_due_paise"] += total
            out["deduction_at_risk_paise"] += int(round((num(inv.get("taxable_amount")) or 0.0) * 100))
    return out
