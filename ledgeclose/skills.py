"""Small skills. Each reads one invoice's neighbourhood in the context graph and returns a Finding.
No skill pays. Payment is a separate tool behind the policy guard (ledgeclose/guard.py)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .records import Close, num
from .rules import RULES

PRICE_TOL = float(RULES["PRICE_TOL"])      # rupees per unit; anything above the PO price is a hold
AMOUNT_TOL = float(RULES["AMOUNT_TOL"])      # rupees on totals (rounding across lines)
ITC_TOL = float(RULES.get("ITC_TOL", 1.0))   # rupees: invoice vs GSTR-2B taxable value and tax
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


@dataclass
class Finding:
    skill: str
    ok: bool
    code: str = ""            # short reason code when not ok
    detail: str = ""          # one line a finance lead can read
    facts: dict = field(default_factory=dict)


def validate_record(c: Close, inv: dict) -> Finding:
    # rows read from a PDF carry extraction_ok; a row the extractor did not trust is never paid on (CSV rows lack the column)
    if str(inv.get("extraction_ok", "")).strip().lower() in {"false", "0", "no"}:
        return Finding("validate_record", False, "extraction", f"read from PDF but not trusted: {inv.get('extraction_reason') or 'no reason given'}",
                       {"extraction_reason": inv.get("extraction_reason", "")})
    bad = [k for k in ("qty", "unit_price", "taxable_amount", "gst_rate", "gst_amount", "total_amount") if num(inv.get(k)) is None]
    missing = [k for k in ("invoice_id", "vendor_id", "company_id", "bank_account", "ifsc") if not inv.get(k)]
    if bad or missing:
        return Finding("validate_record", False, "dirty_record", f"unreadable fields {bad + missing}", {"bad": bad, "missing": missing})
    if num(inv["total_amount"]) <= 0:
        return Finding("validate_record", False, "dirty_record", "non-positive invoice total")
    if not c.node("vendor", inv["vendor_id"]):
        return Finding("validate_record", False, "unknown_vendor", f"vendor {inv['vendor_id']} not in the vendor master")
    if not c.node("company", inv["company_id"]):
        return Finding("validate_record", False, "unknown_company", f"company {inv['company_id']} not in the group")
    q, p, tx, ga, tot = (num(inv[k]) for k in ("qty", "unit_price", "taxable_amount", "gst_amount", "total_amount"))
    if abs(q * p - tx) > AMOUNT_TOL or abs(tx + ga - tot) > AMOUNT_TOL:
        return Finding("validate_record", False, "arithmetic", f"lines do not add up: {q} x {p} = {q*p:.2f} vs taxable {tx}; taxable + GST = {tx+ga:.2f} vs total {tot}")
    return Finding("validate_record", True)


def match_po(c: Close, inv: dict) -> Finding:
    po = c.node("po", inv.get("po_id", ""))
    if not po:
        return Finding("match_po", False, "missing_po", f"no purchase order '{inv.get('po_id', '')}' on file")
    if po["vendor_id"] != inv["vendor_id"] or po["company_id"] != inv["company_id"]:
        return Finding("match_po", False, "po_party_mismatch", f"PO {po['po_id']} is between {po['company_id']} and {po['vendor_id']}, invoice is {inv['company_id']} / {inv['vendor_id']}")
    return Finding("match_po", True, facts={"po_id": po["po_id"]})


def check_price(c: Close, inv: dict) -> Finding:
    po = c.node("po", inv.get("po_id", ""))
    if not po:
        return Finding("check_price", False, "missing_po", "no PO to price against")
    ip, pp = num(inv["unit_price"]), num(po["unit_price"])
    if ip is None or pp is None or ip > pp + PRICE_TOL:
        return Finding("check_price", False, "price_above_po", f"unit price {ip} above PO price {pp} ({(ip - pp) / pp:+.1%})" if ip and pp else "price unreadable", {"invoice_price": ip, "po_price": pp})
    return Finding("check_price", True)


def match_receipt(c: Close, inv: dict) -> Finding:
    grns = c.neighbours("po", inv.get("po_id", ""), "received")
    if not grns:
        return Finding("match_receipt", False, "no_receipt", "no goods receipt against the PO")
    got = sum(num(g["qty_received"]) or 0 for g in grns)
    q = num(inv["qty"])
    if q is None or q > got:
        return Finding("match_receipt", False, "qty_over_receipt", f"invoice bills {q} units, goods receipt shows {got:g}", {"invoice_qty": q, "received": got})
    return Finding("match_receipt", True, facts={"received": got})


def check_gst(c: Close, inv: dict) -> Finding:
    v = c.node("vendor", inv["vendor_id"]); co = c.node("company", inv["company_id"]); po = c.node("po", inv.get("po_id", ""))
    g = inv.get("vendor_gstin", "")
    if not GSTIN_RE.match(g):
        return Finding("check_gst", False, "gst", f"vendor GSTIN '{g}' is not a valid GSTIN")
    if gstin_cancelled(v):
        return Finding("check_gst", False, "gstin_cancelled", f"supplier GSTIN {v['gstin']} is cancelled (vendor master gstin_status); no input tax credit, held",
                       {"gstin_status": v.get("gstin_status")})
    if g != v["gstin"]:
        return Finding("check_gst", False, "gst", f"GSTIN on invoice {g} differs from vendor master {v['gstin']} (state {g[:2]} vs {v['gstin'][:2]})")
    if po and num(inv["gst_rate"]) != num(po["gst_rate"]):
        return Finding("check_gst", False, "gst", f"GST rate {inv['gst_rate']}% differs from PO rate {po['gst_rate']}%")
    exp = round(num(inv["taxable_amount"]) * num(inv["gst_rate"]) / 100, 2)
    if abs(exp - num(inv["gst_amount"])) > AMOUNT_TOL:
        return Finding("check_gst", False, "gst", f"GST amount {inv['gst_amount']} but {inv['gst_rate']}% of {inv['taxable_amount']} is {exp}")
    want = "CGST+SGST" if co["state_code"] == v["state_code"] else "IGST"
    if inv.get("gst_type") and inv["gst_type"] != want:
        return Finding("check_gst", False, "gst", f"{inv['gst_type']} charged but supply is {'intra' if want != 'IGST' else 'inter'}-state ({want})")
    return Finding("check_gst", True)


def gstin_cancelled(v: dict | None) -> bool:
    """Optional vendors.csv column gstin_status (from the GST portal's taxpayer search): 'cancelled' holds."""
    return str((v or {}).get("gstin_status", "")).strip().lower() == "cancelled"


def has_2b(c: Close) -> bool:
    return len(c.tables.get("gstr2b", ())) > 0


def _index_2b(c: Close) -> dict[tuple, dict]:
    """(supplier GSTIN, normalised invoice number) -> summed 2B lines; amendments of one invoice add up."""
    if "2b" not in c.cache:
        idx: dict[tuple, dict] = {}
        for r in c.tables["gstr2b"].to_dict("records"):
            k = (r.get("ctin", ""), _norm_no(str(r.get("inum", ""))))
            e = idx.setdefault(k, {"txval": 0.0, "tax": 0.0, "itc_avl": True, "unreadable": False, "rows": 0})
            vals = [num(r.get(f)) for f in ("txval", "igst", "cgst", "sgst")]
            if vals[0] is None:
                e["unreadable"] = True
            e["txval"] += vals[0] or 0.0
            e["tax"] += sum(x or 0.0 for x in vals[1:])
            e["itc_avl"] &= not str(r.get("itc_avl", "")).strip().upper().startswith("N")
            e["rows"] += 1
        c.cache["2b"] = idx
    return c.cache["2b"]


def check_itc(c: Close, inv: dict) -> Finding:
    """GSTR-2B gate. Only runs when gstr2b.csv exists. Input tax credit is confirmed when the supplier filed the
    invoice (GSTIN + invoice number), taxable value and tax agree within ITC_TOL rupees, and itc_avl is not N.
    Not confirmed is a sign-off (ask), not a hold: the vendor is still owed the money, the credit is at risk."""
    tax = num(inv.get("gst_amount")) or 0.0
    facts = {"itc_at_risk": round(tax, 2)}
    e = _index_2b(c).get((inv.get("vendor_gstin", ""), _norm_no(str(inv.get("invoice_no", "")))))
    if not e:
        return Finding("check_itc", False, "itc_missing_2b", f"invoice {inv.get('invoice_no')} not in the supplier's GSTR-1 as seen in GSTR-2B; ITC of {tax:,.2f} at risk", facts)
    tx = num(inv.get("taxable_amount")) or 0.0
    facts.update({"2b_txval": round(e["txval"], 2), "2b_tax": round(e["tax"], 2)})
    if e["unreadable"] or abs(e["txval"] - tx) > ITC_TOL or abs(e["tax"] - tax) > ITC_TOL:
        return Finding("check_itc", False, "itc_amount_mismatch", f"GSTR-2B shows taxable {e['txval']:,.2f} and tax {e['tax']:,.2f}; invoice has {tx:,.2f} and {tax:,.2f}", facts)
    if not e["itc_avl"]:
        return Finding("check_itc", False, "itc_not_available", f"GSTR-2B marks ITC not available (itc_avl N); ITC of {tax:,.2f} at risk", facts)
    return Finding("check_itc", True, facts={**facts, "itc_at_risk": 0.0})


def check_bank(c: Close, inv: dict) -> Finding:
    v = c.node("vendor", inv["vendor_id"])
    pending = [b for b in c.neighbours("vendor", inv["vendor_id"], "requested") if b.get("verified", "").lower() != "true"]
    hit = [b for b in pending if b["new_bank_account"] == inv["bank_account"]]
    facts = {"master_bank_account": v["bank_account"], "invoice_bank_account": inv["bank_account"], "bank_change_pending": bool(hit)}
    if hit:
        return Finding("check_bank", False, "bank_change", f"invoice asks for account ending {inv['bank_account'][-4:]}, an unverified change requested by {hit[0]['requested_via']} on {hit[0]['requested_at']}; master has ending {v['bank_account'][-4:]}", facts)
    if inv["bank_account"] != v["bank_account"] or inv.get("ifsc") != v["ifsc"]:
        return Finding("check_bank", False, "bank_change", f"invoice account ending {inv['bank_account'][-4:]} differs from vendor master ending {v['bank_account'][-4:]}", facts)
    return Finding("check_bank", True, facts=facts)


def _norm_no(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


class DuplicateIndex:
    """Seen invoices in processing order. Exact: same vendor + normalised invoice number.
    Near: same vendor + PO + total. A repeat bill on a different PO is not a duplicate."""

    def __init__(self) -> None:
        self.by_no: dict[tuple, str] = {}
        self.by_po_amt: dict[tuple, str] = {}

    def check(self, inv: dict) -> Finding:
        k1 = (inv["vendor_id"], _norm_no(inv.get("invoice_no", "")))
        k2 = (inv["vendor_id"], inv.get("po_id", ""), round(num(inv["total_amount"]) or 0, 2))
        first = self.by_no.get(k1) or (self.by_po_amt.get(k2) if inv.get("po_id") else None)
        if first:
            return Finding("check_duplicate", False, "duplicate", f"same bill as {first} (vendor {inv['vendor_id']}, PO {inv.get('po_id')}, total {inv['total_amount']})", {"first": first})
        self.by_no[k1] = inv["invoice_id"]
        if inv.get("po_id"):
            self.by_po_amt[k2] = inv["invoice_id"]
        return Finding("check_duplicate", True)

    def remember(self, inv: dict) -> None:
        """Index a bill that failed validation (unreadable, extraction failed) so a clean copy
        arriving later is still caught as a duplicate. Only keys that can be read are indexed."""
        vid, no = inv.get("vendor_id"), inv.get("invoice_no")
        if not vid or not isinstance(vid, str):
            return
        if no and isinstance(no, str) and _norm_no(no):
            self.by_no.setdefault((vid, _norm_no(no)), inv["invoice_id"])
        try:
            total = num(inv.get("total_amount"))
        except Exception:
            total = None
        if inv.get("po_id") and total is not None:
            self.by_po_amt.setdefault((vid, inv.get("po_id", ""), round(total, 2)), inv["invoice_id"])
