"""DynamoDB memory: same behaviour as the SQLite memory, double pay refused by DynamoDB, S3 archive.

Offline: moto stands in for DynamoDB and S3; no network, no real credentials.
"""
import hashlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3
import pandas as pd
import pytest

moto = pytest.importorskip("moto")
from moto import mock_aws  # noqa: E402

from ledgeclose import archive, pipeline  # noqa: E402
from ledgeclose.memory import Memory, open_memory  # noqa: E402
from ledgeclose.memory_ddb import DynamoMemory  # noqa: E402

TABLE = "test-ledgeclose-memory"
BUCKET = "test-ledgeclose-runs"


@pytest.fixture
def aws(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_SESSION_TOKEN": "testing",
                 "AWS_DEFAULT_REGION": "us-east-1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        ddb = boto3.client("dynamodb", region_name="us-east-1")
        ddb.create_table(TableName=TABLE, BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"}, {"AttributeName": "SK", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}])
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        yield {"ddb": ddb, "s3": s3}


@pytest.fixture(params=["sqlite", "ddb"])
def mem(request, aws):
    return Memory() if request.param == "sqlite" else DynamoMemory(TABLE, client=aws["ddb"])


INV = {"invoice_id": "INV-1", "vendor_id": "V1", "invoice_no": "AB-0012", "po_id": "PO-9"}


# -- interface parity, unit level ---------------------------------------------
def test_parity_empty(mem):
    assert mem.already_paid("INV-1") is None
    assert mem.has_history() is False
    assert mem.prior_duplicate(INV, 100.0) is None
    assert mem.vendor_history("V1") == {"accounts_paid": [], "overrides": []}


def test_parity_record_and_lookup(mem):
    assert mem.record_payment(INV, 100.0, "ACCT-1", "run-a") is True
    mem.commit()
    p = mem.already_paid("INV-1")
    assert p["run_id"] == "run-a" and p["total"] == 100.0 and p["bank_account"] == "ACCT-1" and p["paid_at"]
    assert mem.has_history() is True
    # same bill, new id, invoice number written differently -> duplicate
    hit = mem.prior_duplicate({**INV, "invoice_id": "INV-2", "invoice_no": "ab/0012", "po_id": ""}, 5.0)
    assert hit["invoice_id"] == "INV-1" and hit["run_id"] == "run-a"
    # same PO and total, different number -> duplicate; different total -> not
    assert mem.prior_duplicate({**INV, "invoice_id": "INV-3", "invoice_no": "ZZ-1"}, 100.0)["invoice_id"] == "INV-1"
    assert mem.prior_duplicate({**INV, "invoice_id": "INV-3", "invoice_no": "ZZ-1"}, 101.0) is None
    # the same invoice id is not its own duplicate; another vendor is not a duplicate
    assert mem.prior_duplicate(INV, 100.0) is None
    assert mem.prior_duplicate({**INV, "invoice_id": "INV-4", "vendor_id": "V2"}, 100.0) is None


def test_parity_vendor_history(mem):
    mem.record_payment(INV, 100.0, "ACCT-1", "run-a")
    mem.record_payment({**INV, "invoice_id": "INV-2", "invoice_no": "X2"}, 50.0, "ACCT-1", "run-a")
    mem.record_override("INV-3", "V1", "hold_ok", "bank_account_mismatch", "controller")
    h = mem.vendor_history("V1")
    assert [(a["bank_account"], a["times"]) for a in h["accounts_paid"]] == [("ACCT-1", 2)]
    assert h["overrides"][0]["invoice_id"] == "INV-3" and h["overrides"][0]["by"] == "controller"
    mem.close()


def test_double_pay_refused(mem):
    assert mem.record_payment(INV, 100.0, "ACCT-1", "run-a") is True
    assert mem.record_payment(INV, 100.0, "ACCT-2", "run-b") is False
    assert mem.already_paid("INV-1")["run_id"] == "run-a"  # the first record stands


def test_ddb_conditional_put_refuses_concurrent_pay(aws):
    m = DynamoMemory(TABLE, client=aws["ddb"])
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(lambda i: m.record_payment(INV, 100.0, f"ACCT-{i}", f"run-{i}"), range(8)))
    assert results.count(True) == 1 and results.count(False) == 7
    # DynamoDB itself refuses a raw second put of the payment record
    with pytest.raises(aws["ddb"].exceptions.ConditionalCheckFailedException):
        aws["ddb"].put_item(TableName=TABLE, Item={"PK": {"S": "PAY#INV-1"}, "SK": {"S": "PAY"}},
                            ConditionExpression="attribute_not_exists(PK)")


# -- factory ------------------------------------------------------------------
def test_open_memory_selects_backend(aws, monkeypatch, tmp_path):
    assert isinstance(open_memory(None), Memory)
    assert isinstance(open_memory(tmp_path / "m.sqlite"), Memory)
    monkeypatch.delenv("LEDGECLOSE_OFFLINE", raising=False)
    m = open_memory(f"ddb://{TABLE}")
    assert isinstance(m, DynamoMemory) and m.table == TABLE
    monkeypatch.setenv("LEDGECLOSE_MEMORY_TABLE", TABLE)
    assert open_memory("ddb").table == TABLE
    monkeypatch.setenv("LEDGECLOSE_OFFLINE", "1")
    with pytest.raises(RuntimeError):  # never a silent fresh memory: that would pay twice
        open_memory(f"ddb://{TABLE}")


# -- the pipeline, same scenarios as tests/test_memory.py ------------------------
def _set(tmp: Path) -> Path:
    d = tmp / "set"
    subprocess.run([sys.executable, "scripts/make_practice.py", "--out", str(d), "--invoices", "150"], check=True, capture_output=True)
    return d


@pytest.fixture
def ddb_pipeline(aws, monkeypatch):
    monkeypatch.setattr(pipeline, "open_memory", lambda spec=None: DynamoMemory(TABLE, client=aws["ddb"]) if spec else Memory())
    return f"ddb://{TABLE}"


def test_ddb_rerun_never_pays_twice(tmp_path, ddb_pipeline):
    d = _set(tmp_path)
    m1 = pipeline.run(d, tmp_path / "o1", tmp_path / "t", memory=ddb_pipeline)
    m2 = pipeline.run(d, tmp_path / "o2", tmp_path / "t", memory=ddb_pipeline)
    dec2 = pd.read_csv(tmp_path / "o2" / "decisions.csv", dtype=str).fillna("")
    assert m1["paid"] > 0 and m2["paid"] == 0
    assert (dec2[dec2.decision == "pay"].reasons.str.startswith("already_paid_in_run")).all()


def test_ddb_resubmitted_bill_held_next_quarter(tmp_path, ddb_pipeline):
    d = _set(tmp_path)
    pipeline.run(d, tmp_path / "o1", tmp_path / "t", memory=ddb_pipeline)
    dec = pd.read_csv(tmp_path / "o1" / "decisions.csv", dtype=str)
    paid_id = dec[dec.decision == "pay"].invoice_id.iloc[0]
    inv = pd.read_csv(d / "invoices.csv", dtype=str, keep_default_na=False)
    row = inv[inv.invoice_id == paid_id].copy()
    row["invoice_id"] = "NEXTQ0001"; row["invoice_no"] = row["invoice_no"].str.replace("-", "/")
    d2 = tmp_path / "q2"; d2.mkdir()
    for f in d.glob("*.csv"):
        (d2 / f.name).write_bytes(f.read_bytes())
    row.to_csv(d2 / "invoices.csv", index=False)
    pipeline.run(d2, tmp_path / "o2", tmp_path / "t", memory=ddb_pipeline)
    out = pd.read_csv(tmp_path / "o2" / "decisions.csv", dtype=str).fillna("")
    assert out.iloc[0].decision == "hold" and "duplicate" in out.iloc[0].reasons


# -- S3 archive -----------------------------------------------------------------
def _outputs(tmp: Path) -> tuple[Path, Path]:
    out = tmp / "out"; out.mkdir()
    (out / "exception_list.md").write_text("# exceptions\n")
    (out / "decisions.csv").write_text("invoice_id,decision\nI1,pay\n")
    (out / "close_summary.json").write_text("{}")
    trace = tmp / "r1.jsonl"; trace.write_text('{"step": 1}\n')
    return out, trace


def test_archive_noop_offline(tmp_path, monkeypatch):
    out, trace = _outputs(tmp_path)
    monkeypatch.setenv("LEDGECLOSE_OFFLINE", "1")
    monkeypatch.setenv("LEDGECLOSE_RUNS_BUCKET", BUCKET)
    assert archive.archive_run(out, "r1", trace) is None
    assert not (out / "manifest.json").exists()


def test_archive_noop_unconfigured(tmp_path, monkeypatch):
    out, trace = _outputs(tmp_path)
    monkeypatch.delenv("LEDGECLOSE_OFFLINE", raising=False)
    monkeypatch.delenv("LEDGECLOSE_RUNS_BUCKET", raising=False)
    monkeypatch.setenv("LEDGECLOSE_AWS_RESOURCES", "{}")
    assert archive.archive_run(out, "r1", trace) is None


def test_archive_uploads_with_sse_and_manifest(tmp_path, monkeypatch, aws):
    out, trace = _outputs(tmp_path)
    monkeypatch.delenv("LEDGECLOSE_OFFLINE", raising=False)
    uri = archive.archive_run(out, "r1", trace, client=aws["s3"], bucket=BUCKET)
    assert uri == f"s3://{BUCKET}/runs/r1/"
    s3 = aws["s3"]
    man = json.loads(s3.get_object(Bucket=BUCKET, Key="runs/r1/manifest.json")["Body"].read())
    assert man["exception_list_key"] == "runs/r1/exception_list.md"
    assert man["exception_list_sha256"] == hashlib.sha256(b"# exceptions\n").hexdigest()
    keys = {o["key"] for o in man["objects"]}
    assert {"runs/r1/decisions.csv", "runs/r1/close_summary.json", "runs/r1/trace/r1.jsonl"} <= keys
    head = s3.head_object(Bucket=BUCKET, Key="runs/r1/exception_list.md")
    assert head["ServerSideEncryption"] == "AES256"
    assert man["close_seal_sha256"] is None  # close_summary.json here has no seal
    assert json.loads((out / "manifest.json").read_text()) == man


def test_archive_error_returns_none(tmp_path, monkeypatch, aws):
    out, trace = _outputs(tmp_path)
    monkeypatch.delenv("LEDGECLOSE_OFFLINE", raising=False)
    assert archive.archive_run(out, "r1", trace, client=aws["s3"], bucket="no-such-bucket-xyz") is None


def test_parity_claim_then_release(mem):
    assert mem.record_payment(INV, 100.0, "ACCT-1", "run-a") is True
    assert mem.release_payment("INV-1", "run-b") is False  # another run's claim is not released
    assert mem.release_payment("INV-1", "run-a") is True
    assert mem.already_paid("INV-1") is None
    assert mem.prior_duplicate({**INV, "invoice_id": "INV-2"}, 100.0) is None
    assert mem.vendor_history("V1")["accounts_paid"][0]["times"] == 0
    assert mem.record_payment(INV, 100.0, "ACCT-1", "run-b") is True  # can be paid again after release
