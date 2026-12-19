"""Put the 0-day close source pack in S3 and make it queryable with Athena. Idempotent.

    uv run python infra/setup_lake.py                    # upload, catalogue, prove with 4 queries
    uv run python infra/setup_lake.py --skip-upload      # catalogue and query only
    uv run python infra/setup_lake.py --skip-queries
    uv run python infra/setup_lake.py --teardown         # empty and delete bucket, drop db, workgroup

Environment:
    RESOURCE_PREFIX    required; bucket ${RESOURCE_PREFIX}-close-raw-<random>, Glue database
                       ${RESOURCE_PREFIX with - as _}_close, Athena workgroup ${RESOURCE_PREFIX}
    PROJECT_TAG_KEY    required; tag key on the bucket, database and workgroup
    PROJECT_TAG_VALUE  required; tag value
    AWS_PROFILE        optional; default credential chain otherwise
    CLOSE_PACK_DIR     optional; the source pack folder (or pass --source).
                       Default: data/close/lenskart-0-day-close-2026-07-to-2026-12

Creates, in us-east-1:
    1. S3 bucket (private, all public access blocked, SSE-S3, bucket-owner-enforced, TLS-only
       policy, athena-results/ expiring after 7 days). The pack goes under raw/ with its folder
       layout kept; only files missing or of a different size are uploaded.
       Feeds that share a folder with another layout (cred refund vs settlement, ...) are
       copied server-side to curated/feeds/<table>/ so each table has a folder of its own.
       The MT940 bank statements are parsed (ledgeclose/mt940.py) into
       curated/bank_lines/ and curated/bank_statements/ (tab-separated, typed).
    2. Glue database with one table per CSV feed, columns from each feed's header (all string,
       OpenCSVSerde, header skipped). Daily feeds are partitioned by date_partition with
       partition projection, so new days need no crawler or MSCK REPAIR.
    3. Athena workgroup, engine v3, results to athena-results/, configuration enforced,
       10 GB bytes-scanned cutoff per query.
    4. Four proof queries (row counts, orders per month and channel, bank credits per month,
       Razorpay settlements matched to bank lines by UTR), each with data scanned and runtime.

Merges lake_bucket, glue_database and athena_workgroup into out/aws_resources.json (other keys
kept). No ARNs or account id are written.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import secrets
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ledgeclose import aws_guards, mt940  # noqa: E402

REGION = "us-east-1"
OUT = aws_guards.RESOURCES_PATH
DEFAULT_PACK = ROOT / "data" / "close" / "lenskart-0-day-close-2026-07-to-2026-12"
RAW = "raw/"
FEEDS = "curated/feeds/"
BANK_LINES = "curated/bank_lines/"
BANK_STATEMENTS = "curated/bank_statements/"
RESULTS = "athena-results/"
CUTOFF_BYTES = 10 * 1024**3
THREADS = 32

# (table, glob relative to the pack, partition key or None). One table per file layout.
TABLES: list[tuple[str, str, str | None]] = [
    ("sales_report", "sales_report/date_partition=*/*.csv", "date_partition"),
    ("oms_order", "oms/order/date_partition=*/*.csv", "date_partition"),
    ("oms_payment", "oms/payment/date_partition=*/*.csv", "date_partition"),
    ("oms_refund", "oms/refund/date_partition=*/*.csv", "date_partition"),
    ("pg_cred_settlement", "pg/cred/CRED_Settlement_*.csv", None),
    ("pg_cred_refund", "pg/cred/CRED_Refund_*.csv", None),
    ("pg_easebuzz_settlement", "pg/easebuzz/Easebuzz_Settlement_*.csv", None),
    ("pg_easebuzz_refund", "pg/easebuzz/EASEBUZZ_Refund_*.csv", None),
    ("pg_payu", "pg/payu/*.csv", None),
    ("pg_phonepe", "pg/phonepe/*.csv", None),
    ("pg_pinelabs", "pg/pinelabs/*.csv", None),
    ("pg_plural", "pg/plural/*.csv", None),
    ("pg_razorpay", "pg/razorpay/*.csv", None),
    ("pg_razorpay_pos", "pg/razorpay_pos/*.csv", None),
    ("cod_bluedart", "cod/bluedart/remittance_BLUEDART_*.csv", None),
    ("cod_bluedart_summary", "cod/bluedart/remittance_summary_BLUEDART_*.csv", None),
    ("cod_delhivery", "cod/delhivery/*.csv", None),
    ("cod_shadowfax", "cod/shadowfax/*.csv", None),
    ("cod_velocity", "cod/velocity/*.csv", None),
    ("cod_fsr", "cod/fsr/*.csv", None),
    ("cod_partner_rules", "cod/partner_rules.csv", None),
    ("cms_cash_reco_franchise_day", "cms_pos/cash_reco_franchise_day/*.csv", None),
    ("cms_cash_reco_order_lines", "cms_pos/cash_reco_order_lines/*.csv", None),
    ("cms_orders", "cms_pos/cms_orders/*.csv", None),
    ("cms_missing_credit_upload", "cms_pos/missing_credit_upload/*.csv", None),
    ("cms_wallet_transaction_report", "cms_pos/wallet_transaction_report/date_partition=*/*.csv", "date_partition"),
    ("cogs_barcode_level", "cogs/barcode_level/date_partition=*/*.csv", "date_partition"),
    ("cogs_by_pid_facility", "cogs/cogs_by_pid_facility_*.csv", None),
    ("franchise_master", "franchise/franchise_master/date_partition=*/*.csv", "date_partition"),
    ("franchise_brand_margin", "franchise/franchise_brand_margin/date_partition=*/*.csv", "date_partition"),
    ("insurance_orders", "insurance/insurance_orders_*.csv", None),
    ("insurance_cd_report", "insurance/cd_report_*.csv", None),
    ("insurance_vendor_rules", "insurance/vendor_rules.csv", None),
    ("mdr_pg_commercials", "mdr/pg_commercials.csv", None),
    ("mdr_bank_holidays", "mdr/bank_holidays.csv", None),
    ("mdr_payment_method_buckets", "mdr/payment_method_buckets.csv", None),
]
BANK_DIR = "bank/mt940"

BANK_LINE_TYPES = {
    "value_date": "date", "entry_date": "date", "amount": "decimal(18,2)", "line_no": "int",
}
STATEMENT_COLUMNS = [
    ("statement_id", "string"), ("account", "string"), ("statement_number", "string"),
    ("opening_date", "date"), ("opening_balance", "decimal(18,2)"),
    ("closing_date", "date"), ("closing_balance", "decimal(18,2)"), ("currency", "string"),
    ("line_count", "int"), ("credits", "decimal(18,2)"), ("debits", "decimal(18,2)"),
    ("balance_ok", "boolean"), ("source_file", "string"),
]


# --------------------------------------------------------------------------
def _env(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        sys.exit(f"set {name} in the environment")
    return v


def _session():
    import boto3

    return boto3.Session(profile_name=os.environ.get("AWS_PROFILE") or None, region_name=REGION)


def _client(session, name: str):
    from botocore.config import Config

    return session.client(name, region_name=REGION, config=Config(
        max_pool_connections=THREADS * 2, retries={"max_attempts": 10, "mode": "adaptive"}))


def _save_out(update: dict, drop: tuple[str, ...] = ()) -> None:
    data = aws_guards.load_resources(OUT)
    data.update(update)
    for k in drop:
        data.pop(k, None)
    data.setdefault("region", REGION)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def database_name(prefix: str) -> str:
    return prefix.replace("-", "_").lower() + "_close"


def column_name(header: str) -> str:
    c = re.sub(r"[^a-z0-9]+", "_", header.strip().lstrip("\ufeff").lower()).strip("_")
    return c or "col"


def columns_from_header(line: str, partition: str | None = None) -> list[str]:
    names = next(csv.reader([line.rstrip("\r\n")]))
    out: list[str] = []
    seen: dict[str, int] = {}
    for h in names:
        c = column_name(h)
        if c == partition:
            c = f"{c}_col"
        if c in seen:
            seen[c] += 1
            c = f"{c}_{seen[c]}"
        else:
            seen[c] = 1
        out.append(c)
    return out


# --------------------------------------------------------------------------
# Local pack layout
# --------------------------------------------------------------------------
def _table_folder(glob: str, partition: str | None) -> str:
    parts = glob.split("/")
    if partition:
        i = next(i for i, p in enumerate(parts) if p.startswith(f"{partition}="))
        return "/".join(parts[:i])
    return "/".join(parts[:-1])


def plan_tables(pack: Path) -> list[dict]:
    """For each table: its files, header, S3 location (raw/ when the folder is its alone)."""
    plans = []
    for name, glob, part in TABLES:
        files = sorted(p for p in pack.glob(glob) if p.is_file())
        if not files:
            print(f"[plan] {name}: no files for {glob}, skipped")
            continue
        folder = _table_folder(glob, part)
        under = {p for p in (pack / folder).rglob("*") if p.is_file()} if folder else set()
        own_folder = bool(folder) and under == set(files)
        with files[0].open("r", encoding="utf-8-sig", newline="") as fh:
            header = fh.readline()
        rels = [p.relative_to(pack).as_posix() for p in files]
        if own_folder:
            location = f"{RAW}{folder}/"
            copies = []
        else:
            location = f"{FEEDS}{name}/"
            base = folder + "/" if folder else ""
            copies = [(f"{RAW}{r}", f"{location}{r[len(base):]}") for r in rels]
        parts = sorted({re.search(rf"{part}=([^/]+)", r)[1] for r in rels}) if part else []
        plans.append({
            "name": name, "files": rels, "columns": columns_from_header(header, part),
            "partition": part, "partition_values": parts, "location": location, "copies": copies,
        })
    return plans


def uncovered(pack: Path, plans: list[dict]) -> list[str]:
    covered = {f for p in plans for f in p["files"]}
    out = []
    for p in pack.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(pack).as_posix()
        if rel in covered or rel.startswith(BANK_DIR + "/") or rel.lower() == "readme.md" or p.name.startswith("."):
            continue
        out.append(rel)
    return sorted(out)


# --------------------------------------------------------------------------
# S3
# --------------------------------------------------------------------------
def find_bucket(s3, prefix: str, known: str = "") -> str | None:
    want = f"{prefix}-close-raw-"
    names = []
    for page in s3.get_paginator("list_buckets").paginate():
        names += [b["Name"] for b in page.get("Buckets", []) if b["Name"].startswith(want)]
    if known in names:
        return known
    return sorted(names)[0] if names else None


def setup_bucket(session, prefix: str, tags: dict[str, str], known: str = "") -> str:
    s3 = _client(session, "s3")
    name = find_bucket(s3, prefix, known)
    if name:
        print(f"[s3] bucket exists: {name}")
    else:
        name = f"{prefix}-close-raw-{secrets.token_hex(4)}"
        if len(name) > 63:
            sys.exit(f"bucket name {name!r} is over 63 characters")
        s3.create_bucket(Bucket=name, ObjectOwnership="BucketOwnerEnforced")  # us-east-1: no LocationConstraint
        s3.get_waiter("bucket_exists").wait(Bucket=name)
        print(f"[s3] created bucket: {name}")
    s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    s3.put_bucket_encryption(Bucket=name, ServerSideEncryptionConfiguration={"Rules": [{
        "ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}, "BucketKeyEnabled": True}]})
    s3.put_bucket_policy(Bucket=name, Policy=json.dumps({"Version": "2012-10-17", "Statement": [{
        "Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
        "Resource": [f"arn:aws:s3:::{name}", f"arn:aws:s3:::{name}/*"],
        "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}))
    s3.put_bucket_lifecycle_configuration(Bucket=name, LifecycleConfiguration={"Rules": [{
        "ID": "expire-athena-results", "Status": "Enabled", "Filter": {"Prefix": RESULTS},
        "Expiration": {"Days": 7}, "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1}}]})
    s3.put_bucket_tagging(Bucket=name, Tagging={"TagSet": [{"Key": k, "Value": v} for k, v in tags.items()]})
    return name


def list_sizes(s3, bucket: str, prefix: str) -> dict[str, int]:
    out = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for o in page.get("Contents", []):
            out[o["Key"]] = o["Size"]
    return out


def _content_type(path: str) -> str:
    return "text/csv" if path.lower().endswith(".csv") else "text/plain"


def upload_pack(session, bucket: str, pack: Path) -> dict:
    from boto3.s3.transfer import TransferConfig

    s3 = _client(session, "s3")
    local = {p.relative_to(pack).as_posix(): p.stat().st_size
             for p in pack.rglob("*") if p.is_file() and not p.name.startswith(".")}
    remote = list_sizes(s3, bucket, RAW)
    todo = [r for r, size in local.items() if remote.get(RAW + r) != size]
    total = sum(local.values())
    print(f"[s3] pack: {len(local)} files, {total / 1e6:.1f} MB; already in raw/: "
          f"{len(local) - len(todo)}; to upload: {len(todo)} ({sum(local[r] for r in todo) / 1e6:.1f} MB)")
    if todo:
        cfg = TransferConfig(multipart_threshold=64 * 1024**2, max_concurrency=4)
        t0, done, sent = time.time(), 0, 0

        def put(rel: str) -> int:
            s3.upload_file(str(pack / rel), bucket, RAW + rel, Config=cfg,
                           ExtraArgs={"ContentType": _content_type(rel)})
            return local[rel]

        with ThreadPoolExecutor(THREADS) as ex:
            for fut in as_completed([ex.submit(put, r) for r in todo]):
                sent += fut.result()
                done += 1
                if done % 250 == 0 or done == len(todo):
                    el = time.time() - t0
                    print(f"[s3]   {done}/{len(todo)} files, {sent / 1e6:.0f} MB, {sent / 1e6 / max(el, 1e-6):.1f} MB/s")
    remote = list_sizes(s3, bucket, RAW)
    missing = [r for r, size in local.items() if remote.get(RAW + r) != size]
    if missing:
        sys.exit(f"[s3] {len(missing)} files still missing or different, e.g. {missing[:3]}")
    print(f"[s3] raw/ verified: {len(local)} files, sizes match")
    return {"files": len(local), "bytes": total}


def copy_feeds(session, bucket: str, plans: list[dict]) -> None:
    s3 = _client(session, "s3")
    remote = list_sizes(s3, bucket, FEEDS)
    raw = list_sizes(s3, bucket, RAW)
    todo = [(src, dst) for p in plans for src, dst in p["copies"] if remote.get(dst) != raw.get(src)]
    if not todo:
        print(f"[s3] curated/feeds/ up to date ({sum(len(p['copies']) for p in plans)} files)")
        return

    def cp(pair):
        src, dst = pair
        s3.copy_object(Bucket=bucket, Key=dst, CopySource={"Bucket": bucket, "Key": src},
                       MetadataDirective="COPY")

    with ThreadPoolExecutor(THREADS) as ex:
        list(ex.map(cp, todo))
    print(f"[s3] copied {len(todo)} files into curated/feeds/ (feeds that share a folder)")


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return f"{v:.2f}"
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v).replace("\t", " ").replace("\r", " ").replace("\n", " ")


def bank_tables(pack: Path) -> tuple[str, str, dict]:
    sts = mt940.parse_dir(pack / BANK_DIR)
    lines = io.StringIO()
    lines.write("\t".join(mt940.COLUMNS) + "\n")
    n = 0
    for r in mt940.rows(sts):
        lines.write("\t".join(_fmt(r[c]) for c in mt940.COLUMNS) + "\n")
        n += 1
    stm = io.StringIO()
    stm.write("\t".join(c for c, _ in STATEMENT_COLUMNS) + "\n")
    balanced = 0
    for s in sts:
        cr = sum((ln["amount"] for ln in s.lines if ln["debit_credit"] == "C"), Decimal(0))
        dr = sum((ln["amount"] for ln in s.lines if ln["debit_credit"] == "D"), Decimal(0))
        ok = s.balance_ok()
        balanced += ok is True
        vals = [s.statement_id, s.account, s.number,
                s.opening.date if s.opening else None, s.opening.signed if s.opening else None,
                s.closing.date if s.closing else None, s.closing.signed if s.closing else None,
                (s.opening or s.closing).currency if (s.opening or s.closing) else "",
                len(s.lines), cr, dr, ok, s.source_file]
        stm.write("\t".join(_fmt(v) for v in vals) + "\n")
    stats = {"statements": len(sts), "lines": n, "balanced": balanced,
             "files": len({s.source_file for s in sts})}
    return lines.getvalue(), stm.getvalue(), stats


def upload_bank(session, bucket: str, pack: Path) -> dict:
    s3 = _client(session, "s3")
    lines, stm, stats = bank_tables(pack)
    for key, body in ((f"{BANK_LINES}bank_lines.tsv", lines), (f"{BANK_STATEMENTS}bank_statements.tsv", stm)):
        s3.put_object(Bucket=bucket, Key=key, Body=body.encode(), ContentType="text/tab-separated-values")
    print(f"[bank] parsed {stats['files']} MT940 files: {stats['statements']} statements "
          f"({stats['balanced']} balance), {stats['lines']} lines -> {BANK_LINES}, {BANK_STATEMENTS}")
    return stats


# --------------------------------------------------------------------------
# Glue
# --------------------------------------------------------------------------
def _csv_table_input(bucket: str, plan: dict) -> dict:
    params = {"skip.header.line.count": "1", "classification": "csv", "has_encrypted_data": "false"}
    keys = []
    if plan["partition"]:
        vals = plan["partition_values"]
        k = plan["partition"]
        keys = [{"Name": k, "Type": "string"}]
        params.update({
            "projection.enabled": "true",
            f"projection.{k}.type": "date",
            f"projection.{k}.format": "yyyy-MM-dd",
            f"projection.{k}.range": f"{vals[0]},{vals[-1]}",
            f"projection.{k}.interval": "1",
            f"projection.{k}.interval.unit": "DAYS",
            "storage.location.template": f"s3://{bucket}/{plan['location']}{k}=${{{k}}}/",
        })
    return {
        "Name": plan["name"],
        "Description": f"{len(plan['files'])} files; columns from the feed header, all string",
        "TableType": "EXTERNAL_TABLE",
        "Parameters": params,
        "PartitionKeys": keys,
        "StorageDescriptor": {
            "Columns": [{"Name": c, "Type": "string"} for c in plan["columns"]],
            "Location": f"s3://{bucket}/{plan['location']}",
            "InputFormat": "org.apache.hadoop.mapred.TextInputFormat",
            "OutputFormat": "org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat",
            "SerdeInfo": {
                "SerializationLibrary": "org.apache.hadoop.hive.serde2.OpenCSVSerde",
                "Parameters": {"separatorChar": ",", "quoteChar": '"', "escapeChar": "\\"},
            },
        },
    }


def _tsv_table_input(bucket: str, name: str, location: str, columns: list[tuple[str, str]], desc: str) -> dict:
    return {
        "Name": name,
        "Description": desc,
        "TableType": "EXTERNAL_TABLE",
        "Parameters": {"skip.header.line.count": "1", "classification": "csv", "serialization.null.format": ""},
        "PartitionKeys": [],
        "StorageDescriptor": {
            "Columns": [{"Name": c, "Type": t} for c, t in columns],
            "Location": f"s3://{bucket}/{location}",
            "InputFormat": "org.apache.hadoop.mapred.TextInputFormat",
            "OutputFormat": "org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat",
            "SerdeInfo": {
                "SerializationLibrary": "org.apache.hadoop.hive.serde2.lazy.LazySimpleSerDe",
                "Parameters": {"field.delim": "\t", "serialization.format": "\t", "serialization.null.format": ""},
            },
        },
    }


def setup_glue(session, prefix: str, bucket: str, plans: list[dict], tags: dict[str, str]) -> str:
    glue = _client(session, "glue")
    db = database_name(prefix)
    try:
        glue.get_database(Name=db)
        print(f"[glue] database exists: {db}")
    except glue.exceptions.EntityNotFoundException:
        glue.create_database(DatabaseInput={
            "Name": db, "Description": "0-day close source pack (synthetic): raw feeds and parsed bank lines"},
            Tags=tags)
        print(f"[glue] created database: {db}")

    inputs = [_csv_table_input(bucket, p) for p in plans]
    inputs.append(_tsv_table_input(
        bucket, "bank_lines", BANK_LINES,
        [(c, BANK_LINE_TYPES.get(c, "string")) for c in mt940.COLUMNS],
        "One row per MT940 :61: statement line, parsed by ledgeclose/mt940.py"))
    inputs.append(_tsv_table_input(
        bucket, "bank_statements", BANK_STATEMENTS, STATEMENT_COLUMNS,
        "One row per MT940 statement with opening/closing balance and balance check"))

    existing = set()
    for page in glue.get_paginator("get_tables").paginate(DatabaseName=db):
        existing |= {t["Name"] for t in page.get("TableList", [])}
    for ti in inputs:
        if ti["Name"] in existing:
            glue.update_table(DatabaseName=db, TableInput=ti)
        else:
            glue.create_table(DatabaseName=db, TableInput=ti)
    wanted = {ti["Name"] for ti in inputs}
    stale = sorted(existing - wanted)
    if stale:
        glue.batch_delete_table(DatabaseName=db, TablesToDelete=stale)
    print(f"[glue] {len(inputs)} tables ({len(wanted & existing)} updated, {len(wanted - existing)} created"
          f"{', ' + str(len(stale)) + ' stale dropped' if stale else ''})")
    return db


# --------------------------------------------------------------------------
# Athena
# --------------------------------------------------------------------------
def workgroup_config(bucket: str) -> dict:
    return {
        "ResultConfiguration": {
            "OutputLocation": f"s3://{bucket}/{RESULTS}",
            "EncryptionConfiguration": {"EncryptionOption": "SSE_S3"},
        },
        "EnforceWorkGroupConfiguration": True,
        "PublishCloudWatchMetricsEnabled": True,
        "BytesScannedCutoffPerQuery": CUTOFF_BYTES,
        "RequesterPaysEnabled": False,
        "EngineVersion": {"SelectedEngineVersion": "Athena engine version 3"},
    }


def setup_workgroup(session, prefix: str, bucket: str, tags: dict[str, str]) -> str:
    ath = _client(session, "athena")
    cfg = workgroup_config(bucket)
    try:
        ath.get_work_group(WorkGroup=prefix)
        ath.update_work_group(WorkGroup=prefix, State="ENABLED", ConfigurationUpdates={
            "ResultConfigurationUpdates": cfg["ResultConfiguration"],
            "EnforceWorkGroupConfiguration": True,
            "PublishCloudWatchMetricsEnabled": True,
            "BytesScannedCutoffPerQuery": CUTOFF_BYTES,
            "RequesterPaysEnabled": False,
            "EngineVersion": cfg["EngineVersion"],
        })
        print(f"[athena] workgroup updated: {prefix}")
    except ath.exceptions.InvalidRequestException:
        ath.create_work_group(Name=prefix, Configuration=cfg,
                              Description="0-day close lake: results in the lake bucket, 10 GB per-query cutoff",
                              Tags=[{"Key": k, "Value": v} for k, v in tags.items()])
        print(f"[athena] created workgroup: {prefix}")
    return prefix


def run_query(session, workgroup: str, db: str, sql: str, timeout_s: int = 600) -> dict:
    ath = _client(session, "athena")
    qid = ath.start_query_execution(QueryString=sql, WorkGroup=workgroup,
                                    QueryExecutionContext={"Database": db})["QueryExecutionId"]
    deadline = time.time() + timeout_s
    while True:
        q = ath.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = q["Status"]["State"]
        if state in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        if time.time() > deadline:
            ath.stop_query_execution(QueryExecutionId=qid)
            raise TimeoutError(qid)
        time.sleep(1)
    if state != "SUCCEEDED":
        raise RuntimeError(f"query {qid} {state}: {q['Status'].get('StateChangeReason', '')}")
    rows: list[list[str]] = []
    header: list[str] | None = None
    for page in ath.get_paginator("get_query_results").paginate(QueryExecutionId=qid):
        for r in page["ResultSet"]["Rows"]:
            vals = [d.get("VarCharValue", "") for d in r["Data"]]
            if header is None:
                header = vals
            else:
                rows.append(vals)
    st = q.get("Statistics", {})
    return {"id": qid, "columns": header or [], "rows": rows,
            "scanned_mb": round(st.get("DataScannedInBytes", 0) / 1e6, 2),
            "runtime_s": round(st.get("EngineExecutionTimeInMillis", 0) / 1000, 2),
            "total_s": round(st.get("TotalExecutionTimeInMillis", 0) / 1000, 2)}


def proof_queries(table_names: list[str]) -> list[tuple[str, str]]:
    counts = "\nUNION ALL ".join(f"SELECT '{t}' AS feed, count(*) AS rows FROM \"{t}\"" for t in table_names)
    return [
        ("row counts per feed", f"SELECT * FROM (\n{counts}\n) ORDER BY feed"),
        ("orders per month per channel (sales_report)", """
SELECT substr(date_partition, 1, 7) AS month, nav_channel,
       count(DISTINCT display_order_code) AS orders, count(*) AS lines
FROM sales_report
GROUP BY 1, 2 ORDER BY 1, 2"""),
        ("bank credits per month (bank_lines)", """
SELECT date_format(value_date, '%Y-%m') AS month, count(*) AS credit_lines, sum(amount) AS credits_inr
FROM bank_lines WHERE debit_credit = 'C'
GROUP BY 1 ORDER BY 1"""),
        ("razorpay settlements matched to bank lines by settlement_utr", """
WITH s AS (
  SELECT settlement_utr,
         sum(TRY_CAST(NULLIF(credit, '') AS decimal(18,2)))
           - sum(coalesce(TRY_CAST(NULLIF(debit, '') AS decimal(18,2)), 0)) AS net_settled,
         count(*) AS txn_rows
  FROM pg_razorpay WHERE settlement_utr <> ''
  GROUP BY settlement_utr
), b AS (
  SELECT reference, sum(amount) AS bank_amount, count(*) AS bank_lines
  FROM bank_lines WHERE debit_credit = 'C' GROUP BY reference
)
SELECT count(*) AS settlements,
       sum(txn_rows) AS settlement_rows,
       count(b.reference) AS matched_by_utr,
       round(100.0 * count(b.reference) / count(*), 2) AS match_rate_pct,
       count_if(b.bank_amount = s.net_settled) AS amount_equal,
       count_if(b.reference IS NOT NULL AND b.bank_amount <> s.net_settled) AS amount_differs,
       sum(s.net_settled) AS settled_inr,
       sum(b.bank_amount) AS banked_inr
FROM s LEFT JOIN b ON b.reference = s.settlement_utr"""),
    ]


def print_result(title: str, res: dict, limit: int = 80) -> None:
    print(f"\n== {title}  (scanned {res['scanned_mb']} MB, engine {res['runtime_s']} s, total {res['total_s']} s)")
    cols = res["columns"]
    widths = [max(len(c), *(len(r[i]) for r in res["rows"][:limit])) if res["rows"] else len(c)
              for i, c in enumerate(cols)]
    print("  " + "  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    for r in res["rows"][:limit]:
        print("  " + "  ".join(v.ljust(w) for v, w in zip(r, widths)))
    if len(res["rows"]) > limit:
        print(f"  ... {len(res['rows']) - limit} more rows")


# --------------------------------------------------------------------------
# Teardown
# --------------------------------------------------------------------------
def teardown(session, prefix: str, known: str) -> None:
    ath = _client(session, "athena")
    try:
        ath.delete_work_group(WorkGroup=prefix, RecursiveDeleteOption=True)
        print(f"[athena] deleted workgroup {prefix}")
    except ath.exceptions.InvalidRequestException:
        print("[athena] no workgroup")
    glue = _client(session, "glue")
    try:
        glue.delete_database(Name=database_name(prefix))
        print(f"[glue] dropped database {database_name(prefix)}")
    except glue.exceptions.EntityNotFoundException:
        print("[glue] no database")
    s3 = _client(session, "s3")
    name = find_bucket(s3, prefix, known)
    if not name:
        print("[s3] no bucket")
        return
    n = 0
    for page in s3.get_paginator("list_object_versions").paginate(Bucket=name):
        objs = [{"Key": o["Key"], "VersionId": o["VersionId"]}
                for o in page.get("Versions", []) + page.get("DeleteMarkers", [])]
        for i in range(0, len(objs), 1000):
            s3.delete_objects(Bucket=name, Delete={"Objects": objs[i:i + 1000], "Quiet": True})
            n += len(objs[i:i + 1000])
    s3.delete_bucket(Bucket=name)
    print(f"[s3] emptied ({n} objects) and deleted {name}")


# --------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", default=os.environ.get("CLOSE_PACK_DIR") or str(DEFAULT_PACK))
    ap.add_argument("--teardown", action="store_true")
    ap.add_argument("--skip-upload", action="store_true", help="do not upload raw files (still parses the bank folder)")
    ap.add_argument("--skip-queries", action="store_true")
    ap.add_argument("--results", help="also write the proof query results as JSON to this path")
    args = ap.parse_args()

    prefix = _env("RESOURCE_PREFIX")
    tags = {_env("PROJECT_TAG_KEY"): _env("PROJECT_TAG_VALUE")}
    session = _session()
    known = aws_guards.load_resources(OUT).get("lake_bucket", "")

    if args.teardown:
        teardown(session, prefix, known)
        _save_out({}, drop=("lake_bucket", "glue_database", "athena_workgroup"))
        print(f"wrote {OUT.relative_to(ROOT)}")
        return 0

    pack = Path(args.source).expanduser().resolve()
    if not pack.is_dir():
        sys.exit(f"source pack not found: {pack}")
    t0 = time.time()
    plans = plan_tables(pack)
    left = uncovered(pack, plans)
    if left:
        print(f"[plan] WARNING {len(left)} files are in no table, e.g. {left[:5]}")
    print(f"[plan] {len(plans)} CSV tables; {sum(1 for p in plans if p['copies'])} need their own folder")

    bucket = setup_bucket(session, prefix, tags, known)
    _save_out({"lake_bucket": bucket})
    if not args.skip_upload:
        upload_pack(session, bucket, pack)
    copy_feeds(session, bucket, plans)
    upload_bank(session, bucket, pack)
    db = setup_glue(session, prefix, bucket, plans, tags)
    wg = setup_workgroup(session, prefix, bucket, tags)
    _save_out({"lake_bucket": bucket, "glue_database": db, "athena_workgroup": wg})
    print(f"[out] lake_bucket={bucket} glue_database={db} athena_workgroup={wg} -> {OUT.relative_to(ROOT)}"
          f"  ({time.time() - t0:.0f} s)")

    if args.skip_queries:
        return 0
    results = []
    for title, sql in proof_queries([p["name"] for p in plans] + ["bank_lines", "bank_statements"]):
        res = run_query(session, wg, db, sql)
        print_result(title, res)
        results.append({"title": title, "sql": sql.strip(), **res})
    if args.results:
        Path(args.results).write_text(json.dumps(results, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
