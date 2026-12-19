"""AgentCore Evaluations wrapper: span/log shape, cost, offline and error paths. No AWS calls."""

import json

import pytest

from ledgeclose import agentcore_eval as ae

FACTS = {"invoice_id": "INV-1", "vendor": "V1", "amount": 1000, "reasons": ["price_above_po: 105 above 100"]}
TEXT = "Invoice INV-1 is on hold because the unit price 105 is above the PO price 100."


class FakeAC:
    def __init__(self, values=None, fail=()):
        self.values = values or {"Builtin.Faithfulness": 0.75, "Builtin.Correctness": 1.0}
        self.fail, self.calls = set(fail), []

    def evaluate(self, **kw):
        self.calls.append(kw)
        ev = kw["evaluatorId"]
        if ev in self.fail:
            raise RuntimeError("boom")
        return {"evaluationResults": [{"evaluatorId": ev, "value": self.values[ev], "label": "Yes",
                                       "explanation": "ok", "tokenUsage": {"inputTokens": 1000, "outputTokens": 100}}]}


@pytest.fixture(autouse=True)
def online(monkeypatch):
    monkeypatch.delenv("LEDGECLOSE_OFFLINE", raising=False)

    def no_aws():
        raise AssertionError("unexpected AWS client")

    monkeypatch.setattr(ae, "_client", no_aws)


def test_offline_returns_none(monkeypatch):
    monkeypatch.setenv("LEDGECLOSE_OFFLINE", "1")
    assert ae.score_explanation(FACTS, TEXT, "m") is None


def test_span_and_log_event_match():
    span, log, ids = ae.build_session(FACTS, TEXT, "model-x", latency_ms=1500)
    assert span["traceId"] == log["traceId"] == ids["traceId"]
    assert span["spanId"] == log["spanId"] == ids["spanId"]
    assert span["attributes"]["session.id"] == log["attributes"]["session.id"] == ids["sessionId"]
    assert span["endTimeUnixNano"] - span["startTimeUnixNano"] == 1_500_000_000
    user = json.loads(log["body"]["input"]["messages"][0]["content"]["content"])[0]["text"]
    assert '"invoice_id": "INV-1"' in user
    out = json.loads(log["body"]["output"]["messages"][0]["content"]["message"])[0]["text"]
    assert out == TEXT


def test_scores_cost_and_reference(monkeypatch):
    fake = FakeAC()
    monkeypatch.setattr(ae, "_client", lambda: fake)
    r = ae.score_explanation(FACTS, TEXT, "m", expected="held: price above PO")
    assert r["Builtin.Faithfulness"] == 0.75 and r["Builtin.Correctness"] == 1.0
    assert r["input_tokens"] == 2000 and r["output_tokens"] == 200
    assert r["cost_usd"] == pytest.approx(2 * 0.0005 + 2000 * 0.2e-6 + 200 * 1e-6)
    assert r["latency_ms"] >= 0 and "errors" not in r
    by_ev = {c["evaluatorId"]: c for c in fake.calls}
    assert len(by_ev["Builtin.Faithfulness"]["evaluationInput"]["sessionSpans"]) == 2
    assert "evaluationReferenceInputs" not in by_ev["Builtin.Faithfulness"]
    ref = by_ev["Builtin.Correctness"]["evaluationReferenceInputs"][0]
    assert ref["expectedResponse"]["text"] == "held: price above PO"
    assert set(ref["context"]["spanContext"]) == {"sessionId", "traceId"}  # span-level references are rejected


def test_partial_failure_keeps_other_score(monkeypatch):
    monkeypatch.setattr(ae, "_client", lambda: FakeAC(fail={"Builtin.Correctness"}))
    r = ae.score_explanation(FACTS, TEXT, "m")
    assert r["Builtin.Faithfulness"] == 0.75 and "Builtin.Correctness" not in r
    assert r["errors"] == {"Builtin.Correctness": "RuntimeError"}
    assert r["cost_usd"] == pytest.approx(0.0005 + 1000 * 0.2e-6 + 100 * 1e-6)  # failed evaluations are not charged


def test_all_fail_or_no_client_returns_none(monkeypatch):
    assert ae.score_explanation(FACTS, TEXT, "m") is None  # client raises
    monkeypatch.setattr(ae, "_client", lambda: FakeAC(fail={"Builtin.Correctness", "Builtin.Faithfulness"}))
    assert ae.score_explanation(FACTS, TEXT, "m") is None


def test_error_result_without_value(monkeypatch):
    class Err:
        def evaluate(self, **kw):
            return {"evaluationResults": [{"errorCode": "LogEventMissingException"}]}
    monkeypatch.setattr(ae, "_client", lambda: Err())
    assert ae.score_explanation(FACTS, TEXT, "m") is None


@pytest.mark.parametrize("facts,text", [(None, TEXT), ("x", TEXT), (FACTS, ""), (FACTS, None), ({"a": float("nan")}, TEXT)])
def test_never_raises(monkeypatch, facts, text):
    monkeypatch.setattr(ae, "_client", lambda: FakeAC())
    ae.score_explanation(facts, text, None)
