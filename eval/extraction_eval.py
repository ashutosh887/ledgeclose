"""Score PDF extraction against the rows the PDFs were rendered from.

Usage: uv run python eval/extraction_eval.py --truth data/pdf_hard/truth.csv --got data/pdf_demo/invoices.csv [--meta data/pdf_demo/ingest_meta.json]

Values are compared the way the pipeline reads them: identifiers trimmed and upper-cased, bank accounts as
digits, amounts through num() (so 'Rs.1,20,000' equals '120000.00'), gst_rate without '%', gst_type without
spaces, notes with whitespace collapsed. A truth value that does not parse (e.g. '#REF!') must come back
as the same text or as blank-with-flag; both count as correct only if the row is flagged.
Severity: a row marked extraction_ok=True with a wrong payment-critical field is a BLOCKER (it could pay).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledgeclose.ingest import AMOUNTS, CRITICAL, INVOICE_COLS  # noqa: E402
from ledgeclose.records import num  # noqa: E402


def norm(col: str, v: str):
    v = str(v or "").strip()
    if col in AMOUNTS:
        x = num(v.rstrip("%"))
        return round(x, 2) if x is not None else ("UNREADABLE" if v else "")
    if col == "bank_account":
        return re.sub(r"\D", "", v)
    if col == "gst_type":
        return re.sub(r"\s", "", v.upper())
    if col == "po_id" and v.upper() in {"N/A", "NA", "-", "NIL", "NONE"}:
        return ""  # the pipeline reads 'no PO' the same whether printed as N/A or left blank
    if col == "notes":
        return " ".join(v.split())
    return v.upper()


def score(truth: Path, got: Path) -> dict:
    t = pd.read_csv(truth, dtype=str, keep_default_na=False)
    g = pd.read_csv(got, dtype=str, keep_default_na=False)
    m = t.merge(g, on="invoice_id", how="left", suffixes=("_t", "_g")).fillna("")
    cols = INVOICE_COLS[1:]
    field_ok = {c: 0 for c in cols}
    full = 0
    blockers, misses = [], []
    for r in m.to_dict("records"):
        flagged = r.get("extraction_ok") != "True"
        wrong = [c for c in cols if norm(c, r[f"{c}_t"]) != norm(c, r[f"{c}_g"])]
        for c in cols:
            field_ok[c] += c not in wrong
        full += not wrong
        if wrong:
            misses.append({"invoice_id": r["invoice_id"], "flagged": flagged, "fields": {c: [r[f"{c}_t"], r[f"{c}_g"]] for c in wrong},
                           "reason": r.get("extraction_reason", "")})
        if not flagged and any(c in CRITICAL for c in wrong):
            blockers.append(r["invoice_id"])
    n = len(m)
    return {
        "pdfs": n,
        "field_accuracy": round(sum(field_ok.values()) / (n * len(cols)), 4),
        "field_accuracy_by_column": {c: round(v / n, 3) for c, v in field_ok.items()},
        "invoices_fully_correct": full,
        "flagged_extraction_ok_false": int((m.extraction_ok != "True").sum()),
        "unflagged_with_wrong_critical_field": len(blockers),
        "blocker_ids": blockers,
        "mismatches": misses,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--truth", required=True, type=Path)
    ap.add_argument("--got", required=True, type=Path)
    ap.add_argument("--meta", type=Path)
    a = ap.parse_args()
    res = score(a.truth, a.got)
    if a.meta and a.meta.exists():
        meta = json.loads(a.meta.read_text())
        res["cost_usd_per_pdf"] = meta.get("cost_usd_per_pdf")
        res["ms_per_pdf_mean"] = meta.get("ms_per_pdf_mean")
        res["textract_price_basis"] = meta.get("textract_price_basis")
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
