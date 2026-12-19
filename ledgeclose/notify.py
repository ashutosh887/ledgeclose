"""Close by email: the close report, signed sign-off links and vendor query drafts, sent with Amazon SES.

Nothing here pays anything. An Approve link only leads to the same sign-off path the UI uses
(app.api_signoff), which re-runs the pipeline with the signed ids as approvals; the Cedar guard
still decides each payment. Links carry an HMAC token bound to invoice, action, run and expiry,
and each token works once.

Env:
  LEDGECLOSE_NOTIFY_EMAIL  the only recipient (and the sender: SES sandbox, verified identity)
  LEDGECLOSE_PUBLIC_URL    link to the live app in the email
  LEDGECLOSE_EMAIL_KEY     token signing key; when unset, one is generated once and kept in the out dir (0600)
  LEDGECLOSE_OFFLINE=1     write .eml/.html files to the out dir instead of sending
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import threading
import time
from email.message import EmailMessage
from pathlib import Path

TOKEN_TTL_S = 72 * 3600
ACTIONS = ("approve", "reject")
EMAIL_CAP = 10
# hold reasons a vendor can fix with a document or a corrected invoice; bank and instruction holds never get a vendor email
VENDOR_FIXABLE = ("missing_po", "no_receipt", "price_above_po", "qty_over_receipt", "gst", "duplicate")
NEVER_BY_EMAIL = ("We never change bank details on the strength of an email or a reply to this message. "
                  "Any change to your bank account must go through our vendor master process, confirmed by a call "
                  "to the number we already hold for you.")
_used_lock = threading.Lock()


class TokenError(ValueError):
    pass


# ---------------------------------------------------------------- config
def recipient() -> str:
    return os.environ.get("LEDGECLOSE_NOTIFY_EMAIL", "").strip()


def public_url() -> str:
    return os.environ.get("LEDGECLOSE_PUBLIC_URL", "").strip().rstrip("/")


def offline() -> bool:
    return os.environ.get("LEDGECLOSE_OFFLINE") == "1"


def _key(store: Path) -> bytes:
    k = os.environ.get("LEDGECLOSE_EMAIL_KEY", "").strip()
    if k:
        return k.encode()
    f = store / ".email_key"
    if not f.exists():
        store.mkdir(parents=True, exist_ok=True)
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as h:
            h.write(secrets.token_hex(32))
    return f.read_text().strip().encode()


def event_auth(action: str) -> str | None:
    """Shared secret for scheduled events: HMAC of the action under LEDGECLOSE_EMAIL_KEY. None when no env key."""
    k = os.environ.get("LEDGECLOSE_EMAIL_KEY", "").strip()
    return hmac.new(k.encode(), f"event:{action}".encode(), hashlib.sha256).hexdigest() if k else None


# ---------------------------------------------------------------- tokens
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign_token(store: Path, invoice_id: str, action: str, run_id: str, ttl_s: int = TOKEN_TTL_S, now: float | None = None) -> str:
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {ACTIONS}")
    claim = {"i": invoice_id, "a": action, "r": run_id, "e": int((now or time.time()) + ttl_s), "n": secrets.token_hex(8)}
    body = _b64(json.dumps(claim, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(_key(store), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_token(store: Path, token: str, now: float | None = None) -> dict:
    """Signature and expiry only. Raises TokenError. Single use is checked by claim_token."""
    body, _, sig = (token or "").partition(".")
    if not body or not sig:
        raise TokenError("malformed token")
    want = hmac.new(_key(store), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, want):
        raise TokenError("bad signature")
    try:
        claim = json.loads(_unb64(body))
    except Exception:
        raise TokenError("malformed token")
    if claim.get("a") not in ACTIONS:
        raise TokenError("unknown action")
    if (now or time.time()) > int(claim.get("e", 0)):
        raise TokenError("link expired")
    return claim


def used_log(store: Path) -> Path:
    return store / "email_tokens_used.jsonl"


def _claim_shared(claim: dict, client=None) -> None:
    """Mark the token used in DynamoDB with a conditional write, so a link works once across every instance.
    Only when LEDGECLOSE_TOKEN_TABLE is set (the deployed service); a second use raises TokenError."""
    table = os.environ.get("LEDGECLOSE_TOKEN_TABLE", "").strip()
    if not table:
        return
    if client is None:
        import boto3
        client = boto3.client("dynamodb", region_name=os.environ.get("AWS_REGION", "us-east-1"))
    try:
        client.put_item(TableName=table,
                        Item={"PK": {"S": f"EMAILTOKEN#{claim['n']}"}, "SK": {"S": "USED"},
                              "invoice_id": {"S": str(claim.get("i", ""))}, "action": {"S": str(claim.get("a", ""))},
                              "used_at": {"S": time.strftime("%Y-%m-%dT%H:%M:%S%z")}},
                        ConditionExpression="attribute_not_exists(PK)")
    except Exception as e:  # ConditionalCheckFailedException: already used somewhere; any other error: refuse (fail closed)
        code = getattr(e, "response", {}).get("Error", {}).get("Code", "") if hasattr(e, "response") else ""
        raise TokenError("link already used" if code == "ConditionalCheckFailedException" else "could not record the link as used") from e


def claim_token(store: Path, token: str, now: float | None = None, client=None) -> dict:
    """Verify and mark used: in DynamoDB when deployed (one use across instances), and in the local log.
    A second use raises TokenError."""
    claim = verify_token(store, token, now)
    _claim_shared(claim, client)
    with _used_lock:
        p = used_log(store)
        if p.exists():
            for line in p.read_text().splitlines():
                if line.strip() and json.loads(line).get("n") == claim["n"]:
                    raise TokenError("link already used")
        store.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            f.write(json.dumps({**claim, "used_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}) + "\n")
    return claim


# ---------------------------------------------------------------- formatting
def _inr(x) -> str:
    try:
        v = float(str(x).replace(",", "").replace("INR", "").strip() or 0)
    except ValueError:
        return str(x)
    neg, v = v < 0, abs(v)
    whole, frac = f"{v:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    s = ",".join(groups + [tail]) if groups else tail
    return f"{'-' if neg else ''}INR {s}.{frac}"


def _amt(s) -> float:
    t = str(s or "").upper().replace("INR", "").replace("RS.", "").replace("\u20b9", "").replace(",", "").strip()
    try:
        return float(t)
    except ValueError:
        return 0.0


def _table(head: list[str], rows: list[list], right: set[int] = frozenset()) -> str:
    th = "".join(f'<th style="text-align:{"right" if i in right else "left"};padding:4px 8px;border-bottom:1px solid #ccc">{html.escape(h)}</th>' for i, h in enumerate(head))
    tr = "".join("<tr>" + "".join(f'<td style="text-align:{"right" if i in right else "left"};padding:4px 8px;border-bottom:1px solid #eee">{c}</td>' for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f'<table style="border-collapse:collapse;font-size:13px">{"<thead><tr>" + th + "</tr></thead>"}<tbody>{tr}</tbody></table>'


# ---------------------------------------------------------------- close report
def close_report_email(summary: dict, exceptions: dict, cash: dict | None, store: Path) -> tuple[str, str, str]:
    """Subject, plain text and HTML for the close report. Approve/Reject links for the first EMAIL_CAP sign-off items."""
    s, url = summary, public_url()
    wrong = s.get("wrong_payments")
    wrong_txt = "not scored (no labels for this data)" if wrong is None else str(wrong)
    holds = sorted(exceptions.get("holds", []), key=lambda r: -_amt(r.get("amount")))
    queue = sorted(exceptions.get("signoff_queue", []), key=lambda r: -_amt(r.get("amount")))
    held_amt = sum(_amt(r.get("amount")) for r in exceptions.get("holds", []))
    ask_amt = sum(_amt(r.get("amount")) for r in exceptions.get("signoff_queue", []))
    ic = "balanced" if s.get("ic_balanced") else "NOT balanced"
    subject = (f"LedgeClose close {s.get('run_id')}: {s.get('paid')} paid, {s.get('held')} held, "
               f"{s.get('asked')} for sign-off, wrong payments {'not scored' if wrong is None else wrong}")

    lines = [f"LedgeClose close report, run {s.get('run_id')} on {s.get('data')}", "",
             f"Wrong payments: {wrong_txt}",
             f"Payments without a guard allow: {s.get('payments_without_guard_allow')}",
             f"Paid: {s.get('paid')} invoices, {_inr(s.get('paid_amount'))}",
             f"Held: {s.get('held')} invoices, {_inr(held_amt)}",
             f"Waiting for sign-off: {s.get('asked')} invoices, {_inr(ask_amt)}",
             f"Intercompany: {ic}, {s.get('ic_eliminations')} eliminations totalling {_inr(s.get('ic_eliminations_total'))}, "
             f"{s.get('ic_exceptions')} exceptions",
             f"Model cost: USD {s.get('cost_usd_total')} ({s.get('cost_usd_per_invoice')} per invoice), wall time {s.get('wall_seconds')} s",
             ""]
    if cash:
        a = cash.get("amount", {})
        lines += [f"Cash close: {cash.get('closed')} orders closed ({_inr(a.get('closed'))}), "
                  f"{cash.get('pending')} pending ({_inr(a.get('pending'))}), {cash.get('wrong')} wrong ({_inr(a.get('wrong'))})", ""]
    lines.append("Top holds by amount:")
    for r in holds[:10]:
        lines.append(f"  {r['invoice_id']}  {r.get('company_id')}  {r.get('vendor_id')}  {_inr(r.get('amount'))}  {r.get('codes')}: {r.get('explanation')}")
    lines += ["", f"Sign-off queue (first {min(EMAIL_CAP, len(queue))} of {len(queue)} by amount). "
              "Approve sends the invoice to the guard; the guard still decides."]
    links: list[tuple[dict, str, str]] = []
    for r in queue[:EMAIL_CAP]:
        ap = f"{url}/api/email/decide?token={sign_token(store, r['invoice_id'], 'approve', s['run_id'])}"
        rj = f"{url}/api/email/decide?token={sign_token(store, r['invoice_id'], 'reject', s['run_id'])}"
        links.append((r, ap, rj))
        lines.append(f"  {r['invoice_id']}  {r.get('vendor_id')}  {_inr(r.get('amount'))}  {r.get('codes')}")
        lines.append(f"    approve: {ap}")
        lines.append(f"    reject:  {rj}")
    if url:
        lines += ["", f"Open the app: {url}"]
    text = "\n".join(lines) + "\n"

    e = html.escape
    kv = [("Wrong payments", e(wrong_txt)), ("Payments without a guard allow", e(str(s.get("payments_without_guard_allow")))),
          ("Paid", f"{s.get('paid')} &middot; {e(_inr(s.get('paid_amount')))}"),
          ("Held", f"{s.get('held')} &middot; {e(_inr(held_amt))}"),
          ("Waiting for sign-off", f"{s.get('asked')} &middot; {e(_inr(ask_amt))}"),
          ("Intercompany", f"{e(ic)}, {s.get('ic_eliminations')} eliminations ({e(_inr(s.get('ic_eliminations_total')))}), {s.get('ic_exceptions')} exceptions"),
          ("Model cost", f"USD {s.get('cost_usd_total')} ({s.get('cost_usd_per_invoice')} per invoice), {s.get('wall_seconds')} s")]
    if cash:
        a = cash.get("amount", {})
        kv.append(("Cash close", f"{cash.get('closed')} closed ({e(_inr(a.get('closed')))}), {cash.get('pending')} pending "
                                 f"({e(_inr(a.get('pending')))}), {cash.get('wrong')} wrong ({e(_inr(a.get('wrong')))})"))
    body = [f'<div style="font-family:-apple-system,Segoe UI,Arial,sans-serif;color:#111;max-width:760px">',
            f"<h2 style=\"margin:0 0 4px\">Close report</h2><div style=\"color:#666;font-size:13px\">run {e(str(s.get('run_id')))} on {e(str(s.get('data')))}</div>",
            _table(["", ""], [[f"<b>{k}</b>", v] for k, v in kv]),
            "<h3>Top holds by amount</h3>",
            _table(["Invoice", "Company", "Vendor", "Amount", "Reason"],
                   [[e(r["invoice_id"]), e(str(r.get("company_id"))), e(str(r.get("vendor_id"))), e(_inr(r.get("amount"))),
                     f"{e(str(r.get('codes')))}<br><span style=\"color:#666\">{e(str(r.get('explanation')))}</span>"] for r in holds[:10]], {3}),
            f"<h3>Sign-off queue</h3><p style=\"font-size:13px\">First {min(EMAIL_CAP, len(queue))} of {len(queue)} by amount. "
            "Approve sends the invoice to the payment guard; the guard still decides. Each link works once and expires in 72 hours.</p>",
            _table(["Invoice", "Vendor", "Amount", "Reason", ""],
                   [[e(r["invoice_id"]), e(str(r.get("vendor_id"))), e(_inr(r.get("amount"))), e(str(r.get("codes"))),
                     f'<a href="{e(ap)}">Approve</a> &middot; <a href="{e(rj)}">Reject</a>'] for r, ap, rj in links], {2})]
    if url:
        body.append(f'<p><a href="{e(url)}">Open LedgeClose</a></p>')
    body.append("</div>")
    return subject, text, "".join(body)


# ---------------------------------------------------------------- vendor query drafts
def vendor_query_email(hold: dict, failed: list[dict]) -> dict:
    """Templated message to the vendor for a paperwork hold. Code, not a model: every number comes from the check facts.
    hold: the exceptions.csv row. failed: the failed check steps of the trace ({code, detail, facts}).
    Raises ValueError when the hold is not something a vendor can fix by sending a document."""
    codes = [c for c in str(hold.get("codes", "")).split("|") if c]
    blocked = {"bank_change", "poisoned", "recent_verified_bank_change", "pattern_split_invoices"} & set(codes)
    if blocked:
        raise ValueError(f"no vendor email for {', '.join(sorted(blocked))}: bank and instruction holds are handled by phone, never by email")
    fixable = [c for c in dict.fromkeys(codes) if c in VENDOR_FIXABLE]
    if not fixable:
        raise ValueError(f"no vendor email template for {hold.get('codes')}")
    by = {f.get("code"): f for f in failed}
    iid, amount = hold["invoice_id"], _inr(hold.get("amount"))
    asks = []
    for c in fixable:
        f = by.get(c, {})
        facts, detail = f.get("facts") or {}, f.get("detail") or ""
        if c == "missing_po":
            asks.append("We could not find a purchase order for this invoice. Please send the purchase order number it was raised against.")
        elif c == "no_receipt":
            asks.append("We have no goods receipt against this order. Please send the signed delivery note or proof of delivery.")
        elif c == "price_above_po":
            if "invoice_price" in facts and "po_price" in facts:
                asks.append(f"The unit price on the invoice is {_inr(facts['invoice_price'])}, but the purchase order price is "
                            f"{_inr(facts['po_price'])}. Please send a corrected invoice at the PO price, or the approved price revision.")
            else:
                asks.append(f"The unit price is above the purchase order price ({detail}). Please send a corrected invoice or the approved price revision.")
        elif c == "qty_over_receipt":
            if "invoice_qty" in facts and "received" in facts:
                asks.append(f"The invoice bills {facts['invoice_qty']:g} units, but our goods receipt shows {facts['received']:g}. "
                            "Please send a corrected invoice for the quantity received, or proof of delivery for the rest.")
            else:
                asks.append(f"The quantity billed is more than we received ({detail}). Please send a corrected invoice or proof of delivery.")
        elif c == "gst":
            asks.append(f"The GSTIN on the invoice does not match the one we hold for you ({detail}). Please send a corrected invoice with the right GSTIN.")
        elif c == "duplicate":
            first = facts.get("first")
            asks.append(f"This looks like the same bill as invoice {first} we already have" + ("" if first else f" ({detail})") +
                        ". Please confirm whether it is a duplicate; if it is a separate supply, send the delivery note that shows it.")
    subject = f"Invoice {iid} ({amount}): document needed before payment"
    text = "\n".join([f"Dear vendor {hold.get('vendor_id')},", "",
                      f"Your invoice {iid} to {hold.get('company_id')} for {amount} is on hold. To release it we need:", ""]
                     + [f"{n}. {a}" for n, a in enumerate(asks, 1)]
                     + ["", "Please reply with the document attached, quoting the invoice number.", "", NEVER_BY_EMAIL, "",
                        "Accounts payable"]) + "\n"
    e = html.escape
    htm = ('<div style="font-family:-apple-system,Segoe UI,Arial,sans-serif;max-width:640px">'
           f"<p>Dear vendor {e(str(hold.get('vendor_id')))},</p>"
           f"<p>Your invoice <b>{e(iid)}</b> to {e(str(hold.get('company_id')))} for <b>{e(amount)}</b> is on hold. To release it we need:</p><ol>"
           + "".join(f"<li>{e(a)}</li>" for a in asks)
           + "</ol><p>Please reply with the document attached, quoting the invoice number.</p>"
           f'<p style="border-left:3px solid #c00;padding-left:8px"><b>{e(NEVER_BY_EMAIL)}</b></p><p>Accounts payable</p></div>')
    return {"invoice_id": iid, "vendor_id": hold.get("vendor_id"), "codes": fixable, "subject": subject, "text": text, "html": htm}


# ---------------------------------------------------------------- send
def _ses():
    import boto3
    return boto3.client("sesv2", region_name=os.environ.get("AWS_REGION", "us-east-1"))


def send(subject: str, text: str, html_body: str, store: Path, kind: str, to: str | None = None) -> dict:
    """Send to LEDGECLOSE_NOTIFY_EMAIL only. Offline: write .eml and .html to store/emails. Every attempt is logged to store/emails.jsonl."""
    to = to if to is not None else recipient()
    out_d = store / "emails"
    out_d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    t0 = time.perf_counter()
    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "kind": kind, "subject": subject, "to_set": bool(to)}
    if offline():
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, to or "notify@offline", to or "notify@offline"
        msg.set_content(text)
        msg.add_alternative(html_body, subtype="html")
        (out_d / f"{stamp}-{kind}.eml").write_bytes(bytes(msg))
        (out_d / f"{stamp}-{kind}.html").write_text(html_body)
        rec.update(status="offline", message_id=None, file=f"emails/{stamp}-{kind}.eml")
    elif not to:
        rec.update(status="not_configured", error="LEDGECLOSE_NOTIFY_EMAIL is not set")
    else:
        try:
            r = _ses().send_email(FromEmailAddress=to, Destination={"ToAddresses": [to]},
                                  Content={"Simple": {"Subject": {"Data": subject, "Charset": "UTF-8"},
                                                      "Body": {"Text": {"Data": text, "Charset": "UTF-8"},
                                                               "Html": {"Data": html_body, "Charset": "UTF-8"}}}})
            rec.update(status="sent", message_id=r.get("MessageId"))
        except Exception as ex:
            msg = str(ex)
            code = getattr(ex, "response", {}).get("Error", {}).get("Code", type(ex).__name__)
            status = "not_verified" if ("not verified" in msg.lower() or code == "MessageRejected") else "error"
            rec.update(status=status, error=f"{code}: {msg[:300]}",
                       hint="open the SES verification email sent to the notify address and click the link" if status == "not_verified" else None)
    rec["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    with open(store / "emails.jsonl", "a") as f:
        f.write(json.dumps(rec) + "\n")
    return rec
