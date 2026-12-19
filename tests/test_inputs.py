"""The one command refuses unusable input with a clear message and warns on partial input."""
import subprocess
import sys
from pathlib import Path

from ledgeclose.pipeline import INVOICE_COLS, check_inputs

ROOT = Path(__file__).resolve().parents[1]


def _cli(data: Path, out: Path):
    return subprocess.run([sys.executable, "-m", "ledgeclose.pipeline", "--data", str(data), "--out", str(out),
                           "--traces", str(out / "traces")], cwd=ROOT, capture_output=True, text=True,
                          env={**__import__("os").environ, "LEDGECLOSE_OFFLINE": "1"})


def test_empty_folder_is_an_error(tmp_path):
    errs, _ = check_inputs(tmp_path)
    assert errs and "invoices.csv" in errs[0]
    r = _cli(tmp_path, tmp_path / "out")
    assert r.returncode == 2 and "error:" in r.stderr and "Traceback" not in r.stderr


def test_missing_folder_is_an_error(tmp_path):
    errs, _ = check_inputs(tmp_path / "nope")
    assert errs and "not a folder" in errs[0]


def test_missing_column_and_files_warn(tmp_path):
    cols = [c for c in INVOICE_COLS if c != "total_amount"]
    (tmp_path / "invoices.csv").write_text(",".join(cols) + "\n" + ",".join("1" for _ in cols) + "\n", encoding="utf-8")
    errs, warns = check_inputs(tmp_path)
    assert not errs
    assert any("total_amount" in w for w in warns)
    assert any("vendors.csv" in w for w in warns)


def test_bom_header_is_read(tmp_path):
    (tmp_path / "invoices.csv").write_bytes(b"\xef\xbb\xbf" + (",".join(INVOICE_COLS) + "\r\n").encode())
    _, warns = check_inputs(tmp_path)
    assert not any("lacks required columns" in w for w in warns)
    assert any("no rows" in w for w in warns)
