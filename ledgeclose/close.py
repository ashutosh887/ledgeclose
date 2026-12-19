"""Full close: turn one run's decisions into each company's books, check they balance, and
write the controller's signed exception list.

Inputs are what pipeline.run already produced (decisions, exceptions, intercompany result,
run_meta) plus the loaded records. Outputs, all in `out`:
  accruals.csv          GRNI accruals (goods received, not invoiced), reversal on day 1 of next period
  ap_journal.csv        purchase entries (Dr expense + input GST, Cr AP) and payments (Dr AP, Cr bank)
  trial_balance.csv     per company: debits, credits, difference, balanced
  close_checklist.csv   per company close steps with done / open / blocked
  timeline.json         per company: when its last invoice was decided and when its books balanced
  exception_list.md     one page for the controller, ending in the SHA-256 of the run's outputs
  close_summary.json    the returned dict

All money is integer paise. Floats appear only in display columns.
"""
from __future__ import annotations

import calendar
import csv
import hashlib
import io
import json
import time
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

from .safe_io import cell
from .intercompany import ACCT_PAYABLE, ACCT_RECEIVABLE, fmt_inr, to_paise
from .records import Close, num

ACCT_EXPENSE = "Inventory/Expense"
ACCT_GRNI_DR = "Inventory/Expense (GRNI)"
ACCT_GRNI_CR = "GRNI accrual"
ACCT_AP = "Accounts payable"
ACCT_BANK = "Bank"
ACCT_CGST = "Input CGST"
ACCT_SGST = "Input SGST"
ACCT_IGST = "Input IGST"
ACCT_GST = "Input GST"
ACCT_ROUND = "Rounding difference"
ACCT_IC_CLEAR = "Intercompany elimination clearing"

# Holds whose invoice is not a genuine liability: never booked to AP (and never reduce GRNI).
NOT_BOOKED = {"duplicate", "poisoned", "dirty_record", "unknown_vendor", "unknown_company", "arithmetic", "memory_prior_payment", "extraction"}

JOURNAL_COLS = ["entry_id", "company_id", "date", "account", "debit_paise", "credit_paise", "debit", "credit",
                "invoice_id", "po_id", "vendor_id", "memo"]
ACCRUAL_COLS = ["entry_id", "company_id", "po_id", "vendor_id", "item", "received_qty", "invoiced_qty", "accrual_qty",
                "unit_price_paise", "amount_paise", "amount", "account_dr", "account_cr", "period_end",
                "reverse", "reversal_date"]


def _r(paise: int) -> str:
    return f"{Decimal(paise) / 100:.2f}"


def inr(paise: int | None) -> str:
    return "n/a" if paise is None else f"₹{fmt_inr(paise)}"


def _qty(x) -> Decimal | None:
    v = num(x)
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def _date(s) -> date | None:
    try:
        return date.fromisoformat(str(s).strip()[:10])
    except ValueError:
        return None


def _codes(d: dict) -> set[str]:
    return {x for x in str(d.get("reasons") or "").split("|") if x}


def _write_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows({k: cell(v) for k, v in r.items()} for r in rows)


def _period(c: Close) -> tuple[date, date]:
    """Period end = month end of the latest invoice / receipt date; reversal = day 1 of next month."""
    ds = [d for col, t in (("invoice_date", "invoices"), ("received_date", "grns"))
          if col in c.tables[t] for d in map(_date, c.tables[t][col]) if d]
    ref = max(ds) if ds else date.today()
    end = date(ref.year, ref.month, calendar.monthrange(ref.year, ref.month)[1])
    nxt = date(ref.year + (ref.month == 12), ref.month % 12 + 1, 1)
    return end, nxt


def _align(invoices: list[dict], decisions: list[dict]) -> list[tuple[dict, dict]]:
    """Pair each invoice row with its decision. pipeline.run appends exactly one decision per row in order."""
    if len(invoices) == len(decisions) and all(i.get("invoice_id") == d.get("invoice_id") for i, d in zip(invoices, decisions)):
        return list(zip(invoices, decisions))
    by_id = {d.get("invoice_id"): d for d in decisions}
    return [(i, by_id[i.get("invoice_id")]) for i in invoices if i.get("invoice_id") in by_id]


def _gst_lines(inv: dict, gst: int, c: Close) -> list[tuple[str, int]]:
    t = str(inv.get("gst_type") or "").upper().replace(" ", "")
    if not t:
        co, v = c.node("company", inv.get("company_id", "")), c.node("vendor", inv.get("vendor_id", ""))
        if co and v:
            t = "CGST+SGST" if co.get("state_code") == v.get("state_code") else "IGST"
    if gst == 0:
        return []
    if t == "CGST+SGST":
        half = gst // 2
        return [(ACCT_CGST, gst - half), (ACCT_SGST, half)]
    if t == "IGST":
        return [(ACCT_IGST, gst)]
    return [(ACCT_GST, gst)]


def _line(eid, co, dt, acct, dr, cr, inv=None, memo=""):
    inv = inv or {}
    return {"entry_id": eid, "company_id": co, "date": dt, "account": acct, "debit_paise": dr, "credit_paise": cr,
            "debit": _r(dr), "credit": _r(cr), "invoice_id": inv.get("invoice_id", ""), "po_id": inv.get("po_id", ""),
            "vendor_id": inv.get("vendor_id", ""), "memo": memo}


def build_ap_journal(c: Close, pairs: list[tuple[dict, dict]], companies: set[str], period_end: date) -> tuple[list[dict], dict, set[int]]:
    """Purchase entry for every booked invoice (pay, ask, and holds that are genuine liabilities);
    payment entry for every invoice paid in this run. Returns lines, counts, and the indices booked."""
    lines: list[dict] = []
    booked: set[int] = set()
    counts = defaultdict(int)
    for k, (inv, d) in enumerate(pairs):
        dec = d.get("decision")
        iid = inv.get("invoice_id", "")
        co = inv.get("company_id", "")
        if str(d.get("reasons", "")).startswith("already_paid_in_run:"):
            counts["carried_from_prior_run"] += 1  # booked and paid in the run that paid it
            continue
        if dec not in ("pay", "hold", "ask"):
            counts["not_booked"] += 1
            continue
        if dec == "hold" and _codes(d) & NOT_BOOKED:
            counts["held_not_booked"] += 1
            continue
        tx, gst, tot = (to_paise(inv.get(f)) for f in ("taxable_amount", "gst_amount", "total_amount"))
        if co not in companies or None in (tx, gst, tot) or tot <= 0:
            counts["unbookable"] += 1
            continue
        dt = str(inv.get("invoice_date") or period_end.isoformat())[:10]
        eid = f"PUR-{iid}"
        lines.append(_line(eid, co, dt, ACCT_EXPENSE, tx, 0, inv, f"purchase {iid} ({dec})"))
        for acct, amt in _gst_lines(inv, gst, c):
            lines.append(_line(eid, co, dt, acct, amt, 0, inv, f"input tax {iid}"))
        lines.append(_line(eid, co, dt, ACCT_AP, 0, tot, inv, f"payable to {inv.get('vendor_id', '')}"))
        diff = tot - tx - gst  # rounding within tolerance: book it so the entry balances
        if diff:
            lines.append(_line(eid, co, dt, ACCT_ROUND, max(diff, 0), max(-diff, 0), inv, "invoice rounding"))
        booked.add(k)
        counts[f"booked_{dec}"] += 1
        if dec == "pay":
            paid = to_paise(d.get("pay_amount")) or tot
            pid = f"PAY-{iid}"
            lines.append(_line(pid, co, dt, ACCT_AP, paid, 0, inv, f"paid {inv.get('vendor_id', '')}"))
            lines.append(_line(pid, co, dt, ACCT_BANK, 0, paid, inv, f"bank transfer for {iid}"))
            counts["paid"] += 1
    return lines, dict(counts), booked


def build_accruals(c: Close, pairs: list[tuple[dict, dict]], booked: set[int], companies: set[str],
                   period_end: date, reversal: date) -> tuple[list[dict], list[dict]]:
    """GRNI per PO: received qty minus qty on booked invoices (paid or pending), at PO unit price ex-GST."""
    received: dict[str, Decimal] = defaultdict(Decimal)
    for g in c.tables["grns"].to_dict("records"):
        q = _qty(g.get("qty_received"))
        if q is not None and q > 0:
            received[g.get("po_id", "")] += q
    invoiced: dict[str, Decimal] = defaultdict(Decimal)
    for k in booked:
        inv = pairs[k][0]
        q = _qty(inv.get("qty"))
        if q is not None and q > 0 and inv.get("po_id"):
            invoiced[inv["po_id"]] += q
    rows, lines = [], []
    for po in c.tables["pos"].to_dict("records"):
        pid, co = po.get("po_id", ""), po.get("company_id", "")
        rec, billed = received.get(pid, Decimal(0)), invoiced.get(pid, Decimal(0))
        rem = rec - billed
        price = to_paise(po.get("unit_price"))
        if rem <= 0 or price is None or price <= 0 or co not in companies:
            continue
        amt = int((rem * price).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if amt <= 0:
            continue
        eid = f"GRNI-{pid}"
        rows.append({"entry_id": eid, "company_id": co, "po_id": pid, "vendor_id": po.get("vendor_id", ""),
                     "item": po.get("item", ""), "received_qty": f"{rec:g}", "invoiced_qty": f"{billed:g}",
                     "accrual_qty": f"{rem:g}", "unit_price_paise": price, "amount_paise": amt, "amount": _r(amt),
                     "account_dr": ACCT_GRNI_DR, "account_cr": ACCT_GRNI_CR, "period_end": period_end.isoformat(),
                     "reverse": True, "reversal_date": reversal.isoformat()})
        memo = f"GRNI {pid}: {rem:g} received not invoiced; reverses {reversal.isoformat()}"
        ref = {"po_id": pid, "vendor_id": po.get("vendor_id", "")}
        lines.append(_line(eid, co, period_end.isoformat(), ACCT_GRNI_DR, amt, 0, ref, memo))
        lines.append(_line(eid, co, period_end.isoformat(), ACCT_GRNI_CR, 0, amt, ref, memo))
    return rows, lines


def elimination_lines(ic: dict) -> list[dict]:
    """Eliminations from intercompany.reconcile, plus a per-company clearing line so each company's
    ledger balances on its own; the clearing account nets to zero across the group."""
    out = []
    for e in ic.get("eliminations", []):
        net: dict[str, int] = defaultdict(int)
        for ln in e["lines"]:
            dr, cr = int(ln.get("debit_paise") or 0), int(ln.get("credit_paise") or 0)
            out.append({"entry_id": f"ELIM-{e['ref']}", "company_id": ln["company"], "account": ln["account"],
                        "debit_paise": dr, "credit_paise": cr, "memo": e.get("memo", "")})
            net[ln["company"]] += dr - cr
        for co, n in net.items():
            if n:
                out.append({"entry_id": f"ELIM-{e['ref']}", "company_id": co, "account": ACCT_IC_CLEAR,
                            "debit_paise": max(-n, 0), "credit_paise": max(n, 0), "memo": "group elimination clearing"})
    return out


def ic_net_zero(ic: dict) -> dict[str, bool]:
    """Per company: for every matched pair, booked receivable/payable minus the elimination nets to 0."""
    pairs = {p["ref"]: p for p in ic.get("pairs", [])}
    ok: dict[str, bool] = defaultdict(lambda: True)
    for e in ic.get("eliminations", []):
        p = pairs.get(e["ref"], {})
        rec, pay = to_paise(p.get("receivable")), to_paise(p.get("payable"))
        bal = {(e["creditor"], ACCT_RECEIVABLE): rec or 0, (e["debtor"], ACCT_PAYABLE): -(pay or 0)}
        for ln in e["lines"]:
            key = (ln["company"], ln["account"])
            if key in bal:
                bal[key] += int(ln.get("debit_paise") or 0) - int(ln.get("credit_paise") or 0)
        for (co, _), v in bal.items():
            ok[co] = ok[co] and v == 0 and rec is not None and pay is not None
    return dict(ok)


def _timeline(run_meta: dict, inv_company: list[tuple[str, str]], companies: list[str]) -> tuple[dict, str, float]:
    """Seconds from run start when each company's last invoice was decided. Uses the trace's per-step
    latencies (cumulative, scaled to the run's wall time); falls back to processing order."""
    wall = float(run_meta.get("wall_seconds") or 0.0)
    co_of = defaultdict(list)
    for iid, co in inv_company:
        co_of[iid].append(co)
    last: dict[str, float] = {}
    trace = Path(run_meta.get("trace") or "")
    events: list[tuple[str, float]] = []
    method = "processing_order"
    if trace.is_file():
        cum, seen = 0.0, defaultdict(int)
        try:
            with open(trace) as f:
                for raw in f:
                    s = json.loads(raw)
                    cum += float(s.get("latency_ms") or 0.0)
                    if s.get("step") == "decision":
                        sub = s.get("subject", "")
                        cos = co_of.get(sub, [])
                        co = cos[min(seen[sub], len(cos) - 1)] if cos else ""
                        seen[sub] += 1
                        events.append((co, cum / 1000.0))
            total = cum / 1000.0
            scale = wall / total if total > 0 and wall > 0 else 1.0
            events = [(co, t * scale) for co, t in events]
            method = "trace_latency_scaled_to_wall" if wall > 0 else "trace_latency"
        except (OSError, ValueError):
            events, method = [], "processing_order"
    if not events:
        n = max(len(inv_company), 1)
        step = (wall / n) if wall > 0 else 0.001
        events = [(co, (k + 1) * step) for k, (_, co) in enumerate(inv_company)]
    for co, t in events:
        last[co] = max(last.get(co, 0.0), t)
    end = max([wall] + [t for _, t in events]) if events else wall
    return {co: round(last.get(co, 0.0), 4) for co in companies}, method, end


def _sha(out: Path, decisions: list[dict], exceptions: list[dict]) -> str:
    h = hashlib.sha256()
    for name, rows in (("exceptions.csv", exceptions), ("decisions.csv", decisions)):
        p = out / name
        if p.is_file():
            h.update(p.read_bytes())
        else:
            buf = io.StringIO()
            pd.DataFrame(rows).to_csv(buf, index=False)
            h.update(buf.getvalue().encode())
    return h.hexdigest()


def _exception_md(group: str, companies: list[str], names: dict, held: dict, asks: dict, ic_exc: dict,
                  unassigned: list[dict], checklist: dict, sha: str, policy_hash: str, run_meta: dict,
                  accrual_by_co: dict, group_status: str) -> str:
    L = [f"# Exception list: {group}", "",
         f"Run `{run_meta.get('run_id', '?')}` · {run_meta.get('invoices', '?')} invoices · {group_status}", ""]
    tot_held = tot_ask = 0
    for co in companies:
        h, a, x = held.get(co, []), asks.get(co, []), ic_exc.get(co, [])
        st = checklist[co]["status"]
        L.append(f"## {co} {names.get(co, '')} ({st})")
        if not (h or a or x):
            L += ["No exceptions.", ""]
            continue
        if h:
            L += ["", "Held:", "", "| Invoice | Vendor | Amount | Reason |", "|---|---|---:|---|"]
            for e in h:
                L.append(f"| {e['invoice_id']} | {e['vendor_id']} | {e['amount_txt']} | {e['reason']} |")
        if a:
            L += ["", "Sign-off queue (controller approves before payment):", "", "| Invoice | Vendor | Amount | Reason |", "|---|---|---:|---|"]
            for e in a:
                L.append(f"| {e['invoice_id']} | {e['vendor_id']} | {e['amount_txt']} | {e['reason']} |")
        if x:
            L += ["", "Intercompany exceptions:", ""]
            for e in x:
                L.append(f"- {e['ref']} ({e['status']}): {e['reason']}")
        hp = sum(e["paise"] or 0 for e in h)
        ap = sum(e["paise"] or 0 for e in a)
        tot_held += hp
        tot_ask += ap
        L += ["", f"Totals: {len(h)} held {inr(hp)} · {len(a)} awaiting sign-off {inr(ap)} · "
                  f"{len(x)} intercompany · GRNI accrued {inr(accrual_by_co.get(co, 0))}", ""]
    if unassigned:
        L += ["## Not assigned to a group company", "", "| Invoice | Company | Vendor | Amount | Reason |", "|---|---|---|---:|---|"]
        for e in unassigned:
            L.append(f"| {e['invoice_id']} | {e['company_id'] or '-'} | {e['vendor_id']} | {e['amount_txt']} | {e['reason']} |")
            tot_held += e["paise"] or 0
        L.append("")
    n_held = sum(len(v) for v in held.values()) + len(unassigned)
    n_ask = sum(len(v) for v in asks.values())
    n_ic = len({e["ref"] for v in ic_exc.values() for e in v})
    L += ["## Group totals", "",
          f"- Held: {n_held} invoices, {inr(tot_held)}",
          f"- Awaiting sign-off: {n_ask} invoices, {inr(tot_ask)}",
          f"- Intercompany exceptions: {n_ic}",
          f"- GRNI accrued: {inr(sum(accrual_by_co.values()))}", "",
          f"SHA-256 (exceptions.csv + decisions.csv): `{sha}`  ",
          f"Policy hash: `{policy_hash}`", "",
          "Controller sign-off: ____________________ date ____________", ""]
    return "\n".join(L)


def close_books(c: Close, decisions: list[dict], exceptions: list[dict], ic: dict, run_meta: dict, out: Path) -> dict:
    t_start = time.perf_counter()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    co_tab = c.tables["companies"]
    companies = list(co_tab["company_id"]) if "company_id" in co_tab else []
    co_set = set(companies)
    names = dict(zip(co_tab.get("company_id", []), co_tab.get("name", []))) if len(co_tab) else {}
    period_end, reversal = _period(c)

    invoices = c.tables["invoices"].to_dict("records") if len(c.tables["invoices"]) else []
    pairs = _align(invoices, decisions)

    # 1-2. AP journal and GRNI accruals
    ap_lines, ap_counts, booked = build_ap_journal(c, pairs, co_set, period_end)
    accrual_rows, accrual_lines = build_accruals(c, pairs, booked, co_set, period_end, reversal)
    _write_csv(out / "ap_journal.csv", JOURNAL_COLS, ap_lines)
    _write_csv(out / "accruals.csv", ACCRUAL_COLS, accrual_rows)
    accrual_by_co: dict[str, int] = defaultdict(int)
    for r in accrual_rows:
        accrual_by_co[r["company_id"]] += r["amount_paise"]

    # 3. trial balance per company
    elim = elimination_lines(ic)
    net_zero = ic_net_zero(ic)
    dr: dict[str, int] = defaultdict(int)
    cr: dict[str, int] = defaultdict(int)
    for ln in ap_lines + accrual_lines + elim:
        dr[ln["company_id"]] += int(ln["debit_paise"])
        cr[ln["company_id"]] += int(ln["credit_paise"])
    clearing = sum(int(ln["debit_paise"]) - int(ln["credit_paise"]) for ln in elim if ln["account"] == ACCT_IC_CLEAR)
    entries_ok: dict[str, bool] = defaultdict(lambda: True)
    by_entry: dict[tuple, int] = defaultdict(int)
    for ln in ap_lines + accrual_lines:
        by_entry[(ln["company_id"], ln["entry_id"])] += int(ln["debit_paise"]) - int(ln["credit_paise"])
    for (co, _), v in by_entry.items():
        if v:
            entries_ok[co] = False
    tb_rows, balanced_at_close = [], {}
    for co in companies:
        d, k = dr.get(co, 0), cr.get(co, 0)
        ok = d == k and entries_ok[co] and net_zero.get(co, True)
        tb_rows.append({"company_id": co, "debits_paise": d, "credits_paise": k, "difference_paise": d - k,
                        "debits": _r(d), "credits": _r(k), "difference": _r(d - k),
                        "entries_balanced": entries_ok[co], "ic_net_zero": net_zero.get(co, True), "balanced": ok})
        balanced_at_close[co] = time.perf_counter() - t_start
    _write_csv(out / "trial_balance.csv", list(tb_rows[0].keys()) if tb_rows else ["company_id", "balanced"], tb_rows)
    tb = {r["company_id"]: r for r in tb_rows}
    trial_balance_ok = all(r["balanced"] for r in tb_rows) and clearing == 0

    # 4. checklist
    inv_n: dict[str, int] = defaultdict(int)
    dec_n: dict[str, int] = defaultdict(int)
    for inv, d in pairs:
        co = inv.get("company_id", "")
        dec_n[co] += 1
    for inv in invoices:
        inv_n[inv.get("company_id", "")] += 1
    exc_by_id = {}
    for e in exceptions:
        exc_by_id.setdefault(str(e.get("invoice_id")), e)
    held: dict[str, list] = defaultdict(list)
    asks: dict[str, list] = defaultdict(list)
    unassigned: list[dict] = []
    for inv, d in pairs:
        if d.get("decision") not in ("hold", "ask"):
            continue
        e = exc_by_id.get(str(inv.get("invoice_id")), {})
        p = to_paise(inv.get("total_amount"))
        reason = str(e.get("explanation") or d.get("reasons") or "").replace("|", "/").replace("\n", " ").strip()
        item = {"invoice_id": inv.get("invoice_id", ""), "company_id": inv.get("company_id", ""),
                "vendor_id": inv.get("vendor_id", "") or "-", "paise": p,
                "amount_txt": inr(p) if p is not None else f"'{inv.get('total_amount', '')}'",
                "reason": reason or "held", "codes": d.get("reasons", "")}
        if item["company_id"] not in co_set:
            unassigned.append(item)
        elif d["decision"] == "ask":
            asks[item["company_id"]].append(item)
        else:
            held[item["company_id"]].append(item)
    ic_exc: dict[str, list] = defaultdict(list)
    ic_matched: dict[str, int] = defaultdict(int)
    for e in ic.get("exceptions", []):
        for co in {e.get("creditor"), e.get("debtor")} & co_set:
            ic_exc[co].append(e)
    for e in ic.get("eliminations", []):
        for co in {e.get("creditor"), e.get("debtor")} & co_set:
            ic_matched[co] += 1

    checklist: dict[str, dict] = {}
    ck_rows = []
    for co in companies:
        n_inv, n_dec = inv_n.get(co, 0), dec_n.get(co, 0)
        steps = [
            ("invoices_processed", "done" if n_dec == n_inv else "blocked", f"{n_dec}/{n_inv}", False),
            ("exceptions_listed", "done", str(len(held[co])), False),
            ("held_items_reviewed", "open" if held[co] else "done", str(len(held[co])), bool(held[co])),
            ("signoff_queue_empty", "open" if asks[co] else "done", str(len(asks[co])), bool(asks[co])),
            ("accruals_booked", "done", f"{sum(r['company_id'] == co for r in accrual_rows)} ({inr(accrual_by_co.get(co, 0))})", False),
            ("intercompany_matched", "open" if ic_exc[co] else "done", f"{ic_matched[co]} matched, {len(ic_exc[co])} open", bool(ic_exc[co])),
            ("trial_balance_balanced", "done" if tb[co]["balanced"] else "blocked", f"diff {inr(tb[co]['difference_paise'])}", False),
        ]
        sts = [s for _, s, _, _ in steps]
        if "blocked" in sts:
            status = "blocked"
        elif any(s == "open" and not human for _, s, _, human in steps):
            status = "open"
        elif "open" in sts:
            status = "closed_pending_signoff"
        else:
            status = "closed"
        checklist[co] = {"status": status, "steps": [{"step": n, "status": s, "count": k, "waiting_on_human": h} for n, s, k, h in steps]}
        for n, s, k, h in steps:
            ck_rows.append({"company_id": co, "step": n, "status": s, "count": k, "waiting_on_human": h, "company_status": status})
    _write_csv(out / "close_checklist.csv", ["company_id", "step", "status", "count", "waiting_on_human", "company_status"], ck_rows)
    n_closed = sum(v["status"] == "closed" for v in checklist.values())
    n_pending = sum(v["status"] == "closed_pending_signoff" for v in checklist.values())
    n_blocked = sum(v["status"] == "blocked" for v in checklist.values())
    group_status = (f"{n_closed + n_pending}/{len(companies)} companies closed "
                    f"({n_closed} closed, {n_pending} pending controller sign-off, {n_blocked} blocked); "
                    f"trial balance {'balanced' if trial_balance_ok else 'NOT balanced'}")

    # 5. timeline
    decided, method, run_end = _timeline(run_meta, [(i.get("invoice_id", ""), i.get("company_id", "")) for i, _ in pairs], companies)
    tl_companies = []
    for co in companies:
        bal = round(run_end + balanced_at_close[co], 4) if tb[co]["balanced"] else None
        tl_companies.append({"company_id": co, "last_invoice_decided_s": decided[co], "books_balanced_s": bal,
                             "status": checklist[co]["status"]})
    bal_times = [x["books_balanced_s"] for x in tl_companies]
    all_closed_s = max(bal_times) if bal_times and None not in bal_times else None
    timeline = {"run_id": run_meta.get("run_id"), "method": method, "run_wall_seconds": run_meta.get("wall_seconds"),
                "all_companies_balanced_s": all_closed_s, "companies": tl_companies}
    (out / "timeline.json").write_text(json.dumps(timeline, indent=1))

    # 6. signed exception list
    sha = _sha(out, decisions, exceptions)
    policy_hash = str(run_meta.get("policy_hash") or "")
    md = _exception_md("Group close", companies, names, held, asks, ic_exc, unassigned, checklist, sha, policy_hash,
                       run_meta, accrual_by_co, group_status)
    (out / "exception_list.md").write_text(md)

    files = [str(out / f) for f in ("accruals.csv", "ap_journal.csv", "trial_balance.csv", "close_checklist.csv",
                                    "timeline.json", "exception_list.md", "close_summary.json")]
    result = {
        "accruals_total": sum(accrual_by_co.values()),  # paise
        "accruals_total_inr": inr(sum(accrual_by_co.values())),
        "accrual_entries": len(accrual_rows),
        "companies": len(companies),
        "companies_closed": n_closed,
        "companies_pending_signoff": n_pending,
        "companies_blocked": n_blocked,
        "trial_balance_ok": bool(trial_balance_ok),
        "ic_clearing_net_paise": clearing,
        "ap_counts": ap_counts,
        "group_status": group_status,
        "checklist": checklist,
        "all_companies_balanced_s": all_closed_s,
        "exception_list_sha256": sha,
        "policy_hash": policy_hash,
        "close_seconds": round(time.perf_counter() - t_start, 4),
        "files": files,
    }
    (out / "close_summary.json").write_text(json.dumps(result, indent=1, default=str))
    return result


def close_from_out(data: Path, out: Path) -> dict:
    """Re-run the close on a finished pipeline output folder (decisions.csv, exceptions.csv, ...)."""
    from .records import load
    out = Path(out)
    rd = lambda n: pd.read_csv(out / n, dtype=str, keep_default_na=False).to_dict("records") if (out / n).stat().st_size else []
    ic = json.loads((out / "intercompany.json").read_text()) if (out / "intercompany.json").exists() else {}
    meta = json.loads((out / "run_meta.json").read_text()) if (out / "run_meta.json").exists() else {}
    return close_books(load(Path(data)), rd("decisions.csv"), rd("exceptions.csv"), ic, meta, out)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True, help="folder pipeline.run wrote")
    a = ap.parse_args()
    r = close_from_out(Path(a.data), Path(a.out))
    r.pop("checklist")
    print(json.dumps(r, indent=1))
