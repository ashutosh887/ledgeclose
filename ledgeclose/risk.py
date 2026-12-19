"""Risk tiers: which clean-looking invoices still go to a human.

A risk signal is not proof of a problem. An invoice that passed every check but carries a signal goes to
"ask" (a controller signs); only proof goes to "hold". The one exception is shared_bank_account: two vendors
paid into one account is the fake-vendor pattern itself, so it holds.

The amount tier (above the auto-pay limit) lives in the Cedar guard and is not repeated here.
"""
from __future__ import annotations

from datetime import timedelta

from .patterns import _date
from .records import Close
from .skills import Finding

RECENT_BANK_CHANGE_DAYS = 30
HOLD_PATTERNS = {"shared_bank_account"}


def _first_payment_after_bank_change(inv: dict, c: Close, memory_history: dict | None) -> bool:
    """A verified bank change in the RECENT_BANK_CHANGE_DAYS before the invoice date, and this invoice is the
    first payment into the new account: no earlier payment to it in memory, and no earlier-dated invoice from
    the vendor (in this close) paying into it after the change. The controller confirms the first payment to
    a changed account (a call-back); later ones ride on that confirmation."""
    d = _date(inv.get("invoice_date"))
    vid = inv.get("vendor_id", "")
    vend = c.node("vendor", vid) or {}
    payee = {inv.get("bank_account", ""), vend.get("bank_account", "")} - {""}
    if not d:
        return False
    paid_before = {a.get("bank_account") for a in (memory_history or {}).get("accounts_paid", [])}
    for b in c.neighbours("vendor", vid, "requested"):
        bd, acct = _date(b.get("requested_at")), b.get("new_bank_account", "")
        if not (str(b.get("verified", "")).strip().lower() == "true" and bd and acct in payee
                and d - timedelta(days=RECENT_BANK_CHANGE_DAYS) <= bd <= d) or acct in paid_before:
            continue
        key = (d, inv.get("invoice_id", ""))
        earlier = [o for o in c.neighbours("vendor", vid, "issued")
                   if o.get("invoice_id") != inv.get("invoice_id") and _date(o.get("invoice_date"))
                   and bd <= _date(o["invoice_date"]) and (_date(o["invoice_date"]), o["invoice_id"]) < key
                   and acct in ({o.get("bank_account", ""), vend.get("bank_account", "")} - {""})]
        if not earlier:
            return True
    return False


def tier(inv: dict, c: Close, pattern_findings: list[Finding], memory_history: dict | None) -> tuple[str, list[str]]:
    """("auto", []) | ("ask", reasons) | ("hold", reasons). Reasons are short codes; hold dominates ask.

    memory_history: Memory.vendor_history(vendor_id) read at decision time (it includes payments recorded
    earlier in this run, since record_payment writes to the same connection). None means no payment
    history is available (fresh eval memory): the first-payment signal is then not raised, because without
    a ledger every vendor would look new and the signal would say nothing.
    """
    hold, ask = [], []
    for f in pattern_findings or []:
        if f.ok:
            continue
        code = f.code or f.skill.removeprefix("pattern_")
        (hold if code in HOLD_PATTERNS else ask).append(f"pattern_{code}")

    if memory_history is not None and not memory_history.get("accounts_paid"):
        ask.append("first_payment_to_vendor")

    if _first_payment_after_bank_change(inv, c, memory_history):
        ask.append("recent_verified_bank_change")

    hold, ask = list(dict.fromkeys(hold)), list(dict.fromkeys(ask))
    if hold:
        return "hold", hold + ask
    if ask:
        return "ask", ask
    return "auto", []
