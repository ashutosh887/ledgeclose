"""Nightly close: an EventBridge Scheduler schedule that invokes the app's Lambda every morning.

The Lambda Web Adapter forwards non-HTTP events to POST /events (AWS_LWA_PASS_THROUGH_PATH default);
the app re-runs the close on its default data and emails the report to LEDGECLOSE_NOTIFY_EMAIL.
The event carries an HMAC of the action under LEDGECLOSE_EMAIL_KEY, so a public POST /events is refused.

Env:
    RESOURCE_PREFIX     required; every name starts with it
    PROJECT_TAG_KEY     required; tag key on every resource
    PROJECT_TAG_VALUE   required; tag value
    LEDGECLOSE_EMAIL_KEY  required for the event signature (the Lambda must hold the same value)
    AWS_PROFILE         optional

Creates (us-east-1):
    IAM role    ${RESOURCE_PREFIX}-scheduler-role    lambda:InvokeFunction on ${RESOURCE_PREFIX}-fn only
    schedule    ${RESOURCE_PREFIX}-nightly-close     cron(0 6 * * ? *) Asia/Kolkata
    schedule    ${RESOURCE_PREFIX}-warm              rate(5 minutes): a signed {"action": "warm"} event that
                                                     only reads the cached summary, so page loads skip the cold start

Run:   python infra/setup_schedule.py            (idempotent)
       python infra/setup_schedule.py --teardown
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ledgeclose import notify  # noqa: E402

REGION = "us-east-1"
CRON = "cron(0 6 * * ? *)"
TZ = "Asia/Kolkata"
WARM_RATE = "rate(5 minutes)"


def _env(name: str, required: bool = False) -> str:
    v = os.environ.get(name, "").strip()
    if required and not v:
        sys.exit(f"set {name} in the environment")
    return v


def _session():
    import boto3
    return boto3.Session(profile_name=_env("AWS_PROFILE") or None, region_name=REGION)


def names(prefix: str) -> dict[str, str]:
    return {"schedule": f"{prefix}-nightly-close", "warm": f"{prefix}-warm", "role": f"{prefix}-scheduler-role",
            "function": f"{prefix}-fn"}


def trust_policy(account: str) -> dict:
    return {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "scheduler.amazonaws.com"}, "Action": "sts:AssumeRole",
        "Condition": {"StringEquals": {"aws:SourceAccount": account}}}]}


def invoke_policy(fn_arn: str) -> dict:
    return {"Version": "2012-10-17", "Statement": [{
        "Sid": "InvokeTheAppFunctionOnly", "Effect": "Allow", "Action": "lambda:InvokeFunction",
        "Resource": [fn_arn, f"{fn_arn}:*"]}]}


def event(key_action: str = "nightly-close") -> dict:
    auth = notify.event_auth(key_action)
    if not auth:
        sys.exit("set LEDGECLOSE_EMAIL_KEY in the environment (the same value the Lambda holds)")
    return {"action": key_action, "auth": auth}


def setup(session, prefix: str, tags: dict) -> dict:
    n = names(prefix)
    iam, lam, sch = session.client("iam"), session.client("lambda"), session.client("scheduler")
    account = session.client("sts").get_caller_identity()["Account"]
    fn_arn = lam.get_function(FunctionName=n["function"])["Configuration"]["FunctionArn"]
    new_role = False
    try:
        iam.get_role(RoleName=n["role"])
        iam.update_assume_role_policy(RoleName=n["role"], PolicyDocument=json.dumps(trust_policy(account)))
    except iam.exceptions.NoSuchEntityException:
        iam.create_role(RoleName=n["role"], AssumeRolePolicyDocument=json.dumps(trust_policy(account)),
                        Description="LedgeClose nightly close: invokes the app function",
                        Tags=[{"Key": k, "Value": v} for k, v in tags.items()])
        new_role = True
    iam.put_role_policy(RoleName=n["role"], PolicyName=f"{prefix}-invoke-fn", PolicyDocument=json.dumps(invoke_policy(fn_arn)))
    role_arn = iam.get_role(RoleName=n["role"])["Role"]["Arn"]
    if new_role:
        time.sleep(12)  # a new role takes a moment before the scheduler can assume it
    spec = dict(Name=n["schedule"], ScheduleExpression=CRON, ScheduleExpressionTimezone=TZ, State="ENABLED",
                FlexibleTimeWindow={"Mode": "OFF"}, Description="LedgeClose nightly close and email report",
                Target={"Arn": fn_arn, "RoleArn": role_arn, "Input": json.dumps(event()),
                        "RetryPolicy": {"MaximumRetryAttempts": 2, "MaximumEventAgeInSeconds": 3600}})
    state = _upsert(sch, spec)
    warm = warm_spec(n["warm"], fn_arn, role_arn)
    warm_state = _upsert(sch, warm)
    # schedules themselves do not take tags; the schedule group does. Tag the role (done) and report.
    s = sch.get_schedule(Name=n["schedule"])
    w = sch.get_schedule(Name=n["warm"])
    return {"schedule": n["schedule"], "role": n["role"], "function": n["function"], "state": state,
            "expression": s["ScheduleExpression"], "timezone": s.get("ScheduleExpressionTimezone"), "enabled": s["State"],
            "warm": {"schedule": n["warm"], "state": warm_state, "expression": w["ScheduleExpression"], "enabled": w["State"]}}


def warm_spec(name: str, fn_arn: str, role_arn: str) -> dict:
    """Every 5 minutes, a signed warm event: no retries (a missed ping is harmless), short event age."""
    return dict(Name=name, ScheduleExpression=WARM_RATE, State="ENABLED", FlexibleTimeWindow={"Mode": "OFF"},
                Description="LedgeClose warm ping: keeps the app function warm, changes nothing",
                Target={"Arn": fn_arn, "RoleArn": role_arn, "Input": json.dumps(event("warm")),
                        "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60}})


def _upsert(sch, spec: dict) -> str:
    try:
        sch.get_schedule(Name=spec["Name"])
        sch.update_schedule(**spec)
        return "updated"
    except sch.exceptions.ResourceNotFoundException:
        sch.create_schedule(**spec)
        return "created"


def teardown(session, prefix: str) -> None:
    n = names(prefix)
    iam, sch = session.client("iam"), session.client("scheduler")
    for key in ("schedule", "warm"):
        try:
            sch.delete_schedule(Name=n[key])
            print(f"deleted schedule {n[key]}")
        except sch.exceptions.ResourceNotFoundException:
            pass
    try:
        iam.delete_role_policy(RoleName=n["role"], PolicyName=f"{prefix}-invoke-fn")
    except iam.exceptions.NoSuchEntityException:
        pass
    try:
        iam.delete_role(RoleName=n["role"])
        print(f"deleted role {n['role']}")
    except iam.exceptions.NoSuchEntityException:
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--teardown", action="store_true")
    a = ap.parse_args()
    prefix = _env("RESOURCE_PREFIX", required=True)
    tags = {_env("PROJECT_TAG_KEY", required=True): _env("PROJECT_TAG_VALUE", required=True)}
    session = _session()
    if a.teardown:
        teardown(session, prefix)
    else:
        print(json.dumps(setup(session, prefix, tags), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
