import json
import subprocess
import sys
from pathlib import Path

import pandas as pd

from ledgeclose.pipeline import run


def _set(tmp: Path) -> Path:
    d = tmp / "set"
    subprocess.run([sys.executable, "scripts/make_practice.py", "--out", str(d), "--invoices", "150"], check=True, capture_output=True)
    return d


def test_rerun_never_pays_twice(tmp_path):
    d = _set(tmp_path); mem = tmp_path / "m.sqlite"
    m1 = run(d, tmp_path / "o1", tmp_path / "t", memory=mem)
    m2 = run(d, tmp_path / "o2", tmp_path / "t", memory=mem)
    dec2 = pd.read_csv(tmp_path / "o2" / "decisions.csv", dtype=str).fillna("")
    assert m1["paid"] > 0 and m2["paid"] == 0  # the pay tool released nothing the second time
    assert (dec2[dec2.decision == "pay"].reasons.str.startswith("already_paid_in_run")).all()


def test_resubmitted_bill_held_next_quarter(tmp_path):
    d = _set(tmp_path); mem = tmp_path / "m.sqlite"
    run(d, tmp_path / "o1", tmp_path / "t", memory=mem)
    dec = pd.read_csv(tmp_path / "o1" / "decisions.csv", dtype=str)
    paid_id = dec[dec.decision == "pay"].invoice_id.iloc[0]
    inv = pd.read_csv(d / "invoices.csv", dtype=str, keep_default_na=False)
    row = inv[inv.invoice_id == paid_id].copy()
    row["invoice_id"] = "NEXTQ0001"; row["invoice_no"] = row["invoice_no"].str.replace("-", "/")
    d2 = tmp_path / "q2"; d2.mkdir()
    for f in d.glob("*.csv"):
        (d2 / f.name).write_bytes(f.read_bytes())
    row.to_csv(d2 / "invoices.csv", index=False)
    run(d2, tmp_path / "o2", tmp_path / "t", memory=mem)
    out = pd.read_csv(tmp_path / "o2" / "decisions.csv", dtype=str).fillna("")
    assert out.iloc[0].decision == "hold" and "duplicate" in out.iloc[0].reasons
