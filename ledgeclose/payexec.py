"""Pay executor: the only code that releases a payment, run as a separate process.

The agent process sends {"proposal": ..., "token": ...} lines over a pipe. The executor holds only the
guard's verification key (received once at spawn) and accepts a payment only if the token's signature
matches this exact invoice, vendor, bank account and amount under the current policy hash, and the token
has not been used before. Everything else is refused and logged. Payments are appended to a ledger file.
This is the write boundary: a bug or an injected instruction in the agent cannot produce a payment the
guard did not sign.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import subprocess
import sys
from pathlib import Path


def _claim(invoice_id: str, vendor_id: str, account: str, amount_paise: int, policy_hash: str, nonce: str) -> bytes:
    return json.dumps([invoice_id, vendor_id, account, amount_paise, policy_hash, nonce], separators=(",", ":")).encode()


def serve() -> None:
    key = bytes.fromhex(sys.stdin.readline().strip())
    policy_hash, ledger_path = json.loads(sys.stdin.readline())
    used: set[str] = set()
    paid_invoices: set[str] = set()
    ledger = open(ledger_path, "a")
    for line in sys.stdin:
        try:
            msg = json.loads(line)
            p, token = msg["proposal"], msg.get("token", "")
            nonce, _, sig = token.partition(".")
            amt = round(float(p["pay_amount"]) * 100)
            want = hmac.new(key, _claim(p["invoice_id"], p["payee_vendor_id"], p["payee_bank_account"], amt, policy_hash, nonce), hashlib.sha256).hexdigest()
            if not token or not hmac.compare_digest(sig, want):
                out = {"ok": False, "reason": "bad_signature"}
            elif nonce in used:
                out = {"ok": False, "reason": "token_reused"}
            elif p["invoice_id"] in paid_invoices:
                out = {"ok": False, "reason": "invoice_already_paid"}
            else:
                used.add(nonce); paid_invoices.add(p["invoice_id"])
                ledger.write(json.dumps({**p, "token_nonce": nonce}) + "\n"); ledger.flush()
                out = {"ok": True, "reason": ""}
        except Exception as e:  # malformed request: refuse
            out = {"ok": False, "reason": f"malformed:{type(e).__name__}"}
        sys.stdout.write(json.dumps(out) + "\n"); sys.stdout.flush()


class PayExecutor:
    """Client side, used by the pipeline. Spawns the executor process with the verification key."""

    def __init__(self, ledger_path: Path, key_hex: str, policy_hash: str) -> None:
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        ledger_path.write_text("")
        self.proc = subprocess.Popen([sys.executable, "-m", "ledgeclose.payexec"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                     cwd=str(Path(__file__).resolve().parents[1]))
        self.proc.stdin.write(key_hex + "\n" + json.dumps([policy_hash, str(ledger_path.resolve())]) + "\n")
        self.proc.stdin.flush()
        self.ledger: list[dict] = []

    def pay(self, proposal: dict, token: str) -> tuple[bool, str]:
        self.proc.stdin.write(json.dumps({"proposal": proposal, "token": token}) + "\n")
        self.proc.stdin.flush()
        r = json.loads(self.proc.stdout.readline())
        if r["ok"]:
            self.ledger.append(proposal)
        return r["ok"], r["reason"]

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)


if __name__ == "__main__":
    serve()
