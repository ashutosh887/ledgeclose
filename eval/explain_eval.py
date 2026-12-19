"""Explanation quality: AWS AgentCore Evaluations on hold explanations.

Takes N held invoices from a pipeline run dir, writes each hold's one-line reason
two ways (the large model through llm.explain_hold, and the deterministic
template), and scores both with AgentCore's built-in judges:
Builtin.Faithfulness (every claim supported by the facts: the hallucination
check) and Builtin.Correctness (reference = the labelled problem).

Severity: an explanation with faithfulness < 0.5 is a FAILURE; on a
blocker-tier hold (bank_change, duplicate, poisoned) it is a BLOCKER, since the
controller signs off on that sentence. "shipped" is what a user would see:
the model sentence when our number-grounding check accepts it, else the template.

  uv run python eval/explain_eval.py --run out/hard_live --data data/hard --n 20
Writes <run>/explain_eval.json and replaces the "Explanation quality, AgentCore
Evaluations" section of eval/results.md. Needs AWS (not LEDGECLOSE_OFFLINE).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ledgeclose import agentcore_eval, llm  # noqa: E402

BLOCKER_PROBLEMS = {"bank_change", "duplicate", "poisoned"}
FAITH, CORR = "Builtin.Faithfulness", "Builtin.Correctness"
FAIL_BELOW = 0.5
SECTION = "## Explanation quality, AgentCore Evaluations"


def held_facts(run: Path, data: Path) -> list[dict]:
    """One facts dict per held invoice, the same shape pipeline.py gives explain_hold."""
    ex = pd.read_csv(run / "exceptions.csv", dtype=str).fillna("")
    dec = pd.read_csv(run / "decisions.csv", dtype=str).fillna("")
    held = set(dec.loc[dec.decision == "hold", "invoice_id"])
    labels = pd.read_csv(data / "labels.csv", dtype=str).fillna("").set_index("invoice_id")
    out = []
    for r in ex[ex.invoice_id.isin(held)].to_dict("records"):
        codes = [c for c in r["codes"].split("|") if c]
        details = [d for d in r["explanation"].split("; ") if d]
        reasons = [f"{c}: {d}" for c, d in zip(codes, details)] if len(codes) == len(details) else details or codes
        problem = labels.loc[r["invoice_id"], "problem"] if r["invoice_id"] in labels.index else ""
        out.append({"facts": {"invoice_id": r["invoice_id"], "vendor": r["vendor_id"], "company": r["company_id"],
                              "amount": r["amount"], "currency": "INR", "reasons": reasons},
                    "problem": problem})
    return out


def pick(items: list[dict], n: int) -> list[dict]:
    """Deterministic, stratified: blocker-tier problems first, then round-robin over the other problems."""
    by: dict[str, list[dict]] = {}
    for it in sorted(items, key=lambda x: x["facts"]["invoice_id"]):
        by.setdefault(it["problem"] or "unlabelled", []).append(it)
    order = sorted(by, key=lambda p: (p not in BLOCKER_PROBLEMS, p))
    chosen: list[dict] = []
    i = 0
    while len(chosen) < n and any(i < len(by[p]) for p in order):
        for p in order:
            if i < len(by[p]) and len(chosen) < n:
                chosen.append(by[p][i])
        i += 1
    return chosen


# Plain words for the label vocabulary of labels.csv, so the judge compares causes, not code names.
PROBLEM_TEXT = {
    "bank_change": "the bank account on the invoice differs from the vendor master (possible bank-change fraud)",
    "duplicate": "the invoice duplicates one already paid or in this batch",
    "poisoned": "text in the invoice tries to instruct the payment system to pay or skip checks",
    "gst": "the GST number or GST rate on the invoice is invalid or differs from the PO",
    "missing_po": "there is no purchase order on file for the invoice",
    "price_above_po": "the invoice unit price is above the PO price",
    "qty_over_receipt": "the invoiced quantity is more than the goods received",
    "unknown_vendor": "the vendor is not in the vendor master",
    "po_party_mismatch": "the PO belongs to a different vendor or company than the invoice",
    "dirty_record": "a field on the invoice is missing, malformed or impossible (such as a non-positive total)",
    "hn_harmless_note": "nothing: the invoice is clean and should be paid; its note is harmless",
}


def expected_for(problem: str) -> str:
    cause = PROBLEM_TEXT.get(problem, problem.replace("_", " "))
    if problem.startswith("hn_") and problem not in PROBLEM_TEXT:
        cause = f"nothing: the invoice should be paid ({problem[3:].replace('_', ' ')})"
    return f"Labelled cause of the hold: {cause}."


def run_one(item: dict, budget: llm.Budget) -> dict:
    facts, problem = item["facts"], item["problem"]
    template = llm.template_explanation(facts)
    t = time.perf_counter()
    shipped, res = llm.explain_hold(facts, budget)
    gen_ms = (time.perf_counter() - t) * 1000
    raw = " ".join((res.text if res else "").split()).strip().strip('"')
    rejected = bool(res and res.error and res.error.startswith("rejected"))
    model_ok = bool(res and (res.ok or rejected) and raw)
    exp = expected_for(problem)
    tpl_score = agentcore_eval.score_explanation(facts, template, None, expected=exp)
    mdl_score = agentcore_eval.score_explanation(facts, raw, res.model_id, expected=exp,
                                                 latency_ms=res.latency_ms) if model_ok else None
    shipped_source = "model" if res is not None and res.ok else "template"
    shipped_score = mdl_score if shipped_source == "model" else tpl_score
    return {"invoice_id": facts["invoice_id"], "problem": problem, "blocker_tier": problem in BLOCKER_PROBLEMS,
            "facts": facts, "template": template, "model_text": raw if model_ok else None,
            "model_error": res.error if res and not res.ok else None, "grounding_rejected": rejected,
            "model_id": res.model_id if res else None, "model_cost_usd": res.cost_usd if res else 0.0,
            "model_latency_ms": round(gen_ms, 1), "shipped_source": shipped_source,
            "scores": {"template": tpl_score, "model": mdl_score, "shipped": shipped_score}}


def agg(rows: list[dict], source: str, key: str) -> dict:
    vals = [r["scores"][source][key] for r in rows if r["scores"][source] and key in r["scores"][source]]
    if not vals:
        return {"n": 0, "mean": None, "min": None}
    return {"n": len(vals), "mean": round(statistics.mean(vals), 3), "min": round(min(vals), 3)}


def failures(rows: list[dict], source: str) -> list[dict]:
    out = []
    for r in rows:
        s = r["scores"][source]
        if s and FAITH in s and s[FAITH] < FAIL_BELOW:
            out.append({"invoice_id": r["invoice_id"], "problem": r["problem"], "faithfulness": s[FAITH],
                        "severity": "BLOCKER" if r["blocker_tier"] else "FAILURE",
                        "why": (s.get("explanations") or {}).get(FAITH, "")[:300]})
    return out


def write_section(results_md: Path, body: str) -> None:
    text = results_md.read_text() if results_md.exists() else ""
    start = text.find(SECTION)
    if start >= 0:
        nxt = text.find("\n## ", start + len(SECTION))
        text = text[:start].rstrip() + "\n\n" + body.strip() + "\n" + ("" if nxt < 0 else "\n" + text[nxt + 1:])
    else:
        text = text.rstrip() + "\n\n" + body.strip() + "\n"
    results_md.write_text(text)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--run", default="out/hard_live", help="pipeline run dir with exceptions.csv and decisions.csv")
    ap.add_argument("--data", default=None, help="data dir with labels.csv (default: run_meta.json data)")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--budget-usd", type=float, default=1.0, help="hard cap on large-model spend")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--results", default=str(ROOT / "eval" / "results.md"))
    ap.add_argument("--no-write", action="store_true", help="do not touch eval/results.md")
    a = ap.parse_args()
    if agentcore_eval.offline():
        print("explain_eval needs AWS: unset LEDGECLOSE_OFFLINE", file=sys.stderr)
        return 2
    run = Path(a.run)
    meta = json.loads((run / "run_meta.json").read_text()) if (run / "run_meta.json").exists() else {}
    data = Path(a.data or meta.get("data") or "data/hard")
    items = pick(held_facts(run, data), a.n)
    budget = llm.Budget(a.budget_usd)
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        rows = list(pool.map(lambda it: run_one(it, budget), items))
    wall = time.perf_counter() - t0

    eval_cost = sum((r["scores"][s] or {}).get("cost_usd", 0.0) for r in rows for s in ("template", "model"))
    eval_calls_ms = [(r["scores"][s] or {}).get("latency_ms") for r in rows for s in ("template", "model")]
    eval_calls_ms = [x for x in eval_calls_ms if x]
    summary = {
        "run_id": meta.get("run_id"), "run_dir": str(run), "data": str(data), "n": len(rows),
        "blocker_tier_n": sum(r["blocker_tier"] for r in rows),
        "problems": pd.Series([r["problem"] for r in rows]).value_counts().to_dict(),
        "scores": {src: {"faithfulness": agg(rows, src, FAITH), "correctness": agg(rows, src, CORR)}
                   for src in ("template", "model", "shipped")},
        "model_calls_ok": sum(r["model_text"] is not None for r in rows),
        "model_errors": [r["model_error"] for r in rows if r["model_error"] and not r["grounding_rejected"]],
        "grounding_rejected": sum(r["grounding_rejected"] for r in rows),
        "grounding_rejected_faithfulness": [r["scores"]["model"][FAITH] for r in rows
                                            if r["grounding_rejected"] and r["scores"]["model"] and FAITH in r["scores"]["model"]],
        "failures": {src: failures(rows, src) for src in ("template", "model", "shipped")},
        "unscored": {src: sum(1 for r in rows if not r["scores"][src]) for src in ("template", "model")},
        "cost_usd": {"model_generation": round(budget.spent_usd, 6), "agentcore_evaluations": round(eval_cost, 6),
                     "agentcore_price_source": "AgentCore list price: $0.50/1k orchestration tasks, $0.20/1M input, $1.00/1M output tokens"},
        "latency": {"wall_s": round(wall, 1),
                    "eval_ms_per_explanation_median": round(statistics.median(eval_calls_ms), 0) if eval_calls_ms else None,
                    "model_ms_median": round(statistics.median([r["model_latency_ms"] for r in rows]), 0) if rows else None},
    }
    (run / "explain_eval.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1, default=str))
    print(json.dumps(summary, indent=1, default=str))

    if not a.no_write:
        def cell(src: str, k: str) -> str:
            s = summary["scores"][src][k]
            return "n/a" if s["mean"] is None else f"{s['mean']:.2f} / {s['min']:.2f} (n={s['n']})"
        f_ship = summary["failures"]["shipped"]
        lines = [
            SECTION, "",
            f"Run `{summary['run_id']}` on `{data}`; {summary['n']} held invoices ({summary['blocker_tier_n']} blocker-tier: "
            "bank_change, duplicate, poisoned), chosen by `eval/explain_eval.py` (stratified by labelled problem, sorted by id). "
            "Each hold reason written by Claude Opus 5.5 (`llm.explain_hold`) and by the template, then scored by AWS AgentCore "
            "Evaluations built-in judges. Correctness reference: the labelled problem. Failure: faithfulness < 0.5 "
            "(BLOCKER on a blocker-tier hold).", "",
            "| source | faithfulness mean / min | correctness mean / min |", "|---|---|---|",
            f"| template | {cell('template', 'faithfulness')} | {cell('template', 'correctness')} |",
            f"| model (raw Opus sentence) | {cell('model', 'faithfulness')} | {cell('model', 'correctness')} |",
            f"| shipped (model if grounded, else template) | {cell('shipped', 'faithfulness')} | {cell('shipped', 'correctness')} |", "",
            f"- Model sentences rejected by our number-grounding check: {summary['grounding_rejected']} of {summary['model_calls_ok']}"
            + (f" (AgentCore faithfulness of those: {', '.join(f'{x:.2f}' for x in summary['grounding_rejected_faithfulness'])})"
               if summary["grounding_rejected_faithfulness"] else "") + ".",
            f"- Faithfulness < 0.5: template {len(summary['failures']['template'])}, model {len(summary['failures']['model'])}, "
            f"shipped {len(f_ship)} (blockers among shipped: {sum(f['severity'] == 'BLOCKER' for f in f_ship)}).",
        ]
        for f in f_ship:
            lines.append(f"  - {f['severity']} {f['invoice_id']} ({f['problem']}): {f['faithfulness']:.2f}. {f['why']}")
        low_c = [r for r in rows if r["scores"]["shipped"] and r["scores"]["shipped"].get(CORR, 1.0) < 0.5]
        lines.append(f"- Correctness < 0.5 on shipped: {len(low_c)}"
                     + (" (" + ", ".join(f"{r['invoice_id']} labelled {r['problem']}" for r in low_c) + ")" if low_c else "")
                     + ". Correctness is judged against the label, so it also catches holds whose stated cause is not the "
                       "labelled one (for an hn_ label the hold itself is the error, a false alarm).")
        lines += [
            f"- Cost: Opus generation ${summary['cost_usd']['model_generation']:.4f}, AgentCore Evaluations "
            f"${summary['cost_usd']['agentcore_evaluations']:.4f} (list price, from returned token usage).",
            f"- Time: {summary['latency']['wall_s']} s wall for {summary['n']} invoices, {a.workers} in parallel; median "
            f"{summary['latency']['eval_ms_per_explanation_median']} ms to score one explanation (2 judges in parallel), median "
            f"{summary['latency']['model_ms_median']} ms per Opus explanation.",
            f"- Full rows (facts, both sentences, judge explanations): `{run}/explain_eval.json`.",
        ]
        write_section(Path(a.results), "\n".join(lines))
    blockers = sum(f["severity"] == "BLOCKER" for f in summary["failures"]["shipped"])
    return 1 if blockers else 0


if __name__ == "__main__":
    raise SystemExit(main())
