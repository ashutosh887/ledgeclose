"""Persistent memory across runs (SQLite).

What the agent remembers between closes:
- every payment it released (vendor, normalised invoice number, PO, total, account, run): a bill paid
  last quarter that comes back under a new invoice id is held as a duplicate, and re-running the same
  batch never pays an invoice twice (idempotent pay);
- every bank account a vendor has actually been paid to, with first and last use;
- every human override, so the next run's report shows the history of that vendor;
- each run's hold rate, median amount and account-drift share, for the drift breaker (drift.py).
Opt-in with --memory <path>; evals use a fresh memory so they are repeatable.
open_memory("ddb://<table>") selects the DynamoDB backend (memory_ddb.DynamoMemory), same interface.
"""
from __future__ import annotations

import json
import os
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
create table if not exists runs (run_id text primary key, at text, stats text);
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

    def record_payment(self, inv: dict, total: float, bank_account: str, run_id: str) -> bool:
        """Record a released payment. False if this invoice was already recorded."""
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        cur = self.db.execute("insert or ignore into payments values (?,?,?,?,?,?,?,?)",
                        (inv["invoice_id"], inv["vendor_id"], norm_no(inv.get("invoice_no", "")), inv.get("po_id", ""), total, bank_account, run_id, now))
        self.db.execute("insert into vendor_accounts values (?,?,?,?,1) on conflict(vendor_id, bank_account) do update set last_paid=excluded.last_paid, times=times+1",
                        (inv["vendor_id"], bank_account, now, now))
        return cur.rowcount == 1

    def release_payment(self, invoice_id: str, run_id: str) -> bool:
        """Undo a claim made by record_payment in this run, when the pay itself then failed."""
        r = self.db.execute("select vendor_id, bank_account from payments where invoice_id=? and run_id=?", (invoice_id, run_id)).fetchone()
        if not r:
            return False
        self.db.execute("delete from payments where invoice_id=? and run_id=?", (invoice_id, run_id))
        self.db.execute("update vendor_accounts set times=times-1 where vendor_id=? and bank_account=?", r)
        return True

    def record_override(self, invoice_id: str, vendor_id: str, label: str, problem: str, by: str) -> None:
        self.db.execute("insert into overrides values (?,?,?,?,?,?)", (invoice_id, vendor_id, label, problem, by, time.strftime("%Y-%m-%dT%H:%M:%S")))
        self.db.commit()

    def record_run(self, run_id: str, stats: dict) -> None:
        """Per-run figures the drift breaker compares the next run against."""
        self.db.execute("insert or replace into runs values (?,?,?)", (run_id, time.strftime("%Y-%m-%dT%H:%M:%S"), json.dumps(stats)))

    def run_history(self, limit: int = 10) -> list[dict]:
        rows = self.db.execute("select stats from runs order by at desc, rowid desc limit ?", (limit,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def commit(self) -> None:
        self.db.commit()

    def close(self) -> None:
        self.db.commit()
        self.db.close()


def _ddb_table(spec: str) -> str:
    table = spec[len("ddb://"):].strip("/") if spec.startswith("ddb://") else ""
    if not table:
        table = os.environ.get("LEDGECLOSE_MEMORY_TABLE", "").strip()
    if not table:
        try:
            raw = os.environ.get("LEDGECLOSE_AWS_RESOURCES", "").strip()
            res = json.loads(raw) if raw else json.loads((Path(__file__).resolve().parent.parent / "out" / "aws_resources.json").read_text())
            table = (res or {}).get("memory_table", "")
        except Exception:
            table = ""
    if not table:
        raise ValueError("ddb memory: no table (use ddb://<table>, LEDGECLOSE_MEMORY_TABLE or memory_table in out/aws_resources.json)")
    return table


def open_memory(spec: Path | str | None = None):
    """None -> fresh in-memory SQLite (repeatable evals); "ddb://<table>" or "ddb" -> DynamoDB; any other value -> SQLite file.

    "ddb://" or "ddb" with no table name reads LEDGECLOSE_MEMORY_TABLE, then memory_table in out/aws_resources.json.
    The DynamoDB backend never falls back to a fresh memory: that would let a re-run pay twice.
    """
    if spec is None or spec == "":
        return Memory()
    s = str(spec)
    if s == "ddb" or s.startswith("ddb://"):
        if os.environ.get("LEDGECLOSE_OFFLINE", "").strip().lower() in {"1", "true", "yes"}:
            raise RuntimeError("ddb memory requested but LEDGECLOSE_OFFLINE is set; use a SQLite path offline")
        from .memory_ddb import DynamoMemory

        return DynamoMemory(_ddb_table(s))
    return Memory(spec)
