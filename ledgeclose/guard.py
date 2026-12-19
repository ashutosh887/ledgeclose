"""Pay guard: a Cedar policy engine in front of every payment write.

The guard is independent of every model in the pipeline. It reads only
structured facts, evaluates policies/pay.cedar, and fails closed: a missing
key, a wrong type, a schema error or a policy evaluation error all deny.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

import cedarpy

POLICY_DIR = Path(__file__).resolve().parent.parent / "policies"
POLICY_PATH = POLICY_DIR / "pay.cedar"
SCHEMA_PATH = POLICY_DIR / "schema.cedarschema"

DEFAULT_AUTO_PAY_LIMIT = 5_000_000.0

BOOL_KEYS = (
    "three_way_match",
    "duplicate",
    "gst_valid",
    "price_within_po",
    "bank_change_pending",
    "verifier_agrees",
    "has_po",
    "instruction_detected",
)
STR_KEYS = ("invoice_id", "vendor_id", "company_id", "payee_bank_account", "master_bank_account")


@dataclass
class GuardDecision:
    allowed: bool
    reasons: list[str] = field(default_factory=list)
    policy_hash: str = ""
    latency_ms: float = 0.0
    token: str = ""  # signed authorization, only on allow; the pay executor refuses a payment without it


# Signing key for payment authorizations. Created per process, never written anywhere; handed only to
# the pay executor process at spawn (signing_key_for_executor). Nothing else in the codebase can mint a token.
_KEY = secrets.token_bytes(32)


def _claim(invoice_id: str, vendor_id: str, account: str, amount_paise: int, nonce: str) -> bytes:
    return json.dumps([invoice_id, vendor_id, account, amount_paise, POLICY_HASH, nonce], separators=(",", ":")).encode()


def _issue(ctx: dict) -> str:
    nonce = secrets.token_hex(8)
    amt = _to_paise(ctx["amount"], "amount")
    sig = hmac.new(_KEY, _claim(ctx["invoice_id"], ctx["vendor_id"], ctx["master_bank_account"], amt, nonce), hashlib.sha256).hexdigest()
    return f"{nonce}.{sig}"


def signing_key_for_executor() -> str:
    return _KEY.hex()


def policy_text() -> str:
    return POLICY_PATH.read_text()


def _load():
    text = policy_text()
    return (
        cedarpy.PolicySet.from_str(text),
        cedarpy.Schema.from_str(SCHEMA_PATH.read_text()),
        hashlib.sha256(text.encode()).hexdigest(),
    )


try:
    _POLICIES, _SCHEMA, POLICY_HASH = _load()
except Exception:  # unreadable or invalid policy: every call denies
    _POLICIES = _SCHEMA = None
    POLICY_HASH = "unloaded"


def _to_paise(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and >= 0")
    return round(value * 100)


def _build_request(ctx: dict) -> tuple[dict, list[dict]]:
    if not isinstance(ctx, dict):
        raise TypeError("ctx must be a dict")
    for key in STR_KEYS:
        if not isinstance(ctx.get(key), str) or not ctx[key]:
            raise ValueError(f"{key} must be a non-empty string")
    context = {}
    for key in BOOL_KEYS:
        if type(ctx.get(key)) is not bool:
            raise TypeError(f"{key} must be a bool")
        context[key] = ctx[key]
    human_approved = ctx.get("human_approved", False)
    if type(human_approved) is not bool:
        raise TypeError("human_approved must be a bool")
    risk_signal = ctx.get("risk_signal", False)  # a risk pattern (new vendor, split bill, new account): a human signs
    if type(risk_signal) is not bool:
        raise TypeError("risk_signal must be a bool")
    context.update(
        human_approved=human_approved,
        risk_signal=risk_signal,
        amount_paise=_to_paise(ctx.get("amount"), "amount"),
        auto_pay_limit_paise=_to_paise(ctx.get("auto_pay_limit", DEFAULT_AUTO_PAY_LIMIT), "auto_pay_limit"),
        # Both accounts go to Cedar as-is; the comparison happens in the policy.
        payee_bank_account=ctx["payee_bank_account"],
        master_bank_account=ctx["master_bank_account"],
    )
    invoice = {"type": "Invoice", "id": ctx["invoice_id"]}
    entities = [
        {
            "uid": invoice,
            "attrs": {
                "vendor": {"__entity": {"type": "Vendor", "id": ctx["vendor_id"]}},
                "company": {"__entity": {"type": "Company", "id": ctx["company_id"]}},
            },
            "parents": [],
        },
        {"uid": {"type": "Vendor", "id": ctx["vendor_id"]}, "attrs": {}, "parents": []},
        {"uid": {"type": "Company", "id": ctx["company_id"]}, "attrs": {}, "parents": []},
    ]
    request = {
        "principal": {"type": "Agent", "id": "ledgeclose"},
        "action": {"type": "Action", "id": "pay"},
        "resource": invoice,
        "context": context,
    }
    return request, entities


def authorize_payment(ctx: dict) -> GuardDecision:
    start = time.perf_counter()

    def done(allowed: bool, reasons: list[str]) -> GuardDecision:
        return GuardDecision(allowed, reasons, POLICY_HASH, (time.perf_counter() - start) * 1000)

    try:
        if _POLICIES is None:
            raise RuntimeError("policies not loaded")
        request, entities = _build_request(ctx)
        result = cedarpy.is_authorized(request, _POLICIES, entities, schema=_SCHEMA)
        # Cedar skips a policy that errors; a skipped forbid could let a payment
        # through, so any evaluation error denies the whole request.
        if result.diagnostics.errors:
            return done(False, ["guard_error"])
        ids = result.diagnostics.id_annotations_by_reason
        fired = [ids.get(pid, pid) for pid in result.diagnostics.reasons]
        if result.allowed:
            d = done(True, [])
            d.token = _issue(ctx)
            return d
        forbids = [r for r in fired if r != "permit_clean_payment"]
        return done(False, sorted(forbids) or ["no_permit"])
    except Exception:
        return done(False, ["guard_error"])
