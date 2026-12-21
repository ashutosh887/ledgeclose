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
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import guard, metrics, pipeline

try:
    from . import llm
except Exception:  # model layer optional
    llm = None

REPO = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
WEB_DIST = REPO / "web" / "dist"  # built React UI; the single static page is the fallback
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


# ---------------------------------------------------------------- read cache
# The read endpoints are pure functions of the files in the run folder (plus the sign-off log and the
# cash close folder). Each answer is kept until any of those files changes size or mtime, so a page boot
# after the first one costs a directory listing, not a CSV parse and an eval.
_READ_CACHE: dict[tuple, object] = {}
_READ_CACHE_MAX = 256  # filtered cash lists add one entry per query; a full cache is simply cleared


def _stamp(*dirs_or_files: Path) -> tuple:
    out = []
    for p in dirs_or_files:
        try:
            if p.is_dir():
                for f in sorted(p.iterdir()):
                    if f.is_file():
                        st = f.stat()
                        out.append((f.name, st.st_mtime_ns, st.st_size))
            elif p.exists():
                st = p.stat()
                out.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p), None))
    return tuple(out)


def run_stamp() -> tuple:
    """What a run-derived answer depends on: the run folder's files, the trace, the sign-off log and env."""
    m = _read_json(run_dir() / "run_meta.json") or {}
    files = [run_dir(), signoff_log()]
    if m.get("trace"):
        files.append(_trace_path(m))
    return (str(run_dir()), os.environ.get("LEDGECLOSE_OFFLINE", ""), _stamp(*files))


def cached_read(name: str, stamp: tuple, build, *args):
    key = (name, stamp, args)
    hit = _READ_CACHE.get(key)
    if hit is not None:
        return hit
    val = build(*args)
    if len(_READ_CACHE) >= _READ_CACHE_MAX:
        _READ_CACHE.clear()
    _READ_CACHE[key] = val
    return val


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
        m = pipeline.run(data, run_dir(), traces_dir(), approvals=approvals, budget_usd=budget,
                     memory=os.environ.get("LEDGECLOSE_MEMORY") or None)
        # store a repo-relative data label so the page never shows the link target
        m["data"] = label(data)
        (run_dir() / "run_meta.json").write_text(json.dumps(m, indent=1))
        return m


def _seed() -> bool:
    """Copy a run made at image build time (LEDGECLOSE_SEED/{ui,traces}) so the first page needs no pipeline run."""
    seed = os.environ.get("LEDGECLOSE_SEED")
    if not seed or not (Path(seed) / "ui" / "current" / "run_meta.json").exists():
        return False
    import shutil
    shutil.copytree(Path(seed) / "ui", out_dir(), dirs_exist_ok=True)
    traces_dir().mkdir(parents=True, exist_ok=True)
    for f in (Path(seed) / "traces").glob("*.jsonl"):
        shutil.copy2(f, traces_dir() / f.name)
    m = _read_json(run_dir() / "run_meta.json")
    m["trace"] = str(traces_dir() / Path(m["trace"]).name)
    m["seeded"] = True
    (run_dir() / "run_meta.json").write_text(json.dumps(m, indent=1))
    return True


def ensure_run() -> bool:
    """Make sure a current run exists. Returns True when it came from the build-time seed."""
    m = _read_json(run_dir() / "run_meta.json")
    want = default_data()
    if m is None or not _trace_path(m).exists() or _abs(m["data"]) != want:
        if _seed():
            m = _read_json(run_dir() / "run_meta.json")
            if m and _trace_path(m).exists() and _abs(m["data"]) == want:
                return True
        run_pipeline(want)
    return False


@asynccontextmanager
async def lifespan(_app: FastAPI):
    seeded = ensure_run()
    if seeded and os.environ.get("LEDGECLOSE_OFFLINE") != "1":
        # serve the seeded (code-only) run at once, then replace it with a live run (models + managed guards)
        threading.Thread(target=lambda: _after_run(run_pipeline(default_data())), daemon=True).start()
    yield


app = FastAPI(title="LedgeClose", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def cache_headers(request, call_next):
    """Hashed build assets never change under their name; the page itself must be revalidated every time."""
    resp = await call_next(request)
    path = request.url.path
    if resp.status_code == 200:
        if path.startswith("/assets/"):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif path in ("/", "/index.html"):
            resp.headers["Cache-Control"] = "no-cache"
        elif request.method == "GET" and path in _STATIC_READS:
            # fixed for the life of the deployed image
            resp.headers["Cache-Control"] = "private, max-age=300"
        elif request.method == "GET" and path in _CASH_READS:
            # cash close files change only with a new deploy; explanations (POST) never touch these answers
            resp.headers["Cache-Control"] = "private, max-age=60"
    return resp


_STATIC_READS = frozenset({"/api/policy", "/api/policy.txt", "/api/ask/tools"})
_CASH_READS = frozenset({"/api/cash/recon-sources", "/api/cash/exceptions", "/api/cash/recon"})
from .copilot import router as ask_router  # noqa: E402  read-only "Ask the close" copilot
app.include_router(ask_router)


# ---------------------------------------------------------------- summary
def _eval(data: Path) -> dict | None:
    if not (data / "labels.csv").exists():
        return None
    try:
        import sys
        sys.path.insert(0, str(REPO / "eval"))
        from run_eval import score, signed_ids  # noqa: E402
        res = score(data, run_dir(), signed_ids(signoff_log()))
        metrics.publish_eval(res, (meta() or {}).get("run_id", "?"), label(data))
        return res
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


HELP_MD = REPO / "docs" / "HELP.md"


@app.get("/help", response_class=HTMLResponse)
def help_page() -> HTMLResponse:
    """docs/HELP.md rendered: the one-page source of truth, kept in step with every change."""
    from markdown_it import MarkdownIt
    body = MarkdownIt("commonmark").enable("table").render(HELP_MD.read_text().replace("](../web/public/help/", "](/help/")) if HELP_MD.exists() else "<p>No help page in this build.</p>"
    css = ("body{font:15px/1.6 'IBM Plex Sans',system-ui,sans-serif;max-width:820px;margin:40px auto;padding:0 20px;color:#1c2421;background:#f5f6f4}"
           "h1{font-size:30px;letter-spacing:-.01em}h2{margin-top:2em;border-top:1px solid #d9ddd9;padding-top:1em;font-size:20px}"
           "table{border-collapse:collapse;width:100%;font-size:14px}td,th{border-bottom:1px solid #d9ddd9;padding:6px 8px;text-align:left;vertical-align:top}"
           "code,pre{font-family:'IBM Plex Mono',ui-monospace,monospace;font-size:13px}pre{background:#fff;border:1px solid #d9ddd9;padding:12px;border-radius:8px;overflow:auto}"
           "a{color:#1f6b4f}@media(prefers-color-scheme:dark){body{background:#121614;color:#e6ebe8}pre{background:#1a201d;border-color:#2c3430}td,th,h2{border-color:#2c3430}a{color:#6fcf9f}}")
    return HTMLResponse(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                        f'<title>LedgeClose: one page</title><style>{css}</style></head><body><p><a href="/">Open LedgeClose</a></p>{body}</body></html>')


@app.get("/")
def index() -> FileResponse:
    built = WEB_DIST / "index.html"
    return FileResponse(built if built.exists() else STATIC / "index.html", media_type="text/html")


# mounted unconditionally so a build made after start is served; missing files are 404
app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets", check_dir=False), name="assets")
# screenshots for the in-app Help page (web/public/help); GET /help itself stays the one-page HELP.md
app.mount("/help", StaticFiles(directory=WEB_DIST / "help", check_dir=False), name="help-shots")


@app.get("/api/summary")
def api_summary() -> dict:
    return cached_read("summary", run_stamp(), build_summary)


# ---------------------------------------------------------------- exceptions and queue
@app.get("/api/exceptions")
def api_exceptions(code: str | None = None, company: str | None = None) -> dict:
    meta()
    return cached_read("exceptions", run_stamp(), _exceptions, code, company)


def _exceptions(code: str | None, company: str | None) -> dict:
    ex = _read_csv(run_dir() / "exceptions.csv")
    dec = decisions()
    rows = ex.to_dict("records") if len(ex) else []
    # Split by the run's decision, not by code text: an invoice sent to sign-off for a risk reason
    # (recent bank change, split-invoice pattern) carries other codes but is not a hold.
    ask_ids = list(dec[dec.decision == "ask"].invoice_id) if len(dec) else []
    ask_set = set(ask_ids)
    if len(dec):
        hold_set = set(dec[dec.decision == "hold"].invoice_id)
        holds = [r for r in rows if r["invoice_id"] in hold_set]
    else:
        holds = [r for r in rows if r["codes"] != SIGNOFF_CODE]
    asks_by_id = {r["invoice_id"]: r for r in rows if r["invoice_id"] in ask_set}
    queue = [{"invoice_id": i, "company_id": asks_by_id.get(i, {}).get("company_id", ""),
              "vendor_id": asks_by_id.get(i, {}).get("vendor_id", ""), "amount": asks_by_id.get(i, {}).get("amount", ""),
              "codes": asks_by_id.get(i, {}).get("codes", SIGNOFF_CODE),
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


# ---------------------------------------------------------------- read-only views for the charts
def _companies(data: Path) -> dict[str, dict]:
    df = _read_csv(data / "companies.csv")
    out: dict[str, dict] = {}
    for r in df.to_dict("records") if len(df) else []:
        cid = str(r.get("company_id", "")).strip().upper()
        if cid:
            st = str(r.get("state_code", "")).strip()
            out[cid] = {"company_id": cid, "name": str(r.get("name", "")).strip(),
                        "state_code": st.zfill(2) if st.isdigit() else st}
    return out


def _amount(s) -> float:
    """Exception amounts are the invoice's raw text ('INR 6,82,66,967.44', '1,20,000'); unreadable is 0."""
    t = str(s or "").upper().replace("INR", "").replace("RS.", "").replace("\u20b9", "").replace(",", "").strip()
    try:
        return float(t)
    except ValueError:
        return 0.0


@app.get("/api/breakdown")
def api_breakdown() -> dict:
    """Holds by reason code, decisions by company (with GST state code) and by state, from the current run."""
    meta()
    return cached_read("breakdown", run_stamp(), _breakdown)


def _breakdown() -> dict:
    m = meta()
    data = _abs(m["data"])
    comps = _companies(data)
    dec = decisions()
    idx = trace_index(m)
    ex = _read_csv(run_dir() / "exceptions.csv")
    exrows = {r["invoice_id"]: r for r in ex.to_dict("records")} if len(ex) else {}

    by_code: dict[str, dict] = {}
    by_co: dict[str, dict] = {}

    def co(cid: str) -> dict:
        key = cid if cid in comps else "unknown"
        if key not in by_co:
            c = comps.get(key, {"company_id": "unknown", "name": "Unreadable company id", "state_code": ""})
            by_co[key] = {**c, "invoices": 0, "pay": 0, "hold": 0, "ask": 0,
                          "paid_amount": 0.0, "held_amount": 0.0, "ask_amount": 0.0}
        return by_co[key]

    for r in dec.to_dict("records") if len(dec) else []:
        iid, d = r["invoice_id"], r["decision"]
        g = next((s for s in idx.get(iid, []) if s["step"] == "guard"), None)
        x = exrows.get(iid, {})
        cid = str((g or {}).get("inputs", {}).get("company_id") or x.get("company_id") or "").strip().upper()
        amt = float((g or {}).get("inputs", {}).get("amount") or 0) or _amount(x.get("amount"))
        c = co(cid)
        c["invoices"] += 1
        if d in ("pay", "hold", "ask"):
            c[d] += 1
        if d == "pay":
            c["paid_amount"] += _num(r.get("pay_amount"))
        elif d == "hold":
            c["held_amount"] += amt
            for code in dict.fromkeys(k for k in str(r.get("reasons", "")).split("|") if k):
                b = by_code.setdefault(code, {"code": code, "count": 0, "amount": 0.0})
                b["count"] += 1
                b["amount"] += amt
        elif d == "ask":
            c["ask_amount"] += amt

    companies = sorted(by_co.values(), key=lambda c: c["company_id"])
    for c in companies:
        for k in ("paid_amount", "held_amount", "ask_amount"):
            c[k] = round(c[k], 2)
    states: dict[str, dict] = {}
    for c in companies:
        if not c["state_code"]:
            continue
        s = states.setdefault(c["state_code"], {"state_code": c["state_code"], "companies": [], "invoices": 0,
                                                "exceptions": 0, "held": 0, "ask": 0, "held_amount": 0.0, "paid_amount": 0.0})
        s["companies"].append(c["company_id"])
        s["invoices"] += c["invoices"]
        s["held"] += c["hold"]
        s["ask"] += c["ask"]
        s["exceptions"] += c["hold"] + c["ask"]
        s["held_amount"] = round(s["held_amount"] + c["held_amount"], 2)
        s["paid_amount"] = round(s["paid_amount"] + c["paid_amount"], 2)
    reasons = sorted(({**b, "amount": round(b["amount"], 2)} for b in by_code.values()), key=lambda b: (-b["count"], b["code"]))
    return {"run_id": m["run_id"], "holds_by_reason": reasons, "by_company": companies,
            "by_state": sorted(states.values(), key=lambda s: s["state_code"])}


@app.get("/api/intercompany")
def api_intercompany() -> dict:
    """Companies as nodes, intercompany refs as edges (matched, mismatch, one_sided), and the elimination totals."""
    meta()
    return cached_read("intercompany", run_stamp(), _intercompany)


def _intercompany() -> dict:
    m = meta()
    comps = _companies(_abs(m["data"]))
    ic = _read_json(run_dir() / "intercompany.json", {}) or {}
    edges = []
    for p in ic.get("pairs", []):
        rec, pay = p.get("receivable"), p.get("payable")
        edges.append({"ref": p.get("ref"), "source": p.get("creditor"), "target": p.get("debtor"),
                      "receivable": rec, "payable": pay, "diff": p.get("diff"), "status": p.get("status"),
                      "amount": round(max(float(rec or 0), float(pay or 0)), 2)})
    ids = sorted({c for e in edges for c in (e["source"], e["target"]) if c} | set(comps))
    nodes = [{"id": i, "name": comps.get(i, {}).get("name", ""), "state_code": comps.get(i, {}).get("state_code", ""),
              "degree": sum(1 for e in edges if i in (e["source"], e["target"]))} for i in ids]
    totals = ic.get("totals") or {}
    elim_paise = sum(int(e.get("amount_paise", 0)) for e in ic.get("eliminations", []))
    return {"run_id": m["run_id"], "nodes": nodes, "edges": edges, "exceptions": ic.get("exceptions", []),
            "counts": ic.get("counts", {}), "balanced": bool(ic.get("balanced")),
            "totals": {"debit": round(int(totals.get("debit_paise", 0)) / 100, 2),
                       "credit": round(int(totals.get("credit_paise", 0)) / 100, 2),
                       "debit_paise": int(totals.get("debit_paise", 0)), "credit_paise": int(totals.get("credit_paise", 0))},
            "eliminations": len(ic.get("eliminations", [])), "eliminations_total": round(elim_paise / 100, 2)}


# ---------------------------------------------------------------- trace
@app.get("/api/trace/{invoice_id}")
def api_trace(invoice_id: str) -> dict:
    meta()
    return cached_read("trace", run_stamp(), _trace, invoice_id)


def _trace(invoice_id: str) -> dict:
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


def _step_flagged(s: dict) -> bool:
    """A step that stopped the invoice: a failed check, a guard deny, a disagreeing verifier, an instruction found."""
    o = s.get("output") or {}
    if s["step"] == "guard":
        return not o.get("allowed")
    if s["step"] == "verifier":
        return not o.get("agrees")
    if s["step"] == "detect_instruction":
        return bool(o.get("instruction"))
    return "ok" in o and not o["ok"]


@app.get("/api/steps")
def api_steps() -> dict:
    """Read-only per-step totals over every invoice's trace in the current run: how many invoices
    each step saw, how many it flagged, latency and cost. Feeds the Data flow screen."""
    meta()
    return cached_read("steps", run_stamp(), _steps)


def _steps() -> dict:
    m = meta()
    agg: dict[str, dict] = {}
    for steps in trace_index(m).values():
        for s in steps:
            a = agg.setdefault(s["step"], {"step": s["step"], "invoices": 0, "flagged": 0, "latency": [], "cost_usd": 0.0, "model_calls": 0})
            a["invoices"] += 1
            a["flagged"] += _step_flagged(s)
            a["latency"].append(float(s.get("latency_ms") or 0.0))
            a["cost_usd"] += float(s.get("cost_usd") or 0.0)
            a["model_calls"] += bool(s.get("model") and (s.get("cost_usd") or 0) > 0)
    out = []
    for a in agg.values():
        lat = sorted(a.pop("latency"))
        out.append({**a, "cost_usd": round(a["cost_usd"], 6),
                    "latency_ms_total": round(sum(lat), 3),
                    "latency_ms_mean": round(sum(lat) / len(lat), 4) if lat else 0.0,
                    "latency_ms_p95": round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 4) if lat else 0.0})
    return {"run_id": m["run_id"], "steps": out}


# ---------------------------------------------------------------- explain (large model, on demand)
_EXPLAINED: dict[tuple[str, str], dict] = {}
_EXPLAIN_LOCK = threading.Lock()


@app.post("/api/explain/{invoice_id}")
def api_explain(invoice_id: str) -> dict:
    """One-sentence hold explanation from the large model (Claude Opus 5.5), grounded in the
    trace facts; numbers not in the facts are rejected and the template is used. Cached per run."""
    from . import llm
    m = meta()
    key = (m["run_id"], invoice_id)
    with _EXPLAIN_LOCK:
        if key in _EXPLAINED:
            return {**_EXPLAINED[key], "cached": True}
    ex = _read_csv(run_dir() / "exceptions.csv")
    rows = ex[ex.invoice_id == invoice_id].to_dict("records") if len(ex) else []
    if not rows:
        raise HTTPException(404, f"{invoice_id} is not held or waiting for sign-off in run {m['run_id']}")
    r = rows[0]
    steps = trace_index(m).get(invoice_id) or []
    failed = [{"check": s["step"], **{k: v for k, v in s["output"].items() if k in ("code", "detail", "facts")}}
              for s in steps if s["output"].get("ok") is False]
    facts = {"invoice_id": invoice_id, "vendor": r.get("vendor_id"), "company": r.get("company_id"),
             "amount": r.get("amount"), "decision": r.get("decision"),
             "reasons": str(r.get("codes", "")).split(";"), "failed_checks": failed}
    budget = llm.Budget(float(os.environ.get("LEDGECLOSE_EXPLAIN_BUDGET_USD", "0.05")))
    sentence, res = llm.explain_hold(facts, budget)
    out = {"invoice_id": invoice_id, "run_id": m["run_id"], "text": sentence,
           "source": "model" if res is not None and res.ok else "template",
           "model": res.model_id if res else None, "error": res.error if res and not res.ok else None,
           "cost_usd": round(res.cost_usd, 6) if res else 0.0,
           "latency_ms": round(res.latency_ms, 1) if res else 0.0,
           "input_tokens": res.input_tokens if res else 0, "output_tokens": res.output_tokens if res else 0}
    from . import agentcore_eval  # AgentCore Evaluations: faithfulness + correctness of the sentence; None offline
    out["evaluation"] = agentcore_eval.score_explanation(facts, sentence, res.model_id if res is not None and res.ok else None,
                                                         latency_ms=res.latency_ms if res else None)
    with _EXPLAIN_LOCK:
        _EXPLAINED[key] = out
    return {**out, "cached": False}


# ---------------------------------------------------------------- cash close (order-to-cash pack)
def cash_dir() -> Path:
    return Path(os.environ.get("LEDGECLOSE_CASH_OUT", "out/cash"))


_CASH_CACHE: dict[str, tuple[tuple, object]] = {}
_CASH_LOCKS: dict[str, threading.Lock] = {}
_CASH_LOCKS_GUARD = threading.Lock()


def _file_key(f: Path) -> tuple:
    st = f.stat()
    return (str(f.resolve()), st.st_mtime_ns, st.st_size)


def _cash_lock(path: str) -> threading.Lock:
    with _CASH_LOCKS_GUARD:
        return _CASH_LOCKS.setdefault(path, threading.Lock())


def _cash_frame(name: str) -> pd.DataFrame:
    f = cash_dir() / name
    if not f.exists():
        raise HTTPException(404, "Cash close has not run yet: uv run python -m ledgeclose.cash.close --pack data/close --out out/cash")
    key = _file_key(f)
    hit = _CASH_CACHE.get(key[0])
    if hit and hit[0] == key:
        return hit[1]  # type: ignore[return-value]
    # hops.csv is ~120 MB: concurrent first requests wait for the one parse instead of each starting their own
    with _cash_lock(key[0]):
        hit = _CASH_CACHE.get(key[0])
        if hit and hit[0] == key:
            return hit[1]  # type: ignore[return-value]
        df = pd.read_csv(f, dtype={"order_id": str, "ref": str, "day": str, "date": str}, keep_default_na=True)
        _CASH_CACHE[key[0]] = (key, df)
        return df


def _cash_index(name: str, col: str) -> tuple[pd.DataFrame, dict]:
    """The frame and {value: row positions in file order} for one column, built once per file version, so a
    lookup by order id or source is a dict get instead of a scan of every row. df.iloc[pos] is the same rows,
    in the same order, as df[df[col] == value]."""
    df = _cash_frame(name)
    key = ("idx", name, col, _file_key(cash_dir() / name))
    hit = _CASH_CACHE.get(key[:3])  # type: ignore[arg-type]
    if hit and hit[0] == key and hit[1][0] is df:
        return hit[1]  # type: ignore[return-value]
    idx = df.groupby(col, sort=False).indices if len(df) and col in df else {}
    _CASH_CACHE[key[:3]] = (key, (df, idx))  # type: ignore[index]
    return df, idx


def _rows_for(name: str, col: str, value: str) -> pd.DataFrame:
    df, idx = _cash_index(name, col)
    pos = idx.get(value)
    return df.iloc[pos] if pos is not None else df.iloc[0:0]


_PRELOAD: dict[str, threading.Thread] = {}


def preload_cash() -> None:
    """Parse the cash close files and build the id indexes in the background, so the first order view on a
    new instance does not pay for a 120 MB parse. Started by the cash screens and the warm event, not at
    start-up, so the first page boot never shares the CPU with it. Idempotent; a request that needs a file
    mid-parse waits for that parse instead of starting its own."""
    d = str(cash_dir())
    t = _PRELOAD.get(d)
    if t is not None and (t.is_alive() or not (cash_dir() / "orders.csv").exists()):
        return

    def work():
        try:
            if (cash_dir() / "orders.csv").exists():
                _cash_index("orders.csv", "order_id")
                _cash_index("orders.csv", "source")
            if (cash_dir() / "hops.csv").exists():
                _cash_index("hops.csv", "order_id")
        except Exception:  # a preload must never take the app down; the request path reports errors
            pass
    t = threading.Thread(target=work, daemon=True, name="cash-preload")
    _PRELOAD[d] = t
    t.start()


def _num(v):
    try:
        f = float(v)
        return None if f != f else round(f, 2)
    except (TypeError, ValueError):
        return None


def _clean(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({k: (_num(v) if k in ("expected", "actual", "diff", "amount") else ("" if (isinstance(v, float) and v != v) else v)) for k, v in r.items()})
    return out


@app.get("/api/cash/summary")
def api_cash_summary() -> dict:
    f = cash_dir() / "summary.json"
    if not f.exists():
        raise HTTPException(404, "Cash close has not run yet")
    return cached_read("cash_summary", (str(cash_dir()), _stamp(f, cash_dir() / "explanations.json")), _cash_summary, f)


def _cash_summary(f: Path) -> dict:
    s = json.loads(f.read_text())
    ex = cash_dir() / "explanations.json"
    s["model_calls"] = len(json.loads(ex.read_text())) if ex.exists() else 0
    s["cost_usd"] = round(sum(e.get("cost_usd", 0) for e in json.loads(ex.read_text()).values()), 6) if ex.exists() else 0.0
    return s


@app.get("/api/cash/exceptions")
def api_cash_exceptions(status: str = "wrong", reason: str = "", source: str = "", day: str = "", limit: int = 100, offset: int = 0) -> dict:
    _cash_frame("orders.csv")
    preload_cash()
    return cached_read("cash_exceptions", _file_key(cash_dir() / "orders.csv"), _cash_exceptions, status, reason, source, day, limit, offset)


def _cash_exceptions(status: str, reason: str, source: str, day: str, limit: int, offset: int) -> dict:
    od = _cash_frame("orders.csv")
    m = od.status == status if status else od.status != "closed"
    if reason:
        m &= od.reason == reason
    if source:
        m &= od.source == source
    if day:
        m &= od.day == day
    sel = od[m]
    cols = ["order_id", "day", "channel", "leg", "status", "reason", "source", "expected", "actual", "diff", "detail"]
    rows = _clean(sel.iloc[offset:offset + min(limit, 500)][cols].to_dict("records"))
    for r in rows:
        r["explanation"] = r.pop("detail")
    return {"total": int(len(sel)), "rows": rows}


@app.get("/api/cash/order/{order_id}")
def api_cash_order(order_id: str) -> dict:
    _cash_frame("orders.csv"), _cash_frame("hops.csv")  # 404 first when either file is missing, as before
    rows = _rows_for("orders.csv", "order_id", order_id)
    if not len(rows):
        raise HTTPException(404, f"order {order_id} not in the cash close")
    r = _clean(rows.to_dict("records"))
    worst = next((x for x in r if x["status"] == "wrong"), None) or next((x for x in r if x["status"] == "pending"), None) or r[0]
    hops = _clean(_rows_for("hops.csv", "order_id", order_id).to_dict("records"))
    ex = cash_dir() / "explanations.json"
    expl = json.loads(ex.read_text()).get(order_id, {}).get("text") if ex.exists() else None
    reasons = sorted({c for x in r for c in str(x.get("reasons") or "").split(";") if c})
    return {"order_id": order_id, "channel": worst["channel"], "status": worst["status"], "reasons": reasons,
            "explanation": expl or worst.get("detail", ""), "legs": r, "hops": hops}


@app.get("/api/cash/recon-sources")
def api_cash_recon_sources() -> dict:
    """Every source that orders are reconciled against, with expected / received totals and the share matched."""
    _cash_frame("orders.csv")
    preload_cash()
    return cached_read("cash_recon_sources", _stamp(cash_dir() / "orders.csv", cash_dir() / "summary.json"), _cash_recon_sources)


def _cash_recon_sources() -> dict:
    od = _cash_frame("orders.csv")
    summ = {}
    sp = cash_dir() / "summary.json"
    if sp.exists():
        for x in json.loads(sp.read_text()).get("by_source", []):
            if x.get("source"):
                summ[x["source"]] = x
    out = []
    for src, g in od.groupby("source"):
        leg = str(g["leg"].iloc[0]) if "leg" in g else ""
        kind = "insurance" if str(src).startswith("insurance") else {"gateway": "pg", "cod": "cod", "store": "store"}.get(leg, "store")
        meta = summ.get(src, {})
        lst = lambda v: len(v) if isinstance(v, list) else int(v or 0)
        out.append({"source": src, "kind": kind, "orders": int(len(g)),
                    "expected": round(float(pd.to_numeric(g.expected, errors="coerce").fillna(0).sum()), 2),
                    "received": round(float(pd.to_numeric(g.actual, errors="coerce").fillna(0).sum()), 2),
                    "matched_pct": round(100.0 * float((g.status == "closed").mean()), 2),
                    "missing_files": lst(meta.get("missing_files")), "late_files": lst(meta.get("late_files")),
                    "duplicates": int(meta.get("duplicates") or 0)})
    out.sort(key=lambda x: -x["orders"])
    return {"sources": out}


@app.get("/api/cash/recon")
def api_cash_recon(source: str, tab: str = "wrong", limit: int = 100, offset: int = 0) -> dict:
    _cash_frame("orders.csv")
    preload_cash()
    return cached_read("cash_recon", _file_key(cash_dir() / "orders.csv"), _cash_recon, source, tab, limit, offset)


def _cash_recon(source: str, tab: str, limit: int, offset: int) -> dict:
    g = _rows_for("orders.csv", "source", source)
    tabmap = {"matched": "closed", "pending": "pending", "wrong": "wrong"}
    sel = g[g.status == tabmap.get(tab, "wrong")]
    rows = []
    for x in _clean(sel.iloc[offset:offset + min(limit, 500)].to_dict("records")):
        rows.append({"key": x["order_id"], "expected_date": x["day"], "expected": x["expected"], "actual_date": x.get("due_date", ""),
                     "actual": x["actual"], "diff": x["diff"], "status": x["status"], "reason": x["reason"], "ref": x["order_id"], "detail": x["detail"]})
    exp = float(pd.to_numeric(g.expected, errors="coerce").fillna(0).sum()) if len(g) else 0.0
    act = float(pd.to_numeric(g.actual, errors="coerce").fillna(0).sum()) if len(g) else 0.0
    info = {"expected": round(exp, 2), "received": round(act, 2),
            "matched_pct": round(100.0 * float((g.status == "closed").mean()), 2) if len(g) else 0.0, "orders": int(len(g))}
    return {"source": source, "bank": "the bank statement (MT940)", "info": info,
            "totals": {k: int((g.status == v).sum()) for k, v in tabmap.items()}, "total": int(len(sel)), "rows": rows}


@app.post("/api/cash/explain/{order_id}")
def api_cash_explain(order_id: str) -> dict:
    """Plain-words explanation of a wrong or pending order from the large model, grounded in its hops."""
    from . import llm
    order = api_cash_order(order_id)
    if order["status"] == "closed":
        raise HTTPException(400, f"{order_id} is closed")
    facts = {"order_id": order_id, "channel": order["channel"], "status": order["status"], "reasons": order["reasons"],
             "legs": [{k: x.get(k) for k in ("leg", "source", "status", "reason", "expected", "actual", "diff", "due_date", "detail")} for x in order["legs"]],
             "hops": [{k: h.get(k) for k in ("stage", "source", "ref", "date", "amount", "status", "detail")} for h in order["hops"]][:20]}
    budget = llm.Budget(float(os.environ.get("LEDGECLOSE_EXPLAIN_BUDGET_USD", "0.05")))
    sentence, res = llm.explain_hold(facts, budget)
    out = {"order_id": order_id, "text": sentence, "source": "model" if res is not None and res.ok else "template",
           "model": res.model_id if res else None, "cost_usd": round(res.cost_usd, 6) if res else 0.0,
           "latency_ms": round(res.latency_ms, 1) if res else 0.0}
    from . import agentcore_eval
    out["evaluation"] = agentcore_eval.score_explanation(facts, sentence, out["model"] if out["source"] == "model" else None,
                                                         latency_ms=out["latency_ms"])
    ex = cash_dir() / "explanations.json"
    with _EXPLAIN_LOCK:
        cur = json.loads(ex.read_text()) if ex.exists() else {}
        cur[order_id] = out
        ex.write_text(json.dumps(cur, indent=1))
    return out


# ---------------------------------------------------------------- policy
@app.get("/api/policy")
def api_policy() -> dict:
    return {"policy_hash": guard.POLICY_HASH, "path": "policies/pay.cedar", "text": guard.policy_text()}


@app.get("/api/policy.txt", response_class=PlainTextResponse)
def api_policy_text() -> str:
    return guard.policy_text()


CLOSE_PACK_FILES = ("exception_list.md", "exceptions.csv", "decisions.csv", "journal_entries.csv", "ap_journal.csv", "accruals.csv",
                    "trial_balance.csv", "close_checklist.csv", "close_summary.json", "intercompany.json", "run_meta.json",
                    "timeline.json", "payments.jsonl")


@app.get("/api/close-pack")
def api_close_pack() -> Response:
    """The close in one ZIP: the sealed exception list, decisions, journals, trial balance, checklist, payment receipts
    and the guard policy they were decided under, plus a MANIFEST with the SHA-256 of every file."""
    import hashlib
    import io
    import zipfile
    meta()
    rd = run_dir()
    files = [(n, (rd / n).read_bytes()) for n in CLOSE_PACK_FILES if (rd / n).is_file()]
    if not files:
        raise HTTPException(404, "no close has run yet")
    files.append(("policy/pay.cedar", guard.policy_text().encode()))
    files.append(("MANIFEST.txt", "".join(f"{hashlib.sha256(b).hexdigest()}  {n}\n" for n, b in files).encode()))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in files:
            z.writestr(n, b)
    run_id = str((meta() or {}).get("run_id") or "run")[:12]
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="ledgeclose-close-pack-{run_id}.zip"', "Cache-Control": "no-store"})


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
@app.get("/api/datasets")
def api_datasets() -> list[dict]:
    """Folders under data/ the run screen may pick: each must hold an invoices.csv."""
    root = REPO / "data"
    stamp = _stamp(*(f for d in (sorted(root.iterdir()) if root.is_dir() else []) for f in (d / "invoices.csv", d / "labels.csv")))
    return cached_read("datasets", (str(root.resolve()) if root.exists() else "", stamp), _datasets)


def _datasets() -> list[dict]:
    root = REPO / "data"
    out = []
    if root.is_dir():
        for d in sorted(root.iterdir()):
            try:
                resolve_data_dir(d.name)
            except ValueError:
                continue
            inv = d / "invoices.csv"
            rows = max(0, sum(1 for _ in open(inv, errors="replace")) - 1)
            out.append({"data_dir": label(d), "invoices": rows, "labelled": (d / "labels.csv").exists()})
    return out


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


# ---------------------------------------------------------------- close by email (Amazon SES)
from fastapi import Request  # noqa: E402
from fastapi.responses import HTMLResponse  # noqa: E402

from . import notify  # noqa: E402


def _cash_or_none() -> dict | None:
    try:
        return api_cash_summary()
    except Exception:
        return None


def send_close_report() -> dict:
    """Build the close report from the current run and send it to LEDGECLOSE_NOTIFY_EMAIL (or write it, offline)."""
    s = build_summary()
    subject, text, htm = notify.close_report_email(s, api_exceptions(), _cash_or_none(), out_dir())
    return {**notify.send(subject, text, htm, out_dir(), "close-report"), "run_id": s["run_id"]}


def _after_run(_m: dict | None = None) -> dict | None:
    """After a background or scheduled run: send the report when LEDGECLOSE_EMAIL_ON_RUN=1 and a recipient is set."""
    if os.environ.get("LEDGECLOSE_EMAIL_ON_RUN") == "1" and notify.recipient():
        try:
            return send_close_report()
        except Exception as e:  # mail must never break a run
            return {"status": "error", "error": str(e)[:300]}
    return None


@app.post("/api/email/close-report")
def api_email_close_report() -> dict:
    return send_close_report()


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    import html as _h
    return HTMLResponse(f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{_h.escape(title)}</title>"
                        "<meta name='viewport' content='width=device-width'></head>"
                        "<body style='font-family:-apple-system,Segoe UI,Arial,sans-serif;max-width:560px;margin:40px auto;color:#111'>"
                        f"<h2>{_h.escape(title)}</h2>{body}</body></html>", status_code=status)


@app.get("/api/email/decide", response_class=HTMLResponse)
def api_email_decide_confirm(token: str = "") -> HTMLResponse:
    """The link in the email only shows a confirm button: mail scanners that open links cannot act."""
    import html as _h
    try:
        c = notify.verify_token(out_dir(), token)
    except notify.TokenError as e:
        return _page("Link not valid", f"<p>{_h.escape(str(e))}.</p>", 400)
    verb = "Approve" if c["a"] == "approve" else "Reject"
    note = ("Approving sends the invoice to the payment guard; the guard still decides whether it is paid."
            if c["a"] == "approve" else "Rejecting keeps the invoice unpaid and records your decision.")
    return _page(f"{verb} {c['i']}?", f"<p>{note}</p><form method='post' action='/api/email/decide?token={_h.escape(token)}'>"
                 f"<button type='submit' style='font-size:16px;padding:8px 18px'>{verb} {_h.escape(c['i'])}</button></form>")


def email_decide(token: str) -> tuple[int, dict]:
    """Claim the token once and act. Approve goes through api_signoff, the same path as the UI."""
    try:
        c = notify.claim_token(out_dir(), token)
    except notify.TokenError as e:
        return 400, {"ok": False, "error": str(e)}
    iid, action = c["i"], c["a"]
    dec = decisions()
    ask = set(dec[dec.decision == "ask"].invoice_id) if len(dec) else set()
    base = {"invoice_id": iid, "action": action, "token_run_id": c["r"], "current_run_id": meta()["run_id"]}
    if iid not in ask:
        return 409, {**base, "ok": False, "error": f"{iid} is not in the sign-off queue of the current run"}
    if action == "reject":
        rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "invoice_id": iid, "via": "email", "token_run_id": c["r"],
               "run_id": base["current_run_id"]}
        with open(out_dir() / "email_rejections.jsonl", "a") as f:
            f.write(json.dumps(rec) + "\n")
        return 200, {**base, "ok": True, "paid": False, "outcome": "rejected: stays unpaid"}
    signer = f"email:{notify.recipient() or 'notify'}"
    r = api_signoff(SignOff(invoice_ids=[iid], signer=signer))
    ch = next((x for x in r["changed"] if x["invoice_id"] == iid), {})
    paid = ch.get("after") == "pay"
    return 200, {**base, "ok": True, "paid": paid, "guard_allowed": ch.get("guard_allowed"), "guard_reasons": ch.get("guard_reasons", []),
                 "pay_amount": ch.get("pay_amount"), "run_id_after": r["run_id_after"],
                 "outcome": f"signed off; guard {'allowed: paid ' + str(ch.get('pay_amount')) if paid else 'denied: not paid'}"}


@app.post("/api/email/decide")
async def api_email_decide(request: Request, token: str = ""):
    import html as _h
    status, out = email_decide(token)
    if "application/json" in request.headers.get("accept", "") or "application/json" in request.headers.get("content-type", ""):
        from fastapi.responses import JSONResponse
        return JSONResponse(out, status_code=status)
    if not out.get("ok"):
        return _page("Not done", f"<p>{_h.escape(out.get('error', ''))}</p>", status)
    rs = "".join(f"<li>{_h.escape(str(x))}</li>" for x in out.get("guard_reasons") or [])
    return _page(f"{out['invoice_id']}: {out['outcome']}",
                 f"<p>Run after: {_h.escape(str(out.get('run_id_after', out['current_run_id'])))}</p>" + (f"<p>Guard reasons:</p><ul>{rs}</ul>" if rs else ""))


def _vendor_draft(invoice_id: str) -> dict:
    m = meta()
    dec = decisions()
    hold_ids = set(dec[dec.decision == "hold"].invoice_id) if len(dec) else set()
    if invoice_id not in hold_ids:
        raise HTTPException(404, f"{invoice_id} is not held in run {m['run_id']}")
    ex = _read_csv(run_dir() / "exceptions.csv")
    rows = ex[ex.invoice_id == invoice_id].to_dict("records") if len(ex) else []
    if not rows:
        raise HTTPException(404, f"{invoice_id} has no exception row")
    failed = [{"code": s["output"].get("code"), "detail": s["output"].get("detail"), "facts": s["output"].get("facts") or {}}
              for s in trace_index(m).get(invoice_id, []) if s["output"].get("ok") is False]
    try:
        d = notify.vendor_query_email(rows[0], failed)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {**d, "run_id": m["run_id"], "sent_to_vendor": False}


@app.get("/api/email/vendor-draft/{invoice_id}")
def api_vendor_draft(invoice_id: str) -> dict:
    """A draft only: never sent to the vendor from here."""
    return _vendor_draft(invoice_id)


@app.post("/api/email/vendor-draft/{invoice_id}/send-preview")
def api_vendor_draft_preview(invoice_id: str) -> dict:
    """Sends the draft to LEDGECLOSE_NOTIFY_EMAIL (the controller) as a preview, never to the vendor."""
    d = _vendor_draft(invoice_id)
    r = notify.send(f"[preview, not sent to vendor] {d['subject']}", d["text"], d["html"], out_dir(), "vendor-preview")
    return {**r, "invoice_id": invoice_id, "sent_to_vendor": False}


def _warm_fanout(auth: str | None, n: int) -> int:
    """A page load sends about ten requests at once and a Lambda instance serves one at a time, so one warm
    instance is not enough. Invoke this function n-1 times in parallel with a leaf warm event; each holds its
    instance for 1.5 s, so n instances stay warm. Only on Lambda; returns how many leaf calls succeeded."""
    name = os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
    if not name or n <= 1:
        return 0
    import boto3
    from concurrent.futures import ThreadPoolExecutor
    client = boto3.client("lambda", region_name=os.environ.get("AWS_REGION", "us-east-1"))
    payload = json.dumps({"action": "warm", "leaf": True, "auth": auth or ""}).encode()

    def one(_):
        try:
            r = client.invoke(FunctionName=name, InvocationType="RequestResponse", Payload=payload)
            return 1 if r.get("StatusCode") == 200 and not r.get("FunctionError") else 0
        except Exception:
            return 0
    with ThreadPoolExecutor(max_workers=n - 1) as ex:
        return sum(ex.map(one, range(n - 1)))


@app.get("/api/boot")
def api_boot() -> dict:
    """Everything a page needs on first load in one request (one Lambda instance instead of five)."""
    out: dict = {}
    for key, fn in (("summary", api_summary), ("exceptions", lambda: api_exceptions()), ("breakdown", api_breakdown),
                    ("intercompany", api_intercompany)):
        try:
            out[key] = fn()
        except HTTPException as e:
            out[key] = None
            out.setdefault("errors", {})[key] = {"status": e.status_code, "detail": str(e.detail)}
    try:
        out["cash"] = api_cash_summary()
    except HTTPException as e:
        out["cash"] = None
        out.setdefault("errors", {})["cash"] = {"status": e.status_code, "detail": str(e.detail)}
    return out


@app.post("/events")
async def events(request: Request) -> dict:
    """Non-HTTP Lambda events (EventBridge Scheduler) arrive here via the Lambda Web Adapter pass-through path.
    {"action": "nightly-close"} re-runs the close on the default data and emails the report.
    {"action": "warm"} (every 5 minutes) only keeps the container warm: it reads the cached summary
    and changes nothing."""
    try:
        ev = await request.json()
    except Exception:
        ev = {}
    action = (ev or {}).get("action") or (ev or {}).get("detail", {}).get("action")
    if action not in ("nightly-close", "warm"):
        raise HTTPException(400, "unknown event")
    want = notify.event_auth(action)
    import hmac as _hmac
    if want and not _hmac.compare_digest(str((ev or {}).get("auth", "")), want):
        raise HTTPException(403, "event not signed")
    if action == "warm" and ev.get("leaf"):
        # one of the parallel warm calls: hold this instance busy briefly so the others land on new instances
        preload_cash()  # the parse runs while this instance is held, so its first order view is fast too
        time.sleep(1.5)
        try:
            api_summary()
        except HTTPException:
            pass
        return {"action": "warm", "leaf": True}
    if action == "warm":
        t0 = time.perf_counter()
        preload_cash()
        fan = _warm_fanout(want, int(os.environ.get("LEDGECLOSE_WARM_INSTANCES", "8")))
        try:  # fill the read cache so the next page boot is served from memory
            s = api_summary()
            ok = {"run_id": s.get("run_id")}
        except HTTPException:
            ok = {"run_id": None}
        print(json.dumps({"event": "warm", **ok, "instances": fan, "ms": round(1000 * (time.perf_counter() - t0), 1)}), flush=True)
        return {"action": "warm", **ok, "instances": fan, "ms": round(1000 * (time.perf_counter() - t0), 1)}
    t0 = time.perf_counter()
    m = run_pipeline(default_data())
    mail = send_close_report() if notify.recipient() or notify.offline() else {"status": "not_configured"}
    return {"run_id": m["run_id"], "paid": m["paid"], "held": m["held"], "asked": m["asked"],
            "email": {k: mail.get(k) for k in ("status", "message_id", "error", "latency_ms")},
            "seconds": round(time.perf_counter() - t0, 2)}
