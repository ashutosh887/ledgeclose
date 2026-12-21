"""Planted-fault eval for the order-to-cash close.

The order-to-cash pack has no labels, so we make some: copy the pack (the two large feeds,
sales_report and oms, are linked, not copied, and never changed), plant known faults
in the small feeds, run the close on both packs and check that

  - every planted fault turns its order 'wrong' (or the right reason fires), and
  - no order that was not touched changes status (false alarms).

    uv run python eval/cash_faults.py --pack data/close --work out/cash_faults [--seed 7] [--per-type 10]

Faults (all general, chosen at random with a fixed seed, never by looking at results):
  settlement_amount   a gateway settlement's gross is raised by 7-15%
  settlement_dup      a gateway settlement row is repeated in a later file
  fee_inflated        a gateway fee is raised to 3x the contract
  bank_credit_removed a gateway settlement credit line is deleted from the bank statement
  cod_short           a COD remittance amount is cut by 10-30%
  return_not_refunded a returned prepaid item's refund rows are deleted from oms/refund: the order must
                      show reason return_not_refunded (status pending: the pack gives no refund deadline)
  over_refund         a completed refund on a returned item is raised to 1.5-2x the item's sale
  refund_without_return a completed refund is added for a sold prepaid item that was never returned
Each planted fault is written to labels.csv with the order id(s) it should affect and what must fire
(expect: "wrong", or a reason code that must appear on the order).
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledgeclose.cash import close as cash_close  # noqa: E402

LINKED = ("sales_report", "oms", "cogs")
COPIED_INSIDE_LINKED = {"oms": ("refund",)}  # small feeds inside a linked folder that faults are planted in


def make_copy(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    for p in src.iterdir():
        if p.name in COPIED_INSIDE_LINKED:
            (dst / p.name).mkdir()
            for c in p.iterdir():
                if c.name in COPIED_INSIDE_LINKED[p.name]:
                    shutil.copytree(c, dst / p.name / c.name)
                else:
                    (dst / p.name / c.name).symlink_to(c.resolve(), target_is_directory=c.is_dir())
        elif p.name in LINKED:
            (dst / p.name).symlink_to(p.resolve(), target_is_directory=True)
        elif p.is_dir():
            shutil.copytree(p, dst / p.name)
        else:
            shutil.copy2(p, dst / p.name)


def _pick_csv(folder: Path, rng: random.Random, pattern: str) -> list[Path]:
    files = sorted(folder.glob(pattern))
    rng.shuffle(files)
    return files


def plant_razorpay(pack: Path, rng: random.Random, n: int) -> list[dict]:
    """Settlement amount up, duplicate row, fee inflated: on razorpay payment rows."""
    labels = []
    files = _pick_csv(pack / "pg" / "razorpay", rng, "Razorpay_Settlement_*.csv")
    kinds = ["settlement_amount"] * n + ["settlement_dup"] * n + ["fee_inflated"] * n
    used: set[str] = set()
    fi = 0
    for kind in kinds:
        for _ in range(len(files)):
            f = files[fi % len(files)]
            fi += 1
            df = pd.read_csv(f, dtype=str, keep_default_na=False)
            pay = df[(df.transaction_entity == "payment") & (df.order_id != "") & (~df.order_id.isin(used))]
            if not len(pay):
                continue
            i = rng.choice(list(pay.index))
            oid = df.at[i, "order_id"]
            used.add(oid)
            if kind == "settlement_amount":
                amt = float(df.at[i, "amount"])
                df.at[i, "amount"] = f"{amt * (1 + rng.uniform(0.07, 0.15)):.2f}"
            elif kind == "fee_inflated":
                fee = float(df.at[i, "fee (exclusive tax)"] or 0) or float(df.at[i, "amount"]) * 0.02
                df.at[i, "fee (exclusive tax)"] = f"{fee * 3:.2f}"
                df.at[i, "tax"] = f"{fee * 3 * 0.18:.2f}"
            elif kind == "settlement_dup":
                later = files[(fi + 3) % len(files)]
                ld = pd.read_csv(later, dtype=str, keep_default_na=False)
                ld = pd.concat([ld, df.loc[[i]]], ignore_index=True)
                ld.to_csv(later, index=False)
            df.to_csv(f, index=False)
            labels.append({"fault": kind, "order_id": oid, "file": str(f.relative_to(pack))})
            break
    return labels


def plant_bank_removed(pack: Path, rng: random.Random, n: int) -> list[dict]:
    """Delete gateway settlement credits (:61: + its :86:) from MT940 files; label every order in that settlement."""
    labels = []
    rz = pd.concat([pd.read_csv(f, dtype=str, keep_default_na=False) for f in sorted((pack / "pg" / "razorpay").glob("Razorpay_Settlement_*.csv"))], ignore_index=True)
    utrs = rz[(rz.settlement_utr != "") & (rz.transaction_entity == "payment")].groupby("settlement_utr").order_id.apply(list).to_dict()
    files = sorted((pack / "bank" / "mt940").iterdir())
    cand = list(utrs)
    rng.shuffle(cand)
    for utr in cand:
        if len(labels) >= n:
            break
        for f in files:
            text = f.read_text(errors="replace")
            if utr not in text:
                continue
            lines = text.splitlines(keepends=True)
            out, skip, hit = [], False, False
            for ln in lines:
                if ln.startswith(":61:") and utr in ln and not hit:
                    skip, hit = True, True
                    continue
                if skip and (ln.startswith(":61:") or ln.startswith(":62")):
                    skip = False
                if not skip:
                    out.append(ln)
            if hit:
                f.write_text("".join(out))
                for oid in utrs[utr]:
                    labels.append({"fault": "bank_credit_removed", "order_id": oid, "file": str(f.relative_to(pack)), "utr": utr})
                break
    return labels


def plant_cod_short(pack: Path, rng: random.Random, n: int) -> list[dict]:
    labels = []
    files = _pick_csv(pack / "cod" / "shadowfax", rng, "remittance_*.csv")
    for f in files:
        if len(labels) >= n:
            break
        df = pd.read_csv(f, dtype=str, keep_default_na=False)
        rows = df[(df["COD Amount"] != "") & (df["client_order_id"] != "")]
        if not len(rows):
            continue
        i = rng.choice(list(rows.index))
        df.at[i, "COD Amount"] = f"{float(df.at[i, 'COD Amount']) * rng.uniform(0.7, 0.9):.2f}"
        df.to_csv(f, index=False)
        labels.append({"fault": "cod_short", "order_id": df.at[i, "client_order_id"], "file": str(f.relative_to(pack))})
    return labels


def plant_returns(pack: Path, rng: random.Random, n: int) -> list[dict]:
    """Return and refund faults in the copied oms/refund feed; sales_report stays linked and unchanged."""
    from ledgeclose.cash import returns

    lines = returns.load_lines(pack)
    lines["sale_order_item_code"] = lines["sale_order_item_code"].astype(str).str.strip()
    rem = lines["remark"].str.lower()
    ret_items = set(lines.loc[rem.isin(["rto", "reverse"]), "sale_order_item_code"])
    files = sorted((pack / "oms" / "refund").glob("*/*.csv"))
    frames = {f: pd.read_csv(f, dtype=str, keep_default_na=False) for f in files}
    allr = pd.concat([d.assign(_f=str(f)) for f, d in frames.items()], ignore_index=True)
    refunded = set(allr["item_uw_item_id"].str.strip())
    ret_lines = lines[rem.isin(["rto", "reverse"])]
    # orders with an item already returned and not refunded would carry the reason before planting
    open_orders = set(ret_lines.loc[~ret_lines["sale_order_item_code"].isin(refunded), "display_order_code"].astype(str))
    done = allr[allr["refund_event_type"].isin(["REFUND_COMPLETED", "FRANCHISE_REFUND_COMPLETED"])]
    per_item = done.groupby("item_uw_item_id").size()
    single = done[done["item_uw_item_id"].isin(per_item[per_item == 1].index) & done["item_uw_item_id"].isin(ret_items)
                  & ~done["order_id"].isin(open_orders)]
    single_orders = single.groupby("order_id").item_uw_item_id.apply(list)
    cand = sorted(single_orders.index)
    rng.shuffle(cand)
    labels, used = [], set()

    def edit(order_id: str, fn) -> str:
        for f, d in frames.items():
            m = d["order_id"].eq(order_id)
            if m.any():
                frames[f] = fn(d, m)
                return str(f.relative_to(pack))
        return ""

    for oid in cand[:n]:  # delete every refund row of the order: its returned items now have no refund
        used.add(oid)
        f = ""
        for ff, d in list(frames.items()):
            m = d["order_id"].eq(oid)
            if m.any():
                frames[ff] = d[~m]
                f = str(ff.relative_to(pack))
        labels.append({"fault": "return_not_refunded", "order_id": oid, "file": f, "expect": "return_not_refunded"})
    for oid in cand[n:]:
        if len([x for x in labels if x["fault"] == "over_refund"]) >= n:
            break
        if oid in used:
            continue
        used.add(oid)
        item = single_orders[oid][0]
        sale_amt = pd.to_numeric(lines.loc[(lines["sale_order_item_code"] == item) & rem.eq("sale"), "grand_total"], errors="coerce").max()
        if not sale_amt or pd.isna(sale_amt) or sale_amt <= 10:
            continue
        k = rng.uniform(1.5, 2.0)

        def bump(d, m, item=item, k=k, sale_amt=sale_amt):
            d = d.copy()
            hit = m & d["item_uw_item_id"].str.strip().eq(item) & d["refund_event_type"].isin(["REFUND_COMPLETED", "FRANCHISE_REFUND_COMPLETED"])
            for c in ("item_refund_amount", "refund_amount"):
                if c in d.columns:
                    d.loc[hit, c] = f"{sale_amt * k:.2f}"
            return d
        labels.append({"fault": "over_refund", "order_id": oid, "file": edit(oid, bump), "expect": "wrong"})
    # a completed refund for a sold prepaid item never returned: new ids, so no other order is touched
    sold = lines[rem.eq("sale") & ~lines["sale_order_item_code"].isin(ret_items | refunded)
                 & ~lines["display_order_code"].astype(str).isin(used)]
    sold = sold[pd.to_numeric(sold["grand_total"], errors="coerce") > 10]
    picks = sold.sample(n=min(n, len(sold)), random_state=rng.randint(0, 10**6)) if len(sold) else sold
    donor = done.iloc[0] if len(done) else None
    for i, (_, r) in enumerate(picks.iterrows()):
        if donor is None:
            break
        f = Path(donor["_f"])
        row = {c: donor.get(c, "") for c in frames[f].columns}
        amt = f"{float(r['grand_total']):.2f}"
        row.update({"order_id": str(r["display_order_code"]), "item_uw_item_id": r["sale_order_item_code"],
                    "refund_request_id": f"9{i:010d}", "refund_id": f"RFPLANT{i:011d}", "pg_txn_id": f"PGRPLANT{i:011d}",
                    "pg_merchant_txn_id": f"MRPGRPLANT{i:011d}", "pg_bank_reference": f"RRNPLANT{i:07d}",
                    "item_refund_amount": amt, "refund_amount": amt, "identifier_value": f"9{i:08d}"})
        frames[f] = pd.concat([frames[f], pd.DataFrame([row])], ignore_index=True)
        labels.append({"fault": "refund_without_return", "order_id": str(r["display_order_code"]),
                       "file": str(f.relative_to(pack)), "expect": "wrong"})
    for f, d in frames.items():
        d.to_csv(f, index=False)
    return labels


def score(base: pd.DataFrame, planted: pd.DataFrame, labels: pd.DataFrame, hops: pd.DataFrame | None = None) -> dict:
    def worst(df: pd.DataFrame) -> pd.Series:
        rank = {"closed": 0, "pending": 1, "wrong": 2}
        return df.assign(r=df.status.map(rank)).groupby("order_id").r.max()

    b, p = worst(base), worst(planted)
    lab = set(labels.order_id.astype(str))
    out = {"planted_orders": len(lab), "by_fault": {}}
    def reasons(df: pd.DataFrame) -> dict[str, set[str]]:
        r = df.assign(rs=df["reasons"].fillna("").astype(str)).groupby("order_id").rs.apply(lambda x: set(";".join(x).split(";")))
        return r.to_dict()

    br, pr = reasons(base), reasons(planted)
    if "expect" not in labels.columns:
        labels = labels.assign(expect="wrong")
    labels = labels.assign(expect=labels["expect"].fillna("wrong").replace("", "wrong"))
    for fault, g in labels.groupby("fault"):
        ids = set(g.order_id.astype(str))
        expect = g["expect"].iloc[0]
        if expect == "wrong":
            caught = sum(1 for i in ids if p.get(i, -1) == 2)
            in_base_wrong = sum(1 for i in ids if b.get(i, -1) == 2)
        else:  # a reason that must fire (e.g. return_not_refunded, which is pending by design)
            caught = sum(1 for i in ids if expect in pr.get(i, set()))
            in_base_wrong = sum(1 for i in ids if expect in br.get(i, set()))
        out["by_fault"][fault] = {"planted": len(ids), "expect": expect, "caught": caught, "already_wrong_before": in_base_wrong,
                                  "not_in_close": sum(1 for i in ids if i not in p.index)}
    untouched = [i for i in b.index if i not in lab]
    changed = [i for i in untouched if p.get(i, b[i]) != b[i]]
    # an order that shares a planted file (same settlement / remittance batch) can rightly change: its batch total no
    # longer equals the bank credit. Those are batch neighbours; anything else that changes is a false alarm.
    def fkey(f: str) -> str:
        # partitioned feeds name every file data-000000000000.csv: keep the feed and partition in the key
        parts = str(f).split("/")
        return "/".join(parts[-3:]) if parts[-1].startswith("data-") else parts[-1]

    planted_files = {fkey(f) for f in labels.get("file", pd.Series(dtype=str)).dropna() if f}
    near: set[str] = set()
    if hops is not None and len(hops) and planted_files:
        hf = hops.assign(fname=hops["file"].astype(str).map(fkey))
        near = set(hf[hf.fname.isin(planted_files)].order_id.astype(str))
    nb = [i for i in changed if i in near]
    fa = [i for i in changed if i not in near]
    out["untouched_orders"] = len(untouched)
    out["batch_neighbours_flagged"] = len(nb)
    out["false_alarms"] = len(fa)
    out["false_alarm_examples"] = fa[:10]
    tot = sum(v["planted"] for v in out["by_fault"].values())
    out["recall"] = round(sum(v["caught"] for v in out["by_fault"].values()) / tot, 4) if tot else None
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", default="data/close")
    ap.add_argument("--work", default="out/cash_faults")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--per-type", type=int, default=10)
    ap.add_argument("--legs", default=",".join(cash_close.LEGS))
    a = ap.parse_args()
    t0 = time.perf_counter()
    src = cash_close.find_pack(a.pack)
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    legs = tuple(a.legs.split(","))
    base_out = work / "base"
    cash_close.run(src, base_out, legs=legs)
    mp = work / "pack"
    make_copy(src, mp)
    rng = random.Random(a.seed)
    labels = plant_razorpay(mp, rng, a.per_type) + plant_bank_removed(mp, rng, max(1, a.per_type // 3)) + plant_cod_short(mp, rng, a.per_type)
    if "returns" in legs:
        labels += plant_returns(mp, rng, a.per_type)
    lab = pd.DataFrame(labels)
    lab.to_csv(work / "labels.csv", index=False)
    cash_close.run(mp, work / "planted", legs=legs)
    res = score(pd.read_csv(base_out / "orders.csv", dtype={"order_id": str}),
                pd.read_csv(work / "planted" / "orders.csv", dtype={"order_id": str}), lab,
                pd.read_csv(work / "planted" / "hops.csv", dtype={"order_id": str}, usecols=["order_id", "file"]))
    res["seconds"] = round(time.perf_counter() - t0, 1)
    (work / "score.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
