"""Persistent memory across runs (SQLite).

What the agent remembers between closes:
- every payment it released (vendor, normalised invoice number, PO, total, account, run): a bill paid
  last quarter that comes back under a new invoice id is held as a duplicate, and re-running the same
  batch never pays an invoice twice (idempotent pay);
- every bank account a vendor has actually been paid to, with first and last use;
- every human override, so the next run's report shows the history of that vendor.
Opt-in with --memory <path>; evals use a fresh memory so they are repeatable.
"""
from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

SCHEMA = """
create table if not exists payments (invoice_id text primary key, vendor_id text, norm_no text, po_id text,
  total real, bank_account text, run_id text, paid_at text);
create index if not exists payments_no on payments(vendor_id, norm_no);
create index if not exists payments_po on payments(vendor_id, po_id, total);
create table if not exists vendor_accounts (vendor_id text, bank_account text, first_paid text, last_paid text, times int,
  primary key (vendor_id, bank_account));
create table if not exists overrides (invoice_id text, vendor_id text, label text, problem text, by text, at text);
"""


def norm_no(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper()).lstrip("0")


class Memory:
    def __init__(self, path: Path | str = ":memory:") -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)

    def already_paid(self, invoice_id: str) -> dict | None:
        r = self.db.execute("select run_id, total, bank_account, paid_at from payments where invoice_id=?", (invoice_id,)).fetchone()
        return dict(zip(("run_id", "total", "bank_account", "paid_at"), r)) if r else None

    def prior_duplicate(self, inv: dict, total: float) -> dict | None:
        """A different invoice id that bills what was already paid in an earlier run."""
        q = ("select invoice_id, run_id, paid_at from payments where invoice_id<>? and vendor_id=? and "
             "(norm_no=? or (po_id<>'' and po_id=? and abs(total-?)<0.005)) limit 1")
        r = self.db.execute(q, (inv["invoice_id"], inv["vendor_id"], norm_no(inv.get("invoice_no", "")), inv.get("po_id", ""), total)).fetchone()
        return dict(zip(("invoice_id", "run_id", "paid_at"), r)) if r else None

    def has_history(self) -> bool:
        return self.db.execute("select 1 from payments limit 1").fetchone() is not None

    def vendor_history(self, vendor_id: str) -> dict:
        accts = self.db.execute("select bank_account, first_paid, last_paid, times from vendor_accounts where vendor_id=?", (vendor_id,)).fetchall()
        ovr = self.db.execute("select invoice_id, label, problem, by, at from overrides where vendor_id=? order by at desc limit 5", (vendor_id,)).fetchall()
        return {"accounts_paid": [dict(zip(("bank_account", "first_paid", "last_paid", "times"), a)) for a in accts],
                "overrides": [dict(zip(("invoice_id", "label", "problem", "by", "at"), o)) for o in ovr]}

    def record_payment(self, inv: dict, total: float, bank_account: str, run_id: str) -> None:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.db.execute("insert or ignore into payments values (?,?,?,?,?,?,?,?)",
                        (inv["invoice_id"], inv["vendor_id"], norm_no(inv.get("invoice_no", "")), inv.get("po_id", ""), total, bank_account, run_id, now))
        self.db.execute("insert into vendor_accounts values (?,?,?,?,1) on conflict(vendor_id, bank_account) do update set last_paid=excluded.last_paid, times=times+1",
                        (inv["vendor_id"], bank_account, now, now))

    def record_override(self, invoice_id: str, vendor_id: str, label: str, problem: str, by: str) -> None:
        self.db.execute("insert into overrides values (?,?,?,?,?,?)", (invoice_id, vendor_id, label, problem, by, time.strftime("%Y-%m-%dT%H:%M:%S")))
        self.db.commit()

    def commit(self) -> None:
        self.db.commit()
