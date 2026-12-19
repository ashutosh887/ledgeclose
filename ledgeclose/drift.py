"""Drift breaker: compares this run with the history of earlier runs kept in persistent memory, before any
money moves, and switches the run to safe mode when it looks wrong. In safe mode nothing is auto-paid: every
invoice that would have been paid becomes an ask (reason drift_safe_mode) through the existing Cedar rule
risk_needs_signoff, so only a controller's signature lifts it and both policy engines still decide.

Signals (thresholds in rules.json; the factory may not change them):
  hold_rate          this run's hold rate vs the mean of earlier runs, in percentage points
  bank_change_share  share of invoices whose vendor (master or invoice) account is not one the vendor was paid to
  median_ratio       this run's median invoice amount vs the mean of earlier medians (either direction)
  manual             LEDGECLOSE_SAFE_MODE=1: an operator's kill switch (e.g. when the wrong-payment alarm fires)
With no history there is nothing to compare, so only the manual switch can trip it.
"""
from __future__ import annotations

import os
import statistics

from .records import num
from .rules import RULES

HOLD_RATE_PP = float(RULES["DRIFT_HOLD_RATE_PP"])
BANK_CHANGE_SHARE = float(RULES["DRIFT_BANK_CHANGE_SHARE"])
MEDIAN_RATIO = float(RULES["DRIFT_MEDIAN_RATIO"])
HISTORY_RUNS = int(RULES["DRIFT_HISTORY_RUNS"])


def manual() -> bool:
    return os.environ.get("LEDGECLOSE_SAFE_MODE", "").strip().lower() in {"1", "true", "yes"}


def _acct(s) -> str:
    return "".join(ch for ch in str(s or "") if ch.isalnum()).upper()


def pre_signals(invoices: list[dict], c, mem, with_history: bool) -> dict:
    """Signals readable from the input and memory alone, before any check runs."""
    amts = [a for a in (num(i.get("total_amount")) for i in invoices) if a]
    out = {"invoices": len(invoices), "median_amount": round(statistics.median(amts), 2) if amts else 0.0}
    if not with_history:
        return out
    paid: dict[str, set[str]] = {}
    seen = changed = 0
    for inv in invoices:
        vid = inv.get("vendor_id", "")
        if vid not in paid:
            paid[vid] = {_acct(a.get("bank_account")) for a in mem.vendor_history(vid).get("accounts_paid", []) if (a.get("times") or 0) > 0}
        if not paid[vid]:
            continue  # a vendor never paid before has no account to drift from
        seen += 1
        master = _acct((c.node("vendor", vid) or {}).get("bank_account"))
        on_inv = _acct(inv.get("bank_account"))
        if (master and master not in paid[vid]) or (on_inv and on_inv not in paid[vid]):
            changed += 1
    out["vendors_with_history_invoices"] = seen
    out["bank_change_share"] = round(changed / seen, 4) if seen else 0.0
    return out


def evaluate(history: list[dict], pre: dict, hold_rate: float) -> dict:
    hist = history[:HISTORY_RUNS]
    sig: dict = {"hold_rate": round(hold_rate, 4), "median_amount": pre.get("median_amount", 0.0),
                 "bank_change_share": pre.get("bank_change_share", 0.0),
                 "thresholds": {"hold_rate_pp": HOLD_RATE_PP, "bank_change_share": BANK_CHANGE_SHARE, "median_ratio": MEDIAN_RATIO}}
    reasons = []
    if manual():
        reasons.append("manual_kill_switch")
    if hist:
        h_hold = statistics.mean(float(h.get("hold_rate", 0)) for h in hist)
        meds = [float(h.get("median_amount", 0)) for h in hist if float(h.get("median_amount", 0)) > 0]
        h_med = statistics.mean(meds) if meds else 0.0
        sig["history_hold_rate"] = round(h_hold, 4)
        sig["history_median_amount"] = round(h_med, 2)
        sig["hold_rate_delta_pp"] = round(abs(hold_rate - h_hold) * 100, 2)
        if sig["hold_rate_delta_pp"] > HOLD_RATE_PP:
            reasons.append("hold_rate_shift")
        if sig["bank_change_share"] > BANK_CHANGE_SHARE:
            reasons.append("bank_account_drift")
        m = pre.get("median_amount", 0.0)
        if h_med and m:
            sig["median_ratio"] = round(max(m / h_med, h_med / m), 3)
            if sig["median_ratio"] > MEDIAN_RATIO:
                reasons.append("amount_scale_shift")
    return {"checked": True, "history_runs": len(hist), "signals": sig, "safe_mode": bool(reasons), "reasons": reasons}


def explain(dr: dict) -> str:
    s = dr["signals"]
    parts = {"manual_kill_switch": "an operator switched on safe mode",
             "hold_rate_shift": f"hold rate {s.get('hold_rate', 0):.0%} against {s.get('history_hold_rate', 0):.0%} in earlier runs",
             "bank_account_drift": f"{s.get('bank_change_share', 0):.0%} of invoices name an account their vendor was never paid to",
             "amount_scale_shift": f"median invoice amount moved {s.get('median_ratio', 0)}x"}
    return "drift breaker: " + "; ".join(parts[r] for r in dr["reasons"]) + "; no auto-pay this run"
