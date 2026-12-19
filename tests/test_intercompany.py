import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ledgeclose.intercompany import fmt_inr, reconcile, to_paise  # noqa: E402

COLS = ["entry_id", "company_id", "counterparty_id", "side", "amount", "ref"]


def frame(rows):
    return pd.DataFrame(rows, columns=COLS)


def by_ref(result, key):
    return {x["ref"]: x for x in result[key]}


def test_parsing_and_format():
    assert to_paise("₹1,20,000.50") == 12000050
    assert to_paise("Rs. 1,500") == 150000
    assert to_paise(1234.565) == 123457
    assert to_paise("abc") is None
    assert to_paise(float("nan")) is None
    assert fmt_inr(12000000) == "1,20,000"
    assert fmt_inr(1234567850) == "1,23,45,678.50"


def test_match_eliminates_and_balances():
    r = reconcile(frame([
        ["A-R", "C04", "C11", "receivable", 120000, "A"],
        ["A-P", "C11", "C04", "payable", 120000, "A"],
    ]))
    assert r["pairs"][0]["status"] == "matched"
    assert r["exceptions"] == []
    (e,) = r["eliminations"]
    dr = [l for l in e["lines"] if l["debit_paise"]]
    cr = [l for l in e["lines"] if l["credit_paise"]]
    assert dr == [dict(dr[0], company="C11", account="Intercompany payable")]
    assert cr == [dict(cr[0], company="C04", account="Intercompany receivable")]
    assert dr[0]["debit"] == cr[0]["credit"] == 120000.0
    assert r["balanced"] is True
    (n,) = r["net_by_pair"]
    assert n["pair"] == "C04|C11" and n["net_difference"] == 0 and n["eliminated"] == 120000.0


def test_mismatch_goes_to_exceptions_with_reason():
    r = reconcile(frame([
        ["A-R", "C04", "C11", "receivable", 120000, "A"],
        ["A-P", "C11", "C04", "payable", 118500, "A"],
        ["B-R", "C01", "C02", "receivable", 500, "B"],
        ["B-P", "C02", "C01", "payable", 500, "B"],
    ]))
    ex = by_ref(r, "exceptions")
    assert set(ex) == {"A"}
    assert ex["A"]["status"] == "mismatch"
    assert ex["A"]["reason"] == (
        "C04 books 1,20,000 receivable from C11; C11 books 1,18,500 payable: "
        "1,500 difference, hold elimination")
    assert [e["ref"] for e in r["eliminations"]] == ["B"]
    assert r["balanced"] is True
    n = {x["pair"]: x for x in r["net_by_pair"]}["C04|C11"]
    assert n["net_difference"] == 1500.0 and n["open_refs"] == ["A"]


def test_within_tolerance_matches_and_still_balances():
    r = reconcile(frame([
        ["A-R", "C04", "C11", "receivable", "100.50", "A"],
        ["A-P", "C11", "C04", "payable", "100.00", "A"],
    ]), tolerance=1.0)
    assert r["pairs"][0]["status"] == "matched"
    assert r["balanced"] is True
    assert r["totals"]["debit_paise"] == r["totals"]["credit_paise"]


def test_one_sided():
    r = reconcile(frame([
        ["A-R", "C04", "C11", "receivable", 120000, "A"],
        ["B-P", "C05", "C06", "payable", 7000, "B"],
    ]))
    ex = by_ref(r, "exceptions")
    assert ex["A"]["status"] == "one_sided" and "C11 books no payable" in ex["A"]["reason"]
    assert ex["B"]["status"] == "one_sided" and "C06 books no receivable" in ex["B"]["reason"]
    assert r["eliminations"] == []
    assert r["balanced"] is True


def test_dirty_input_does_not_crash():
    r = reconcile(frame([
        # text amounts with ₹ and commas: still match
        ["A-R", "C04", "C11", "receivable", "₹1,20,000", "A"],
        ["A-P", "C11", "C04", "payable", "1,20,000.00", "A"],
        # missing counterparty
        ["B-R", "C01", None, "receivable", 500, "B"],
        ["B-P", "C02", "C01", "payable", 500, "B"],
        # company booking against itself
        ["C-R", "C07", "C07", "receivable", 900, "C"],
        ["C-P", "C07", "C07", "payable", 900, "C"],
        # duplicate entry id
        ["D-R", "C08", "C09", "receivable", 300, "D"],
        ["D-P", "C09", "C08", "payable", 300, "D"],
        ["D-P", "C09", "C08", "payable", 300, "D"],
        # unparseable amount
        ["E-R", "C10", "C12", "receivable", "twelve", "E"],
        ["E-P", "C12", "C10", "payable", 12, "E"],
        # no ref at all
        ["F-R", "C13", "C14", "receivable", 50, None],
    ]))
    ex = by_ref(r, "exceptions")
    assert [e["ref"] for e in r["eliminations"]] == ["A"]
    assert {"B", "C", "D", "E"} <= set(ex)
    assert "no counterparty" in ex["B"]["reason"]
    assert "against itself" in ex["C"]["reason"]
    assert "booked twice" in ex["D"]["reason"]
    assert "not a number" in ex["E"]["reason"]
    assert any("no ref" in x["reason"] for x in r["exceptions"])
    assert r["balanced"] is True


def test_empty_frame():
    r = reconcile(frame([]))
    assert r["pairs"] == [] and r["eliminations"] == [] and r["balanced"] is True


DATA = ROOT / "data" / "standin"


@pytest.mark.skipif(not (DATA / "intercompany.csv").exists(), reason="stand-in data absent")
def test_standin_set_against_labels():
    ic = pd.read_csv(DATA / "intercompany.csv")
    labels = pd.read_csv(DATA / "intercompany_labels.csv")
    r = reconcile(ic)
    ex_refs = {e["ref"] for e in r["exceptions"]}
    expected_mismatch = set(labels.loc[labels.expected == "mismatch", "ref"])
    expected_match = set(labels.loc[labels.expected == "match", "ref"])
    assert expected_mismatch <= ex_refs
    assert not (expected_match & ex_refs)
    assert {e["ref"] for e in r["eliminations"]} == expected_match
    assert r["balanced"] is True
