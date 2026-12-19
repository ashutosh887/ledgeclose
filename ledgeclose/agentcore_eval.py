"""AgentCore Evaluations (on-demand Evaluate) on hold explanations.

One hold explanation is wrapped as a single OpenTelemetry session: one span plus
the matching log event (the API rejects a span without its log event:
LogEventMissingException). The user message is the facts JSON the explanation
was written from; the assistant message is the explanation. AWS's built-in
LLM-as-judge evaluators then score it, one evaluator per call (the on-demand
quota is one evaluator per request), the calls run in parallel.

- Builtin.Faithfulness: is every claim supported by the facts in the input?
  This is the hallucination / groundedness check.
- Builtin.Correctness: is the response factually right; with an expected
  response (the labelled reason) as reference when the caller gives one.

score_explanation never raises: None offline (LEDGECLOSE_OFFLINE=1) or when
every evaluator call failed. It is an observer, never a gate on a payment.

Cost: AgentCore list price (aws.amazon.com/bedrock/agentcore/pricing, read
2026-12-19): $0.50 per 1,000 orchestration tasks (one task per evaluator per
call), $0.20 per 1M reasoning-model input tokens, $1.00 per 1M output tokens.
cost_usd is computed from the tokenUsage each result returns.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

REGION = "us-east-1"
DEFAULT_EVALUATORS = ("Builtin.Faithfulness", "Builtin.Correctness")
USD_PER_TASK = 0.50 / 1000
USD_PER_INPUT_TOKEN = 0.20 / 1_000_000
USD_PER_OUTPUT_TOKEN = 1.00 / 1_000_000
SERVICE = "ledgeclose"
SCOPE = "strands.telemetry.tracer"  # the scope name the evaluator's span converter recognises


def offline() -> bool:
    return os.environ.get("LEDGECLOSE_OFFLINE", "").strip().lower() in {"1", "true", "yes"}


_client_obj: Any = None
_lock = threading.Lock()


def _client():
    global _client_obj
    with _lock:
        if _client_obj is None:
            import boto3
            from botocore.config import Config

            profile = os.environ.get("AWS_PROFILE") or None
            if profile and profile not in boto3.Session().available_profiles:
                profile = None
            session = boto3.Session(profile_name=profile, region_name=REGION)
            _client_obj = session.client(
                "bedrock-agentcore", region_name=REGION,
                config=Config(retries={"max_attempts": 3, "mode": "adaptive"}, connect_timeout=5, read_timeout=60),
            )
        return _client_obj


def build_session(facts: dict, text: str, model_id: str | None, latency_ms: float | None = None) -> tuple[dict, dict, dict]:
    """(span, log_event, ids) for one explanation; ids = {traceId, spanId, sessionId}."""
    now = time.time_ns()
    dur = int(max(latency_ms or 1.0, 1.0) * 1_000_000)
    tid, sid, sess = uuid.uuid4().hex, uuid.uuid4().hex[:16], str(uuid.uuid4())
    question = ("Write the one-line reason this invoice payment is on hold, using only these facts.\n"
                "Facts:\n" + json.dumps(facts, default=str, ensure_ascii=False))
    resource = {"attributes": {"service.name": SERVICE}}
    span = {
        "traceId": tid, "spanId": sid, "name": f"invoke_agent {SERVICE}", "kind": "SPAN_KIND_INTERNAL",
        "startTimeUnixNano": now - dur, "endTimeUnixNano": now,
        "attributes": {"session.id": sess, "gen_ai.operation.name": "invoke_agent", "gen_ai.system": "strands-agents",
                       "gen_ai.agent.name": SERVICE, "gen_ai.request.model": model_id or "template"},
        "scope": {"name": SCOPE}, "resource": resource,
    }
    log = {
        "traceId": tid, "spanId": sid, "timeUnixNano": now, "observedTimeUnixNano": now, "severityNumber": 9,
        "body": {
            "input": {"messages": [{"role": "user", "content": {"content": json.dumps([{"text": question}])}}]},
            "output": {"messages": [{"role": "assistant",
                                     "content": {"message": json.dumps([{"text": text}]), "finish_reason": "end_turn"}}]},
        },
        "attributes": {"event.name": SCOPE, "session.id": sess},
        "scope": {"name": SCOPE}, "resource": resource,
    }
    return span, log, {"traceId": tid, "spanId": sid, "sessionId": sess}


def cost_usd(input_tokens: int, output_tokens: int, tasks: int) -> float:
    return tasks * USD_PER_TASK + input_tokens * USD_PER_INPUT_TOKEN + output_tokens * USD_PER_OUTPUT_TOKEN


def _one(evaluator: str, span: dict, log: dict, ids: dict, expected: str | None) -> dict:
    kw: dict[str, Any] = {"evaluatorId": evaluator, "evaluationInput": {"sessionSpans": [span, log]}}
    if expected and evaluator == "Builtin.Correctness":
        # trace-level context: span-level reference inputs are rejected, session-level ones take no expectedResponse
        ctx = {"sessionId": ids["sessionId"], "traceId": ids["traceId"]}
        kw["evaluationReferenceInputs"] = [{"context": {"spanContext": ctx}, "expectedResponse": {"text": expected}}]
    t = time.perf_counter()
    try:
        resp = _client().evaluate(**kw)
    except Exception as e:
        return {"evaluator": evaluator, "error": type(e).__name__, "ms": (time.perf_counter() - t) * 1000}
    res = [r for r in resp.get("evaluationResults") or [] if r.get("value") is not None]
    if not res:
        errs = [r.get("errorCode") or r.get("errorMessage") for r in resp.get("evaluationResults") or []]
        return {"evaluator": evaluator, "error": ";".join(str(e) for e in errs if e) or "no_result",
                "ms": (time.perf_counter() - t) * 1000}
    r = res[0]
    tu = r.get("tokenUsage") or {}
    return {"evaluator": evaluator, "value": float(r["value"]), "label": r.get("label"),
            "explanation": (r.get("explanation") or "")[:600],
            "input_tokens": int(tu.get("inputTokens") or 0), "output_tokens": int(tu.get("outputTokens") or 0),
            "ms": (time.perf_counter() - t) * 1000}


def score_explanation(facts: dict, text: str, model_id: str | None, *, expected: str | None = None,
                      evaluators: tuple[str, ...] = DEFAULT_EVALUATORS, latency_ms: float | None = None) -> dict | None:
    """{"Builtin.Faithfulness": 0.75, "Builtin.Correctness": 1.0, "labels": {...}, "explanations": {...},
    "errors": {...}, "latency_ms": wall ms (evaluators in parallel), "cost_usd": list-price cost} or None."""
    try:
        if offline() or not isinstance(text, str) or not text.strip():
            return None
        span, log, ids = build_session(facts if isinstance(facts, dict) else {"facts": facts}, text, model_id, latency_ms)
        t = time.perf_counter()
        with ThreadPoolExecutor(max_workers=max(1, len(evaluators))) as pool:
            results = list(pool.map(lambda ev: _one(ev, span, log, ids, expected), evaluators))
        ok = [r for r in results if "value" in r]
        if not ok:
            return None
        out: dict[str, Any] = {r["evaluator"]: r["value"] for r in ok}
        out["labels"] = {r["evaluator"]: r.get("label") for r in ok}
        out["explanations"] = {r["evaluator"]: r.get("explanation") for r in ok}
        errors = {r["evaluator"]: r["error"] for r in results if "error" in r}
        if errors:
            out["errors"] = errors
        tin = sum(r.get("input_tokens", 0) for r in ok)
        tout = sum(r.get("output_tokens", 0) for r in ok)
        out["input_tokens"], out["output_tokens"] = tin, tout
        out["latency_ms"] = round((time.perf_counter() - t) * 1000, 1)
        out["cost_usd"] = round(cost_usd(tin, tout, len(ok)), 6)  # failed evaluations are not charged
        out["trace_id"] = ids["traceId"]
        return out
    except Exception:
        return None
