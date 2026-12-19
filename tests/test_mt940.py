"""MT940 parser on two tiny made-up statements, one per layout."""

from datetime import date
from decimal import Decimal

from ledgeclose import mt940

# Layout A: one statement, LF, CR/DR marks, supplementary line after :61:.
LAYOUT_A = """{1:F01TESTBANKAXXX0000000000}{2:I940TESTBICXXXXN}{4:
:20:ACC123
:25:ACC123
:28C:7/1
:60F:C261230INR1000,00
:61:2612301230CR250,50NTRFSETLREF0001//BR001
SETLREF0001
:86:NEFT Cr-TEST GATEWAY-ACME LTD
:61:2612300102DR100,00NSTONONREF//BR002
NONREF
:86:SWEEP OUT
TO PARENT ACCOUNT
:62F:C261230INR1150,50
-}
"""

# Layout B: two statements in one file, CRLF, C/D marks, :60M:/:62M: and a header block 3.
LAYOUT_B = (
    "{1:F01TESTBANKBXXX.SN..ISN..}{2:I940TESTBANKBXXXN}{3:{108:0001}}{4:\r\n"
    ":20:270105\r\n"
    ":25:ACC999\r\n"
    ":28C:5/1\r\n"
    ":60F:C270105INR500,00\r\n"
    ":61:2701050105C75,25NCOLOTHERS\r\n"
    "CSH/CASH -05/01-STORE 01\r\n"
    ":86:CITY ONE\r\n"
    "CSH/CASH -05/01-STORE 01OTHERS\r\n"
    ":62M:C270105INR575,25\r\n"
    "-}{5:}{1:F01TESTBANKBXXX.SN..ISN..}{2:I940TESTBANKBXXXN}{3:{108:0002}}{4:\r\n"
    ":20:270105\r\n"
    ":25:ACC999\r\n"
    ":28C:5/2\r\n"
    ":60M:C270105INR575,25\r\n"
    ":61:270105D25,25NSTOOTHERS\r\n"
    ":86:CHARGES\r\n"
    ":61:270105RC10,NMSCREV1\r\n"
    ":86:REVERSAL\r\n"
    ":62F:C270105INR540,00\r\n"
    ":64:C270105INR540,00\r\n"
    "-}{5:}\r\n"
)


def test_layout_a_single_statement():
    sts = mt940.parse_text(LAYOUT_A, "a.TXT")
    assert len(sts) == 1
    st = sts[0]
    assert st.statement_id == "ACC123/7/1" and st.account == "ACC123"
    assert st.balance_ok() is True
    r1, r2 = list(mt940.rows(sts))
    assert r1["value_date"] == date(2026, 12, 30) and r1["entry_date"] == date(2026, 12, 30)
    assert r1["debit_credit"] == "C" and r1["dc_mark"] == "CR"
    assert r1["amount"] == Decimal("250.50") and r1["currency"] == "INR"
    assert r1["reference"] == "SETLREF0001" and r1["bank_reference"] == "BR001"
    assert r1["transaction_type"] == "NTRF" and r1["supplementary"] == "SETLREF0001"
    assert r1["narration"] == "NEFT Cr-TEST GATEWAY-ACME LTD"
    assert r1["source_file"] == "a.TXT" and r1["line_no"] == 6
    # Entry date in the next year is resolved across the year end.
    assert r2["entry_date"] == date(2027, 1, 2)
    assert r2["debit_credit"] == "D" and r2["amount"] == Decimal("100.00")
    assert r2["narration"] == "SWEEP OUT TO PARENT ACCOUNT"


def test_layout_b_multi_statement_crlf():
    sts = mt940.parse_text(LAYOUT_B, "b.swt1")
    assert [s.statement_id for s in sts] == ["270105/5/1", "270105/5/2"]
    assert all(s.balance_ok() for s in sts)
    rows = list(mt940.rows(sts))
    assert len(rows) == 3
    a, b, c = rows
    assert a["debit_credit"] == "C" and a["amount"] == Decimal("75.25")
    assert a["reference"] == "OTHERS" and a["supplementary"] == "CSH/CASH -05/01-STORE 01"
    assert a["narration"] == "CITY ONE CSH/CASH -05/01-STORE 01OTHERS"
    assert b["entry_date"] == b["value_date"] == date(2027, 1, 5)  # no entry date given
    assert b["debit_credit"] == "D" and b["bank_reference"] == ""
    # RC = reversal of a credit: money out. "10," is a valid MT940 amount.
    assert c["dc_mark"] == "RC" and c["debit_credit"] == "D" and c["amount"] == Decimal("10")


def test_unbalanced_statement_is_reported():
    broken = LAYOUT_A.replace(":62F:C261230INR1150,50", ":62F:C261230INR1150,00")
    assert mt940.parse_text(broken)[0].balance_ok() is False
