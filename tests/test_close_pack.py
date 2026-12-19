"""Close outputs: identical on a re-run, spreadsheet-safe, readable from a zip, and downloadable as one pack."""
import subprocess
import sys
import zipfile

import pandas as pd
import pytest

from ledgeclose import pipeline, safe_io

SEALED = ("decisions.csv", "exceptions.csv", "journal_entries.csv", "ap_journal.csv", "accruals.csv", "trial_balance.csv")


@pytest.fixture(scope="module")
def practice(tmp_path_factory):
    d = tmp_path_factory.mktemp("p") / "data"
    subprocess.run([sys.executable, "scripts/make_practice.py", "--out", str(d)], check=True, capture_output=True)
    return d


def _drop_timing(path):
    df = pd.read_csv(path, dtype=str).fillna("")
    return df.drop(columns=[c for c in df.columns if c.endswith("_ms") or c in ("latency_ms", "run_id")], errors="ignore")


def test_same_input_same_close(practice, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    pipeline.run(practice, a, traces=tmp_path / "ta")
    pipeline.run(practice, b, traces=tmp_path / "tb")
    for f in SEALED:
        if (a / f).exists():
            pd.testing.assert_frame_equal(_drop_timing(a / f), _drop_timing(b / f), obj=f)
    pa = sorted(l for l in (a / "payments.jsonl").read_text().splitlines() if l.strip())
    pb = sorted(l for l in (b / "payments.jsonl").read_text().splitlines() if l.strip())
    assert len(pa) == len(pb) > 0


def test_formula_cells_are_neutralised():
    assert safe_io.cell("=HYPERLINK(\"http://x\",\"pay\")") == "'=HYPERLINK(\"http://x\",\"pay\")"
    assert safe_io.cell("@SUM(A1)") == "'@SUM(A1)" and safe_io.cell("+91 cmd") == "'+91 cmd"
    assert safe_io.cell("-1250.50") == "-1250.50" and safe_io.cell("hold") == "hold" and safe_io.cell(42) == 42


def test_vendor_note_formula_does_not_reach_csv_as_formula(practice, tmp_path):
    data = tmp_path / "d"
    subprocess.run([sys.executable, "scripts/make_practice.py", "--out", str(data)], check=True, capture_output=True)
    inv = pd.read_csv(data / "invoices.csv", dtype=str)
    inv.loc[0, "invoice_id"] = "=cmd|' /C calc'!A0"
    inv.to_csv(data / "invoices.csv", index=False)
    out = tmp_path / "o"
    pipeline.run(data, out, traces=tmp_path / "t")
    for f in ("decisions.csv", "exceptions.csv"):
        for line in (out / f).read_text().splitlines():
            assert not any(cell.startswith("=") for cell in line.split(",")), (f, line)


def test_zip_input(practice, tmp_path):
    z = tmp_path / "pack.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for p in practice.iterdir():
            zf.write(p, f"pack/{p.name}")
    d = safe_io.open_input(z)
    assert (d / "invoices.csv").exists()
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../escape.csv", "x")
    with pytest.raises(ValueError):
        safe_io.open_input(bad)


def test_close_pack_download(practice, tmp_path, monkeypatch):
    import io

    from fastapi.testclient import TestClient

    out = tmp_path / "ui"
    pipeline.run(practice, out / "current", traces=tmp_path / "t")
    monkeypatch.setenv("LEDGECLOSE_OUT", str(out))
    from ledgeclose import app as appmod
    r = TestClient(appmod.app).get("/api/close-pack")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert {"exception_list.md", "decisions.csv", "trial_balance.csv", "policy/pay.cedar", "MANIFEST.txt"} <= names
    import hashlib
    for line in z.read("MANIFEST.txt").decode().splitlines():
        h, n = line.split("  ", 1)
        assert hashlib.sha256(z.read(n)).hexdigest() == h
