"""Order-to-cash close on an order-to-cash source pack.

For every business day, follow each order from sale to money in the bank and say
what is closed, what is still pending and what is wrong, with the evidence.

Each leg (gateway, cod, store) is a module with

    reconcile(pack: Path, snapshot: date, bank: pandas.DataFrame) -> LegResult

`bank` is the parsed MT940 credit/debit lines (ledgeclose.mt940 rows, one row per
:61: line, with value_date, amount, debit_credit, reference, narration, source_file).

A LegResult holds two DataFrames with the columns below. The combiner
(ledgeclose.cash.close) concatenates the legs, serves them to the UI and scores them.

Statuses
- closed:  every hop present and amounts agree (sale = captured = settled net of fee
           within tolerance = bank credit found for the settlement reference).
- pending: the next piece of evidence is not due yet given the contract cycle
           (T+n working days, bank holidays) and the snapshot date. Pending is a valid
           answer; a forced match is not.
- wrong:   evidence contradicts the sale (amount mismatch, fee above contract,
           duplicate settlement, settled but no bank credit after the cycle, refund
           with no return, settlement with no order, cash short, COD delivered but not
           remitted after the cycle, ...). Reason codes are snake_case.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

ORDER_COLUMNS = [
    "order_id",      # display_order_code / order_id as in sales_report
    "day",           # business day of the sale, ISO yyyy-mm-dd (IST)
    "channel",       # Web | COCO | FOFO (from sales_report nav_channel)
    "leg",           # gateway | cod | store
    "source",        # provider / courier / facility, lower case, e.g. razorpay, bluedart, store-cash
    "status",        # closed | pending | wrong
    "reason",        # '' when closed; snake_case code otherwise (first/primary reason)
    "reasons",       # ';'-joined list of all reason codes
    "expected",      # rupees expected at the bank for this order (sale net of fee where known), float
    "actual",        # rupees evidenced (settled / remitted / deposited) , float or NaN when missing
    "diff",          # actual - expected, float or NaN
    "due_date",      # ISO date the next evidence is due (for pending), '' otherwise
    "detail",        # one plain sentence with the numbers, built in code
]

HOP_COLUMNS = [
    "order_id",
    "stage",         # sale | order | payment | settlement | remittance | cash_pickup | bank
    "source",        # feed name, e.g. sales_report, oms, razorpay, bluedart, cms_pos, hdfc
    "ref",           # the key seen at this hop (txn id, settlement id, UTR, AWB, deposit ref)
    "date",          # ISO date
    "amount",        # rupees, float or NaN
    "status",        # ok | missing | mismatch | pending | duplicate
    "file",          # source file path relative to the pack root
    "detail",        # short note
]

STATUSES = ("closed", "pending", "wrong")


@dataclass
class LegResult:
    leg: str
    orders: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=ORDER_COLUMNS))
    hops: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=HOP_COLUMNS))
    # per source feed: expected / received totals, files present, missing and late files, duplicate rows
    sources: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # bank lines this leg matched to its evidence, as (source_file, line_no) of the MT940 row;
    # the close uses it to find the credits no leg claimed (ledgeclose.cash.unclaimed)
    claimed: list[tuple[str, int]] = field(default_factory=list)

    def check(self) -> "LegResult":
        missing = [c for c in ORDER_COLUMNS if c not in self.orders.columns]
        assert not missing, f"{self.leg} orders missing columns {missing}"
        missing = [c for c in HOP_COLUMNS if c not in self.hops.columns]
        assert not missing, f"{self.leg} hops missing columns {missing}"
        bad = set(self.orders["status"]) - set(STATUSES)
        assert not bad, f"{self.leg} bad statuses {bad}"
        return self
