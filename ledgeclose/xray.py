"""Post-deploy loop, part 2: a finished step trace exported to AWS X-Ray, one X-Ray trace per invoice.

    export_trace(trace_path, dataset, client=None) -> {"sent": n, "unprocessed": k, ...} | None

Segment = the invoice (name "ledgeclose"); subsegments = the pipeline steps in order, each as long as its
recorded latency. Steps that call a managed service (model, Bedrock Guardrails, Verified Permissions)
are marked namespace "remote", so the X-Ray trace map draws them as downstream nodes.
Annotations (searchable): run_id, dataset, invoice_id, decision, reasons, first_reason, cost_usd.
Metadata: per-step cost, model and the step's (truncated) output.

Timing: the JSONL trace keeps durations, not wall-clock starts, so steps are laid end to end and
the run is anchored to end at the trace file's mtime. Durations are real; the start times are not.

Sampling (a post-hoc export, so the run is never slowed): every hold and ask, a stable 5% of pays
(hash of run_id + invoice_id), every non-invoice subject (intercompany); cap 200 traces per run.
When holds alone would fill the cap, a tenth of it stays for sampled pays so the pay path (and its
managed guard calls) stays on the trace map. Sent with PutTraceSegments in batches of 50.

Never raises. None when LEDGECLOSE_OFFLINE=1, LEDGECLOSE_XRAY=0, or (without LEDGECLOSE_XRAY=1) when the
resources file has no observability section.

CLI:  uv run python -m ledgeclose.xray --trace traces/<run_id>.jsonl --dataset hard
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import aws_guards

SERVICE = "ledgeclose"
PAY_SAMPLE_RATE = 0.05
MAX_TRACES = 200
BATCH = 50
OUTPUT_CHARS = 800
REMOTE_MODELS = {"verified-permissions": "VerifiedPermissions", "bedrock-guardrail": "BedrockGuardrails"}


def enabled() -> bool:
    if aws_guards.offline():
        return False
    flag = os.environ.get("LEDGECLOSE_XRAY", "").strip()
    if flag in {"0", "false", "no"}:
        return False
    if flag in {"1", "true", "yes"}:
        return True
    return bool(aws_guards.load_resources().get("observability"))


def read_trace(path: str | Path) -> "OrderedDict[str, list[dict]]":
    by: OrderedDict[str, list[dict]] = OrderedDict()
    for ln in Path(path).read_text().splitlines():
        try:
            r = json.loads(ln)
        except Exception:
            continue
        by.setdefault(str(r.get("subject", "?")), []).append(r)
    return by


def decision_of(steps: list[dict]) -> tuple[str | None, str]:
    for s in reversed(steps):
        if s.get("step") == "decision":
            o = s.get("output") or {}
            return o.get("decision"), str(o.get("reasons") or "")
        if s.get("step") == "memory_already_paid":
            return "pay", "already_paid"
    return None, ""


def _bucket(run_id: str, subject: str) -> float:
    return int(hashlib.sha256(f"{run_id}:{subject}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def sample(by: "OrderedDict[str, list[dict]]", rate: float = PAY_SAMPLE_RATE, cap: int = MAX_TRACES) -> list[str]:
    """Subjects to export: holds and asks first, then other subjects, then the sampled pays; at most cap."""
    holds, others, pays = [], [], []
    for sub, steps in by.items():
        dec, _ = decision_of(steps)
        if dec in ("hold", "ask"):
            holds.append(sub)
        elif dec is None:
            others.append(sub)
        elif _bucket(str(steps[0].get("run_id", "")), sub) < rate:
            pays.append(sub)
    others = others[:cap]
    reserve = min(len(pays), cap // 10, cap - len(others))  # a few pays stay visible even on a hold-heavy run
    holds = holds[:max(0, cap - len(others) - reserve)]
    pays = pays[:cap - len(others) - len(holds)]
    return holds + others + pays


def _trace_id(t: float) -> str:
    return f"1-{int(t):08x}-{secrets.token_hex(12)}"


def _ann_value(v: Any) -> Any:
    if isinstance(v, (bool, int, float)):
        return v
    return str(v)[:250]


def build_segment(subject: str, steps: list[dict], dataset: str, start: float) -> tuple[dict, float]:
    """One X-Ray segment document for one subject; returns (doc, end_time)."""
    run_id = str(steps[0].get("run_id", "?"))
    dec, reasons = decision_of(steps)
    t = start
    subs, cost = [], 0.0
    for s in steps:
        dur = max(float(s.get("latency_ms") or 0.0), 0.001) / 1000
        c = float(s.get("cost_usd") or 0.0)
        cost += c
        model = s.get("model")
        out = s.get("output") or {}
        sub = {"id": secrets.token_hex(8), "name": str(s.get("step", "step"))[:200], "start_time": t, "end_time": t + dur,
               "annotations": {"step": _ann_value(s.get("step")), **({"ok": out["ok"]} if isinstance(out.get("ok"), bool) else {}),
                               **({"code": _ann_value(out["code"])} if out.get("code") else {})},
               "metadata": {"ledgeclose": {"cost_usd": c, "model": model, "output": json.dumps(out, default=str)[:OUTPUT_CHARS]}}}
        if model:
            sub["namespace"] = "remote"
            sub["name"] = REMOTE_MODELS.get(model, "Bedrock")
            sub["annotations"]["model"] = _ann_value(model)
        if s.get("step") == "pay_executor" and out.get("paid") is False:
            sub["error"] = True  # a guard-signed payment the executor refused
        subs.append(sub)
        t += dur
    end = max(t, start + 0.001)
    ann = {"run_id": run_id, "dataset": _ann_value(dataset), "invoice_id": _ann_value(subject),
           "decision": dec or "none", "reasons": reasons[:250] or "none", "first_reason": (reasons.split("|")[0] or "none")[:250],
           "cost_usd": round(cost, 6), "steps": len(steps)}
    doc = {"name": SERVICE, "id": secrets.token_hex(8), "trace_id": _trace_id(start), "start_time": start, "end_time": end,
           "annotations": ann, "metadata": {"ledgeclose": {"export": "post-hoc from JSONL step trace; durations real, starts laid end to end"}},
           "subsegments": subs}
    return doc, end


def build_documents(path: str | Path, dataset: str, rate: float = PAY_SAMPLE_RATE, cap: int = MAX_TRACES,
                    anchor_end: float | None = None) -> list[dict]:
    by = read_trace(path)
    chosen = sample(by, rate, cap)
    total = sum(max(float(s.get("latency_ms") or 0), 0.001) / 1000 for sub in chosen for s in by[sub])
    if anchor_end is None:
        try:
            anchor_end = Path(path).stat().st_mtime
        except Exception:
            anchor_end = time.time()
    anchor_end = min(anchor_end, time.time())
    t = anchor_end - total - 0.001 * len(chosen)
    docs = []
    for sub in chosen:
        doc, t = build_segment(sub, by[sub], dataset, t)
        t += 0.001
        docs.append(doc)
    return docs


def export_trace(path: str | Path, dataset: str, client: Any = None, rate: float = PAY_SAMPLE_RATE,
                 cap: int = MAX_TRACES) -> dict | None:
    if client is None and not enabled():
        return None
    try:
        docs = build_documents(path, dataset, rate, cap)
        xr = client or aws_guards._client("xray")
        unprocessed = 0
        for i in range(0, len(docs), BATCH):
            resp = xr.put_trace_segments(TraceSegmentDocuments=[json.dumps(d, default=str) for d in docs[i:i + BATCH]])
            unprocessed += len(resp.get("UnprocessedTraceSegments", []) or [])
        decisions: dict[str, int] = {}
        for d in docs:
            decisions[d["annotations"]["decision"]] = decisions.get(d["annotations"]["decision"], 0) + 1
        return {"sent": len(docs) - unprocessed, "unprocessed": unprocessed, "by_decision": decisions,
                "run_id": docs[0]["annotations"]["run_id"] if docs else None}
    except Exception as e:
        return {"sent": 0, "error": type(e).__name__}


def main() -> int:
    ap = argparse.ArgumentParser(description="export a finished step trace to AWS X-Ray")
    ap.add_argument("--trace", required=True)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--rate", type=float, default=PAY_SAMPLE_RATE)
    ap.add_argument("--cap", type=int, default=MAX_TRACES)
    a = ap.parse_args()
    os.environ.setdefault("LEDGECLOSE_XRAY", "1")
    res = export_trace(a.trace, a.dataset, rate=a.rate, cap=a.cap)
    print(json.dumps(res, indent=1))
    return 0 if res and res.get("sent") else 1


if __name__ == "__main__":
    raise SystemExit(main())
