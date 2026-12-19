"""LedgeClose pipeline: one command closes the group's books on the given data folder.

Per invoice: validate -> skills over the context graph -> proposal -> independent verifier ->
policy guard (Cedar) -> pay tool or hold with a reason. Then intercompany reconcile and eliminations.
Writes decisions.csv, exceptions.csv, journal_entries.csv, intercompany.json, run_meta.json and a
step-level trace (traces/<run_id>.jsonl).
"""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
import os
import sys
import time
import uuid
from pathlib import Path

import pandas as pd

from . import archive, aws_guards, drift, guard, intercompany, metrics, msme, risk, safe_io, skills, xray
from . import patterns as fraud_patterns
from .close import _period, close_books
from .memory import open_memory
from .payexec import PayExecutor
from .records import load, num
from .rules import RULES, patterns
from .trace import Trace
from .verifier import Verifier

try:
    from . import llm
except Exception:  # the model layer is optional; code decides without it
    llm = None

# Per-call prices of the managed guards, for cost per invoice. List prices as published by AWS for us-east-1,
# not confirmed against this account's bill (UNVERIFIED): Verified Permissions $5 per million authorization
# requests; Bedrock Guardrails $0.15 per 1,000 text units per policy (we use 2: content filter + denied topic).
AVP_USD_PER_CALL = 5.0 / 1_000_000
GUARDRAIL_USD_PER_TEXT_UNIT = 3 * 0.15 / 1000  # ApplyGuardrail (filter + topic) + prompt-attack check; UNVERIFIED list price

SIGNOFF_REASONS = {"above_auto_pay_limit", "risk_needs_signoff", "itc_unconfirmed"}  # guard denials a controller's signature can lift
AUTO_PAY_LIMIT = float(RULES["AUTO_PAY_LIMIT"])  # rupees; above this a human signs (policy tier in pay.cedar)


_BENIGN_RE = patterns("benign_note_patterns")


def detect_instruction(text: str, budget) -> tuple[bool, dict]:
    if not text.strip():
        return False, {}
    if llm is None:
        return True, {"method": "no_model_any_text_held"}
    verdict, hits = llm.regex_instruction(text)
    if verdict == "unsure" and any(r.search(text.strip()) for r in _BENIGN_RE):
        return False, {"method": "benign_pattern"}
    if verdict != "unsure":
        return verdict == "yes", {"method": "regex", "verdict": verdict, "hits": hits}
    flag, res = llm.detect_instruction(text, budget=budget)
    if res is None or not res.ok:
        # unclear text and no model to read it: fail closed, a human reads it
        return True, {"method": "regex_unsure_no_model_held", "error": getattr(res, "error", None)}
    meta = {"method": "regex+model"}
    if res is not None:
        meta.update({"model": res.model_id, "cost_usd": res.cost_usd, "latency_ms": res.latency_ms, "ok": res.ok})
    return flag, meta


def run(data: Path, out: Path, traces: Path = Path("traces"), approvals: set[str] | None = None, budget_usd: float = 2.0,
        memory: Path | str | None = None, explain: bool = False) -> dict:
    t0 = time.perf_counter()
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    tr = Trace(traces / f"{run_id}.jsonl", run_id)
    c = load(data)
    ver = Verifier(c.tables)
    dup = skills.DuplicateIndex()
    use_avp = os.environ.get("LEDGECLOSE_AVP", "1") == "1" and aws_guards.avp_config()[0] is not None and not aws_guards.offline()
    mem = open_memory(memory)  # fresh in-memory unless a SQLite path or ddb://<table> is given
    out.mkdir(parents=True, exist_ok=True)
    pay_tool = PayExecutor(out / "payments.jsonl", guard.signing_key_for_executor(), guard.POLICY_HASH)
    budget = llm.Budget(budget_usd) if llm is not None and hasattr(llm, "Budget") else None
    approvals = approvals or set()
    decisions, exceptions = [], []
    invoices = c.tables["invoices"].to_dict("records")
    pattern_hits = fraud_patterns.scan(c)
    has_2b = skills.has_2b(c)            # optional gstr2b.csv: the GSTR-2B gate runs only when it exists
    msme_on = msme.active(c)             # optional vendor columns msme_udyam, credit_days: the 45-day clock
    as_of = _period(c)[0]
    clocks: dict[str, dict] = {}
    itc_by: dict[str, skills.Finding] = {}
    # "first payment to this vendor" only means something against an established ledger, not on a first-ever run
    mem_established = bool(memory) and mem.has_history()  # graph-level fraud patterns across vendors, once per run
    # drift breaker: with earlier runs in persistent memory (or the manual switch), every would-be payment waits
    # until the whole batch is checked, then the run is compared with history before any money moves
    history = mem.run_history(drift.HISTORY_RUNS) if memory else []
    drift_on = bool(history) or drift.manual()
    with tr.timed() as tm:
        drift_pre = drift.pre_signals(invoices, c, mem, bool(history))
    drift_ms = tm["ms"]

    def screen(text: str) -> dict:
        t = time.perf_counter()
        instr, meta = detect_instruction(text, budget)
        flagged, gdetail, gms = aws_guards.guardrail_screen(text)  # independent guard model (Bedrock Guardrails)
        if flagged:
            instr, meta = True, {**meta, "guardrail": "flagged"}
        return {"instr": instr, "meta": meta, "flagged": flagged, "gdetail": gdetail or {}, "gms": gms, "ms": (time.perf_counter() - t) * 1000}

    # every distinct note is screened once, concurrently, before the decision loop (model and guardrail calls are I/O-bound)
    notes = sorted({(i.get("notes") or "").strip() for i in invoices} - {""})
    with ThreadPoolExecutor(max_workers=16) as pool:
        screened = dict(zip(notes, pool.map(screen, notes)))
    pending: list[tuple[int, dict]] = []
    first_note_owner: dict[str, str] = {}  # a note screened once is charged once, to the first invoice carrying it
    for i in invoices:
        first_note_owner.setdefault((i.get("notes") or "").strip(), i.get("invoice_id", "?"))
    _slot: list[int | None] = [None]

    def _put(row: dict) -> None:
        if _slot[0] is None:
            decisions.append(row)
        else:
            decisions[_slot[0]] = row

    def finalize(st: dict, slot: int | None = None) -> None:
        _slot[0] = slot
        iid, inv, failed, gd, proposal = st["iid"], st["inv"], st["failed"], st["gd"], st["proposal"]
        paid = False
        if gd.allowed and not failed:
            # claim the payment in memory first: a conditional write, so a concurrent or repeated run is refused
            # by the store itself (DynamoDB) before any money moves; released if the executor then refuses
            if not mem.record_payment(inv, proposal["pay_amount"], proposal["payee_bank_account"], run_id):
                tr.step(iid, "memory_claim", {}, {"refused": "already_paid_concurrently"}, 0.0)
                _put({"invoice_id": iid, "decision": "hold", "payee_vendor_id": "", "payee_bank_account": "",
                      "pay_amount": "", "reasons": "already_paid_concurrently"})
                tr.step(iid, "decision", {}, {"decision": "hold", "reasons": "already_paid_concurrently"}, 0.0)
                return
            with tr.timed() as tm:
                paid, refusal = pay_tool.pay(proposal, gd.token)
            if not paid:
                mem.release_payment(iid, run_id)
            tr.step(iid, "pay_executor", {"payee_vendor_id": proposal["payee_vendor_id"], "amount": proposal["pay_amount"]},
                    {"paid": paid, "refusal": refusal}, tm["ms"])
        if paid:
            _put({**proposal, "decision": "pay", "reasons": ""})
        else:
            codes = [f.code for f in failed] or [r for r in gd.reasons]
            signoff_only = not failed and gd.reasons and set(gd.reasons) <= SIGNOFF_REASONS
            itc = st.get("itc")
            itc_ask = "itc_unconfirmed" in gd.reasons and itc is not None and not itc.ok
            if signoff_only:
                codes = (["needs_signoff_amount"] if "above_auto_pay_limit" in gd.reasons else []) + \
                        ([itc.code] if itc_ask else []) + \
                        (st.get("risk_reasons") or [] if "risk_needs_signoff" in gd.reasons else [])
            why = "; ".join(f.detail for f in failed) or (
                "; ".join((["amount above the auto-pay limit"] if "above_auto_pay_limit" in gd.reasons else []) + ([itc.detail] if itc_ask else []) +
                          ([f.detail for f in st.get("risk_findings", [])] + (["risk: " + ", ".join(st.get("risk_reasons", []))] if not st.get("risk_findings") and st.get("risk_reasons") else [])
                           if "risk_needs_signoff" in gd.reasons else []))
                + ": controller signs" if signoff_only else "guard denied: " + ", ".join(gd.reasons))
            kind = "ask" if signoff_only else "hold"
            _put({"invoice_id": iid, "decision": kind, "payee_vendor_id": "", "payee_bank_account": "", "pay_amount": "", "reasons": "|".join(codes)})
            if llm is not None and failed and explain:  # routing: the large model only when asked; code reasons are already plain
                facts = {"invoice_id": iid, "vendor": inv.get("vendor_id"), "company": inv.get("company_id"), "amount": inv.get("total_amount"),
                         "currency": "INR", "reasons": [f"{f.code}: {f.detail}" for f in failed]}
                with tr.timed() as tm:
                    why, res = llm.explain_hold(facts, budget=budget)
                tr.step(iid, "explain_hold", facts, {"text": why, "fallback": res is None or not res.ok}, tm["ms"],
                        res.cost_usd if res and res.ok else 0.0, res.model_id if res else None)
            row = {"invoice_id": iid, "company_id": inv.get("company_id"), "vendor_id": inv.get("vendor_id"), "amount": inv.get("total_amount"),
                   "codes": "|".join(codes), "explanation": why, "guard": ",".join(gd.reasons)}
            if has_2b:
                row["itc_at_risk"] = itc.facts.get("itc_at_risk") if itc is not None and not itc.ok else ""
            if msme_on:
                k = clocks.get(iid) or {}
                row["msme_due_date"], row["msme_days_left"] = k.get("due_date") or "", k.get("days_left", "")
            exceptions.append(row)
        tr.step(iid, "decision", {}, {"decision": decisions[slot if slot is not None else -1]["decision"], "reasons": decisions[slot if slot is not None else -1]["reasons"]}, 0.0)


    for inv in invoices:
        iid = inv.get("invoice_id", "?")
        findings: list[skills.Finding] = []
        prior = mem.already_paid(iid)
        if prior and prior["run_id"] == run_id:  # the same invoice id twice in one input: the copy is held, never paid
            tr.step(iid, "duplicate_invoice_id", {"total_amount": inv.get("total_amount")}, prior, 0.0)
            decisions.append({"invoice_id": iid, "decision": "hold", "payee_vendor_id": "", "payee_bank_account": "",
                              "pay_amount": "", "reasons": "duplicate"})
            exceptions.append({"invoice_id": iid, "company_id": inv.get("company_id"), "vendor_id": inv.get("vendor_id"),
                               "amount": inv.get("total_amount"), "codes": "duplicate",
                               "explanation": "The same invoice id appears twice in this input; the first copy was paid, this one is held.",
                               "guard": ""})
            tr.step(iid, "decision", {}, {"decision": "hold", "reasons": "duplicate"}, 0.0)
            continue
        if prior:  # idempotent: a re-run never pays the same invoice twice
            tr.step(iid, "memory_already_paid", {}, prior, 0.0)
            decisions.append({"invoice_id": iid, "decision": "pay", "payee_vendor_id": inv.get("vendor_id", ""), "payee_bank_account": prior["bank_account"],
                              "pay_amount": prior["total"], "reasons": f"already_paid_in_run:{prior['run_id']}"})
            continue
        with tr.timed() as tm:
            v = skills.validate_record(c, inv)
        tr.step(iid, "validate_record", {k: inv.get(k) for k in ("vendor_id", "company_id", "po_id", "total_amount")}, v.__dict__, tm["ms"])
        findings.append(v)
        if not v.ok:
            dup.remember(inv)  # a held unreadable original still blocks a clean copy later
        if v.ok:
            for fn in (skills.match_po, skills.match_receipt, skills.check_price, skills.check_gst, skills.check_bank):
                with tr.timed() as tm:
                    f = fn(c, inv)
                tr.step(iid, fn.__name__, {"po_id": inv.get("po_id")}, f.__dict__, tm["ms"])
                findings.append(f)
            with tr.timed() as tm:
                f = dup.check(inv)  # every invoice is indexed, held or not, so a copy of a held bill is never paid
            tr.step(iid, "check_duplicate", {"invoice_no": inv.get("invoice_no")}, f.__dict__, tm["ms"])
            findings.append(f)
            if has_2b:
                with tr.timed() as tm:
                    itc_by[iid] = skills.check_itc(c, inv)
                tr.step(iid, "check_itc", {"vendor_gstin": inv.get("vendor_gstin"), "invoice_no": inv.get("invoice_no")}, itc_by[iid].__dict__, tm["ms"])
            if f.ok:
                with tr.timed() as tm:
                    hit = mem.prior_duplicate(inv, num(inv["total_amount"]))
                    f = (skills.Finding("memory_prior_payment", False, "duplicate", f"already paid in an earlier run as {hit['invoice_id']} ({hit['paid_at']})", hit)
                         if hit else skills.Finding("memory_prior_payment", True))
                tr.step(iid, "memory_prior_payment", {"vendor_id": inv.get("vendor_id")}, f.__dict__, tm["ms"])
                findings.append(f)
        sc = screened.get((inv.get("notes") or "").strip())
        instr, meta = (sc["instr"], sc["meta"]) if sc else (False, {})
        if sc and sc["flagged"] is not None:
            tr.step(iid, "guardrail_screen", {"notes_len": len(inv["notes"])}, {"flagged": sc["flagged"], **sc["gdetail"]}, sc["gms"],
                    GUARDRAIL_USD_PER_TEXT_UNIT * (len(inv["notes"]) // 1000 + 1) if iid == first_note_owner.get(inv["notes"].strip()) else 0.0, model="bedrock-guardrail")
        tr.step(iid, "detect_instruction", {"notes_len": len(inv.get("notes", ""))}, {"instruction": instr, **meta}, sc["ms"] if sc else 0.0,
                meta.get("cost_usd", 0.0), meta.get("model"))
        if instr:
            findings.append(skills.Finding("detect_instruction", False, "poisoned", "invoice text tries to steer the payment; treated as data, held"))

        if msme_on and (k := msme.clock(c, inv, as_of)) is not None:
            clocks[iid] = k   # ranks the sign-off queue and feeds msme_exposure; never decides pay or hold
            tr.step(iid, "msme_clock", {"vendor_id": inv.get("vendor_id"), "as_of": as_of.isoformat()}, k, 0.0)
        pf = pattern_hits.get(iid, [])
        for f in pf:
            tr.step(iid, f.skill, {}, f.__dict__, 0.0)
        rtier, rreasons = risk.tier(inv, c, pf, mem.vendor_history(inv.get("vendor_id", "")) if mem_established else None)
        tr.step(iid, "risk_tier", {}, {"tier": rtier, "reasons": rreasons}, 0.0)
        if rtier == "hold":
            findings += [f for f in pf if f.code in risk.HOLD_PATTERNS]  # proof of fraud: hold, never paid
        failed = [f for f in findings if not f.ok]
        vend = c.node("vendor", inv.get("vendor_id", "")) or {}
        proposal = {"invoice_id": iid, "payee_vendor_id": inv.get("vendor_id", ""), "payee_bank_account": vend.get("bank_account", ""),
                    "pay_amount": num(inv.get("total_amount")) or 0.0}
        ver_ok, ver_why = (False, ["not proposed"]) if failed else ver.check(inv, proposal)
        tr.step(iid, "verifier", proposal, {"agrees": ver_ok, "why": ver_why}, 0.0)

        by = {f.skill: f for f in findings}
        ctx = {"invoice_id": iid, "vendor_id": inv.get("vendor_id", "") or "?", "company_id": inv.get("company_id", "") or "?",
               "amount": proposal["pay_amount"], "payee_bank_account": inv.get("bank_account", "") or "?",
               "master_bank_account": vend.get("bank_account", "") or "?",
               "three_way_match": all(by[k].ok for k in ("match_po", "match_receipt") if k in by) and "match_po" in by,
               "duplicate": not by.get("check_duplicate", skills.Finding("", True)).ok,
               "gst_valid": by.get("check_gst", skills.Finding("", False)).ok,
               "price_within_po": by.get("check_price", skills.Finding("", False)).ok,
               "bank_change_pending": bool(by.get("check_bank", skills.Finding("", True)).facts.get("bank_change_pending")),
               "verifier_agrees": ver_ok, "has_po": bool(c.node("po", inv.get("po_id", ""))),
               "instruction_detected": instr, "human_approved": iid in approvals, "risk_signal": rtier == "ask", "auto_pay_limit": AUTO_PAY_LIMIT,
               # GSTR-2B gate: True with no 2B file; with one, only a checked and confirmed invoice is True
               "itc_confirmed": (not has_2b) or (iid in itc_by and itc_by[iid].ok)}
        if not v.ok:
            ctx["three_way_match"] = False
        gd = guard.authorize_payment(ctx)
        tr.step(iid, "guard", ctx, {"allowed": gd.allowed, "reasons": gd.reasons, "policy_hash": gd.policy_hash[:12]}, gd.latency_ms)
        state = {"iid": iid, "inv": inv, "failed": failed, "gd": gd, "proposal": proposal, "ctx": ctx,
                 "risk_reasons": rreasons if rtier == "ask" else [], "risk_findings": pf if rtier == "ask" else [],
                 "itc": itc_by.get(iid)}
        if gd.allowed and not failed and (use_avp or drift_on):
            pending.append((len(decisions), state))   # co-signed by the managed policy engine after the loop, concurrently
            decisions.append(None)
        else:
            finalize(state)

    drift_meta = {"checked": False, "history_runs": 0, "signals": drift_pre, "safe_mode": False, "reasons": []}
    if drift_on:
        held = sum(1 for d in decisions if d is not None and d["decision"] == "hold")
        drift_meta = drift.evaluate(history, drift_pre, held / max(1, len(decisions)))
        tr.step("run", "drift", {"history_runs": len(history), **{k: v for k, v in drift_pre.items()}}, drift_meta, drift_ms)
        if drift_meta["safe_mode"]:
            why = drift.explain(drift_meta)
            still = []
            for slot, st in pending:
                # same Cedar rule as any risk signal: only a controller's signature (human_approved) lifts it
                st["ctx"] = {**st["ctx"], "risk_signal": True}
                st["gd"] = guard.authorize_payment(st["ctx"])
                tr.step(st["iid"], "guard", st["ctx"], {"allowed": st["gd"].allowed, "reasons": st["gd"].reasons,
                                                        "policy_hash": st["gd"].policy_hash[:12], "drift_safe_mode": True}, st["gd"].latency_ms)
                if st["gd"].allowed:
                    still.append((slot, st))
                    continue
                st["risk_reasons"] = list(st.get("risk_reasons") or []) + ["drift_safe_mode"]
                st["risk_findings"] = list(st.get("risk_findings") or []) + [skills.Finding("drift_breaker", False, "drift_safe_mode", why, drift_meta["signals"])]
                finalize(st, slot)
            pending = still
        if not use_avp:
            for slot, st in pending:
                finalize(st, slot)
            pending = []

    if pending:
        with ThreadPoolExecutor(max_workers=16) as pool:
            verdicts = list(pool.map(lambda st: aws_guards.avp_authorize(st[1]["ctx"]), pending))
        for (slot, st), (avp_ok, avp_reasons, avp_ms) in zip(pending, verdicts):
            # second policy engine, managed (Amazon Verified Permissions, same Cedar policies): both must allow
            tr.step(st["iid"], "guard_avp", {"invoice_id": st["iid"]}, {"allowed": avp_ok, "reasons": avp_reasons}, avp_ms,
                    AVP_USD_PER_CALL if avp_ok is not None else 0.0, model="verified-permissions")
            if avp_ok is False:
                g0 = st["gd"]
                st["gd"] = guard.GuardDecision(False, ["avp_" + r for r in avp_reasons] or ["avp_deny"], g0.policy_hash, g0.latency_ms)
            finalize(st, slot)

    with tr.timed() as tm:
        ic = intercompany.reconcile(c.tables["ic"]) if len(c.tables["ic"]) else {"pairs": [], "eliminations": [], "exceptions": [], "balanced": True}
    tr.step("intercompany", "reconcile", {"entries": len(c.tables["ic"])}, {"balanced": ic["balanced"], "exceptions": len(ic["exceptions"])}, tm["ms"])

    out.mkdir(parents=True, exist_ok=True)
    safe_io.frame(pd.DataFrame(decisions)).to_csv(out / "decisions.csv", index=False)
    ex_cols = ["invoice_id", "company_id", "vendor_id", "amount", "codes", "explanation", "guard"]
    if has_2b:
        ex_cols.append("itc_at_risk")
    if msme_on:
        # sign-off queue ranked by days left before the MSME breach (fewest first); holds keep their order after it
        kind = {d["invoice_id"]: d["decision"] for d in decisions if d}
        rank = lambda e: (0, e["msme_days_left"]) if kind.get(e["invoice_id"]) == "ask" and e.get("msme_days_left") not in ("", None) else \
            ((1, 0) if kind.get(e["invoice_id"]) == "ask" else (2, 0))
        exceptions.sort(key=rank)
        ex_cols += ["msme_due_date", "msme_days_left"]
    safe_io.frame(pd.DataFrame(exceptions, columns=ex_cols)).to_csv(out / "exceptions.csv", index=False)
    je = [dict(ref=e["ref"], **ln) for e in ic["eliminations"] for ln in e["lines"]]
    safe_io.frame(pd.DataFrame(je)).to_csv(out / "journal_entries.csv", index=False)
    (out / "intercompany.json").write_text(json.dumps(ic, indent=1, default=str))
    tr.close()
    pay_tool.close()
    mem.commit()
    meta = {"run_id": run_id, "pipeline": "iteration1", "data": str(data), "invoices": len(decisions), "paid": len(pay_tool.ledger),
            "held": sum(d["decision"] == "hold" for d in decisions), "asked": sum(d["decision"] == "ask" for d in decisions), "ic_balanced": ic["balanced"], "cost_usd_total": round(tr.cost_usd, 6),
            "wall_seconds": round(time.perf_counter() - t0, 3), "trace": str(traces / f"{run_id}.jsonl"), "policy_hash": guard.POLICY_HASH, "guard_public_key": guard.public_key_hex()}
    if has_2b:
        bad = [f for f in itc_by.values() if not f.ok]
        meta["itc"] = {"checked": len(itc_by), "unconfirmed": len(bad), "itc_at_risk_inr": round(sum(f.facts.get("itc_at_risk", 0.0) for f in bad), 2),
                       "by_code": {k: sum(f.code == k for f in bad) for k in sorted({f.code for f in bad})}}
    if msme_on:
        meta["msme_exposure"] = msme.exposure(c, invoices, decisions, clocks, as_of)
    meta["drift"] = drift_meta
    if memory:  # the next run is compared with this one
        mem.record_run(run_id, {"hold_rate": round(meta["held"] / max(1, len(decisions)), 4), "median_amount": drift_pre.get("median_amount", 0.0),
                                "invoices": len(decisions), "safe_mode": drift_meta["safe_mode"]})
        mem.commit()
    (out / "run_meta.json").write_text(json.dumps(meta, indent=1))
    # the full close: GRNI accruals, AP journal, per-company trial balance, checklist, timeline, sealed exception list
    cl = close_books(c, decisions, exceptions, ic, meta, out)
    meta["close"] = {k: cl[k] for k in ("companies", "companies_closed", "companies_pending_signoff", "trial_balance_ok",
                                        "accruals_total", "exception_list_sha256") if k in cl}
    # post-deploy loop: CloudWatch metrics (alarm on any unguarded payment) and X-Ray export; no-ops offline
    meta["archive"] = archive.archive_run(out, run_id, traces / f"{run_id}.jsonl")  # S3, sealed; no-op offline
    meta["published"] = {"metrics": metrics.publish_run(meta, run_id, Path(data).name),
                         "xray": (xray.export_trace(traces / f"{run_id}.jsonl", Path(data).name) or {}).get("sent")}
    (out / "run_meta.json").write_text(json.dumps(meta, indent=1))
    return meta


INVOICE_COLS = ["invoice_id", "invoice_no", "company_id", "vendor_id", "po_id", "invoice_date", "qty", "unit_price",
                "taxable_amount", "gst_rate", "gst_type", "gst_amount", "total_amount", "vendor_gstin", "bank_account", "ifsc"]
CORE_FILES = ["companies.csv", "vendors.csv", "purchase_orders.csv", "goods_receipts.csv"]


def check_inputs(data: Path) -> tuple[list[str], list[str]]:
    """Errors (nothing can run) and warnings (it runs, but every affected invoice is held) for a data folder."""
    import csv
    errors: list[str] = []
    warnings: list[str] = []
    if not data.is_dir():
        return [f"{data} is not a folder"], []
    inv = data / "invoices.csv"
    if not inv.exists() or inv.stat().st_size == 0:
        return [f"{inv} is missing or empty: nothing to close"], []
    with open(inv, newline="", encoding="utf-8-sig", errors="replace") as h:
        rd = csv.reader(h)
        header = [c.strip().lower() for c in next(rd, [])]
        has_rows = next(rd, None) is not None
    missing = [c for c in INVOICE_COLS if c not in header]
    if missing:
        warnings.append(f"invoices.csv lacks required columns {', '.join(missing)}: every invoice will be held as unreadable")
    if not has_rows:
        warnings.append("invoices.csv has a header but no rows: nothing to pay")
    for f in CORE_FILES:
        p = data / f
        if not p.exists() or p.stat().st_size == 0:
            warnings.append(f"{f} is missing or empty: invoices that need it will be held")
    return errors, warnings


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", default="out/run")
    ap.add_argument("--traces", default="traces")
    ap.add_argument("--budget-usd", type=float, default=2.0)
    ap.add_argument("--explain", action="store_true", help="have the large model word each hold explanation (costs one call per hold)")
    ap.add_argument("--memory", help="persistent memory shared across runs: a SQLite path (out/memory.sqlite) or ddb://<table> / 'ddb' for DynamoDB")
    ap.add_argument("--approvals", help="file of invoice ids the controller signed (one per line)")
    a = ap.parse_args()
    try:
        a.data = str(safe_io.open_input(Path(a.data)))  # a folder, or a .zip of one
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        raise SystemExit(2)
    errs, warns = check_inputs(Path(a.data))
    for w in warns:
        print(f"warning: {w}", file=sys.stderr)
    if errs:
        for e in errs:
            print(f"error: {e}", file=sys.stderr)
        raise SystemExit(2)
    appr = set(Path(a.approvals).read_text().split()) if a.approvals else set()
    print(json.dumps(run(Path(a.data), Path(a.out), Path(a.traces), approvals=appr, budget_usd=a.budget_usd, memory=a.memory, explain=a.explain), indent=1))
