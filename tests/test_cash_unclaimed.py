"""Unclaimed bank lines on made-up rows (nothing here comes from the real pack). Offline."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from ledgeclose import llm
from ledgeclose.cash import unclaimed as U


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv("LEDGECLOSE_OFFLINE", "1")


def _line(n, amount, narration, dc="C", reference="NONREF", supplementary="", account="111122223333", vd="2026-03-05"):
    return dict(source_file="mt940/s1.TXT", line_no=n, account=account, value_date=vd, debit_credit=dc,
                amount=amount, reference=reference, supplementary=supplementary, narration=narration)


@pytest.fixture()
def pack(tmp_path: Path) -> Path:
    (tmp_path / "pg" / "zpay").mkdir(parents=True)
    pd.DataFrame([
        ["payment", "T1", "1000.00", "20.00", "0", "980.00", "ZPAYUTR0001"],
        ["payment", "T2", "500.00", "10.00", "0", "490.00", "ZPAYUTR0001"],
        ["refund", "T3", "100.00", "0", "100.00", "0", "ZPAYUTR0001"],
    ], columns=["type", "entity_id", "amount", "fee", "debit", "credit", "settlement_utr"]).to_csv(
        tmp_path / "pg" / "zpay" / "settlement.csv", index=False)
    (tmp_path / "cod" / "quickship").mkdir(parents=True)
    pd.DataFrame([["AWB1", "750.00", "QSUTR00077"], ["AWB2", "250.00", "QSUTR00077"]],
                 columns=["AWBNO", "AMOUNT", "UTR NO"]).to_csv(tmp_path / "cod" / "quickship" / "remit.csv", index=False)
    return tmp_path


# ------------------------------------------------------------------ which lines are unclaimed

def test_unclaimed_lines_skips_claimed_and_flags_copies():
    bank = pd.DataFrame([
        _line(1, 900.0, "NEFT Cr-U1-ZPAY-LENSKART", reference="U1"),
        _line(2, 900.0, "NEFT Cr-U1-ZPAY-LENSKART", reference="U1"),   # exact copy of line 1
        _line(3, 50.0, "SOMETHING ELSE"),
        _line(4, 70.0, "LATE LINE", vd="2026-04-02"),                  # after the snapshot
    ])
    un = U.unclaimed_lines(bank, {("mt940/s1.TXT", 1)}, date(2026, 3, 31))
    assert list(un["line_no"]) == [2, 3]
    assert list(un["dup_of_claimed"]) == [True, False]


# ------------------------------------------------------------------ rules

@pytest.mark.parametrize("narration,dc,cat", [
    ("BENGALURU CSH/CASH  -02/03-LKTEST   901OTHERS", "C", "store_cash_deposit"),
    ("HK500901TERMINAL 1 CARDS SETTL. 02/03/26", "C", "card_terminal_settlement"),
    ("INT.PD 01-01-2026 TO 31-03-2026", "C", "interest"),
    ("CBDT INCOME TAX REFUND AY 2025-26", "C", "tax_refund"),
    ("NEFT RETURN - ACCOUNT CLOSED - HACK000123", "C", "refund_or_reversal"),
    ("NEFT Cr-UTR99-LENSKART RETAIL PVT LTD-LENSKART SOLUTIONS", "C", "intercompany_transfer"),
    ("99990000009009   AUTO SWEEPOUT TO LENSKART SOLUTIONS P", "D", "intercompany_transfer"),
    ("CASH MANAGEMENT SERVICES 999900009009OTHERS", "D", "intercompany_transfer"),
    ("NEFT Cr-UTR1-RAZORPAY SOFTWARE PVT LTD-LENSKART SOLUTIONS", "C", "gateway_settlement"),
    ("NEFT Cr-UTR2-BLUE DART EXPRESS LTD-LENSKART", "C", "cod_remittance"),
    ("NEFT Cr-UTR3-MEDIBUDDY-LENSKART SOLUTIONS LTD", "C", "insurance_payout"),
    ("SMS CHARGES QTR", "D", "bank_charges"),
])
def test_rules(narration, dc, cat):
    hit = U.rule_classify(_line(1, 10.0, narration, dc=dc), U.Names.from_pack(None))
    assert hit is not None and hit["category"] == cat, (narration, hit)


def test_rules_leave_unreadable_lines_to_the_model():
    names = U.Names.from_pack(None)
    for narr in ("IMPS/P2A/612345678901/RAVI KUMAR", "BY TRANSFER 0045 MISC", "UPI/CR/512345678901/ABC TRADERS"):
        assert U.rule_classify(_line(1, 10.0, narr), names) is None, narr


def test_names_come_from_the_pack(pack):
    names = U.Names.from_pack(pack)
    hit = U.rule_classify(_line(1, 10.0, "NEFT Cr-X1-QUICKSHIP LOGISTICS-LENSKART"), names)
    assert hit["category"] == "cod_remittance" and hit["counterparty"] == "quickship"
    hit = U.rule_classify(_line(1, 10.0, "NEFT Cr-X1-ZPAY PAYMENTS-LENSKART"), names)
    assert hit["category"] == "gateway_settlement"


# ------------------------------------------------------------------ reference check

def test_verify_settlement_net_of_fees_and_refunds(pack):
    idx = U.RefIndex(pack)
    ok, detail = idx.verify("ZPAYUTR0001", 1370.0)   # 980 + 490 - 100
    assert ok, detail
    ok, _ = idx.verify("ZPAYUTR0001", 5000.0)
    assert not ok
    ok, detail = idx.verify("NOSUCHREF99", 1370.0)
    assert not ok and "not in" in detail
    ok, _ = idx.verify("QSUTR00077", 1000.0)          # remittance total
    assert ok


# ------------------------------------------------------------------ model output is checked in code

@pytest.mark.parametrize("item,why", [
    ({"id": 9, "category": "interest", "counterparty": "", "possible_reference": "", "confidence": 0.5}, "not in batch"),
    ({"id": 0, "category": "lottery", "counterparty": "", "possible_reference": "", "confidence": 0.5}, "not allowed"),
    ({"id": 0, "category": "duplicate_bank_line", "counterparty": "", "possible_reference": "", "confidence": 0.5}, "not allowed"),
    ({"id": 0, "category": "other", "counterparty": "", "possible_reference": "", "confidence": 1.7}, "out of range"),
    ({"id": 0, "category": "other", "counterparty": 5, "possible_reference": "", "confidence": 0.2}, "not text"),
    ("free text", "not an object"),
])
def test_validate_item_rejects(item, why):
    clean, reason = U.validate_item(item, {0, 1})
    assert clean is None and why in reason


def _fake_model(answers):
    calls = []

    def fake(tier, system, user, schema, max_tokens, budget=None, tool_name="record"):
        calls.append(json.loads(user.split("\n", 1)[1].rsplit("\n", 1)[0]))
        res = llm.LLMResult(model_id="fake", tier=tier, ok=True, cost_usd=0.001, input_tokens=100, output_tokens=50)
        (budget or llm.get_budget()).charge(res.cost_usd)
        return {"items": answers}, res
    return fake, calls


def test_model_reference_counts_only_when_files_and_amount_agree(pack, monkeypatch):
    bank = pd.DataFrame([
        _line(1, 1370.0, "BY CLG 0099 ZPAYUTR0001"),           # real ref, amount agrees -> explained by model
        _line(2, 1500.0, "BY CLG 0099 ZPAYUTR0001 PART"),      # real ref, wrong amount -> unexplained
        _line(3, 800.0, "MISC CREDIT 77"),                     # invented ref -> unexplained
        _line(4, 60.0, "MISC CREDIT 78"),                      # no ref -> unexplained, guess kept
        _line(5, 40.0, "NEFT Cr-U9-ZPAY PAYMENTS-LENSKART"),   # rules: never sent to the model
    ])
    answers = [
        {"id": 0, "category": "gateway_settlement", "counterparty": "zpay", "possible_reference": "ZPAYUTR0001", "confidence": 0.9},
        {"id": 1, "category": "gateway_settlement", "counterparty": "zpay", "possible_reference": "ZPAYUTR0001", "confidence": 0.9},
        {"id": 2, "category": "customer_payment", "counterparty": "x", "possible_reference": "MADEUP12345", "confidence": 0.8},
        {"id": 3, "category": "interest", "counterparty": "bank", "possible_reference": "", "confidence": 0.4},
        {"id": 4, "category": "other", "counterparty": "", "possible_reference": "", "confidence": 0.1},  # not in batch
    ]
    fake, calls = _fake_model(answers)
    monkeypatch.setattr(llm, "call_json", fake)
    df, s = U.classify(bank, set(), pack, budget=llm.Budget(1.0))
    by = df.set_index("line_no")
    assert len(calls) == 1 and {d["id"] for d in calls[0]} == {0, 1, 2, 3}
    assert by.loc[1, "status"] == "explained" and by.loc[1, "method"] == "model" and by.loc[1, "reference_verified"]
    assert by.loc[2, "status"] == "unexplained" and "does not agree" in by.loc[2, "verify_detail"]
    assert by.loc[3, "status"] == "unexplained" and by.loc[3, "model_reference"] == "MADEUP12345"
    assert by.loc[4, "status"] == "unexplained" and by.loc[4, "model_category"] == "interest"
    assert by.loc[5, "method"] == "rule" and by.loc[5, "category"] == "gateway_settlement"
    c = s["unclaimed_credits"]
    assert c["count"] == 5 and c["explained_by_model_verified"] == 1 and c["explained_by_rule"] == 1
    assert c["unexplained"] == 3 and c["model_calls"] == 1 and c["cost_usd"] == pytest.approx(0.001)


def test_offline_makes_no_model_calls(pack):
    bank = pd.DataFrame([_line(1, 10.0, "MISC CREDIT 77"), _line(2, 20.0, "INT.PD Q1")])
    df, s = U.classify(bank, set(), pack)
    c = s["unclaimed_credits"]
    assert c["model_calls"] == 0 and c["cost_usd"] == 0 and c["offline"] is True
    assert c["unexplained"] == 1 and c["explained_by_rule"] == 1
    assert "offline" in df.loc[df["line_no"] == 1, "model_error"].iloc[0]


def test_budget_refuses_before_calling(pack, monkeypatch):
    monkeypatch.delenv("LEDGECLOSE_OFFLINE")
    called = []
    monkeypatch.setattr(llm, "_bedrock", lambda: called.append(1))
    bank = pd.DataFrame([_line(1, 10.0, "MISC CREDIT 77")])
    df, s = U.classify(bank, set(), pack, budget=llm.Budget(0.0))
    assert not called and s["unclaimed_credits"]["budget_refused"] == 1
    assert df["status"].iloc[0] == "unexplained"


def test_run_writes_csv_and_trace(pack, tmp_path):
    bank = pd.DataFrame([_line(1, 10.0, "MISC CREDIT 77"), _line(2, 20.0, "INT.PD Q1")])
    out = tmp_path / "out"
    s = U.run(bank, [], pack, out)
    df = pd.read_csv(out / "unclaimed.csv")
    assert list(df.columns) == U.COLUMNS and len(df) == 2
    steps = [json.loads(x)["step"] for x in (out / "unclaimed_trace.jsonl").read_text().splitlines()]
    assert steps.count("unclaimed.rules") == 2 and "unclaimed.model" in steps
    assert s["unclaimed_credits"]["count"] == 2


def test_cod_leg_reports_the_lines_it_matched(tmp_path, monkeypatch):
    import ledgeclose.cash.cod as cod
    from test_cash_cod import SNAP, _bank
    from test_cash_cod import pack as cod_pack

    pk = cod_pack.__wrapped__(tmp_path) if hasattr(cod_pack, "__wrapped__") else None
    if pk is None:
        pytest.skip("cod fixture not importable")
    monkeypatch.setitem(cod.COURIER_NAMES, "slowco", r"SLOWCO")
    monkeypatch.setitem(cod.COURIER_NAMES, "zippy", r"ZIPPY")
    bank = _bank()
    bank["line_no"] = range(len(bank))
    res = cod.reconcile(pk, SNAP, bank).check()
    credit_lines = set(bank.loc[bank["debit_credit"] == "C", "line_no"])
    assert {n for _, n in res.claimed} == credit_lines
    un = U.unclaimed_lines(bank.assign(value_date=bank["value_date"].astype(str)), set(res.claimed))
    assert (un["debit_credit"] == "D").all()
