"""Create (or update) the post-deploy monitoring for LedgeClose. Idempotent.

    uv run python infra/setup_observability.py             # create or update
    uv run python infra/setup_observability.py --teardown  # delete everything below

Environment:
    RESOURCE_PREFIX     required; every name starts with it
    PROJECT_TAG_KEY     required; tag key on every resource
    PROJECT_TAG_VALUE   required; tag value
    AWS_PROFILE         optional; default credential chain otherwise
    ALERT_EMAIL         optional; subscribes this address to the alert topic (confirm by email)
    COST_PER_INVOICE_ALARM_USD  optional; cost alarm threshold, default 0.01

Creates in us-east-1:
    SNS topic   ${RESOURCE_PREFIX}-alerts             alarm action; no subscription unless ALERT_EMAIL
    alarm       ${RESOURCE_PREFIX}-wrong-payments     MAX(PaymentsWithoutGuardAllow, WrongPayments) > 0
    alarm       ${RESOURCE_PREFIX}-cost-per-invoice   CostPerInvoiceUSD > threshold
    dashboard   ${RESOURCE_PREFIX}                    run metrics, alarms, Lambda log query
Alarms read the dimensionless series that ledgeclose/metrics.py writes next to the per-Dataset one, so
any dataset trips them. Missing data is "not breaching": no run, no alarm.

Merges an "observability" section (names only, no ARNs, no account id) into out/aws_resources.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ledgeclose import aws_guards  # noqa: E402
from ledgeclose.metrics import NAMESPACE  # noqa: E402

REGION = "us-east-1"
OUT = aws_guards.RESOURCES_PATH


def _env(name: str, required: bool = False) -> str:
    v = os.environ.get(name, "").strip()
    if required and not v:
        sys.exit(f"set {name} in the environment")
    return v


def _session():
    import boto3

    return boto3.Session(profile_name=_env("AWS_PROFILE") or None, region_name=REGION)


def names(prefix: str) -> dict[str, str]:
    return {"topic": f"{prefix}-alerts", "alarm_wrong": f"{prefix}-wrong-payments",
            "alarm_cost": f"{prefix}-cost-per-invoice", "dashboard": prefix, "log_group": f"/aws/lambda/{prefix}-fn"}


def _metric(mid: str, name: str, stat: str = "Maximum") -> dict:
    return {"Id": mid, "ReturnData": False,
            "MetricStat": {"Metric": {"Namespace": NAMESPACE, "MetricName": name}, "Period": 60, "Stat": stat}}


def wrong_payment_alarm(n: dict, topic_arn: str) -> dict:
    return {
        "AlarmName": n["alarm_wrong"],
        "AlarmDescription": "BLOCKER: a payment left without a guard allow (from the step trace) or the eval scored a wrong payment.",
        "ActionsEnabled": True, "AlarmActions": [topic_arn], "OKActions": [topic_arn],
        "Metrics": [_metric("pwga", "PaymentsWithoutGuardAllow"), _metric("wp", "WrongPayments"),
                    {"Id": "worst", "Expression": "MAX([pwga, wp])", "Label": "wrong or unguarded payments", "ReturnData": True}],
        "ComparisonOperator": "GreaterThanThreshold", "Threshold": 0.0, "EvaluationPeriods": 1, "DatapointsToAlarm": 1,
        "TreatMissingData": "notBreaching",
    }


def cost_alarm(n: dict, topic_arn: str, threshold: float) -> dict:
    return {
        "AlarmName": n["alarm_cost"],
        "AlarmDescription": f"Cost per invoice above ${threshold} on a run.",
        "ActionsEnabled": True, "AlarmActions": [topic_arn],
        "Namespace": NAMESPACE, "MetricName": "CostPerInvoiceUSD", "Statistic": "Maximum", "Period": 60,
        "ComparisonOperator": "GreaterThanThreshold", "Threshold": threshold, "EvaluationPeriods": 1, "DatapointsToAlarm": 1,
        "TreatMissingData": "notBreaching",
    }


def dashboard_body(n: dict, alarm_arns: list[str]) -> dict:
    def series(*metrics: str, stat: str = "Sum") -> list:
        return [[{"expression": f"SEARCH('{{{NAMESPACE},Dataset}} MetricName=\"{m}\"', '{stat}', 300)",
                  "id": f"e{i}", "label": m}] for i, m in enumerate(metrics)]

    def ts(title: str, metrics: list, x: int, y: int, w: int = 8, h: int = 6, stat: str = "Sum", view: str = "timeSeries") -> dict:
        return {"type": "metric", "x": x, "y": y, "width": w, "height": h,
                "properties": {"title": title, "region": REGION, "view": view, "stacked": False, "stat": stat, "period": 300,
                               "metrics": metrics}}

    def agg(*metrics: str) -> list:
        return [[NAMESPACE, m] for m in metrics]

    return {"widgets": [
        {"type": "text", "x": 0, "y": 0, "width": 24, "height": 2, "properties": {"markdown":
            "## LedgeClose: post-deploy loop\nEvery run publishes its outcome (namespace `LedgeClose`, per Dataset and in total). "
            "The wrong-payments alarm fires on any payment without a guard allow or any eval-scored wrong payment. "
            "Per-invoice step traces: X-Ray, filter `annotation.decision = \"hold\"`."}},
        {"type": "alarm", "x": 0, "y": 2, "width": 24, "height": 2, "properties": {"title": "Alarms", "alarms": alarm_arns}},
        ts("Wrong or unguarded payments (must stay 0)", agg("PaymentsWithoutGuardAllow", "WrongPayments"), 0, 4, stat="Maximum", view="singleValue"),
        ts("Last run: invoices, paid, held, asked", agg("Invoices", "Paid", "Held", "AskedForSignoff"), 8, 4, stat="Maximum", view="singleValue"),
        ts("Books balanced (1 = yes), guard denials", agg("BooksBalanced", "GuardDenials"), 16, 4, stat="Minimum", view="singleValue"),
        ts("Decisions per Dataset", series("Paid", "Held", "AskedForSignoff"), 0, 10),
        ts("Cost per invoice (USD)", agg("CostPerInvoiceUSD") + [[NAMESPACE, "CostUSD", {"yAxis": "right"}]], 8, 10, stat="Maximum"),
        ts("Latency: ms per invoice, wall seconds", agg("MsPerInvoice") + [[NAMESPACE, "WallSeconds", {"yAxis": "right"}]], 16, 10, stat="Maximum"),
        ts("Eval: planted caught, false alarms, wrong payments", agg("PlantedCaught", "FalseAlarms", "WrongPayments"), 0, 16, stat="Maximum"),
        ts("Model calls and managed guard calls", agg("ModelCalls", "ManagedGuardCalls"), 8, 16),
        ts("Guard denials per Dataset", series("GuardDenials"), 16, 16),
        {"type": "log", "x": 0, "y": 22, "width": 24, "height": 6, "properties": {
            "title": f"Lambda log: {n['log_group']} (errors first)", "region": REGION, "view": "table",
            "query": f"SOURCE '{n['log_group']}' | fields @timestamp, @message, @duration "
                     "| filter @message like /(?i)(error|exception|traceback|denied|REPORT)/ | sort @timestamp desc | limit 50"}},
    ]}


def _tag(cw, arn: str, tags: dict) -> None:
    try:
        cw.tag_resource(ResourceARN=arn, Tags=[{"Key": k, "Value": v} for k, v in tags.items()])
    except Exception as e:
        print(f"[tag] could not tag {arn.split(':')[-1]}: {type(e).__name__}")


def setup(session, prefix: str, tags: dict) -> dict:
    n = names(prefix)
    sns = session.client("sns", region_name=REGION)
    cw = session.client("cloudwatch", region_name=REGION)

    topic_arn = sns.create_topic(Name=n["topic"], Tags=[{"Key": k, "Value": v} for k, v in tags.items()])["TopicArn"]
    sns.tag_resource(ResourceArn=topic_arn, Tags=[{"Key": k, "Value": v} for k, v in tags.items()])
    print(f"[sns] topic ready: {n['topic']}")
    email = _env("ALERT_EMAIL")
    if email:
        subs = [s for p in sns.get_paginator("list_subscriptions_by_topic").paginate(TopicArn=topic_arn) for s in p["Subscriptions"]]
        if not any(s.get("Endpoint") == email for s in subs):
            sns.subscribe(TopicArn=topic_arn, Protocol="email", Endpoint=email)
            print("[sns] email subscription requested (confirm from the inbox)")

    threshold = float(_env("COST_PER_INVOICE_ALARM_USD") or 0.01)
    alarm_arns = []
    for spec in (wrong_payment_alarm(n, topic_arn), cost_alarm(n, topic_arn, threshold)):
        cw.put_metric_alarm(**spec, Tags=[{"Key": k, "Value": v} for k, v in tags.items()])
        arn = cw.describe_alarms(AlarmNames=[spec["AlarmName"]])["MetricAlarms"][0]["AlarmArn"]
        _tag(cw, arn, tags)  # Tags on PutMetricAlarm are ignored when the alarm already exists
        alarm_arns.append(arn)
        print(f"[alarm] ready: {spec['AlarmName']}")

    resp = cw.put_dashboard(DashboardName=n["dashboard"], DashboardBody=json.dumps(dashboard_body(n, alarm_arns)))
    for m in resp.get("DashboardValidationMessages", []) or []:
        print(f"[dashboard] {m.get('DataPath')}: {m.get('Message')}")
    dash_arn = cw.get_dashboard(DashboardName=n["dashboard"])["DashboardArn"]
    _tag(cw, dash_arn, tags)
    print(f"[dashboard] ready: {n['dashboard']}")

    return {"metrics_namespace": NAMESPACE, "dashboard": n["dashboard"], "topic": n["topic"],
            "alarms": [n["alarm_wrong"], n["alarm_cost"]], "cost_per_invoice_alarm_usd": threshold,
            "xray_service": "ledgeclose", "log_group": n["log_group"]}


def teardown(session, prefix: str) -> None:
    n = names(prefix)
    cw = session.client("cloudwatch", region_name=REGION)
    sns = session.client("sns", region_name=REGION)
    cw.delete_alarms(AlarmNames=[n["alarm_wrong"], n["alarm_cost"]])
    print("[alarm] deleted")
    try:
        cw.delete_dashboards(DashboardNames=[n["dashboard"]])
        print("[dashboard] deleted")
    except Exception as e:
        print(f"[dashboard] {type(e).__name__}")
    for page in sns.get_paginator("list_topics").paginate():
        for t in page["Topics"]:
            if t["TopicArn"].rsplit(":", 1)[-1] == n["topic"]:
                sns.delete_topic(TopicArn=t["TopicArn"])
                print("[sns] topic deleted")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--teardown", action="store_true")
    a = ap.parse_args()
    prefix = _env("RESOURCE_PREFIX", required=True)
    tags = {_env("PROJECT_TAG_KEY", required=True): _env("PROJECT_TAG_VALUE", required=True)}
    session = _session()
    out = aws_guards.load_resources(OUT)  # merge, never clobber the guard sections
    if a.teardown:
        teardown(session, prefix)
        out.pop("observability", None)
    else:
        out["region"] = REGION
        out["observability"] = setup(session, prefix, tags)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n")
    print(json.dumps(out.get("observability", {}), indent=2))
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
