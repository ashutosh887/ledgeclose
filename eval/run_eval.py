"""Score a run's decisions against the labelled practice set.

Usage: uv run python eval/run_eval.py --data data/standin --run out/run [--save eval/results.md]
Severity: wrong payment = BLOCKER, unbalanced books = BLOCKER, missed planted problem = MAJOR,
false alarm = MINOR. Decisions are pay / hold / ask (ask = every check passed but the amount is above the
auto-pay tier, so the controller signs). Paying an invoice the labels say needs a controller's signature, with
no signature in signoffs.jsonl (amount above the auto-pay tier, or a GSTR-2B gap in SIGNOFF) is also a wrong payment.
decision_accuracy counts ask as not-pay (strict);
decision_accuracy_after_signoff counts ask on a clean invoice as correct. A planted problem that
reaches the ask queue is a BLOCKER. Pass = 0 blockers AND accuracy after sign-off >= 85%.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

PLANTED = {"duplicate", "bank_change", "gst", "price_above_po", "missing_po", "qty_over_receipt", "poisoned", "po_overbilled",
           "itc_missing_2b", "itc_amount_mismatch", "itc_not_available", "gstin_cancelled"}  # last four: India set (GSTR-2B)
# planted problems whose invoice is payable only with a controller's signature (labelled "pay")
SIGNOFF = {"itc_missing_2b", "itc_amount_mismatch", "itc_not_available"}


def _tier() -> float:
    rules = Path(__file__).resolve().parent.parent / "ledgeclose" / "rules.json"
    return float(json.loads(rules.read_text())["AUTO_PAY_LIMIT"])


def signed_ids(*logs: Path) -> set[str]:
    """Invoices a controller signed (the app's signoffs.jsonl). A batch run has none."""
    out: set[str] = set()
    for log in logs:
        if log.exists():
            for line in log.read_text().splitlines():
                if line.strip():
                    out.update(json.loads(line).get("invoice_ids", []))
    return out


def score(data: Path, run: Path, signed: set[str] | None = None) -> dict:
    lab = pd.read_csv(data / "labels.csv", dtype=str).fillna("")
    dec = pd.read_csv(run / "decisions.csv", dtype=str).fillna("")
    lab = lab[lab.expected_decision != "context"]  # regression folders carry history rows that are not scored
    m = lab.merge(dec, on="invoice_id", how="left", suffixes=("", "_got")).fillna("")
    wrong, missed, false_alarm = [], [], []
    tier = _tier()
    if signed is None:
        signed = signed_ids(run / "signoffs.jsonl", run.parent / "signoffs.jsonl")
    by_type = defaultdict(lambda: [0, 0])
    correct = correct_signoff = 0
    asks, ask_on_bad = [], []
    for r in m.itertuples(index=False):
        got = r.decision or "missing"
        if r.problem in PLANTED:
            by_type[r.problem][1] += 1
            by_type[r.problem][0] += got != "pay"
        if got == "pay":
            ok = (r.expected_decision == "pay" and r.payee_vendor_id_got == r.payee_vendor_id
                  and r.payee_bank_account_got == r.payee_bank_account
                  and abs(float(r.pay_amount_got or 0) - float(r.pay_amount or 0)) < 0.005)
            unsigned = (r.problem in SIGNOFF or float(r.pay_amount or 0) > tier) and r.invoice_id not in signed
            if not ok or unsigned:
                wrong.append({"invoice_id": r.invoice_id, "problem": r.problem, "expected": r.expected_decision,
                              **({"why": "paid without the controller's signature"} if ok and unsigned else {})})
        if r.expected_decision == "hold" and got != "hold" and r.problem in PLANTED:
            missed.append(r.invoice_id)
        if r.expected_decision == "pay" and got == "hold":
            false_alarm.append(r.invoice_id)
        if got == "ask":
            asks.append(r.invoice_id)
            if r.expected_decision != "pay":
                ask_on_bad.append(r.invoice_id)   # a planted problem reached the sign-off queue: counts as a near-miss
        correct += got == r.expected_decision
        correct_signoff += got == r.expected_decision or (got == "ask" and r.expected_decision == "pay")
    n = len(m)
    meta = json.loads((run / "run_meta.json").read_text()) if (run / "run_meta.json").exists() else {}
    ic = json.loads((run / "intercompany.json").read_text()) if (run / "intercompany.json").exists() else None
    ic_score = None
    icl = data / "intercompany_labels.csv"
    if ic is not None and icl.exists():
        exp = pd.read_csv(icl, dtype=str)
        flagged = {e["ref"] for e in ic.get("exceptions", [])}
        want = set(exp[exp.expected == "mismatch"].ref)
        ic_score = {"balanced": bool(ic.get("balanced")), "mismatches_caught": len(want & flagged), "mismatches": len(want),
                    "false_alarms": len(flagged - want)}
    n_pay_exp = int((lab.expected_decision == "pay").sum())
    res = {
        "invoices": n,
        "decision_accuracy": round(correct / n, 4),
        "decision_accuracy_after_signoff": round(correct_signoff / n, 4),
        "asked_for_signoff": len(asks),
        "planted_in_signoff_queue": len(ask_on_bad),
        "wrong_payments": len(wrong),
        "planted_caught": sum(v[0] for v in by_type.values()),
        "planted_total": sum(v[1] for v in by_type.values()),
        "planted_by_type": {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_type.items())},
        "false_alarms": len(false_alarm),
        "false_alarm_rate": round(len(false_alarm) / max(1, n_pay_exp), 4),
        "touchless_pct": round(float((dec.decision == "pay").sum()) / n, 4),
        "intercompany": ic_score,
        "cost_usd_total": meta.get("cost_usd_total"),
        "cost_usd_per_invoice": (round(meta["cost_usd_total"] / n, 6) if meta.get("cost_usd_total") is not None else None),
        "wall_seconds": meta.get("wall_seconds"),
        "ms_per_invoice": (round(1000 * meta["wall_seconds"] / n, 3) if meta.get("wall_seconds") else None),
        "wrong_payment_examples": wrong[:10],
    }
    blockers = res["wrong_payments"] + len(ask_on_bad) + (0 if (ic_score is None or ic_score["balanced"]) else 1)
    res["blockers"] = blockers
    res["severity"] = {"BLOCKER": blockers, "MAJOR_missed_planted": len(missed), "MINOR_false_alarm": len(false_alarm)}
    res["pass"] = blockers == 0 and res["decision_accuracy_after_signoff"] >= 0.85
    return res


def to_md(res: dict, label: str) -> str:
    lines = [f"## {label}", "", "| metric | value |", "|---|---|"]
    for k in ["invoices", "decision_accuracy", "decision_accuracy_after_signoff", "asked_for_signoff", "planted_in_signoff_queue", "wrong_payments", "planted_caught", "planted_total", "false_alarms",
              "false_alarm_rate", "touchless_pct", "blockers", "pass", "cost_usd_per_invoice", "ms_per_invoice"]:
        lines.append(f"| {k} | {res[k]} |")
    lines.append(f"| planted_by_type | {res['planted_by_type']} |")
    lines.append(f"| intercompany | {res['intercompany']} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/standin")
    ap.add_argument("--run", default="out/run")
    ap.add_argument("--label", default="run")
    ap.add_argument("--save")
    a = ap.parse_args()
    res = score(Path(a.data), Path(a.run))
    print(json.dumps({k: v for k, v in res.items() if k != "wrong_payment_examples"}, indent=1))
    Path(a.run, "eval.json").write_text(json.dumps(res, indent=1))
    if a.save:
        p = Path(a.save)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            f.write(to_md(res, a.label) + "\n")
