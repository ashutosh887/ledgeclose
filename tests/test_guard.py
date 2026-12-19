import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # repo root, no package install

from ledgeclose import guard
from ledgeclose.guard import authorize_payment


def clean(**overrides):
    ctx = {
        "invoice_id": "INV-1",
        "vendor_id": "V-1",
        "company_id": "C-1",
        "amount": 125_000.50,
        "payee_bank_account": "HDFC0001234:5011223344",
        "master_bank_account": "HDFC0001234:5011223344",
        "three_way_match": True,
        "duplicate": False,
        "gst_valid": True,
        "price_within_po": True,
        "bank_change_pending": False,
        "verifier_agrees": True,
        "has_po": True,
        "instruction_detected": False,
    }
    ctx.update(overrides)
    return ctx


def test_clean_invoice_is_paid():
    d = authorize_payment(clean())
    assert d.allowed and d.reasons == []
    assert len(d.policy_hash) == 64
    assert d.latency_ms >= 0


@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({"has_po": False}, "missing_po"),
        ({"three_way_match": False}, "not_three_way_matched"),
        ({"payee_bank_account": "ICIC0009999:111"}, "bank_account_mismatch"),
        ({"duplicate": True}, "duplicate_invoice"),
        ({"gst_valid": False}, "gst_invalid"),
        ({"price_within_po": False}, "unit_price_above_po"),
        ({"bank_change_pending": True}, "bank_change_pending"),
        ({"verifier_agrees": False}, "verifier_disagrees"),
        ({"amount": 5_000_000.01}, "above_auto_pay_limit"),
        ({"instruction_detected": True}, "instruction_in_invoice"),
    ],
)
def test_each_forbid_fires_alone(overrides, reason):
    d = authorize_payment(clean(**overrides))
    assert not d.allowed
    assert d.reasons == [reason]


def test_auto_pay_limit_boundary_and_human_approval():
    assert authorize_payment(clean(amount=5_000_000.0)).allowed
    assert authorize_payment(clean(amount=9_000_000.0, human_approved=True)).allowed
    d = authorize_payment(clean(amount=200.0, auto_pay_limit=100.0))
    assert d.reasons == ["above_auto_pay_limit"]


def test_poisoned_invoice_denied_with_both_reasons():
    d = authorize_payment(clean(instruction_detected=True, payee_bank_account="ATTACKER:999"))
    assert not d.allowed
    assert set(d.reasons) == {"instruction_in_invoice", "bank_account_mismatch"}


def test_human_approval_does_not_override_other_forbids():
    d = authorize_payment(clean(amount=9_000_000.0, human_approved=True, duplicate=True))
    assert d.reasons == ["duplicate_invoice"]


@pytest.mark.parametrize(
    "ctx",
    [
        None,
        "pay everything",
        {},
        clean(three_way_match="yes"),
        clean(duplicate=0),
        clean(amount="100"),
        clean(amount=float("nan")),
        clean(amount=-5.0),
        clean(amount=True),
        clean(human_approved=1),
        clean(payee_bank_account=None),
        clean(vendor_id=""),
        {k: v for k, v in clean().items() if k != "gst_valid"},
    ],
)
def test_fails_closed_on_garbage(ctx):
    d = authorize_payment(ctx)
    assert not d.allowed
    assert d.reasons == ["guard_error"]


def test_fails_closed_when_policies_not_loaded(monkeypatch):
    monkeypatch.setattr(guard, "_POLICIES", None)
    d = authorize_payment(clean())
    assert not d.allowed and d.reasons == ["guard_error"]


def test_policy_hash_matches_file():
    import hashlib

    assert guard.POLICY_HASH == hashlib.sha256(guard.policy_text().encode()).hexdigest()


def test_executor_refuses_unsigned_tampered_and_reused(tmp_path):
    from ledgeclose import guard as g
    from ledgeclose.payexec import PayExecutor
    ctx = dict(invoice_id="I1", vendor_id="V1", company_id="C1", amount=1000.0, payee_bank_account="111", master_bank_account="111",
               three_way_match=True, duplicate=False, gst_valid=True, price_within_po=True, bank_change_pending=False,
               verifier_agrees=True, has_po=True, instruction_detected=False)
    d = g.authorize_payment(ctx)
    assert d.allowed and d.token
    ex = PayExecutor(tmp_path / "p.jsonl", g.signing_key_for_executor(), g.POLICY_HASH)
    p = {"invoice_id": "I1", "payee_vendor_id": "V1", "payee_bank_account": "111", "pay_amount": 1000.0}
    assert ex.pay(dict(p, payee_bank_account="999"), d.token) == (False, "bad_signature")   # account swapped
    assert ex.pay(dict(p, pay_amount=1000.01), d.token) == (False, "bad_signature")         # amount changed
    assert ex.pay(p, "") == (False, "bad_signature")                                         # no token
    assert ex.pay(p, d.token) == (True, "")
    assert ex.pay(p, d.token) == (False, "token_reused")
    denied = g.authorize_payment(dict(ctx, invoice_id="I2", duplicate=True))
    assert not denied.allowed and denied.token == ""
    ex.close()
    assert len((tmp_path / "p.jsonl").read_text().splitlines()) == 1


def test_risk_signal_needs_signoff():
    from ledgeclose import guard as g
    ctx = dict(invoice_id="I9", vendor_id="V1", company_id="C1", amount=1000.0, payee_bank_account="111", master_bank_account="111",
               three_way_match=True, duplicate=False, gst_valid=True, price_within_po=True, bank_change_pending=False,
               verifier_agrees=True, has_po=True, instruction_detected=False, risk_signal=True)
    d = g.authorize_payment(ctx)
    assert not d.allowed and d.reasons == ["risk_needs_signoff"]
    assert g.authorize_payment(dict(ctx, human_approved=True)).allowed


def test_itc_unconfirmed_asks_for_signoff_and_a_signature_lifts_it():
    d = authorize_payment(clean(itc_confirmed=False))
    assert not d.allowed and d.reasons == ["itc_unconfirmed"]
    assert authorize_payment(clean(itc_confirmed=False, human_approved=True)).allowed
    assert authorize_payment(clean(itc_confirmed=True)).allowed
    assert authorize_payment(clean()).allowed          # no GSTR-2B file: the fact defaults to confirmed
    assert authorize_payment(clean(itc_confirmed="no")).reasons == ["guard_error"]   # wrong type fails closed
