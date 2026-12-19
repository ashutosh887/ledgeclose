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
