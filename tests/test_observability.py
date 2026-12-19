"""Post-deploy loop: CloudWatch metric payload, X-Ray export and sampling, offline no-op. No AWS calls:
boto3 clients are replaced with stubs that record what they were sent."""

import json

import pytest

from ledgeclose import metrics, xray


def _line(sub, step, output=None, ms=1.0, cost=0.0, model=None, run_id="R1"):
    return json.dumps({"run_id": run_id, "subject": sub, "step": step, "inputs": {}, "output": output or {},
                       "latency_ms": ms, "cost_usd": cost, "model": model})


def _invoice(sub, decision, reasons="", allowed=True, paid=None, avp=None, model_cost=0.0):
    rows = [_line(sub, "validate_record", {"ok": True}),
            _line(sub, "detect_instruction", {"instruction": False}, ms=200, cost=model_cost, model="claude-small" if model_cost else None),
            _line(sub, "guard", {"allowed": allowed, "reasons": [] if allowed else ["missing_po"]}, ms=0.5)]
    if avp is not None:
        rows.append(_line(sub, "guard_avp", {"allowed": avp, "reasons": []}, ms=40, cost=5e-6, model="verified-permissions"))
    if paid is not None:
        rows.append(_line(sub, "pay_executor", {"paid": paid, "refusal": None}))
    rows.append(_line(sub, "decision", {"decision": decision, "reasons": reasons}, ms=0))
    return rows


@pytest.fixture
def trace_file(tmp_path):
    rows = []
    rows += _invoice("INV1", "pay", allowed=True, paid=True, avp=True, model_cost=0.0004)
    rows += _invoice("INV2", "hold", "missing_po|no_receipt", allowed=False)
    rows += _invoice("INV3", "ask", "needs_signoff_amount", allowed=False)
    rows.append(_line("intercompany", "reconcile", {"balanced": True, "exceptions": 0}, ms=3))
    p = tmp_path / "R1.jsonl"
    p.write_text("\n".join(rows) + "\n")
    return p


@pytest.fixture
def meta(trace_file):
    return {"run_id": "R1", "invoices": 3, "paid": 1, "held": 1, "asked": 1, "ic_balanced": True, "cost_usd_total": 0.0004,
            "wall_seconds": 0.3, "trace": str(trace_file), "close": {"trial_balance_ok": True},
            "eval": {"wrong_payments": 0, "false_alarms": 2, "planted_caught": 7}}


class StubCW:
    def __init__(self):
        self.calls = []

    def put_metric_data(self, **kw):
        self.calls.append(kw)
        return {}


class StubXRay:
    def __init__(self, unprocessed=0):
        self.batches, self.unprocessed = [], unprocessed

    def put_trace_segments(self, TraceSegmentDocuments):
        self.batches.append([json.loads(d) for d in TraceSegmentDocuments])
        return {"UnprocessedTraceSegments": [{"Id": "x"}] * self.unprocessed}


# ---------------------------------------------------------------- metrics
def test_values_from_meta_trace_and_eval(meta):
    v = metrics.build_values(meta)
    assert v["Invoices"] == 3 and v["Paid"] == 1 and v["Held"] == 1 and v["AskedForSignoff"] == 1
    assert v["PaymentsWithoutGuardAllow"] == 0
    assert v["GuardDenials"] == 2
    assert v["ModelCalls"] == 1 and v["ManagedGuardCalls"] == 1
    assert v["BooksBalanced"] == 1.0
    assert v["CostPerInvoiceUSD"] == pytest.approx(0.0004 / 3)
    assert v["MsPerInvoice"] == pytest.approx(100.0)
    assert (v["WrongPayments"], v["FalseAlarms"], v["PlantedCaught"]) == (0, 2, 7)


def test_payment_without_guard_allow_is_counted(tmp_path):
    rows = _invoice("BAD1", "pay", allowed=False, paid=True) + _invoice("BAD2", "pay", allowed=True, paid=True, avp=False)
    rows += [_line("NOGUARD", "pay_executor", {"paid": True})]
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(rows))
    assert metrics.summarize_trace(p)["payments_without_guard_allow"] == 3


def test_unbalanced_books_and_no_eval(meta):
    meta = {**meta, "ic_balanced": False}
    meta.pop("eval")
    v = metrics.build_values(meta)
    assert v["BooksBalanced"] == 0.0
    assert "WrongPayments" not in v and "FalseAlarms" not in v


def test_payload_shape_dataset_and_aggregate(meta):
    data = metrics.build_metric_data(meta, "R1", "hard")
    names = {d["MetricName"] for d in data}
    assert {"Invoices", "Paid", "Held", "AskedForSignoff", "PaymentsWithoutGuardAllow", "GuardDenials", "CostUSD",
            "CostPerInvoiceUSD", "MsPerInvoice", "WallSeconds", "ModelCalls", "BooksBalanced",
            "WrongPayments", "FalseAlarms", "PlantedCaught"} <= names
    for name in names:  # every metric once per Dataset and once without dimensions (what the alarms watch)
        rows = [d for d in data if d["MetricName"] == name]
        assert len(rows) == 2
        assert sorted(len(d.get("Dimensions", [])) for d in rows) == [0, 1]
    assert all(d["Dimensions"] == [{"Name": "Dataset", "Value": "hard"}] for d in data if "Dimensions" in d)
    assert all(isinstance(d["Value"], float) and d["Unit"] for d in data)
    assert len(data) <= 1000


def test_publish_batches_one_call(meta):
    cw = StubCW()
    assert metrics.publish_run(meta, "R1", "hard", client=cw) is True
    assert len(cw.calls) == 1 and cw.calls[0]["Namespace"] == "LedgeClose"


def test_publish_never_raises(meta):
    class Boom:
        def put_metric_data(self, **kw):
            raise RuntimeError("throttled")
    assert metrics.publish_run(meta, "R1", "hard", client=Boom()) is False


def test_noop_offline(meta, monkeypatch):
    monkeypatch.setenv("LEDGECLOSE_OFFLINE", "1")
    monkeypatch.setenv("LEDGECLOSE_METRICS", "1")
    monkeypatch.setenv("LEDGECLOSE_XRAY", "1")
    assert metrics.publish_run(meta, "R1", "hard") is None
    assert xray.export_trace(meta["trace"], "hard") is None


def test_default_on_only_with_observability_section(monkeypatch):
    monkeypatch.delenv("LEDGECLOSE_OFFLINE", raising=False)
    monkeypatch.delenv("LEDGECLOSE_METRICS", raising=False)
    monkeypatch.delenv("LEDGECLOSE_XRAY", raising=False)
    monkeypatch.setenv("LEDGECLOSE_AWS_RESOURCES", json.dumps({"avp": {}}))
    assert not metrics.enabled() and not xray.enabled()
    monkeypatch.setenv("LEDGECLOSE_AWS_RESOURCES", json.dumps({"observability": {"metrics_namespace": "LedgeClose"}}))
    assert metrics.enabled() and xray.enabled()
    monkeypatch.setenv("LEDGECLOSE_METRICS", "0")
    assert not metrics.enabled()


# ---------------------------------------------------------------- x-ray
def test_sampling_keeps_holds_asks_and_other_subjects(trace_file):
    chosen = xray.sample(xray.read_trace(trace_file), rate=0.0)
    assert chosen == ["INV2", "INV3", "intercompany"]
    assert "INV1" in xray.sample(xray.read_trace(trace_file), rate=1.0)


def test_sampling_rate_and_cap(tmp_path):
    rows = []
    for i in range(2000):
        rows += [_line(f"P{i}", "decision", {"decision": "pay", "reasons": ""})]
    for i in range(30):
        rows += [_line(f"H{i}", "decision", {"decision": "hold", "reasons": "duplicate"})]
    p = tmp_path / "big.jsonl"
    p.write_text("\n".join(rows))
    by = xray.read_trace(p)
    chosen = xray.sample(by, rate=0.05, cap=10_000)
    pays = [c for c in chosen if c.startswith("P")]
    assert all(f"H{i}" in chosen for i in range(30))
    assert 60 <= len(pays) <= 140  # ~5% of 2000, stable hash
    assert xray.sample(by, rate=0.05, cap=10_000) == chosen  # deterministic
    capped = xray.sample(by, rate=0.05, cap=50)
    assert len(capped) == 50 and capped[:30] == [f"H{i}" for i in range(30)]


def test_segment_document_shape(trace_file):
    docs = xray.build_documents(trace_file, "hard", rate=1.0, anchor_end=1_766_000_000.0)
    by = {d["annotations"]["invoice_id"]: d for d in docs}
    hold = by["INV2"]
    assert hold["name"] == "ledgeclose"
    assert hold["trace_id"].startswith("1-") and len(hold["trace_id"].split("-")[2]) == 24
    assert hold["annotations"]["decision"] == "hold"
    assert hold["annotations"]["first_reason"] == "missing_po"
    assert hold["annotations"]["dataset"] == "hard" and hold["annotations"]["run_id"] == "R1"
    assert [s["name"] for s in hold["subsegments"]] == ["validate_record", "detect_instruction", "guard", "decision"]
    for s in hold["subsegments"]:
        assert hold["start_time"] <= s["start_time"] <= s["end_time"] <= hold["end_time"] + 1e-9
    pay = by["INV1"]
    remote = [s for s in pay["subsegments"] if s.get("namespace") == "remote"]
    assert {s["name"] for s in remote} == {"Bedrock", "VerifiedPermissions"}
    assert pay["annotations"]["cost_usd"] == pytest.approx(0.000405)
    assert max(d["end_time"] for d in docs) <= 1_766_000_000.0
    assert all(len(json.dumps(d)) < 64_000 for d in docs)


def test_export_batches_and_reports(trace_file, monkeypatch):
    monkeypatch.setattr(xray, "BATCH", 2)
    xr = StubXRay()
    res = xray.export_trace(trace_file, "hard", client=xr, rate=1.0)
    assert res["sent"] == 4 and res["unprocessed"] == 0
    assert [len(b) for b in xr.batches] == [2, 2]
    assert res["by_decision"] == {"hold": 1, "ask": 1, "none": 1, "pay": 1}


def test_export_never_raises(trace_file):
    class Boom:
        def put_trace_segments(self, **kw):
            raise RuntimeError("denied")
    assert xray.export_trace(trace_file, "hard", client=Boom())["sent"] == 0


# ---------------------------------------------------------------- infra specs
def test_alarm_and_dashboard_specs():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("setup_obs", Path(__file__).resolve().parent.parent / "infra" / "setup_observability.py")
    so = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(so)
    n = so.names("pfx")
    a = so.wrong_payment_alarm(n, "arn:topic")
    assert a["AlarmName"] == "pfx-wrong-payments" and a["TreatMissingData"] == "notBreaching" and a["Threshold"] == 0
    assert {m["MetricStat"]["Metric"]["MetricName"] for m in a["Metrics"] if "MetricStat" in m} == {"PaymentsWithoutGuardAllow", "WrongPayments"}
    assert sum(1 for m in a["Metrics"] if m["ReturnData"]) == 1
    c = so.cost_alarm(n, "arn:topic", 0.01)
    assert c["MetricName"] == "CostPerInvoiceUSD" and c["Threshold"] == 0.01
    body = so.dashboard_body(n, ["arn:a1"])
    logs = [w for w in body["widgets"] if w["type"] == "log"]
    assert logs and "/aws/lambda/pfx-fn" in logs[0]["properties"]["query"]


def test_publish_eval_sends_only_eval_metrics():
    cw = StubCW()
    assert metrics.publish_eval({"wrong_payments": 0, "false_alarms": 1, "planted_caught": 9}, "R1", "hard", client=cw) is True
    assert {d["MetricName"] for d in cw.calls[0]["MetricData"]} == {"WrongPayments", "FalseAlarms", "PlantedCaught"}
    assert metrics.publish_eval({"error": "no labels"}, "R1", "hard", client=cw) is False
