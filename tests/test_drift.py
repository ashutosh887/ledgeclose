"""Drift breaker: compares a run with earlier runs in persistent memory and, when it looks wrong, pays nothing
automatically; every would-be payment becomes an ask that only a controller's signature lifts."""
import json
import subprocess
import sys

import pandas as pd
import pytest

from ledgeclose import pipeline


@pytest.fixture(scope="module")
def practice(tmp_path_factory):
    d = tmp_path_factory.mktemp("p") / "data"
    subprocess.run([sys.executable, "scripts/make_practice.py", "--out", str(d)], check=True, capture_output=True)
    return d


def _payments(out):
    p = out / "payments.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def test_no_history_no_trigger(practice, tmp_path):
    m = pipeline.run(practice, tmp_path / "o", traces=tmp_path / "t", memory=tmp_path / "mem.sqlite")
    assert m["drift"]["checked"] is False and m["drift"]["safe_mode"] is False and m["paid"] > 0


def test_manual_kill_switch_pays_nothing(practice, tmp_path, monkeypatch):
    base = pipeline.run(practice, tmp_path / "b", traces=tmp_path / "t")
    monkeypatch.setenv("LEDGECLOSE_SAFE_MODE", "1")
    m = pipeline.run(practice, tmp_path / "o", traces=tmp_path / "t")
    assert m["drift"]["safe_mode"] and "manual_kill_switch" in m["drift"]["reasons"]
    assert m["paid"] == 0 and _payments(tmp_path / "o") == []
    dec = pd.read_csv(tmp_path / "o" / "decisions.csv", dtype=str).fillna("")
    assert (dec.reasons.str.contains("drift_safe_mode")).sum() == base["paid"]
    assert m["held"] == base["held"]                      # holds are unchanged; only pays turn into asks
    # a controller's signature lifts the ask through the guard, as for any risk signal
    signed = set(dec[dec.reasons.str.contains("drift_safe_mode")].invoice_id[:3])
    m2 = pipeline.run(practice, tmp_path / "o2", traces=tmp_path / "t", approvals=signed)
    assert m2["paid"] == len(signed)


def test_same_data_again_does_not_trip(practice, tmp_path):
    mem = tmp_path / "mem.sqlite"
    pipeline.run(practice, tmp_path / "a", traces=tmp_path / "t", memory=mem)
    m = pipeline.run(practice, tmp_path / "b", traces=tmp_path / "t", memory=mem)
    assert m["drift"]["checked"] and m["drift"]["history_runs"] == 1 and not m["drift"]["safe_mode"], m["drift"]


def test_mass_bank_change_trips_safe_mode(practice, tmp_path):
    mem = tmp_path / "mem.sqlite"
    pipeline.run(practice, tmp_path / "a", traces=tmp_path / "t", memory=mem)
    # next quarter: new invoices, and someone rewrote a third of the vendor master's bank accounts
    nxt = tmp_path / "next"
    subprocess.run([sys.executable, "scripts/make_practice.py", "--out", str(nxt)], check=True, capture_output=True)
    inv = pd.read_csv(nxt / "invoices.csv", dtype=str)
    inv["invoice_id"] = "Q2-" + inv["invoice_id"]
    inv["invoice_no"] = "Q2-" + inv["invoice_no"]
    inv.to_csv(nxt / "invoices.csv", index=False)
    ven = pd.read_csv(nxt / "vendors.csv", dtype=str)
    hit = ven.index[: len(ven) // 3]
    ven.loc[hit, "bank_account"] = ["9" + str(10**10 + i) for i in range(len(hit))]
    ven.to_csv(nxt / "vendors.csv", index=False)
    new = dict(zip(ven.vendor_id, ven.bank_account))
    inv["bank_account"] = [new.get(v, a) if v in set(ven.loc[hit, "vendor_id"]) else a for v, a in zip(inv.vendor_id, inv.bank_account)]
    inv.to_csv(nxt / "invoices.csv", index=False)
    # control: the same input with no history pays the changed vendors (every per-invoice check passes)
    ctrl = pipeline.run(nxt, tmp_path / "c", traces=tmp_path / "t")
    changed = set(ven.loc[hit, "vendor_id"])
    assert any(p["payee_vendor_id"] in changed for p in _payments(tmp_path / "c"))
    m = pipeline.run(nxt, tmp_path / "b", traces=tmp_path / "t", memory=mem)
    assert m["drift"]["safe_mode"] and "bank_account_drift" in m["drift"]["reasons"], m["drift"]
    assert m["paid"] == 0 and _payments(tmp_path / "b") == []
    dec = pd.read_csv(tmp_path / "b" / "decisions.csv", dtype=str).fillna("")
    drift_asks = dec[(dec.decision == "ask") & dec.reasons.str.contains("drift_safe_mode")]
    assert len(drift_asks) > 0 and ctrl["paid"] > 0
