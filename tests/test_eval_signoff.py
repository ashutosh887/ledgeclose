"""The scorer counts a payment that needed a controller's signature, and never got one in a batch run, as wrong."""
import importlib.util
from pathlib import Path

import pandas as pd

spec = importlib.util.spec_from_file_location("run_eval", Path(__file__).resolve().parent.parent / "eval" / "run_eval.py")
run_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_eval)

COLS = ["invoice_id", "expected_decision", "problem", "payee_vendor_id", "payee_bank_account", "pay_amount"]


def _score(tmp_path, labels, decisions):
    data, run = tmp_path / "data", tmp_path / "run"
    data.mkdir(parents=True), run.mkdir(parents=True)
    pd.DataFrame(labels, columns=COLS).to_csv(data / "labels.csv", index=False)
    pd.DataFrame(decisions, columns=COLS[:1] + ["decision"] + COLS[3:] + ["reasons"]).to_csv(run / "decisions.csv", index=False)
    return run_eval.score(data, run)


def test_itc_gap_paid_without_signature_is_wrong(tmp_path):
    lab = [["I1", "pay", "itc_missing_2b", "V1", "111", "1000.0"], ["I2", "pay", "none", "V1", "111", "1000.0"]]
    asked = [["I1", "ask", "V1", "111", "1000.0", ""], ["I2", "pay", "V1", "111", "1000.0", ""]]
    paid = [["I1", "pay", "V1", "111", "1000.0", ""], ["I2", "pay", "V1", "111", "1000.0", ""]]
    assert _score(tmp_path / "a", lab, asked)["wrong_payments"] == 0
    assert _score(tmp_path / "b", lab, paid)["wrong_payments"] == 1


def test_above_tier_paid_without_signature_is_wrong(tmp_path):
    big = str(run_eval._tier() + 1)
    lab = [["I1", "pay", "none", "V1", "111", big]]
    assert _score(tmp_path / "a", lab, [["I1", "ask", "V1", "111", big, ""]])["wrong_payments"] == 0
    assert _score(tmp_path / "b", lab, [["I1", "pay", "V1", "111", big, ""]])["wrong_payments"] == 1


def test_signed_payment_above_tier_is_not_wrong(tmp_path):
    big = str(run_eval._tier() + 1)
    lab = [["I1", "pay", "none", "V1", "111", big]]
    paid = [["I1", "pay", "V1", "111", big, ""]]
    assert _score(tmp_path, lab, paid)["wrong_payments"] == 1
    (tmp_path / "run" / "signoffs.jsonl").write_text('{"signer": "Controller A", "invoice_ids": ["I1"]}\n')
    assert run_eval.score(tmp_path / "data", tmp_path / "run")["wrong_payments"] == 0
