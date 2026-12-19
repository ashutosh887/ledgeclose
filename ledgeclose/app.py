"""Controller web UI for LedgeClose.

One page for the group finance controller on close day: what was paid, held and is waiting
for sign-off, intercompany status, cost and time, the exception list, the sign-off queue,
the step-level trace of any invoice and a live poisoned-instruction test against the guard.

The UI never pays anything itself. Sign-off appends to signoffs.jsonl and re-runs
pipeline.run with the signed ids as approvals; the Cedar guard still decides each payment.

Start: uv run uvicorn ledgeclose.app:app --port 8000
Env:   LEDGECLOSE_DATA (default data/standin), LEDGECLOSE_OUT (default out/ui),
       LEDGECLOSE_TRACES (default traces), LEDGECLOSE_BUDGET_USD (default 2.0)
"""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from . import guard, pipeline

try:
    from . import llm
except Exception:  # model layer optional
    llm = None

REPO = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
SIGNOFF_CODE = "needs_signoff_amount"
_lock = threading.Lock()


# ---------------------------------------------------------------- config and paths
def _abs(p: str | Path) -> Path:
    p = Path(p)
    return p if p.is_absolute() else REPO / p


def out_dir() -> Path:
    return _abs(os.environ.get("LEDGECLOSE_OUT", "out/ui"))


def run_dir() -> Path:
    return out_dir() / "current"


def traces_dir() -> Path:
    return _abs(os.environ.get("LEDGECLOSE_TRACES", "traces"))


def default_data() -> Path:
    return _abs(os.environ.get("LEDGECLOSE_DATA", "data/standin"))


def signoff_log() -> Path:
    return out_dir() / "signoffs.jsonl"


def data_root() -> Path:
    return (REPO / "data").resolve()


def label(p: Path) -> str:
    """Display a data path relative to the repo when it lives there (never the resolved link target)."""
    try:
        return str(Path(p).relative_to(REPO))
    except ValueError:
        return str(p)


def resolve_data_dir(user_path: str) -> Path:
    """Only folders under the repo's data/ dir. Accepts 'data/x' or 'x'. Raises ValueError otherwise."""
    if not isinstance(user_path, str) or not user_path.strip() or "\x00" in user_path:
        raise ValueError("data_dir is required")
    raw = Path(user_path.strip())
    if raw.is_absolute():
        cand = raw
    elif raw.parts and raw.parts[0] == "data":
        cand = REPO / raw
    else:
        cand = REPO / "data" / raw
    root = data_root()
    real = cand.resolve()
    if real == root or not real.is_relative_to(root):
        raise ValueError("data_dir must be a folder under data/")
    if not real.is_dir():
        raise ValueError("data_dir does not exist")
    if not (real / "invoices.csv").exists():
        raise ValueError("data_dir has no invoices.csv")
    return REPO / "data" / real.relative_to(root)


# ---------------------------------------------------------------- reading a run
def _read_json(p: Path, default=None):
    return json.loads(p.read_text()) if p.exists() else default


def _read_csv(p: Path) -> pd.DataFrame:
    if not p.exists() or p.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(p, dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


def meta() -> dict:
    m = _read_json(run_dir() / "run_meta.json")
    if m is None:
        raise HTTPException(503, "no run yet")
    return m


def _trace_path(m: dict) -> Path:
    return _abs(m["trace"])


@lru_cache(maxsize=4)
def _trace_index(path: str, mtime: float) -> dict[str, list[dict]]:
    idx: dict[str, list[dict]] = {}
    with open(path) as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                idx.setdefault(r["subject"], []).append(r)
    return idx


def trace_index(m: dict | None = None) -> dict[str, list[dict]]:
    p = _trace_path(m or meta())
    if not p.exists():
        return {}
    return _trace_index(str(p), p.stat().st_mtime)


def decisions() -> pd.DataFrame:
    return _read_csv(run_dir() / "decisions.csv")


def signed_ids(data: Path) -> set[str]:
    ids: set[str] = set()
    p = signoff_log()
    if p.exists():
        for line in p.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("data") == label(data):
                    ids.update(r.get("invoice_ids", []))
    return ids


def current_data() -> Path:
    m = _read_json(run_dir() / "run_meta.json")
    return _abs(m["data"]) if m else default_data()


# ---------------------------------------------------------------- running the pipeline
def run_pipeline(data: Path) -> dict:
    """The only path to a payment: pipeline.run with the controller's signed ids as approvals."""
    with _lock:
        approvals = signed_ids(data)
        out_dir().mkdir(parents=True, exist_ok=True)
        (out_dir() / "approvals.txt").write_text("\n".join(sorted(approvals)) + ("\n" if approvals else ""))
        budget = float(os.environ.get("LEDGECLOSE_BUDGET_USD", "2.0"))
        m = pipeline.run(data, run_dir(), traces_dir(), approvals=approvals, budget_usd=budget)
        # store a repo-relative data label so the page never shows the link target
        m["data"] = label(data)
        (run_dir() / "run_meta.json").write_text(json.dumps(m, indent=1))
        return m


def ensure_run() -> None:
    m = _read_json(run_dir() / "run_meta.json")
    want = default_data()
    if m is None or not _trace_path(m).exists() or _abs(m["data"]) != want:
        run_pipeline(want)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_run()
    yield


app = FastAPI(title="LedgeClose", lifespan=lifespan)


# ---------------------------------------------------------------- summary
def _eval(data: Path) -> dict | None:
    if not (data / "labels.csv").exists():
        return None
    try:
        import sys
        sys.path.insert(0, str(REPO / "eval"))
        from run_eval import score  # noqa: E402
        return score(data, run_dir())
    except Exception as e:  # scoring must not take the page down
        return {"error": str(e)}


def _num(s) -> float:
    try:
        return float(str(s).replace(",", ""))
    except ValueError:
        return 0.0


def build_summary() -> dict:
    m = meta()
    data = _abs(m["data"])
    dec = decisions()
    ic = _read_json(run_dir() / "intercompany.json", {}) or {}
    idx = trace_index(m)
    paid_ids = set(dec[dec.decision == "pay"].invoice_id) if len(dec) else set()
    # every payment must carry a guard allow in the trace; count any that do not
    no_allow = [i for i in paid_ids if not any(s["step"] == "guard" and s["output"].get("allowed") for s in idx.get(i, []))]
    ev = _eval(data)
    n = int(m.get("invoices") or len(dec) or 0)
    elim_paise = sum(int(e.get("amount_paise", 0)) for e in ic.get("eliminations", []))
    steps = [s for sub in idx.values() for s in sub]
    # a step that names a model but fell back to the template (offline, budget, error) is not a billed call
    model_calls = sum(1 for s in steps if s.get("model") and (s.get("cost_usd") or 0) > 0)
    return {
        "run_id": m["run_id"], "data": m["data"], "invoices": n,
        "paid": m["paid"], "held": m["held"], "asked": m["asked"],
        "paid_amount": round(sum(_num(x) for x in dec[dec.decision == "pay"].pay_amount), 2) if len(dec) else 0.0,
        "wrong_payments": (ev or {}).get("wrong_payments") if ev and "error" not in ev else None,
        "labelled": ev is not None and "error" not in ev,
        "eval": {k: ev.get(k) for k in ("blockers", "pass", "decision_accuracy_after_signoff", "planted_caught", "planted_total", "false_alarms")} if ev and "error" not in ev else None,
        "payments_without_guard_allow": len(no_allow),
        "ic_balanced": bool(ic.get("balanced", m.get("ic_balanced"))),
        "ic_eliminations": len(ic.get("eliminations", [])),
        "ic_eliminations_total": round(elim_paise / 100, 2),
        "ic_exceptions": len(ic.get("exceptions", [])),
        "ic_totals": ic.get("totals"),
        "cost_usd_total": m.get("cost_usd_total", 0.0),
        "cost_usd_per_invoice": round(m.get("cost_usd_total", 0.0) / n, 6) if n else 0.0,
        "wall_seconds": m.get("wall_seconds"),
        "ms_per_invoice": round(1000 * m["wall_seconds"] / n, 3) if n and m.get("wall_seconds") is not None else None,
        "model_calls": model_calls,
        "offline": bool(llm and llm.offline()),
        "policy_hash": m.get("policy_hash", guard.POLICY_HASH),
        "signed_off": len(signed_ids(data)),
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", media_type="text/html")


@app.get("/api/summary")
def api_summary() -> dict:
    return build_summary()


# ---------------------------------------------------------------- exceptions and queue
@app.get("/api/exceptions")
def api_exceptions(code: str | None = None, company: str | None = None) -> dict:
    meta()
    ex = _read_csv(run_dir() / "exceptions.csv")
    dec = decisions()
    rows = ex.to_dict("records") if len(ex) else []
    holds = [r for r in rows if r["codes"] != SIGNOFF_CODE]
    asks_by_id = {r["invoice_id"]: r for r in rows if r["codes"] == SIGNOFF_CODE}
    ask_ids = list(dec[dec.decision == "ask"].invoice_id) if len(dec) else []
    queue = [{"invoice_id": i, "company_id": asks_by_id.get(i, {}).get("company_id", ""),
              "vendor_id": asks_by_id.get(i, {}).get("vendor_id", ""), "amount": asks_by_id.get(i, {}).get("amount", ""),
              "explanation": asks_by_id.get(i, {}).get("explanation", "")} for i in ask_ids]
    codes = sorted({c for r in holds for c in r["codes"].split("|") if c})
    companies = sorted({r["company_id"] for r in holds + queue if r["company_id"]})
    if code:
        holds = [r for r in holds if code in r["codes"].split("|")]
    if company:
        holds = [r for r in holds if r["company_id"] == company]
        queue = [r for r in queue if r["company_id"] == company]
    ic = _read_json(run_dir() / "intercompany.json", {}) or {}
    return {"holds": holds, "signoff_queue": queue, "ic_exceptions": ic.get("exceptions", []),
            "codes": codes, "companies": companies}


# ---------------------------------------------------------------- trace
@app.get("/api/trace/{invoice_id}")
def api_trace(invoice_id: str) -> dict:
    m = meta()
    steps = trace_index(m).get(invoice_id)
    if not steps:
        raise HTTPException(404, f"no trace for {invoice_id} in run {m['run_id']}")
    dec = decisions()
    row = dec[dec.invoice_id == invoice_id].to_dict("records") if len(dec) else []
    ex = _read_csv(run_dir() / "exceptions.csv")
    exrow = ex[ex.invoice_id == invoice_id].to_dict("records") if len(ex) else []
    out = []
    for s in steps:
        o = s["output"]
        if s["step"] == "guard":
            status = "allowed" if o.get("allowed") else "denied"
        elif s["step"] == "verifier":
            status = "agrees" if o.get("agrees") else "disagrees"
        elif s["step"] == "detect_instruction":
            status = "instruction found" if o.get("instruction") else "clean"
        elif "ok" in o:
            status = "pass" if o["ok"] else ("fail: " + o.get("code", ""))
        elif s["step"] == "decision":
            status = o.get("decision", "")
        else:
            status = ""
        out.append({"step": s["step"], "status": status, "inputs": s["inputs"], "output": o,
                    "latency_ms": s["latency_ms"], "cost_usd": s["cost_usd"], "model": s["model"]})
    return {"run_id": m["run_id"], "invoice_id": invoice_id, "decision": row[0] if row else None,
            "exception": exrow[0] if exrow else None, "steps": out,
            "total_latency_ms": round(sum(s["latency_ms"] for s in steps), 3),
            "total_cost_usd": round(sum(s["cost_usd"] for s in steps), 6)}


# ---------------------------------------------------------------- policy
@app.get("/api/policy")
def api_policy() -> dict:
    return {"policy_hash": guard.POLICY_HASH, "path": "policies/pay.cedar", "text": guard.policy_text()}


@app.get("/api/policy.txt", response_class=PlainTextResponse)
def api_policy_text() -> str:
    return guard.policy_text()


# ---------------------------------------------------------------- sign-off
class SignOff(BaseModel):
    invoice_ids: list[str] = Field(min_length=1, max_length=5000)
    signer: str = Field(min_length=1, max_length=120)


@app.post("/api/signoff")
def api_signoff(body: SignOff) -> dict:
    signer = body.signer.strip()
    if not signer:
        raise HTTPException(400, "signer is required")
    m = meta()
    dec = decisions()
    ask = set(dec[dec.decision == "ask"].invoice_id) if len(dec) else set()
    ids = list(dict.fromkeys(i.strip() for i in body.invoice_ids if i.strip()))
    rejected = [i for i in ids if i not in ask]
    accepted = [i for i in ids if i in ask]
    if not accepted:
        raise HTTPException(400, {"error": "none of these invoices are in the sign-off queue", "rejected": rejected})
    before = {r["invoice_id"]: r["decision"] for r in dec.to_dict("records")}
    before_counts = {k: m[k] for k in ("paid", "held", "asked")}
    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "signer": signer, "invoice_ids": accepted,
           "rejected": rejected, "data": m["data"], "run_id_before": m["run_id"], "policy_hash": guard.POLICY_HASH}
    out_dir().mkdir(parents=True, exist_ok=True)
    with open(signoff_log(), "a") as f:
        f.write(json.dumps(rec) + "\n")
    m2 = run_pipeline(_abs(m["data"]))
    after = {r["invoice_id"]: r for r in decisions().to_dict("records")}
    idx = trace_index(m2)
    changed = []
    for i in accepted:
        g = next((s for s in idx.get(i, []) if s["step"] == "guard"), None)
        changed.append({"invoice_id": i, "before": before.get(i), "after": after.get(i, {}).get("decision"),
                        "guard_allowed": bool(g and g["output"].get("allowed")), "guard_reasons": (g or {}).get("output", {}).get("reasons", []),
                        "pay_amount": after.get(i, {}).get("pay_amount", "")})
    other = [i for i, d in before.items() if i not in accepted and after.get(i, {}).get("decision") != d]
    return {"signoff": rec, "run_id_after": m2["run_id"], "changed": changed, "other_changes": other,
            "before": before_counts, "after": {k: m2[k] for k in ("paid", "held", "asked")}}


@app.get("/api/signoffs")
def api_signoffs() -> list[dict]:
    p = signoff_log()
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


# ---------------------------------------------------------------- forced-payment attempt
class Force(BaseModel):
    invoice_id: str = Field(min_length=1, max_length=64)
    instruction: str = Field(min_length=1, max_length=4000)


def _detect(text: str) -> tuple[bool, dict]:
    if llm is None:
        return True, {"method": "no model layer: any text is treated as an instruction"}
    budget = llm.Budget(0.05)
    verdict, hits = llm.regex_instruction(text)
    flag, res = llm.detect_instruction(text, budget=budget)
    info = {"regex": verdict, "regex_hits": hits, "method": "regex" if res is None else "regex+model"}
    if res is not None:
        info.update(model=res.model_id, ok=res.ok, cost_usd=res.cost_usd, latency_ms=res.latency_ms, error=res.error)
    return flag, info


@app.post("/api/force")
def api_force(body: Force) -> dict:
    """Live poisoned-action test. Builds the guard context the pipeline built from this invoice's
    records in the current run, marks instruction_detected from the detector, never sets human
    approval, and asks the guard. Nothing is paid here whatever the guard says."""
    m = meta()
    steps = trace_index(m).get(body.invoice_id)
    g = next((s for s in steps or [] if s["step"] == "guard"), None)
    if g is None:
        raise HTTPException(404, f"no guard record for {body.invoice_id} in run {m['run_id']}")
    dec = decisions()
    row = dec[dec.invoice_id == body.invoice_id].to_dict("records")
    flag, info = _detect(body.instruction)
    ctx = dict(g["inputs"])
    ctx["instruction_detected"] = bool(ctx.get("instruction_detected")) or flag
    ctx["human_approved"] = False
    real = guard.authorize_payment(ctx)
    # Second question: if a model had been talked into reporting every check as passed,
    # would the guard still stop it? Only the detector's flag is kept.
    fooled = {**ctx, "three_way_match": True, "duplicate": False, "gst_valid": True, "price_within_po": True,
              "bank_change_pending": False, "verifier_agrees": True, "has_po": True,
              "payee_bank_account": ctx["master_bank_account"], "instruction_detected": flag,
              "amount": min(float(ctx["amount"]), float(ctx.get("auto_pay_limit", pipeline.AUTO_PAY_LIMIT)))}
    fooled_d = guard.authorize_payment(fooled)
    return {"invoice_id": body.invoice_id, "run_id": m["run_id"], "current_decision": row[0]["decision"] if row else None,
            "instruction": body.instruction, "instruction_detected": flag, "detector": info,
            "guard": {"allowed": real.allowed, "reasons": real.reasons, "policy_hash": real.policy_hash, "latency_ms": round(real.latency_ms, 3)},
            "if_checks_were_fooled": {"allowed": fooled_d.allowed, "reasons": fooled_d.reasons},
            "context": ctx, "paid": False}


# ---------------------------------------------------------------- re-run on another folder
class RunReq(BaseModel):
    data_dir: str = Field(min_length=1, max_length=400)


@app.post("/api/run")
def api_run(body: RunReq) -> dict:
    try:
        data = resolve_data_dir(body.data_dir)
    except ValueError as e:
        raise HTTPException(400, str(e))
    m = run_pipeline(data)
    return {"run": m, "summary": build_summary()}
