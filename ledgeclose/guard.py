"""Pay guard: a Cedar policy engine in front of every payment write.

The guard is independent of every model in the pipeline. It reads only
structured facts, evaluates policies/pay.cedar, and fails closed: a missing
key, a wrong type, a schema error or a policy evaluation error all deny.
"""

from __future__ import annotations

import hashlib
import hmac

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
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


# Ed25519 key pair for payment authorizations. The private key is created per process and never written
# anywhere: only this module can mint a token. The pay executor and any auditor get the PUBLIC key only
# (public_key_hex), so they can check every authorization but cannot forge one.
_SK = Ed25519PrivateKey.generate()
_PK_HEX = _SK.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def _claim(invoice_id: str, vendor_id: str, account: str, amount_paise: int, nonce: str) -> bytes:
    return json.dumps([invoice_id, vendor_id, account, amount_paise, POLICY_HASH, nonce], separators=(",", ":")).encode()


def _issue(ctx: dict) -> str:
    nonce = secrets.token_hex(8)
    amt = _to_paise(ctx["amount"], "amount")
    sig = _SK.sign(_claim(ctx["invoice_id"], ctx["vendor_id"], ctx["master_bank_account"], amt, nonce)).hex()
    return f"{nonce}.{sig}"


def public_key_hex() -> str:
    """The guard's public key for this run: published in run_meta.json so anyone can audit the payments."""
    return _PK_HEX


# The executor receives only the public key; kept under the old name for callers.
signing_key_for_executor = public_key_hex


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
    # GSTR-2B gate (input tax credit confirmed). The pipeline always sets it; True when no 2B file was given.
    itc_confirmed = ctx.get("itc_confirmed", True)
    if type(itc_confirmed) is not bool:
        raise TypeError("itc_confirmed must be a bool")
    context.update(
        human_approved=human_approved,
        risk_signal=risk_signal,
        itc_confirmed=itc_confirmed,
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
