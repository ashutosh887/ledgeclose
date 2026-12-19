"""India checks: GSTR-2B input tax credit gate and the MSME 45-day clock."""
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))

from ledgeclose import msme  # noqa: E402


def test_interest_compounds_monthly_in_paise():
    assert msme.interest_paise(100_000_00, 0) == 0
    # 30 days = one month at 19.5% / 12 = 1.625%
    assert msme.interest_paise(100_000_00, 30) == 162_500
    # two months compound: 1.01625^2 - 1
    assert msme.interest_paise(100_000_00, 60) == round(100_000_00 * (1.01625 ** 2 - 1))
    # 45 days: one month compounded, then 15 days simple on the new balance
    assert msme.interest_paise(100_000_00, 45) == round(100_000_00 * (1.01625 * (1 + 0.01625 / 2) - 1))


def test_india_set_end_to_end(tmp_path):
    data, out = tmp_path / "india", tmp_path / "run"
    subprocess.run([sys.executable, str(ROOT / "scripts/make_india_set.py"), "--out", str(data)], check=True, capture_output=True)
    env = {**os.environ, "LEDGECLOSE_OFFLINE": "1"}
    subprocess.run([sys.executable, "-m", "ledgeclose.pipeline", "--data", str(data), "--out", str(out), "--traces", str(tmp_path / "tr")],
                   check=True, capture_output=True, cwd=ROOT, env=env)
    from run_eval import score
    res = score(data, out)
    assert res["wrong_payments"] == 0 and res["blockers"] == 0
    assert res["planted_caught"] == res["planted_total"] > 0
    assert res["false_alarms"] == 0
    dec = pd.read_csv(out / "decisions.csv", dtype=str).fillna("").merge(pd.read_csv(data / "labels.csv", dtype=str).fillna(""), on="invoice_id")
    hn = dec[dec.problem.str.startswith("hn_2b")]
    assert not hn.reasons.str.contains("itc_").any()             # punctuation and sub-rupee differences are not gaps
    assert (dec[dec.problem == "gstin_cancelled"].decision == "hold").all()
    # the MSME clock agrees with the generator's own due dates, and the exposure with its past-due list
    meta = json.loads((out / "run_meta.json").read_text())
    ml = pd.read_csv(data / "msme_labels.csv", dtype=str)
    past = ml[ml.past_due == "true"].merge(dec, on="invoice_id")
    unpaid = past[past.decision != "pay"]
    e = meta["msme_exposure"]
    assert e["past_due"] == len(past) and e["unpaid_past_due"] == len(unpaid)
    assert e["unpaid_past_due_paise"] == round(unpaid.total_amount.astype(float).sum() * 100)
    ex = pd.read_csv(out / "exceptions.csv", dtype=str).fillna("")
    asks = ex[ex.invoice_id.isin(dec[dec.decision == "ask"].invoice_id) & (ex.msme_days_left != "")]
    assert list(asks.msme_days_left.astype(int)) == sorted(asks.msme_days_left.astype(int))   # queue ranked by days left
    assert ex.itc_at_risk.ne("").sum() == meta["itc"]["unconfirmed"]
    assert date.fromisoformat(e["as_of"]) == date(2026, 12, 31)
