"""Run the order-to-cash close: parse the bank once, run every leg, combine, summarise.

    uv run python -m ledgeclose.cash.close --pack data/close/<pack> --out out/cash [--snapshot 2027-01-31]

Writes orders.csv, hops.csv, sources.json and summary.json to --out. A leg that fails
is reported in summary["legs"] with its error; the others still run. Bank lines no leg
claimed are classified by ledgeclose.cash.unclaimed (unclaimed.csv, summary["unclaimed_credits"]).
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

import pandas as pd

from . import HOP_COLUMNS, ORDER_COLUMNS, LegResult
from .. import mt940

LEGS = ("gateway", "cod", "store", "returns")  # returns: prepaid returns vs oms/refund (ledgeclose.cash.returns)
DEFAULT_SNAPSHOT = date(2027, 1, 31)


def find_pack(path: str | Path) -> Path:
    """Accept the pack root or a folder that contains it."""
    p = Path(path)
    if (p / "README.md").exists() and (p / "bank").exists():
        return p
    for c in sorted(p.glob("*/")):
        if (c / "bank").exists():
            return c
    raise FileNotFoundError(f"no close pack (with bank/) under {p}")


def load_bank(pack: Path) -> pd.DataFrame:
    folder = pack / "bank"
    stmts = mt940.parse_dir(folder) if folder.exists() else []
    df = pd.DataFrame(list(mt940.rows(stmts)))
    if len(df):
        df["amount"] = df["amount"].astype(float)
    return df


def _run_leg(name: str, pack: Path, snapshot: date, bank: pd.DataFrame):
    tl = time.perf_counter()
    try:
        mod = importlib.import_module(f"ledgeclose.cash.{name}")
        res: LegResult = mod.reconcile(pack, snapshot, bank).check()
        return name, res, {"ok": True, "orders": len(res.orders), "seconds": round(time.perf_counter() - tl, 2), "notes": res.notes}
    except ModuleNotFoundError as e:
        return name, None, {"ok": False, "error": f"not built: {e}"}
    except Exception as e:  # a broken leg must not hide the others
        return name, None, {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]}


def run(pack: str | Path, out: str | Path, snapshot: date = DEFAULT_SNAPSHOT, legs: tuple[str, ...] = LEGS,
        unclaimed_budget_usd: float | None = None) -> dict:
    t0 = time.perf_counter()
    pack, out = find_pack(pack), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tb = time.perf_counter()
    bank = load_bank(pack)
    bank_s = time.perf_counter() - tb
    orders, hops, sources, legs_meta = [], [], [], {}
    claimed: set[tuple[str, int]] = set()

    # legs are independent: run each in its own process (the heavy pandas work holds the GIL, so threads do not help)
    with ProcessPoolExecutor(max_workers=len(legs)) as ex:
        results = list(ex.map(_run_leg, legs, [pack] * len(legs), [snapshot] * len(legs), [bank] * len(legs)))
    for name, res, meta in results:
        legs_meta[name] = meta
        if res is not None:
            orders.append(res.orders[ORDER_COLUMNS])
            hops.append(res.hops[HOP_COLUMNS])
            sources += [{**s, "leg": name} for s in res.sources]
            claimed |= {(str(f), int(n)) for f, n in res.claimed}
    od = pd.concat(orders, ignore_index=True) if orders else pd.DataFrame(columns=ORDER_COLUMNS)
    hd = pd.concat(hops, ignore_index=True) if hops else pd.DataFrame(columns=HOP_COLUMNS)
    od.to_csv(out / "orders.csv", index=False)
    hd.to_csv(out / "hops.csv", index=False)
    (out / "sources.json").write_text(json.dumps(sources, indent=1, default=str))
    summary = summarise(od, sources, snapshot)
    # bank lines no leg claimed: rules, then the small model, checked in code (never changes an order)
    tu = time.perf_counter()
    try:
        from . import unclaimed
        if unclaimed_budget_usd is None:
            unclaimed_budget_usd = float(os.environ.get("LEDGECLOSE_UNCLAIMED_BUDGET_USD", unclaimed.DEFAULT_BUDGET_USD))
        summary.update(unclaimed.run(bank, claimed, pack, out, snapshot, unclaimed_budget_usd))
        failed = [n for n, m in legs_meta.items() if not m.get("ok")]
        if failed:
            summary["unclaimed_credits"]["note"] = f"legs failed ({', '.join(failed)}): their bank lines count as unclaimed"
    except Exception as e:  # the close must still write its summary
        summary["unclaimed_credits"] = {"error": f"{type(e).__name__}: {e}"}
    summary["unclaimed_seconds"] = round(time.perf_counter() - tu, 2)
    summary.update(pack=pack.name, bank_lines=len(bank), bank_seconds=round(bank_s, 2), legs=legs_meta,
                   wall_seconds=round(time.perf_counter() - t0, 2))
    (out / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    return summary


def summarise(od: pd.DataFrame, sources: list[dict], snapshot: date) -> dict:
    def amt(df: pd.DataFrame) -> float:
        return round(float(pd.to_numeric(df["expected"], errors="coerce").fillna(0).sum()), 2)

    by_status = {s: od[od.status == s] for s in ("closed", "pending", "wrong")}
    days = od.groupby("day").status.value_counts().unstack(fill_value=0) if len(od) else pd.DataFrame()
    by_day = []
    for d, r in days.iterrows():
        c, p, w = (int(r.get(k, 0)) for k in ("closed", "pending", "wrong"))
        by_day.append({"date": d, "closed": c, "pending": p, "wrong": w, "state": "closed" if p == 0 and w == 0 else "open"})
    by_channel = []
    for ch, g in od.groupby("channel"):
        by_channel.append({"channel": ch, **{s: int((g.status == s).sum()) for s in ("closed", "pending", "wrong")}, "amount": amt(g)})
    bad = od[od.status != "closed"]
    by_reason = [{"reason": r, "count": int(len(g)), "amount": amt(g), "status": g.status.iloc[0]}
                 for r, g in bad.groupby("reason")]
    by_reason.sort(key=lambda x: -x["count"])
    return {
        "period": {"from": min(od.day) if len(od) else None, "to": max(od.day) if len(od) else None, "snapshot": snapshot.isoformat()},
        "orders": int(len(od)), **{s: int(len(v)) for s, v in by_status.items()},
        "amount": {s: amt(v) for s, v in by_status.items()},
        "by_channel": by_channel, "by_day": by_day, "by_reason": by_reason,
        "by_source": [{k: s.get(k) for k in ("source", "kind", "expected", "received", "matched_pct", "missing_files", "late_files", "duplicates", "leg")} for s in sources],
        "days_closed": sum(1 for d in by_day if d["state"] == "closed"), "days": len(by_day),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", default="data/close")
    ap.add_argument("--out", default="out/cash")
    ap.add_argument("--snapshot", default=DEFAULT_SNAPSHOT.isoformat())
    ap.add_argument("--legs", default=",".join(LEGS))
    a = ap.parse_args()
    s = run(a.pack, a.out, date.fromisoformat(a.snapshot), tuple(a.legs.split(",")))
    print(json.dumps({k: s[k] for k in ("orders", "closed", "pending", "wrong", "amount", "days_closed", "days", "legs", "wall_seconds")}, indent=1, default=str))


if __name__ == "__main__":
    main()
