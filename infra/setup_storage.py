"""Create (or update) LedgeClose's storage: the DynamoDB memory table and the S3 run archive. Idempotent.

    uv run python infra/setup_storage.py            # create or update, then smoke-test
    uv run python infra/setup_storage.py --teardown # empty and delete both

Environment (all three required):
    RESOURCE_PREFIX    names are ${RESOURCE_PREFIX}-memory and ${RESOURCE_PREFIX}-runs-<hash>
    PROJECT_TAG_KEY    tag key put on both resources
    PROJECT_TAG_VALUE  tag value
    AWS_PROFILE        optional; default credential chain otherwise

Creates, in us-east-1:
    1. DynamoDB table ${RESOURCE_PREFIX}-memory: PK/SK strings, on-demand billing, point-in-time
       recovery on. Single-table layout described in ledgeclose/memory_ddb.py.
    2. S3 bucket ${RESOURCE_PREFIX}-runs-<10 hex of sha256(prefix:account)>: all public access
       blocked, default encryption SSE-S3, bucket-owner-enforced ownership, versioning on, TLS-only
       bucket policy, lifecycle that expires objects (and old versions) after 30 days.

Merges memory_table and runs_bucket into out/aws_resources.json (other keys are kept).
No ARNs or account id are written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ledgeclose import aws_guards  # noqa: E402

REGION = "us-east-1"
OUT = aws_guards.RESOURCES_PATH
EXPIRE_DAYS = 30


def _env(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        sys.exit(f"set {name} in the environment")
    return v


def _session():
    import boto3

    return boto3.Session(profile_name=os.environ.get("AWS_PROFILE") or None, region_name=REGION)


def _save_out(update: dict, drop: tuple[str, ...] = ()) -> None:
    data = aws_guards.load_resources(OUT)
    data.update(update)
    for k in drop:
        data.pop(k, None)
    data.setdefault("region", REGION)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def table_name(prefix: str) -> str:
    return f"{prefix}-memory"


def bucket_name(prefix: str, account: str) -> str:
    """Stable per account, without the account id in the name."""
    return f"{prefix}-runs-{hashlib.sha256(f'{prefix}:{account}'.encode()).hexdigest()[:10]}"


# --------------------------------------------------------------------------
# DynamoDB
# --------------------------------------------------------------------------
def setup_table(session, prefix: str, tags: dict[str, str]) -> str:
    ddb = session.client("dynamodb", region_name=REGION)
    name = table_name(prefix)
    try:
        desc = ddb.describe_table(TableName=name)["Table"]
        print(f"[ddb] table exists: {name} ({desc['TableStatus']})")
        arn = desc["TableArn"]
    except ddb.exceptions.ResourceNotFoundException:
        desc = ddb.create_table(
            TableName=name, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"}, {"AttributeName": "SK", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            Tags=[{"Key": k, "Value": v} for k, v in tags.items()],
        )["TableDescription"]
        arn = desc["TableArn"]
        print(f"[ddb] creating table: {name}")
    ddb.get_waiter("table_exists").wait(TableName=name, WaiterConfig={"Delay": 2, "MaxAttempts": 60})
    ddb.tag_resource(ResourceArn=arn, Tags=[{"Key": k, "Value": v} for k, v in tags.items()])
    try:
        ddb.update_continuous_backups(TableName=name, PointInTimeRecoverySpecification={"PointInTimeRecoveryEnabled": True})
    except Exception as e:  # PITR can lag table creation by a few seconds; not essential
        print(f"[ddb] point-in-time recovery not enabled yet: {type(e).__name__}")
    return name


def smoke_table(name: str) -> bool:
    from ledgeclose.memory_ddb import DynamoMemory

    m = DynamoMemory(name)
    had_history = m.has_history()
    iid = f"SMOKE-{int(time.time())}"
    inv = {"invoice_id": iid, "vendor_id": "SMOKE-VENDOR", "invoice_no": iid, "po_id": ""}
    first = m.record_payment(inv, 1.0, "SMOKE-ACCT", "smoke")
    second = m.record_payment(inv, 1.0, "SMOKE-ACCT", "smoke")
    ok = first is True and second is False and m.already_paid(iid) is not None
    # clean the smoke rows so they never count as real history
    for pk, sk in ((f"PAY#{iid}", "PAY"), ("VENDOR#SMOKE-VENDOR", f"PAY#{iid}"), ("VENDOR#SMOKE-VENDOR", "ACCT#SMOKE-ACCT")):
        m.client.delete_item(TableName=name, Key={"PK": {"S": pk}, "SK": {"S": sk}})
    if not had_history:
        m.client.delete_item(TableName=name, Key={"PK": {"S": "META"}, "SK": {"S": "HISTORY"}})
    print(f"[ddb] smoke: first pay recorded={first}, second pay refused={second is False} -> {'ok' if ok else 'FAILED'}")
    return ok


def teardown_table(session, prefix: str) -> None:
    ddb = session.client("dynamodb", region_name=REGION)
    try:
        ddb.delete_table(TableName=table_name(prefix))
        print(f"[ddb] deleting {table_name(prefix)}")
    except ddb.exceptions.ResourceNotFoundException:
        print("[ddb] no table")


# --------------------------------------------------------------------------
# S3
# --------------------------------------------------------------------------
def setup_bucket(session, prefix: str, account: str, tags: dict[str, str]) -> str:
    s3 = session.client("s3", region_name=REGION)
    name = bucket_name(prefix, account)
    try:
        s3.head_bucket(Bucket=name, ExpectedBucketOwner=account)
        print(f"[s3] bucket exists: {name}")
    except Exception:
        s3.create_bucket(Bucket=name, ObjectOwnership="BucketOwnerEnforced")  # us-east-1: no LocationConstraint
        print(f"[s3] created bucket: {name}")
        s3.get_waiter("bucket_exists").wait(Bucket=name)
    s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    s3.put_bucket_encryption(Bucket=name, ServerSideEncryptionConfiguration={
        "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}, "BucketKeyEnabled": True}]})
    s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})
    s3.put_bucket_lifecycle_configuration(Bucket=name, LifecycleConfiguration={"Rules": [{
        "ID": f"expire-after-{EXPIRE_DAYS}-days", "Status": "Enabled", "Filter": {"Prefix": ""},
        "Expiration": {"Days": EXPIRE_DAYS},
        "NoncurrentVersionExpiration": {"NoncurrentDays": EXPIRE_DAYS},
        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1}}]})
    s3.put_bucket_policy(Bucket=name, Policy=json.dumps({"Version": "2012-10-17", "Statement": [{
        "Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
        "Resource": [f"arn:aws:s3:::{name}", f"arn:aws:s3:::{name}/*"],
        "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}))
    s3.put_bucket_tagging(Bucket=name, Tagging={"TagSet": [{"Key": k, "Value": v} for k, v in tags.items()]})
    return name


def smoke_bucket(session, name: str) -> bool:
    s3 = session.client("s3", region_name=REGION)
    key = "smoke/setup.txt"
    s3.put_object(Bucket=name, Key=key, Body=b"ok", ServerSideEncryption="AES256")
    head = s3.head_object(Bucket=name, Key=key)
    pab = s3.get_public_access_block(Bucket=name)["PublicAccessBlockConfiguration"]
    ver = s3.get_bucket_versioning(Bucket=name).get("Status")
    ok = head.get("ServerSideEncryption") == "AES256" and all(pab.values()) and ver == "Enabled"
    print(f"[s3] smoke: sse={head.get('ServerSideEncryption')} public_blocked={all(pab.values())} versioning={ver} -> {'ok' if ok else 'FAILED'}")
    return ok


def teardown_bucket(session, prefix: str, account: str) -> None:
    s3 = session.client("s3", region_name=REGION)
    name = bucket_name(prefix, account)
    try:
        s3.head_bucket(Bucket=name, ExpectedBucketOwner=account)
    except Exception:
        print("[s3] no bucket")
        return
    for page in s3.get_paginator("list_object_versions").paginate(Bucket=name):
        objs = [{"Key": v["Key"], "VersionId": v["VersionId"]} for v in page.get("Versions", []) + page.get("DeleteMarkers", [])]
        if objs:
            s3.delete_objects(Bucket=name, Delete={"Objects": objs, "Quiet": True})
    s3.delete_bucket(Bucket=name)
    print(f"[s3] deleted {name}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--teardown", action="store_true", help="empty and delete the table and the bucket")
    ap.add_argument("--no-smoke", action="store_true")
    args = ap.parse_args()
    prefix = _env("RESOURCE_PREFIX")
    tags = {_env("PROJECT_TAG_KEY"): _env("PROJECT_TAG_VALUE")}
    session = _session()
    account = session.client("sts", region_name=REGION).get_caller_identity()["Account"]  # used, never printed
    if args.teardown:
        teardown_table(session, prefix)
        teardown_bucket(session, prefix, account)
        _save_out({}, drop=("memory_table", "runs_bucket"))
        return 0
    table = setup_table(session, prefix, tags)
    bucket = setup_bucket(session, prefix, account, tags)
    _save_out({"memory_table": table, "runs_bucket": bucket})
    print(f"[out] memory_table={table} runs_bucket={bucket} -> {OUT.relative_to(ROOT)}")
    if args.no_smoke:
        return 0
    return 0 if (smoke_table(table) & smoke_bucket(session, bucket)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
