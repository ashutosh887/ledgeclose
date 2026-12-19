"""Served-app speed: gzip on large answers, immutable cache headers on hashed assets, no-cache on the page,
and the read cache (same answer object until a file in the run folder changes)."""
import asyncio
import gzip
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def _call(app, path: str, headers: list[tuple[bytes, bytes]] | None = None):
    raw, _, q = path.partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": raw, "raw_path": raw.encode(), "query_string": q.encode(), "root_path": "",
             "headers": [(b"host", b"test")] + (headers or []), "client": ("test", 1), "server": ("test", 80)}
    out = {"status": 0, "headers": {}, "body": b""}
    sent = {"done": False}

    async def receive():
        if not sent["done"]:
            sent["done"] = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
            out["headers"] = {k.decode().lower(): v.decode() for k, v in msg.get("headers", [])}
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return out


@pytest.fixture(scope="module")
def appmod(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("speed")
    data = tmp / "data"
    subprocess.run([sys.executable, str(REPO / "scripts" / "make_practice.py"), "--out", str(data), "--invoices", "300",
                    "--companies", "10", "--vendors", "40"], check=True, capture_output=True)
    mp = pytest.MonkeyPatch()
    for k, v in {"LEDGECLOSE_OFFLINE": "1", "LEDGECLOSE_DATA": str(data), "LEDGECLOSE_OUT": str(tmp / "out"),
                 "LEDGECLOSE_TRACES": str(tmp / "traces"), "LEDGECLOSE_CASH_OUT": str(tmp / "cash")}.items():
        mp.setenv(k, v)
    from ledgeclose import app as a
    a.ensure_run()
    yield a
    mp.undo()


def test_gzip_on_large_answers(appmod):
    r = _call(appmod.app, "/api/exceptions", [(b"accept-encoding", b"gzip")])
    assert r["status"] == 200 and r["headers"].get("content-encoding") == "gzip"
    plain = _call(appmod.app, "/api/exceptions")
    assert "content-encoding" not in plain["headers"]
    assert json.loads(gzip.decompress(r["body"])) == json.loads(plain["body"])
    assert len(r["body"]) < len(plain["body"]) / 3


def test_cache_headers(appmod):
    page = _call(appmod.app, "/")
    assert page["status"] == 200 and page["headers"]["cache-control"] == "no-cache"
    assets = appmod.WEB_DIST / "assets"
    files = sorted(assets.glob("*.js")) if assets.exists() else []
    if not files:
        pytest.skip("no built web assets in this checkout")
    a = _call(appmod.app, f"/assets/{files[0].name}")
    assert a["status"] == 200 and a["headers"]["cache-control"] == "public, max-age=31536000, immutable"
    assert "cache-control" not in _call(appmod.app, "/assets/missing-file.js")["headers"]


def test_read_cache_hits_and_invalidates(appmod):
    s1, s2 = appmod.api_summary(), appmod.api_summary()
    assert s1 is s2  # second read is served from memory
    b1 = appmod.api_breakdown()
    assert appmod.api_breakdown() is b1
    assert appmod.api_exceptions("x", None) is not appmod.api_exceptions(None, None)  # keyed on the query too
    f = appmod.run_dir() / "run_meta.json"
    m = json.loads(f.read_text())
    m["paid"] = m["paid"] + 1
    f.write_text(json.dumps(m, indent=1))
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    s3 = appmod.api_summary()
    assert s3 is not s1 and s3["paid"] == s1["paid"] + 1
    m["paid"] -= 1
    f.write_text(json.dumps(m, indent=1))


def test_cash_summary_cache_follows_the_file(appmod, tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGECLOSE_CASH_OUT", str(tmp_path))
    (tmp_path / "summary.json").write_text(json.dumps({"orders": 1}))
    a = appmod.api_cash_summary()
    assert appmod.api_cash_summary() is a and a["orders"] == 1
    (tmp_path / "summary.json").write_text(json.dumps({"orders": 22}))
    assert appmod.api_cash_summary()["orders"] == 22


def _cash_pack(d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / "summary.json").write_text(json.dumps({"orders": 5, "by_source": [{"source": "razorpay", "missing_files": ["a"], "duplicates": 1}]}))
    (d / "orders.csv").write_text(
        "order_id,day,channel,leg,source,status,reason,reasons,expected,actual,diff,due_date,detail\n"
        "1,2026-07-01,Web,gateway,razorpay,wrong,short,short,100,90,-10,,a\n"
        "2,2026-07-01,Web,gateway,payu,closed,,,50,50,0,,b\n"
        "1,2026-07-02,Web,cod,cod_x,pending,late,late,100,,,2026-07-09,c\n"
        "3,2026-07-02,COCO,store,store_a,wrong,gap,gap,10,5,-5,,d\n"
        "4,2026-07-03,Web,gateway,razorpay,closed,,,20,20,0,,e\n")
    (d / "hops.csv").write_text("order_id,stage,source,ref,date,amount,status,file,detail\n"
                                "1,capture,razorpay,r1,2026-07-01,100,ok,f,x\n2,capture,payu,r2,2026-07-01,50,ok,f,y\n"
                                "1,settle,razorpay,r3,2026-07-02,90,short,f,z\n")


def test_cash_index_matches_full_scan(appmod, tmp_path, monkeypatch):
    """The id/source index returns the same rows, in the same order, as filtering the whole frame."""
    _cash_pack(tmp_path)
    monkeypatch.setenv("LEDGECLOSE_CASH_OUT", str(tmp_path))
    od, hd = appmod._cash_frame("orders.csv"), appmod._cash_frame("hops.csv")
    for oid in ("1", "2", "3", "nope"):
        assert appmod._rows_for("orders.csv", "order_id", oid).equals(od[od.order_id == oid])
        assert appmod._rows_for("hops.csv", "order_id", oid).equals(hd[hd.order_id == oid])
    for src in ("razorpay", "payu", "nosuch"):
        assert appmod._rows_for("orders.csv", "source", src).equals(od[od.source == src])
    o = appmod.api_cash_order("1")
    assert [x["status"] for x in o["legs"]] == ["wrong", "pending"] and len(o["hops"]) == 2 and o["status"] == "wrong"
    r = appmod.api_cash_recon("razorpay", "wrong")
    assert r["total"] == 1 and r["totals"] == {"matched": 1, "pending": 0, "wrong": 1} and r["info"]["expected"] == 120.0
    assert appmod.api_cash_recon("razorpay", "wrong") is r  # cached
    srcs = appmod.api_cash_recon_sources()
    assert appmod.api_cash_recon_sources() is srcs and {s["source"] for s in srcs["sources"]} == {"razorpay", "payu", "cod_x", "store_a"}
    e = appmod.api_cash_exceptions()
    assert e["total"] == 2 and appmod.api_cash_exceptions() is e
    assert appmod.api_cash_exceptions(status="", source="razorpay")["total"] == 1


def test_cash_cache_follows_the_file(appmod, tmp_path, monkeypatch):
    _cash_pack(tmp_path)
    monkeypatch.setenv("LEDGECLOSE_CASH_OUT", str(tmp_path))
    assert appmod.api_cash_exceptions()["total"] == 2
    f = tmp_path / "orders.csv"
    f.write_text(f.read_text().replace("payu,closed", "payu,wrong"))
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert appmod.api_cash_exceptions()["total"] == 3
    assert appmod.api_cash_order("2")["status"] == "wrong"


def test_steps_and_trace_cached(appmod):
    s = appmod.api_steps()
    assert appmod.api_steps() is s and s["steps"]
    iid = next(iter(appmod.trace_index()))
    t = appmod.api_trace(iid)
    assert appmod.api_trace(iid) is t and t["invoice_id"] == iid
    with pytest.raises(appmod.HTTPException):
        appmod.api_trace("NO-SUCH-INVOICE")


def test_read_cache_headers(appmod):
    assert _call(appmod.app, "/api/policy")["headers"]["cache-control"] == "private, max-age=300"
    assert "cache-control" not in _call(appmod.app, "/api/summary")["headers"]  # run-dependent: never cached
