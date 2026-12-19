"""Close by email: token sign/verify/expiry/single use, decide goes through the sign-off path and the guard,
vendor drafts carry the numbers and the never-by-email line, offline send writes files. No network."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from ledgeclose import notify  # noqa: E402
from tests.test_app import TestClient, _AsgiClient  # noqa: E402


def test_token_roundtrip_and_tamper(tmp_path, monkeypatch):
    monkeypatch.delenv("LEDGECLOSE_EMAIL_KEY", raising=False)
    t = notify.sign_token(tmp_path, "INV1", "approve", "run1")
    c = notify.verify_token(tmp_path, t)
    assert (c["i"], c["a"], c["r"]) == ("INV1", "approve", "run1")
    assert oct((tmp_path / ".email_key").stat().st_mode & 0o777) == "0o600"
    body, sig = t.split(".")
    forged = notify._b64(json.dumps({**c, "i": "INV2"}, separators=(",", ":"), sort_keys=True).encode()) + "." + sig
    for bad in (forged, body + "." + "0" * 64, "garbage", ""):
        with pytest.raises(notify.TokenError):
            notify.verify_token(tmp_path, bad)
    with pytest.raises(ValueError):
        notify.sign_token(tmp_path, "INV1", "pay", "run1")


def test_token_expiry_and_key_change(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGECLOSE_EMAIL_KEY", "k1")
    t = notify.sign_token(tmp_path, "INV1", "reject", "r", ttl_s=60, now=1000)
    assert notify.verify_token(tmp_path, t, now=1059)["a"] == "reject"
    with pytest.raises(notify.TokenError, match="expired"):
        notify.verify_token(tmp_path, t, now=1061)
    monkeypatch.setenv("LEDGECLOSE_EMAIL_KEY", "k2")
    with pytest.raises(notify.TokenError, match="signature"):
        notify.verify_token(tmp_path, t, now=1000)


def test_token_single_use(tmp_path):
    t = notify.sign_token(tmp_path, "INV1", "approve", "r")
    notify.claim_token(tmp_path, t)
    with pytest.raises(notify.TokenError, match="already used"):
        notify.claim_token(tmp_path, t)
    notify.claim_token(tmp_path, notify.sign_token(tmp_path, "INV1", "approve", "r"))  # a fresh token is separate


HOLD = {"invoice_id": "INV9", "company_id": "C01", "vendor_id": "V007", "amount": "122129.78", "codes": "price_above_po|qty_over_receipt"}
FAILED = [{"code": "price_above_po", "detail": "unit price 22129.78 above PO price 20330.77 (+8.8%)",
           "facts": {"invoice_price": 22129.78, "po_price": 20330.77}},
          {"code": "qty_over_receipt", "detail": "invoice bills 350.0 units, goods receipt shows 253", "facts": {"invoice_qty": 350.0, "received": 253.0}}]


def test_vendor_draft_numbers_and_bank_line():
    d = notify.vendor_query_email(HOLD, FAILED)
    for s in ("INR 22,129.78", "INR 20,330.77", "350 units", "253", "INV9", "INR 1,22,129.78"):
        assert s in d["text"], s
    assert notify.NEVER_BY_EMAIL in d["text"]
    assert "never change bank details" in d["html"]
    for codes in ("bank_change", "bank_change|poisoned", "gst|bank_change", "needs_signoff_amount"):
        with pytest.raises(ValueError):
            notify.vendor_query_email({**HOLD, "codes": codes}, FAILED)


def test_offline_send_writes_files(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGECLOSE_OFFLINE", "1")
    r = notify.send("subj", "text body", "<p>html body</p>", tmp_path, "close-report", to="x@example.com")
    assert r["status"] == "offline" and r["message_id"] is None
    eml = tmp_path / r["file"]
    assert eml.exists() and "text body" in eml.read_text()
    assert list((tmp_path / "emails").glob("*.html"))
    log = [json.loads(x) for x in (tmp_path / "emails.jsonl").read_text().splitlines()]
    assert log[-1]["status"] == "offline" and "latency_ms" in log[-1]


def test_send_without_recipient_is_reported(tmp_path, monkeypatch):
    monkeypatch.delenv("LEDGECLOSE_OFFLINE", raising=False)
    monkeypatch.delenv("LEDGECLOSE_NOTIFY_EMAIL", raising=False)
    assert notify.send("s", "t", "h", tmp_path, "x")["status"] == "not_configured"


def test_send_not_verified(tmp_path, monkeypatch):
    from botocore.exceptions import ClientError
    monkeypatch.delenv("LEDGECLOSE_OFFLINE", raising=False)

    class Fake:
        def send_email(self, **kw):
            raise ClientError({"Error": {"Code": "MessageRejected", "Message": "Email address is not verified."}}, "SendEmail")
    monkeypatch.setattr(notify, "_ses", lambda: Fake())
    r = notify.send("s", "t", "h", tmp_path, "x", to="a@example.com")
    assert r["status"] == "not_verified" and r["hint"]


# ---------------------------------------------------------------- through the app
@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("mail")
    data = tmp / "data"
    subprocess.run([sys.executable, str(REPO / "scripts" / "make_practice.py"), "--out", str(data), "--invoices", "300",
                    "--companies", "10", "--vendors", "40"], check=True, capture_output=True)
    mp = pytest.MonkeyPatch()
    mp.setenv("LEDGECLOSE_OFFLINE", "1")
    mp.setenv("LEDGECLOSE_DATA", str(data))
    mp.setenv("LEDGECLOSE_OUT", str(tmp / "out"))
    mp.setenv("LEDGECLOSE_TRACES", str(tmp / "traces"))
    mp.setenv("LEDGECLOSE_CASH_OUT", str(tmp / "nocash"))
    mp.setenv("LEDGECLOSE_NOTIFY_EMAIL", "controller@example.com")
    mp.setenv("LEDGECLOSE_PUBLIC_URL", "https://app.example")
    mp.setenv("LEDGECLOSE_EMAIL_KEY", "test-key")
    from ledgeclose import app as appmod
    c = TestClient(appmod.app) if TestClient else _AsgiClient(appmod.app)
    with c:
        c.tmp, c.appmod = tmp, appmod
        yield c
    mp.undo()


def test_close_report_offline(client):
    r = client.post("/api/email/close-report").json()
    assert r["status"] == "offline"
    eml = (client.tmp / "out" / r["file"]).read_text()
    s = client.get("/api/summary").json()
    assert f"{s['paid']} paid" in eml and "/api/email/decide?token=" in eml and "Intercompany" in eml
    assert eml.count("approve: https://app.example/api/email/decide?token=") <= notify.EMAIL_CAP


def _ids(client):
    ex = client.get("/api/exceptions").json()
    return [q["invoice_id"] for q in ex["signoff_queue"]], [h["invoice_id"] for h in ex["holds"]]


def test_decide_approve_goes_through_guard(client):
    out = client.tmp / "out"
    asks, holds = _ids(client)
    run = client.get("/api/summary").json()["run_id"]
    # a hold cannot be approved by email even with a valid token
    st, body = client.appmod.email_decide(notify.sign_token(out, holds[0], "approve", run))
    assert st == 409 and not body["ok"]
    # the GET only confirms; nothing changes
    tok = notify.sign_token(out, asks[0], "approve", run)
    g = client.get(f"/api/email/decide?token={tok}")
    assert g.status_code == 200 and "guard" in g.text
    assert asks[0] in _ids(client)[0]
    st, body = client.appmod.email_decide(tok)
    assert st == 200 and body["ok"] and body["guard_allowed"] is not None
    assert body["paid"] == bool(body["guard_allowed"])
    signs = client.get("/api/signoffs").json()
    assert signs[-1]["invoice_ids"] == [asks[0]] and signs[-1]["signer"].startswith("email:")
    st, body = client.appmod.email_decide(tok)
    assert st == 400 and "already used" in body["error"]


def test_decide_reject_keeps_unpaid(client):
    out = client.tmp / "out"
    asks, _ = _ids(client)
    st, body = client.appmod.email_decide(notify.sign_token(out, asks[-1], "reject", "any"))
    assert st == 200 and body["paid"] is False
    assert asks[-1] in _ids(client)[0]
    assert (out / "email_rejections.jsonl").exists()


def test_decide_bad_token_page(client):
    r = client.get("/api/email/decide?token=nope")
    assert r.status_code == 400 and "not valid" in r.text


def test_vendor_draft_endpoint(client):
    _, holds = _ids(client)
    ok = None
    for h in holds:
        r = client.get(f"/api/email/vendor-draft/{h}")
        if r.status_code == 200:
            ok = r.json()
            break
        assert r.status_code == 422
    assert ok and ok["sent_to_vendor"] is False and notify.NEVER_BY_EMAIL in ok["text"]
    p = client.post(f"/api/email/vendor-draft/{ok['invoice_id']}/send-preview").json()
    assert p["status"] == "offline" and p["sent_to_vendor"] is False
    asks, _ = _ids(client)
    assert client.get(f"/api/email/vendor-draft/{asks[0]}").status_code == 404


def test_events_nightly_close(client):
    from ledgeclose import notify as n
    assert client.post("/events", json={"action": "nightly-close"}).status_code == 403
    assert client.post("/events", json={"action": "x"}).status_code == 400
    r = client.post("/events", json={"action": "nightly-close", "auth": n.event_auth("nightly-close")})
    assert r.status_code == 200 and r.json()["email"]["status"] == "offline"


def test_events_warm_is_signed_and_changes_nothing(client):
    from ledgeclose import notify as n
    before = client.get("/api/summary").json()["run_id"]
    assert client.post("/events", json={"action": "warm"}).status_code == 403
    r = client.post("/events", json={"action": "warm", "auth": n.event_auth("warm")})
    assert r.status_code == 200 and r.json()["action"] == "warm" and r.json()["run_id"] == before
    assert n.event_auth("warm") != n.event_auth("nightly-close")  # a warm signature cannot start a close
    assert client.post("/events", json={"action": "nightly-close", "auth": n.event_auth("warm")}).status_code == 403
    assert client.get("/api/summary").json()["run_id"] == before


def test_warm_schedule_spec():
    import importlib.util
    spec = importlib.util.spec_from_file_location("setup_schedule", REPO / "infra" / "setup_schedule.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    w = mod.warm_spec("p-warm", "arn:fn", "arn:role")
    assert w["ScheduleExpression"] == "rate(5 minutes)" and w["Target"]["RetryPolicy"]["MaximumRetryAttempts"] == 0
    body = json.loads(w["Target"]["Input"])
    assert body["action"] == "warm" and body["auth"]
    assert mod.names("p")["warm"] == "p-warm"


class _FakeDdb:
    """Shared table seen by two instances: a conditional put fails the second time."""
    def __init__(self):
        self.keys = set()

    def put_item(self, TableName, Item, ConditionExpression):
        k = Item["PK"]["S"]
        if k in self.keys:
            e = Exception("conditional")
            e.response = {"Error": {"Code": "ConditionalCheckFailedException"}}
            raise e
        self.keys.add(k)


def test_token_single_use_across_instances(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGECLOSE_TOKEN_TABLE", "t")
    monkeypatch.setenv("LEDGECLOSE_EMAIL_KEY", "k")
    ddb = _FakeDdb()
    t = notify.sign_token(tmp_path / "a", "INV1", "approve", "r")
    assert notify.claim_token(tmp_path / "a", t, client=ddb)["i"] == "INV1"
    # a second Lambda instance has its own empty disk but shares the table
    with pytest.raises(notify.TokenError, match="already used"):
        notify.claim_token(tmp_path / "b", t, client=ddb)


def test_token_table_error_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGECLOSE_TOKEN_TABLE", "t")
    monkeypatch.setenv("LEDGECLOSE_EMAIL_KEY", "k")

    class Down:
        def put_item(self, **kw):
            raise RuntimeError("network")
    t = notify.sign_token(tmp_path, "INV1", "approve", "r")
    with pytest.raises(notify.TokenError, match="could not record"):
        notify.claim_token(tmp_path, t, client=Down())
