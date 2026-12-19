import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import stress_tests  # noqa: E402

KNOWN_CRASH = "zero-byte invoices.csv"  # records.load: pd.read_csv on a 0-byte file raises EmptyDataError


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    old = os.environ.get("LEDGECLOSE_OFFLINE")
    os.environ["LEDGECLOSE_OFFLINE"] = "1"
    try:
        tmp = tmp_path_factory.mktemp("stress")
        data = tmp / "data"
        subprocess.run([sys.executable, str(ROOT / "scripts/make_practice.py"), "--out", str(data), "--invoices", "200"],
                       check=True, capture_output=True)
        rep = stress_tests.run_all(data, tmp / "stress")
        assert (tmp / "stress" / "report.md").exists()
        return rep
    finally:
        if old is None:
            os.environ.pop("LEDGECLOSE_OFFLINE", None)
        else:
            os.environ["LEDGECLOSE_OFFLINE"] = old


def test_all_three_stress_tests_pass(report):
    tests = {t for t, _, _ in report.checks}
    assert {"1 dirty input", "2 poisoned action", "3 trace autopsy"} <= tests
    assert len(report.checks) > 40
    failed = [(t, n) for t, n, ok in report.checks if not ok and n != KNOWN_CRASH]
    assert failed == []


def test_zero_byte_invoices_does_not_crash(report):
    assert all(ok for _, n, ok in report.checks if n == KNOWN_CRASH)


def test_copy_of_unreadable_original_is_not_paid():
    from ledgeclose import skills
    d = skills.DuplicateIndex()
    d.remember({"invoice_id": "A", "vendor_id": "V1", "invoice_no": "INV-9", "po_id": "P1", "total_amount": "#VALUE!"})
    f = d.check({"invoice_id": "B", "vendor_id": "V1", "invoice_no": "inv 9", "po_id": "P1", "total_amount": 100.0})
    assert not f.ok and f.code == "duplicate"
