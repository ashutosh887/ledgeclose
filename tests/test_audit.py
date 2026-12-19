"""Payment receipts can be audited from the raw data, the policy file and the run's public key alone,
and every kind of tampering with a receipt is caught."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ledgeclose import audit

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    d = tmp_path_factory.mktemp("audit")
    data, out = d / "data", d / "run"
    subprocess.run([sys.executable, str(REPO / "scripts" / "make_practice.py"), "--out", str(data), "--invoices", "200",
                    "--companies", "6", "--vendors", "30"], check=True, cwd=REPO, capture_output=True)
    env = {**os.environ, "LEDGECLOSE_OFFLINE": "1"}
    subprocess.run([sys.executable, "-m", "ledgeclose.pipeline", "--data", str(data), "--out", str(out), "--memory", str(d / "m.sqlite")],
                   check=True, cwd=REPO, env=env, capture_output=True)
    return data, out


def _rewrite(out: Path, fn) -> str:
    p = out / "payments.jsonl"
    orig = p.read_text()
    rows = [json.loads(x) for x in orig.splitlines() if x.strip()]
    fn(rows)
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return orig


def test_clean_run_passes_every_check(run):
    data, out = run
    r = audit.audit(out, data)
    assert r["payments"] > 0 and r["passed"] == r["payments"]
    assert all(v == r["payments"] for v in r["checks"].values())
    assert len(r["public_key"]) == 64


def test_executor_holds_no_signing_key():
    from ledgeclose import guard
    # what the executor and the auditor receive is a 32-byte Ed25519 public key, not the signing key
    assert guard.signing_key_for_executor() == guard.public_key_hex()
    assert len(bytes.fromhex(guard.public_key_hex())) == 32


@pytest.mark.parametrize("tamper,expect", [
    (lambda rs: rs[0].update(payee_bank_account="999999999999"), {"signature", "records"}),
    (lambda rs: rs[0].update(pay_amount=rs[0]["pay_amount"] + 1000), {"signature", "records"}),
    (lambda rs: rs[0].update(policy_hash="0" * 64), {"signature", "policy"}),
    (lambda rs: rs[0].update(token=rs[1]["token"]), {"signature", "once"}),
    (lambda rs: rs.append(dict(rs[0])), {"once"}),
])
def test_tampering_is_caught(run, tamper, expect):
    data, out = run
    orig = _rewrite(out, tamper)
    try:
        r = audit.audit(out, data)
    finally:
        (out / "payments.jsonl").write_text(orig)
    assert r["passed"] < r["payments"]
    failed = {f.split(":")[0] for x in r["failures"] for f in x["failed"]}
    assert expect <= failed
