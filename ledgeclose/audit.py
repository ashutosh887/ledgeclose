"""Audit a pay run without trusting LedgeClose.

Each line of payments.jsonl is a payment receipt: the payee, account and amount, the policy hash it was
allowed under, and the guard's Ed25519 signature over exactly those facts. run_meta.json publishes the
guard's public key for that run. This command re-checks every receipt from three inputs only: the raw
data folder, the Cedar policy file and that public key. It needs no private key and calls no model.

For each payment:
  1. signature   the token is a valid Ed25519 signature by the run's public key over these exact facts
  2. policy      the policy hash in the receipt equals the hash of the policy file on disk
  3. records     an independent re-derivation from the raw CSVs (ledgeclose/verifier.py) agrees:
                 payee is the PO vendor, account is the vendor master account, amount is the invoice total,
                 quantity within the goods receipt, PO not paid beyond its value
  4. once        no invoice paid twice, no token used twice

    uv run python -m ledgeclose.audit --run out/run --data <data dir>
Exit code 0 only if every receipt passes.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import guard
from .payexec import verify
from .records import load
from .verifier import Verifier


def audit(run: Path, data: Path) -> dict:
    meta = json.loads((run / "run_meta.json").read_text())
    pk = meta.get("guard_public_key", "")
    rows = [json.loads(x) for x in (run / "payments.jsonl").read_text().splitlines() if x.strip()]
    tables = load(data).tables
    inv = {r["invoice_id"]: r for r in tables["invoices"].to_dict("records")}
    ver = Verifier(tables)
    seen_inv: set[str] = set()
    seen_tok: set[str] = set()
    fails: list[dict] = []
    checks = {"signature": 0, "policy": 0, "records": 0, "once": 0}
    total = 0.0
    for p in rows:
        why = []
        amt = round(float(p["pay_amount"]) * 100)
        if pk and verify(pk, p["invoice_id"], p["payee_vendor_id"], p["payee_bank_account"], amt, p.get("policy_hash", ""), p.get("token", "")):
            checks["signature"] += 1
        else:
            why.append("signature")
        if p.get("policy_hash") == guard.POLICY_HASH:
            checks["policy"] += 1
        else:
            why.append("policy")
        i = inv.get(p["invoice_id"])
        ok, reasons = ver.check(i, p) if i else (False, ["invoice not in data"])
        if ok:
            checks["records"] += 1
        else:
            why.append("records: " + "; ".join(reasons))
        if p["invoice_id"] in seen_inv or p.get("token") in seen_tok:
            why.append("once")
        else:
            checks["once"] += 1
        seen_inv.add(p["invoice_id"]); seen_tok.add(p.get("token"))
        total += float(p["pay_amount"])
        if why:
            fails.append({"invoice_id": p["invoice_id"], "failed": why})
    return {"run_id": meta.get("run_id"), "payments": len(rows), "amount": round(total, 2), "passed": len(rows) - len(fails),
            "checks": checks, "failures": fails[:50], "public_key": pk, "policy_hash": guard.POLICY_HASH}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run", type=Path, default=Path("out/run"))
    ap.add_argument("--data", type=Path, required=True)
    a = ap.parse_args()
    r = audit(a.run, a.data)
    print(json.dumps(r, indent=1, ensure_ascii=False))
    return 0 if r["payments"] and r["passed"] == r["payments"] else 1


if __name__ == "__main__":
    sys.exit(main())
