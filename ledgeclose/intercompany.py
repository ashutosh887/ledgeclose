"""Intercompany reconciliation and elimination.

Each ref should carry one receivable row (the creditor company) and one payable
row (the debtor company). Pairs that agree within tolerance are eliminated with a
journal entry; everything else is held as an exception with a one-line reason.

All money is handled as integer paise; floats appear only in output fields for
display.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import pandas as pd

ACCT_RECEIVABLE = "Intercompany receivable"
ACCT_PAYABLE = "Intercompany payable"
ACCT_ROUNDING = "Intercompany rounding difference"

_STRIP = re.compile(r"(₹|rs\.?|inr|,|\s)", re.IGNORECASE)


def to_paise(value) -> int | None:
    """Parse an amount (number or text like '₹1,20,000.50') into integer paise. None if unusable."""
    if value is None:
        return None
    if isinstance(value, float) and value != value:  # NaN
        return None
    text = _STRIP.sub("", str(value))
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    if not text:
        return None
    try:
        d = Decimal(text)
    except InvalidOperation:
        return None
    if not d.is_finite():
        return None
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def fmt_inr(paise: int) -> str:
    """Indian digit grouping: 120000 rupees -> '1,20,000'; paise shown only when non-zero."""
    sign = "-" if paise < 0 else ""
    paise = abs(paise)
    rupees, p = divmod(paise, 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups + [tail])
    return f"{sign}{s}.{p:02d}" if p else f"{sign}{s}"


def _rupees(paise: int) -> float:
    return float(Decimal(paise) / 100)


def _clean(v) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return ""
    return str(v).strip()


def reconcile(ic: pd.DataFrame, tolerance: float = 1.0) -> dict:
    tol_paise = to_paise(tolerance) or 0
    exceptions: list[dict] = []
    pairs: list[dict] = []
    eliminations: list[dict] = []

    # 1. normalise rows; row-level defects send the whole ref to exceptions
    rows: list[dict] = []
    for i, r in enumerate(ic.to_dict("records")):
        rows.append({
            "entry_id": _clean(r.get("entry_id")) or f"row{i + 1}",
            "company": _clean(r.get("company_id")).upper(),
            "counterparty": _clean(r.get("counterparty_id")).upper(),
            "side": _clean(r.get("side")).lower(),
            "raw_amount": _clean(r.get("amount")),
            "paise": to_paise(r.get("amount")),
            "ref": _clean(r.get("ref")),
        })

    defects: dict[str, list[str]] = defaultdict(list)
    seen: dict[str, dict] = {}
    kept: list[dict] = []
    for row in rows:
        key = row["ref"] or f"(no ref: {row['entry_id']})"
        row["ref"] = key
        eid = row["entry_id"]
        sig = (row["company"], row["counterparty"], row["side"], row["paise"], row["ref"])
        if eid in seen:
            prev = seen[eid]
            prev_sig = (prev["company"], prev["counterparty"], prev["side"], prev["paise"], prev["ref"])
            if sig == prev_sig:
                defects[key].append(f"entry {eid} booked twice (identical copy)")
            else:
                defects[key].append(f"entry id {eid} used twice with different details")
                if prev["ref"] != key:
                    defects[prev["ref"]].append(f"entry id {eid} used twice with different details")
            continue
        seen[eid] = row
        if not row["ref"] or row["ref"].startswith("(no ref"):
            defects[key].append(f"entry {eid} has no ref")
        if not row["company"]:
            defects[key].append(f"entry {eid} has no company")
        if not row["counterparty"]:
            defects[key].append(f"{row['company'] or eid} entry {eid} has no counterparty")
        if row["company"] and row["company"] == row["counterparty"]:
            defects[key].append(f"{row['company']} books entry {eid} against itself")
        if row["side"] not in ("receivable", "payable"):
            defects[key].append(f"entry {eid} side '{row['side']}' is not receivable or payable")
        if row["paise"] is None:
            defects[key].append(f"entry {eid} amount '{row['raw_amount']}' is not a number")
        elif row["paise"] <= 0:
            defects[key].append(f"entry {eid} amount {fmt_inr(row['paise'])} is not positive")
        kept.append(row)

    by_ref: dict[str, list[dict]] = defaultdict(list)
    for row in kept:
        by_ref[row["ref"]].append(row)
    for ref in defects:
        by_ref.setdefault(ref, [])

    # 2. pair each ref
    for ref in sorted(by_ref):
        group = by_ref[ref]
        recs = [r for r in group if r["side"] == "receivable"]
        pays = [r for r in group if r["side"] == "payable"]
        rec = recs[0] if len(recs) == 1 else None
        pay = pays[0] if len(pays) == 1 else None
        creditor = (rec or {}).get("company") or (pay or {}).get("counterparty") or ""
        debtor = (pay or {}).get("company") or (rec or {}).get("counterparty") or ""
        r_amt = rec["paise"] if rec and rec["paise"] is not None else None
        p_amt = pay["paise"] if pay and pay["paise"] is not None else None
        diff = (r_amt - p_amt) if (r_amt is not None and p_amt is not None) else None
        entries = [r["entry_id"] for r in group]

        reasons = list(defects.get(ref, []))
        status = None
        if len(recs) > 1:
            reasons.append(f"{len(recs)} receivable rows under one ref")
        if len(pays) > 1:
            reasons.append(f"{len(pays)} payable rows under one ref")
        if not reasons and (not recs or not pays):
            status = "one_sided"
            if recs:
                reasons.append(
                    f"{creditor} books {fmt_inr(r_amt)} receivable from {debtor}; "
                    f"{debtor} books no payable: hold elimination, ask {debtor} to confirm")
            elif pays:
                reasons.append(
                    f"{debtor} books {fmt_inr(p_amt)} payable to {creditor}; "
                    f"{creditor} books no receivable: hold elimination, ask {creditor} to confirm")
            else:
                reasons.append("no usable rows under this ref")
        if not reasons and rec and pay:
            if rec["counterparty"] != pay["company"] or pay["counterparty"] != rec["company"]:
                reasons.append(
                    f"{rec['company']} books receivable from {rec['counterparty']} but "
                    f"{pay['company']} books payable to {pay['counterparty']}: companies disagree, hold elimination")
            elif abs(diff) > tol_paise:
                reasons.append(
                    f"{creditor} books {fmt_inr(r_amt)} receivable from {debtor}; {debtor} books "
                    f"{fmt_inr(p_amt)} payable: {fmt_inr(abs(diff))} difference, hold elimination")

        if reasons:
            if status is None:
                status = "one_sided" if (not recs or not pays) and not defects.get(ref) else "mismatch"
            exceptions.append({
                "ref": ref, "status": status, "creditor": creditor, "debtor": debtor,
                "entries": entries, "reason": "; ".join(reasons),
                "receivable": None if r_amt is None else _rupees(r_amt),
                "payable": None if p_amt is None else _rupees(p_amt),
            })
        else:
            status = "matched"
            lines = [
                {"company": debtor, "account": ACCT_PAYABLE, "counterparty": creditor,
                 "debit_paise": p_amt, "credit_paise": 0},
                {"company": creditor, "account": ACCT_RECEIVABLE, "counterparty": debtor,
                 "debit_paise": 0, "credit_paise": r_amt},
            ]
            if diff:  # within tolerance: book the residue so the entry still balances
                lines.append({"company": creditor, "account": ACCT_ROUNDING, "counterparty": debtor,
                              "debit_paise": diff if diff > 0 else 0,
                              "credit_paise": -diff if diff < 0 else 0})
            for ln in lines:
                ln["debit"] = _rupees(ln["debit_paise"])
                ln["credit"] = _rupees(ln["credit_paise"])
            eliminations.append({
                "ref": ref, "memo": f"Eliminate intercompany balance {ref} ({debtor} owes {creditor})",
                "creditor": creditor, "debtor": debtor,
                "amount": _rupees(r_amt), "amount_paise": r_amt, "lines": lines,
            })

        pairs.append({
            "ref": ref, "creditor": creditor, "debtor": debtor,
            "receivable": None if r_amt is None else _rupees(r_amt),
            "payable": None if p_amt is None else _rupees(p_amt),
            "diff": None if diff is None else _rupees(diff),
            "status": status,
        })

    # 3. post: book balances minus eliminations, per company / account / counterparty
    ledger: dict[tuple, int] = defaultdict(int)  # +debit / -credit
    matched_refs = {e["ref"] for e in eliminations}
    ref_rows = {ref: by_ref[ref] for ref in matched_refs}
    for ref, group in ref_rows.items():
        for r in group:
            acct = ACCT_RECEIVABLE if r["side"] == "receivable" else ACCT_PAYABLE
            sign = 1 if r["side"] == "receivable" else -1
            ledger[(ref, r["company"], acct)] += sign * r["paise"]
    total_dr = total_cr = 0
    for e in eliminations:
        for ln in e["lines"]:
            total_dr += ln["debit_paise"]
            total_cr += ln["credit_paise"]
            if ln["account"] != ACCT_ROUNDING:
                ledger[(e["ref"], ln["company"], ln["account"])] += ln["debit_paise"] - ln["credit_paise"]
    matched_net_zero = all(v == 0 for v in ledger.values())
    entries_balance = all(
        sum(ln["debit_paise"] for ln in e["lines"]) == sum(ln["credit_paise"] for ln in e["lines"])
        for e in eliminations)

    # 4. net per unordered company pair, after eliminations
    net: dict[tuple, dict] = {}
    for p in pairs:
        a, b = p["creditor"], p["debtor"]
        if not a or not b:
            continue
        key = tuple(sorted((a, b)))
        d = net.setdefault(key, {"eliminated": 0, "open_rec": 0, "open_pay": 0, "open_refs": []})
        sign = 1 if a == key[0] else -1  # + means key[0] is owed by key[1]
        if p["status"] == "matched":
            d["eliminated"] += next(e["amount_paise"] for e in eliminations if e["ref"] == p["ref"])
            continue
        d["open_refs"].append(p["ref"])
        group = by_ref.get(p["ref"], [])
        for r in group:
            if r["paise"] is None or r["side"] not in ("receivable", "payable"):
                continue
            if r["side"] == "receivable":
                d["open_rec"] += sign * r["paise"]
            else:
                d["open_pay"] += sign * r["paise"]
    net_by_pair = []
    for (a, b), d in sorted(net.items()):
        net_by_pair.append({
            "pair": f"{a}|{b}", "company_a": a, "company_b": b,
            "eliminated": _rupees(d["eliminated"]),
            # signed toward company_a: + means company_a is owed by company_b
            "open_receivable": _rupees(d["open_rec"]),
            "open_payable": _rupees(d["open_pay"]),
            "net_difference": _rupees(d["open_rec"] - d["open_pay"]),
            "open_refs": d["open_refs"],
        })

    counts = defaultdict(int)
    for p in pairs:
        counts[p["status"]] += 1
    return {
        "pairs": pairs,
        "eliminations": eliminations,
        "exceptions": exceptions,
        "net_by_pair": net_by_pair,
        "balanced": bool(total_dr == total_cr and entries_balance and matched_net_zero),
        "totals": {"debit_paise": total_dr, "credit_paise": total_cr},
        "counts": dict(counts),
    }
