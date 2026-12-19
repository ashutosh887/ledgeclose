"""Load the close data into typed records and a context graph.

Graph nodes: company, vendor, po, grn (goods receipt), invoice, bank_change, ic_entry.
Edges carry the relation (company-ordered->po, vendor-supplies->po, po-received->grn,
invoice-bills->po, vendor-requested->bank_change, company-owes->company for intercompany).
Skills read the neighbourhood of one invoice, never the whole dataset.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import networkx as nx
import pandas as pd

FILES = {"companies": "companies.csv", "vendors": "vendors.csv", "bank_changes": "vendor_bank_changes.csv",
         "pos": "purchase_orders.csv", "grns": "goods_receipts.csv", "invoices": "invoices.csv", "ic": "intercompany.csv",
         "gstr2b": "gstr2b.csv"}  # gstr2b.csv is optional: the GST portal's GSTR-2B (ctin, inum, idt, txval, igst, cgst, sgst, itc_avl)


def num(x) -> float | None:
    """Parse an amount that may arrive as text ('1,20,000.50', '₹ 500', ' 12 '). None if it is not a number."""
    if x is None:
        return None
    s = re.sub(r"[₹,%\s]|INR|Rs\.?", "", str(x), flags=re.I)
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v == v and abs(v) != float("inf") else None


@dataclass
class Close:
    tables: dict[str, pd.DataFrame]
    g: nx.MultiDiGraph = field(default_factory=nx.MultiDiGraph)
    cache: dict = field(default_factory=dict)   # per-close indexes built on first use (GSTR-2B lookup)

    def node(self, kind: str, key: str) -> dict | None:
        n = f"{kind}:{key}"
        return self.g.nodes[n] if key and n in self.g else None

    def neighbours(self, kind: str, key: str, rel: str) -> list[dict]:
        n = f"{kind}:{key}"
        if n not in self.g:
            return []
        out = [self.g.nodes[v] for _, v, d in self.g.out_edges(n, data=True) if d["rel"] == rel]
        out += [self.g.nodes[u] for u, _, d in self.g.in_edges(n, data=True) if d["rel"] == rel]
        return out


ID_COLS = {"company_id", "vendor_id", "po_id", "grn_id", "invoice_id", "counterparty_id", "gstin", "vendor_gstin", "ifsc", "new_ifsc", "ref", "entry_id", "gst_type", "ctin"}
ACCT_COLS = {"bank_account", "new_bank_account"}


def canon(df: pd.DataFrame) -> pd.DataFrame:
    """One spelling per identifier before anything is compared: trim, upper-case ids, GSTIN and IFSC;
    bank accounts to digits only. Amount columns stay text and are parsed by num() where used."""
    df = df.map(lambda s: s.strip() if isinstance(s, str) else s)
    for col in df.columns:
        if col in ID_COLS:
            df[col] = df[col].str.upper()
        elif col in ACCT_COLS:
            df[col] = df[col].str.replace(r"\D", "", regex=True)
    return df


def load(data: Path) -> Close:
    t = {}
    for k, f in FILES.items():
        p = data / f
        t[k] = canon(pd.read_csv(p, dtype=str, keep_default_na=False)) if p.exists() and p.stat().st_size > 0 else pd.DataFrame()
    c = Close(t)
    g = c.g
    for r in t["companies"].to_dict("records"):
        g.add_node(f"company:{r['company_id']}", kind="company", **r)
    for r in t["vendors"].to_dict("records"):
        g.add_node(f"vendor:{r['vendor_id']}", kind="vendor", **r)
    for r in t["pos"].to_dict("records"):
        g.add_node(f"po:{r['po_id']}", kind="po", **r)
        g.add_edge(f"company:{r['company_id']}", f"po:{r['po_id']}", rel="ordered")
        g.add_edge(f"vendor:{r['vendor_id']}", f"po:{r['po_id']}", rel="supplies")
    for r in t["grns"].to_dict("records"):
        g.add_node(f"grn:{r['grn_id']}", kind="grn", **r)
        g.add_edge(f"po:{r['po_id']}", f"grn:{r['grn_id']}", rel="received")
    for i, r in enumerate(t["bank_changes"].to_dict("records")):
        g.add_node(f"bank_change:{i}", kind="bank_change", **r)
        g.add_edge(f"vendor:{r['vendor_id']}", f"bank_change:{i}", rel="requested")
    for r in t["invoices"].to_dict("records"):
        g.add_node(f"invoice:{r['invoice_id']}", kind="invoice", **r)
        if r.get("po_id"):
            g.add_edge(f"invoice:{r['invoice_id']}", f"po:{r['po_id']}", rel="bills")
        g.add_edge(f"vendor:{r.get('vendor_id', '')}", f"invoice:{r['invoice_id']}", rel="issued")
    for r in t["ic"].to_dict("records"):
        g.add_edge(f"company:{r.get('company_id', '')}", f"company:{r.get('counterparty_id', '')}", rel="intercompany", **r)
    return c
