"""MT940 bank statement parser.

Turns SWIFT MT940 statements into one row per :61: statement line. Handles the
two layouts seen in bank feeds:

* one statement per file, LF line ends, ``:61:`` marks written as ``CR``/``DR``
  (``C``/``D`` followed by a funds code), and
* several statements per file (``{1:..}{2:..}{3:..}{4:`` ... ``-}{5:..}`` blocks
  back to back, ``:60M:``/``:62M:`` intermediate balances), CRLF line ends,
  ``:61:`` marks written as ``C``/``D``.

Tags read: :20: :25: :28C: :60F:/:60M: :61: :86: :62F:/:62M:. Lines that do not
start with a tag continue the previous tag (a ``:61:`` continuation is the
supplementary details sub-field, an ``:86:`` continuation is more narration).

Nothing is de-duplicated: a repeated line in the feed is a repeated row here,
with its line number, so the reconciliation decides what a duplicate is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Iterator

COLUMNS = [
    "statement_id",
    "account",
    "statement_number",
    "value_date",
    "entry_date",
    "debit_credit",
    "dc_mark",
    "amount",
    "currency",
    "transaction_type",
    "reference",
    "bank_reference",
    "supplementary",
    "narration",
    "source_file",
    "line_no",
]

_TAG = re.compile(r"^:(\d{2}[A-Z]?):(.*)$")
_BAL = re.compile(r"^(?P<mark>[CD])(?P<date>\d{6})(?P<ccy>[A-Z]{3})(?P<amount>[\d,.]+)$")
_LINE61 = re.compile(
    r"^(?P<value>\d{6})"
    r"(?P<entry>\d{4})?"
    r"(?P<mark>RC|RD|C|D)"
    r"(?P<funds>[A-Z])?"
    r"(?P<amount>\d[\d,]*(?:[.,]\d*)?)"
    r"(?P<ttype>[NSF][A-Z0-9]{3})"
    r"(?P<ref>.*?)"
    r"(?://(?P<bankref>.*))?$"
)


class MT940Error(ValueError):
    pass


def _amount(s: str) -> Decimal:
    s = s.strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    if s.endswith("."):
        s += "0"
    return Decimal(s)


def _yymmdd(s: str) -> date:
    return date(2000 + int(s[:2]), int(s[2:4]), int(s[4:6]))


def _entry_date(value: date, mmdd: str) -> date:
    """Entry date carries no year: take the one closest to the value date."""
    m, d = int(mmdd[:2]), int(mmdd[2:])
    best = None
    for y in (value.year - 1, value.year, value.year + 1):
        try:
            cand = date(y, m, d)
        except ValueError:
            continue
        if best is None or abs((cand - value).days) < abs((best - value).days):
            best = cand
    if best is None:
        raise MT940Error(f"bad entry date {mmdd}")
    return best


@dataclass
class Balance:
    mark: str
    date: date
    currency: str
    amount: Decimal

    @property
    def signed(self) -> Decimal:
        return self.amount if self.mark == "C" else -self.amount


@dataclass
class Statement:
    source_file: str
    reference: str = ""          # :20:
    account: str = ""            # :25:
    number: str = ""             # :28C:
    opening: Balance | None = None
    closing: Balance | None = None
    lines: list[dict] = field(default_factory=list)

    @property
    def statement_id(self) -> str:
        return f"{self.reference}/{self.number}"

    def balance_ok(self) -> bool | None:
        """Opening + credits - debits == closing, or None when a balance is missing."""
        if not (self.opening and self.closing):
            return None
        net = sum((ln["amount"] if ln["debit_credit"] == "C" else -ln["amount"] for ln in self.lines), Decimal(0))
        return self.opening.signed + net == self.closing.signed


def _parse_balance(v: str) -> Balance:
    m = _BAL.match(v.strip())
    if not m:
        raise MT940Error(f"bad balance {v!r}")
    return Balance(m["mark"], _yymmdd(m["date"]), m["ccy"], _amount(m["amount"]))


def _parse_61(v: str, cont: list[str]) -> dict:
    m = _LINE61.match(v.strip())
    if not m:
        raise MT940Error(f"bad :61: {v!r}")
    value = _yymmdd(m["value"])
    mark = m["mark"]
    # RC = reversal of a credit (money out), RD = reversal of a debit (money in).
    dc = {"C": "C", "D": "D", "RC": "D", "RD": "C"}[mark]
    return {
        "value_date": value,
        "entry_date": _entry_date(value, m["entry"]) if m["entry"] else value,
        "debit_credit": dc,
        "dc_mark": mark + (m["funds"] or ""),
        "amount": _amount(m["amount"]),
        "transaction_type": m["ttype"],
        "reference": m["ref"].strip(),
        "bank_reference": (m["bankref"] or "").strip(),
        "supplementary": " ".join(c.strip() for c in cont if c.strip()),
    }


def _blocks(text: str) -> Iterator[list[tuple[int, str]]]:
    """Yield the body lines (with 1-based line numbers) of each {4: ... -} block."""
    cur: list[tuple[int, str]] | None = None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip("\r\n")
        if line.startswith("-}") or line.strip() == "-":
            if cur is not None:
                yield cur
            cur = None
            if "{4:" in line:
                cur = []
            continue
        if "{4:" in line:
            if cur:
                yield cur
            cur = []
            rest = line.split("{4:", 1)[1].strip()
            if rest:
                cur.append((n, rest))
            continue
        if cur is None:
            # Statements without a SWIFT header: start at the first tag.
            if _TAG.match(line):
                cur = []
            else:
                continue
        cur.append((n, line))
    if cur:
        yield cur


def parse_text(text: str, source_file: str = "") -> list[Statement]:
    statements: list[Statement] = []
    for body in _blocks(text):
        # Group into (tag, first line number, [value lines]).
        fields: list[tuple[str, int, list[str]]] = []
        for n, line in body:
            m = _TAG.match(line)
            if m:
                fields.append((m[1], n, [m[2]]))
            elif fields:
                fields[-1][2].append(line)
        st = Statement(source_file=source_file)
        pending: dict | None = None
        for tag, n, vals in fields:
            head = vals[0].strip()
            if tag == "20":
                st.reference = head
            elif tag == "25":
                st.account = head
            elif tag == "28C":
                st.number = head
            elif tag in ("60F", "60M"):
                st.opening = _parse_balance(head)
            elif tag in ("62F", "62M"):
                st.closing = _parse_balance(head)
            elif tag == "61":
                pending = _parse_61(head, vals[1:])
                pending["line_no"] = n
                pending["narration"] = ""
                st.lines.append(pending)
            elif tag == "86" and pending is not None:
                pending["narration"] = " ".join(v.strip() for v in vals if v.strip())
        if st.reference or st.lines:
            ccy = (st.opening or st.closing).currency if (st.opening or st.closing) else ""
            for ln in st.lines:
                ln.update(
                    statement_id=st.statement_id,
                    account=st.account,
                    statement_number=st.number,
                    currency=ccy,
                    source_file=source_file,
                )
            statements.append(st)
    return statements


def parse_file(path: str | Path, source_name: str | None = None) -> list[Statement]:
    p = Path(path)
    text = p.read_bytes().decode("utf-8", errors="replace")
    return parse_text(text, source_name or p.name)


def rows(statements: Iterable[Statement]) -> Iterator[dict]:
    for st in statements:
        for ln in st.lines:
            yield {k: ln.get(k, "") for k in COLUMNS}


def parse_dir(folder: str | Path, patterns: tuple[str, ...] = ("*.TXT", "*.txt", "*.swt1", "*.sta", "*.940")) -> list[Statement]:
    folder = Path(folder)
    seen: set[Path] = set()
    out: list[Statement] = []
    for pat in patterns:
        for p in sorted(folder.rglob(pat)):
            if p in seen:
                continue
            seen.add(p)
            out.extend(parse_file(p, str(p.relative_to(folder))))
    return out
