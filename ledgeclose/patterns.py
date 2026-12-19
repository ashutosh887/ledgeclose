"""Cross-vendor fraud patterns over the whole close.

The per-invoice skills read one invoice's neighbourhood. These checks read the whole graph once per run,
before the invoice loop, and return findings keyed by invoice id:

- shared_bank_account: one bank account (canonical digits) on file for two or more vendors (vendor master
  or bank-change request), or an invoice asking to be paid into another vendor's account. A fake vendor pointed at an employee's or another
  vendor's account looks like this. Every invoice that would pay into that account is flagged.
- split_invoices: one vendor billing one company 2+ invoices within SPLIT_WINDOW_DAYS, each under the
  auto-pay limit, summing over it, on 2+ distinct POs for the same item raised within the same window. Splitting a bill to
  stay under the sign-off tier looks like this.
- new_vendor_fast_payment: a vendor first seen well inside the data window (no earlier PO, receipt,
  invoice or bank-change request in the data) whose first invoice lands within FAST_DAYS of its first PO.

These are risk signals, not proof. ledgeclose/risk.py decides what each one does to the decision.
Run `python -m ledgeclose.patterns data/standin data/hard` to see how many invoices each pattern touches
and how those invoices are labelled (the false-alarm cost).
"""
from __future__ import annotations

import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import networkx as nx

from .records import Close, load, num
from .skills import Finding

SPLIT_WINDOW_DAYS = 7
FAST_DAYS = 7
# A vendor counts as new only if it first appears at least this many days after the data window opens:
# a vendor seen in the first weeks of the extract may have history before the extract began.
NEW_VENDOR_LOOKBACK_DAYS = 30
MIN_ACCOUNT_DIGITS = 6     # shorter "accounts" are blanks or junk, not a shared payee


def _auto_pay_limit() -> float:
    from . import pipeline  # late import: pipeline imports this module
    return float(pipeline.AUTO_PAY_LIMIT)


def _date(s) -> date | None:
    s = (s or "").strip() if isinstance(s, str) else ""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def _money(x: float) -> str:
    return f"₹{x:,.0f}"


def _payee_graph(c: Close) -> nx.Graph:
    """Local graph vendor -- account -- invoice. A copy: the close's own graph is not touched.
    Vendor-account edges come from master data only (vendor master, bank-change requests); invoice edges
    record which invoices pay into an account."""
    h = nx.Graph()
    for n, d in c.g.nodes(data=True):
        k = d.get("kind")
        if k == "vendor" and len(d.get("bank_account", "")) >= MIN_ACCOUNT_DIGITS:
            h.add_edge(n, f"account:{d['bank_account']}", via="master")
        elif k == "bank_change" and d.get("vendor_id") and len(d.get("new_bank_account", "")) >= MIN_ACCOUNT_DIGITS:
            h.add_edge(f"vendor:{d['vendor_id']}", f"account:{d['new_bank_account']}", via="bank_change")
        elif k == "invoice" and len(d.get("bank_account", "")) >= MIN_ACCOUNT_DIGITS:
            h.add_edge(n, f"account:{d['bank_account']}", via="pays_into")
    return h


def shared_bank_account(c: Close) -> dict[str, list[Finding]]:
    """Two kinds of hit.
    master: two vendors' master data (master account or a bank-change request) name the same account. Every
      invoice that would pay into it is flagged, because each one matches its own master and check_bank passes.
    invoice: an invoice from vendor A carries an account that vendor B's master data names. Only A's invoice
      is flagged: B's own invoices to B's own account are not suspicious on that evidence alone."""
    h = _payee_graph(c)
    owners: dict[str, list[str]] = {}
    for a in (n for n in h if n.startswith("account:")):
        vs = sorted({v.split(":", 1)[1] for v in h.neighbors(a) if v.startswith("vendor:")})
        if vs:
            owners[a.split(":", 1)[1]] = vs
    out: dict[str, list[Finding]] = defaultdict(list)
    for inv in c.tables["invoices"].to_dict("records"):
        vid = inv.get("vendor_id", "")
        master = (c.node("vendor", vid) or {}).get("bank_account", "")
        for acct in sorted({inv.get("bank_account", ""), master} - {""}):
            vs = owners.get(acct, [])
            kind = "master" if len(vs) >= 2 else ("invoice" if vs and vid not in vs and acct == inv.get("bank_account") else None)
            if not kind:
                continue
            allv = sorted(set(vs) | {vid})
            invs = sorted(i.split(":", 1)[1] for i in h.neighbors(f"account:{acct}") if i.startswith("invoice:"))
            detail = (f"account ending {acct[-4:]} is on file for {len(vs)} vendors ({', '.join(vs)}); {len(invs)} invoice(s) pay into it"
                      if kind == "master" else
                      f"{vid}'s invoice asks for account ending {acct[-4:]}, which is on file for {', '.join(vs)}")
            out[inv["invoice_id"]].append(Finding("pattern_shared_bank_account", False, "shared_bank_account", detail,
                                                  {"bank_account_last4": acct[-4:], "vendors": allv, "invoices": invs, "source": kind}))
    return dict(out)


def split_invoices(c: Close, limit: float | None = None) -> dict[str, list[Finding]]:
    limit = _auto_pay_limit() if limit is None else limit
    # one purchase cut into pieces: same vendor, same company, same item on the PO
    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for inv in c.tables["invoices"].to_dict("records"):
        po = c.node("po", inv.get("po_id", ""))
        tot, d = num(inv.get("total_amount")), _date(inv.get("invoice_date"))
        pd_ = _date(po.get("po_date")) if po else None
        if po and tot is not None and 0 < tot < limit and d and pd_:
            groups[(inv.get("vendor_id", ""), inv.get("company_id", ""), po.get("item", "").strip().lower())].append({**inv, "_tot": tot, "_d": d, "_pd": pd_})
    out: dict[str, list[Finding]] = defaultdict(list)
    win = timedelta(days=SPLIT_WINDOW_DAYS)
    for (vid, cid, item), rows in groups.items():
        if len(rows) < 2:
            continue
        rows.sort(key=lambda r: (r["_d"], r["invoice_id"]))
        flagged: dict[str, tuple] = {}
        for i, a in enumerate(rows):
            # invoices dated within the window from this one, on POs raised within the window of this one's PO
            w = [r for r in rows[i:] if r["_d"] - a["_d"] <= win and abs(r["_pd"] - a["_pd"]) <= win]
            # one bill per (invoice number, PO): a copy of the same bill is a duplicate, not a split
            seen, uniq = set(), []
            for r in w:
                key = (r.get("invoice_no", "").upper().replace(" ", ""), r["po_id"])
                if key not in seen:
                    seen.add(key); uniq.append(r)
            pos = {r["po_id"] for r in uniq}
            total = sum(r["_tot"] for r in uniq)
            if len(uniq) >= 2 and len(pos) >= 2 and total > limit:
                ids = tuple(r["invoice_id"] for r in uniq)
                for r in uniq:
                    if r["invoice_id"] not in flagged or len(ids) > len(flagged[r["invoice_id"]][0]):
                        flagged[r["invoice_id"]] = (ids, total, sorted(pos), uniq[0]["_d"], uniq[-1]["_d"])
        for iid, (ids, total, pos, d0, d1) in flagged.items():
            out[iid].append(Finding(
                "pattern_split_invoices", False, "split_invoices",
                f"{vid} billed {cid} {len(ids)} invoices between {d0} and {d1}, each under the {_money(limit)} auto-pay limit, "
                f"together {_money(total)}, on POs {', '.join(pos)} for the same item ({item}) raised within {SPLIT_WINDOW_DAYS} days",
                {"vendor_id": vid, "company_id": cid, "item": item, "invoices": list(ids), "pos": pos, "sum": round(total, 2)}))
    return dict(out)


def new_vendor_fast_payment(c: Close) -> dict[str, list[Finding]]:
    first: dict[str, date] = {}          # first date anything about the vendor appears
    first_po: dict[str, date] = {}
    first_inv: dict[str, date] = {}

    def seen(vid: str, d: date | None, book: dict[str, date] | None = None) -> None:
        if not vid or not d:
            return
        first[vid] = min(first.get(vid, d), d)
        if book is not None:
            book[vid] = min(book.get(vid, d), d)

    po_dates = []
    for po in c.tables["pos"].to_dict("records"):
        d = _date(po.get("po_date")); seen(po.get("vendor_id", ""), d, first_po)
        if d:
            po_dates.append(d)
    for g in c.tables["grns"].to_dict("records"):
        po = c.node("po", g.get("po_id", ""))
        if po:
            seen(po.get("vendor_id", ""), _date(g.get("received_date")))
    for inv in c.tables["invoices"].to_dict("records"):
        seen(inv.get("vendor_id", ""), _date(inv.get("invoice_date")), first_inv)
    for b in c.tables["bank_changes"].to_dict("records"):
        seen(b.get("vendor_id", ""), _date(b.get("requested_at")))
    if not po_dates:
        return {}
    window_open = min(po_dates)
    out: dict[str, list[Finding]] = defaultdict(list)
    for inv in c.tables["invoices"].to_dict("records"):
        vid, d = inv.get("vendor_id", ""), _date(inv.get("invoice_date"))
        if vid not in first_po or vid not in first_inv or not d:
            continue
        p0, i0 = first_po[vid], first_inv[vid]
        is_new = first[vid] >= p0 and (p0 - window_open).days >= NEW_VENDOR_LOOKBACK_DAYS
        if is_new and 0 <= (i0 - p0).days <= FAST_DAYS and (d - p0).days <= FAST_DAYS:
            out[inv["invoice_id"]].append(Finding(
                "pattern_new_vendor_fast_payment", False, "new_vendor_fast_payment",
                f"{vid} first appears on {p0} ({(p0 - window_open).days} days into the data, no earlier history) "
                f"and invoices {(i0 - p0).days} day(s) after its first PO",
                {"vendor_id": vid, "first_po": str(p0), "first_invoice": str(i0), "invoices": [inv["invoice_id"]]}))
    return dict(out)


PATTERNS = (shared_bank_account, split_invoices, new_vendor_fast_payment)


def scan(c: Close) -> dict[str, list[Finding]]:
    """All patterns once over the close. invoice_id -> findings (ok=False). Invoices with no hit are absent."""
    out: dict[str, list[Finding]] = defaultdict(list)
    for p in PATTERNS:
        for iid, fs in p(c).items():
            out[iid].extend(fs)
    return dict(out)


def false_alarm_report(data: Path) -> dict:
    import pandas as pd
    c = load(data)
    hits = scan(c)
    lab = pd.read_csv(data / "labels.csv", dtype=str, keep_default_na=False).set_index("invoice_id")
    rep: dict = {"invoices": len(c.tables["invoices"])}
    for code in ("shared_bank_account", "split_invoices", "new_vendor_fast_payment"):
        ids = [i for i, fs in hits.items() if any(f.code == code for f in fs)]
        labs = [lab.loc[i, "expected_decision"] if i in lab.index else "?" for i in ids]
        rep[code] = {"touched": len(ids), "pay": labs.count("pay"), "hold": labs.count("hold"), "other": len(labs) - labs.count("pay") - labs.count("hold")}
    return rep


if __name__ == "__main__":
    import json
    for d in sys.argv[1:] or ["data/standin", "data/hard"]:
        print(d, json.dumps(false_alarm_report(Path(d))))
