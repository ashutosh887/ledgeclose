"""Post-deploy loop, part 1: every run's outcome as CloudWatch custom metrics.

    publish_run(meta, run_id, dataset) -> True (sent) | False (tried, failed) | None (not enabled)

Namespace `LedgeClose`. Each metric is written twice: once with the dimension Dataset=<label> (per data
folder on the dashboard) and once with no dimension (the alarms watch the aggregate, so a wrong payment
on any dataset trips them).

Metrics: Invoices, Paid, Held, AskedForSignoff, PaymentsWithoutGuardAllow, GuardDenials, CostUSD,
CostPerInvoiceUSD, MsPerInvoice, WallSeconds, ModelCalls, ManagedGuardCalls, BooksBalanced (0/1), and
when an eval score is present (meta["eval"] or top-level keys): WrongPayments, FalseAlarms, PlantedCaught.

Counts the run meta does not carry (payments without a guard allow, guard denials, model calls) are read
from the run's step trace (meta["trace"]), so the metric is computed from what actually happened, not
from what the pipeline says happened.

When it sends:
    - never when LEDGECLOSE_OFFLINE=1 or LEDGECLOSE_METRICS=0;
    - always when LEDGECLOSE_METRICS=1;
    - otherwise only when the resources file (out/aws_resources.json or LEDGECLOSE_AWS_RESOURCES) has
      observability.metrics_namespace, i.e. after infra/setup_observability.py has run.
Never raises. One PutMetricData call per run (well under the 1,000-datum limit).

CLI (publish a finished run):
    uv run python -m ledgeclose.metrics --meta out/run/run_meta.json --dataset hard [--eval out/run/eval.json]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

from . import aws_guards

NAMESPACE = "LedgeClose"
MANAGED_GUARD_MODELS = {"verified-permissions", "bedrock-guardrail"}

UNITS = {
    "Invoices": "Count", "Paid": "Count", "Held": "Count", "AskedForSignoff": "Count",
    "PaymentsWithoutGuardAllow": "Count", "GuardDenials": "Count", "CostUSD": "None",
    "CostPerInvoiceUSD": "None", "MsPerInvoice": "Milliseconds", "WallSeconds": "Seconds",
    "ModelCalls": "Count", "ManagedGuardCalls": "Count", "BooksBalanced": "None",
    "WrongPayments": "Count", "FalseAlarms": "Count", "PlantedCaught": "Count",
}


def namespace() -> str:
    obs = aws_guards.load_resources().get("observability", {}) or {}
    return os.environ.get("LEDGECLOSE_METRICS_NAMESPACE", "").strip() or obs.get("metrics_namespace") or NAMESPACE


def enabled() -> bool:
    if aws_guards.offline():
        return False
    flag = os.environ.get("LEDGECLOSE_METRICS", "").strip()
    if flag in {"0", "false", "no"}:
        return False
    if flag in {"1", "true", "yes"}:
        return True
    return bool((aws_guards.load_resources().get("observability", {}) or {}).get("metrics_namespace"))


def summarize_trace(path: str | Path | None) -> dict[str, int]:
    """Guard and model counts from a step trace. Missing or unreadable trace -> {}."""
    if not path:
        return {}
    try:
        lines = Path(path).read_text().splitlines()
    except Exception:
        return {}
    guard_ok: dict[str, bool] = {}  # an invoice is allowed only if every guard step that ran allowed it
    paid: set[str] = set()
    denials = model_calls = managed = 0
    for ln in lines:
        try:
            r = json.loads(ln)
        except Exception:
            continue
        sub, step, out = r.get("subject"), r.get("step"), r.get("output") or {}
        if step in ("guard", "guard_avp"):
            allowed = out.get("allowed")
            if allowed is False:
                denials += step == "guard"  # a denial counts once per invoice: the local guard's verdict
                guard_ok[sub] = False
            elif allowed is True:
                guard_ok.setdefault(sub, True)
        elif step == "pay_executor" and out.get("paid"):
            paid.add(sub)
        model = r.get("model")
        if model in MANAGED_GUARD_MODELS:
            managed += 1
        elif model:
            model_calls += 1
    return {"payments_without_guard_allow": sum(1 for s in paid if not guard_ok.get(s, False)),
            "guard_denials": denials, "model_calls": model_calls, "managed_guard_calls": managed}


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def build_values(meta: dict) -> dict[str, float]:
    """meta (+ its trace, + an optional eval score) -> {MetricName: value}. Pure; used by tests."""
    tr = summarize_trace(meta.get("trace"))
    n = _num(meta.get("invoices")) or 0.0
    cost = _num(meta.get("cost_usd_total"))
    wall = _num(meta.get("wall_seconds"))
    v: dict[str, float | None] = {
        "Invoices": n, "Paid": _num(meta.get("paid")), "Held": _num(meta.get("held")),
        "AskedForSignoff": _num(meta.get("asked")),
        "PaymentsWithoutGuardAllow": _num(meta.get("payments_without_guard_allow", tr.get("payments_without_guard_allow"))),
        "GuardDenials": _num(meta.get("guard_denials", tr.get("guard_denials"))),
        "CostUSD": cost,
        "CostPerInvoiceUSD": (cost / n) if cost is not None and n else None,
        "MsPerInvoice": (1000 * wall / n) if wall is not None and n else None,
        "WallSeconds": wall,
        "ModelCalls": _num(meta.get("model_calls", tr.get("model_calls"))),
        "ManagedGuardCalls": _num(meta.get("managed_guard_calls", tr.get("managed_guard_calls"))),
        "BooksBalanced": None,
    }
    close = meta.get("close") or {}
    if "ic_balanced" in meta or "trial_balance_ok" in close:
        v["BooksBalanced"] = float(bool(meta.get("ic_balanced", True)) and bool(close.get("trial_balance_ok", True)))
    ev = meta.get("eval") or meta
    for key, name in (("wrong_payments", "WrongPayments"), ("false_alarms", "FalseAlarms"), ("planted_caught", "PlantedCaught")):
        if key in ev:
            v[name] = _num(ev[key])
    return {k: float(x) for k, x in v.items() if x is not None}


def build_metric_data(meta: dict, run_id: str, dataset: str, when: dt.datetime | None = None) -> list[dict]:
    when = when or dt.datetime.now(dt.timezone.utc)
    data = []
    for name, value in build_values(meta).items():
        base = {"MetricName": name, "Value": value, "Unit": UNITS.get(name, "None"), "Timestamp": when}
        data.append({**base, "Dimensions": [{"Name": "Dataset", "Value": (dataset or "unknown")[:255]}]})
        data.append(dict(base))
    return data


def publish_run(meta: dict, run_id: str, dataset: str, client: Any = None) -> bool | None:
    """Send the run's metrics. None when not enabled, False on any error, True when CloudWatch accepted them."""
    if client is None and not enabled():
        return None
    try:
        data = build_metric_data(meta, run_id, dataset)
        cw = client or aws_guards._client("cloudwatch")
        ns = namespace()
        for i in range(0, len(data), 500):
            cw.put_metric_data(Namespace=ns, MetricData=data[i:i + 500])
        return True
    except Exception:
        return False


EVAL_METRICS = ("WrongPayments", "FalseAlarms", "PlantedCaught")


def publish_eval(ev: dict, run_id: str, dataset: str, client: Any = None) -> bool | None:
    """Only the eval metrics, for a caller that scores after the run already published (app.py), so run
    counts are not sent twice. Same enable rules and return values as publish_run."""
    if client is None and not enabled():
        return None
    if not isinstance(ev, dict) or "error" in ev:
        return False
    try:
        data = [d for d in build_metric_data({"eval": ev}, run_id, dataset) if d["MetricName"] in EVAL_METRICS]
        if not data:
            return False
        (client or aws_guards._client("cloudwatch")).put_metric_data(Namespace=namespace(), MetricData=data)
        return True
    except Exception:
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description="publish a finished run's metrics to CloudWatch")
    ap.add_argument("--meta", required=True, help="run_meta.json written by the pipeline")
    ap.add_argument("--dataset", required=True, help="label for the Dataset dimension, e.g. hard")
    ap.add_argument("--eval", help="eval.json from eval/run_eval.py (adds WrongPayments, FalseAlarms, PlantedCaught)")
    a = ap.parse_args()
    meta = json.loads(Path(a.meta).read_text())
    if a.eval:
        meta["eval"] = json.loads(Path(a.eval).read_text())
    os.environ.setdefault("LEDGECLOSE_METRICS", "1")  # asked for explicitly
    ok = publish_run(meta, meta.get("run_id", "?"), a.dataset)
    print(json.dumps({"published": ok, "namespace": namespace(), "values": build_values(meta)}, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
