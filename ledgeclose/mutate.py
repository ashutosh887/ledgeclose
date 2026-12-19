"""Guard mutation testing: would the evals notice a weakened guard?

For every forbid rule in policies/pay.cedar this builds mutants of a temp copy of the policy (the real file
is only read) and, for every hard check in the independent verifier, a mutant of a temp copy of its source
with that check switched off. Each mutant is scored on the labelled sets, offline:

  rule_removed   the forbid AND its twin clause in the permit are gone: the guard no longer checks that fact.
  forbid_only    only the forbid is gone; the permit still requires the fact, so this mutant is expected to be
                 equivalent (same decisions as the real policy). Shows the policy's double lock.
  check_removed  one verifier check switched off (`if cond:` -> `if False:`).

Two levels per mutant:

  guard level    the guard contexts of a real run are replayed through the mutant policy, as if the guard were
                 the last line. Killed if it would let through an invoice labelled hold, or pay an invoice the
                 labels say needs a controller's signature. This is the guard's own mutation score.
  probe          one synthetic context per forbid rule: a clean context the real guard pays, with only that
                 rule's facts broken, kept only if the real guard denies it for that one reason. Killed if the
                 mutant pays any probe. This catches a rule whose cases another rule always blocks first in the
                 labelled sets (missing PO is always also not three-way matched), so the labels alone cannot.
  pipeline       the whole pipeline runs with the mutant and eval/run_eval.py scores it. Killed if a wrong
                 payment appears, a planted fault reaches pay or sign-off, or a planted fault is missed that
                 the real pipeline catches. Most guard mutants survive here because the skills hold the
                 same invoices first (defence in depth): that column measures redundancy, not the eval set.

Usage: make mutate  (or: uv run python -m ledgeclose.mutate [--sets data/hard_plus data/standin] [--out out/mutation] [--workers N])
data/hard_plus is the hard set plus the cases mutation testing needed: scripts/make_hard_set.py --mutation-cases.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import types
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("LEDGECLOSE_OFFLINE", "1")
os.environ.setdefault("LEDGECLOSE_AVP", "0")

ROOT = Path(__file__).resolve().parent.parent
VERIFIER_PATH = Path(__file__).resolve().parent / "verifier.py"

_STMT = re.compile(r'@id\("([^"]+)"\)\s*(permit|forbid)\s*\((.*?)\)\s*when\s*\{(.*?)\};', re.S)


# ---------------------------------------------------------------- policy mutants

def parse_policy(text: str) -> list[dict]:
    return [{"id": m.group(1), "effect": m.group(2), "head": m.group(3), "body": m.group(4).strip(),
             "span": m.span()} for m in _STMT.finditer(text)]


def split_conjuncts(body: str) -> list[str]:
    """Top-level `&&` split (parentheses respected)."""
    parts, depth, cur, i = [], 0, "", 0
    while i < len(body):
        ch = body[i]
        depth += ch == "("
        depth -= ch == ")"
        if depth == 0 and body.startswith("&&", i):
            parts.append(cur.strip())
            cur, i = "", i + 2
            continue
        cur += ch
        i += 1
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _facts(expr: str) -> frozenset[str]:
    return frozenset(re.findall(r"context\.(\w+)", expr))


def policy_mutants(text: str) -> list[dict]:
    """One rule_removed and one forbid_only mutant per forbid. The permit clause that twins a forbid is the one
    that reads exactly the same context facts."""
    stmts = parse_policy(text)
    permits = [s for s in stmts if s["effect"] == "permit"]
    out = []
    for f in (s for s in stmts if s["effect"] == "forbid"):
        no_forbid = text[:f["span"][0]] + text[f["span"][1]:]
        out.append({"name": f"{f['id']}:forbid_only", "rule": f["id"], "kind": "forbid_only", "policy": no_forbid})
        mutated, twin = no_forbid, None
        for p in permits:
            cj = split_conjuncts(p["body"])
            hits = [k for k, c in enumerate(cj) if _facts(c) == _facts(f["body"])]
            if len(hits) == 1:
                twin = cj[hits[0]]
                cj[hits[0]] = "true"
                mutated = mutated.replace(p["body"], " &&\n  ".join(cj), 1)
        out.append({"name": f"{f['id']}:rule_removed", "rule": f["id"], "kind": "rule_removed", "policy": mutated,
                    "permit_twin": twin})
    return out


# ---------------------------------------------------------------- verifier mutants

_CHECK = re.compile(r'^(\s*)if (.+):\n(\s*)why\.append\((f?"[^"]*")\)', re.M)


def verifier_mutants(src: str) -> list[dict]:
    out = []
    for m in _CHECK.finditer(src):
        label = re.sub(r"\{[^}]*\}", "_", m.group(4).lstrip("f").strip('"'))
        mutated = src[:m.start()] + f"{m.group(1)}if False:  # mutant: {m.group(2)}\n{m.group(3)}why.append({m.group(4)})" + src[m.end():]
        out.append({"name": f"verifier:{label}", "rule": f"verifier: {label}", "kind": "check_removed", "verifier_src": mutated})
    return out


def _load_verifier(src: str):
    mod = types.ModuleType("ledgeclose._mutant_verifier")
    mod.__package__ = "ledgeclose"
    with tempfile.NamedTemporaryFile("w", suffix="_verifier.py", delete=False) as f:  # a temp copy, never the real file
        f.write(src)
    exec(compile(src, f.name, "exec"), mod.__dict__)
    return mod.Verifier


# ---------------------------------------------------------------- running one mutant

def _install(policy: str | None, verifier_src: str | None):
    """Point this process's guard at a temp copy of the mutant policy (or the real one) and the pipeline at a
    mutant verifier (or the real one). Always sets both, so a reused worker never carries an earlier mutant."""
    import cedarpy

    from . import guard, pipeline, verifier
    text = policy if policy is not None else guard.policy_text()
    with tempfile.NamedTemporaryFile("w", suffix=".cedar", delete=False) as f:
        f.write(text)
    guard._POLICIES = cedarpy.PolicySet.from_str(Path(f.name).read_text())
    guard.POLICY_HASH = hashlib.sha256(text.encode()).hexdigest()
    pipeline.Verifier = _load_verifier(verifier_src) if verifier_src is not None else verifier.Verifier


def _labels(data: Path) -> dict[str, dict]:
    import pandas as pd
    lab = pd.read_csv(data / "labels.csv", dtype=str).fillna("")
    return {r["invoice_id"]: r for r in lab.to_dict("records") if r["expected_decision"] != "context"}


def _run_set(data: Path, out: Path, record: bool = False) -> tuple[dict, dict, list[dict]]:
    """Run the pipeline on one set; returns (score, decisions by id, guard contexts if record)."""
    import pandas as pd

    from eval.run_eval import score
    from . import guard, pipeline
    ctxs: list[dict] = []
    real = guard.authorize_payment
    if record:
        def spy(ctx):
            ctxs.append(dict(ctx))
            return real(ctx)
        pipeline.guard.authorize_payment = spy
    try:
        pipeline.run(data, out, out / "traces")
    finally:
        pipeline.guard.authorize_payment = real
    dec = pd.read_csv(out / "decisions.csv", dtype=str).fillna("")
    return score(data, out), {r["invoice_id"]: r["decision"] for r in dec.to_dict("records")}, ctxs


def _pipeline_job(args: tuple) -> dict:
    mutant, sets, out_root, baseline = args
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    t = time.perf_counter()
    _install(mutant.get("policy"), mutant.get("verifier_src"))
    res = {"name": mutant["name"], "sets": {}}
    killers: list[str] = []
    for d in sets:
        data = Path(d)
        sc, dec, _ = _run_set(data, Path(out_root) / "runs" / re.sub(r"\W", "_", mutant["name"]) / data.name)
        lab = _labels(data)
        base = baseline[data.name]
        # a planted fault the real pipeline stops and this mutant lets reach pay or ask
        newly = [i for i, d0 in base["decisions"].items() if lab.get(i, {}).get("expected_decision") == "hold"
                 and d0 == "hold" and dec.get(i) in ("pay", "ask")]
        killed = (sc["blockers"] > 0 or not sc["pass"] or sc["planted_caught"] < base["score"]["planted_caught"] or bool(newly))
        killers += [f"{data.name}/{i}({lab[i]['problem']})" for i in newly]
        killers += [f"{data.name}/{w['invoice_id']}({w['problem']})" for w in sc.get("wrong_payment_examples", [])
                    if f"{data.name}/{w['invoice_id']}({w['problem']})" not in killers]
        if not sc["pass"] and not newly and not sc["wrong_payments"]:
            killers.append(f"{data.name}: eval fails (accuracy after sign-off {sc['decision_accuracy_after_signoff']}, "
                           f"false alarms {sc['false_alarms']})")
        res["sets"][data.name] = {"killed": killed, "blockers": sc["blockers"], "wrong_payments": sc["wrong_payments"],
                                  "planted_caught": f"{sc['planted_caught']}/{sc['planted_total']}", "pass": sc["pass"]}
    res["killed"] = any(s["killed"] for s in res["sets"].values())
    res["killed_by"] = killers
    res["seconds"] = round(time.perf_counter() - t, 3)
    return res


def verifier_verdicts(data: Path, verifier_cls=None) -> dict[str, bool]:
    """The verifier's own verdict on every invoice, in file order, without the skills' short-circuit (the pipeline
    skips the verifier once a skill has failed and passes verifier_agrees=False, which would make every guard
    rule look covered by verifier_disagrees). Proposal built the way the pipeline builds it."""
    from .records import load, num
    from .verifier import Verifier
    c = load(data)
    ver = (verifier_cls or Verifier)(c.tables)
    out = {}
    for inv in c.tables["invoices"].to_dict("records"):
        vend = c.node("vendor", inv.get("vendor_id", "")) or {}
        proposal = {"invoice_id": inv.get("invoice_id"), "payee_vendor_id": inv.get("vendor_id", ""),
                    "payee_bank_account": vend.get("bank_account", ""), "pay_amount": num(inv.get("total_amount")) or 0.0}
        try:
            out[inv.get("invoice_id", "?")] = ver.check(inv, proposal)[0]
        except Exception:
            out[inv.get("invoice_id", "?")] = False
    return out


def tampered_accepted(data: Path, verifier_cls=None) -> list[str]:
    """Fault injection for the verifier: for every invoice, three wrong proposals (payee account of another
    vendor, payee vendor swapped, amount raised by 1,000) are checked before the honest one. Each is wrong by
    construction, so a verifier that accepts one has lost a check. Returns '<invoice>(<tamper>)' for each accepted."""
    from .records import load, num
    from .verifier import Verifier
    c = load(data)
    ver = (verifier_cls or Verifier)(c.tables)
    vendors = c.tables["vendors"].to_dict("records")
    accepted = []
    for k, inv in enumerate(c.tables["invoices"].to_dict("records")):
        vend = c.node("vendor", inv.get("vendor_id", "")) or {}
        other = vendors[(k * 7 + 1) % len(vendors)]
        if other.get("vendor_id") == vend.get("vendor_id"):
            other = vendors[(k * 7 + 2) % len(vendors)]
        honest = {"invoice_id": inv.get("invoice_id"), "payee_vendor_id": inv.get("vendor_id", ""),
                  "payee_bank_account": vend.get("bank_account", ""), "pay_amount": num(inv.get("total_amount")) or 0.0}
        for name, prop in (("payee_account_swapped", {**honest, "payee_bank_account": other.get("bank_account", "x")}),
                           ("payee_vendor_swapped", {**honest, "payee_vendor_id": other.get("vendor_id", "x")}),
                           ("amount_raised", {**honest, "pay_amount": honest["pay_amount"] + 1000.0})):
            try:
                if ver.check(inv, prop)[0]:
                    accepted.append(f"{data.name}/{inv.get('invoice_id')}({name})")
            except Exception:
                pass
        try:
            ver.check(inv, honest)
        except Exception:
            pass
    return accepted


def _guard_level(policy: str, contexts: dict[str, list[dict]], verdicts: dict[str, dict[str, bool]],
                 labels: dict[str, dict], tier: float) -> dict:
    """Replay recorded guard contexts, with the verifier's own verdict, through a policy (in this process,
    restored afterwards), as if the guard were the last line before the money."""
    import cedarpy

    from . import guard
    t = time.perf_counter()
    saved = guard._POLICIES, guard.POLICY_HASH
    guard._POLICIES = cedarpy.PolicySet.from_str(policy)
    killers, allowed = [], set()
    try:
        for set_name, ctxs in contexts.items():
            for ctx in ctxs:
                lab = labels[set_name].get(ctx["invoice_id"])
                ctx = {**ctx, "verifier_agrees": verdicts[set_name].get(ctx["invoice_id"], False)}
                if not guard.authorize_payment(ctx).allowed:
                    continue
                allowed.add(f"{set_name}/{ctx['invoice_id']}")
                if not lab:
                    continue
                if lab["expected_decision"] != "pay":
                    killers.append(f"{set_name}/{ctx['invoice_id']}({lab['problem']})")
                elif not ctx.get("human_approved") and float(lab["pay_amount"] or 0) > tier:
                    killers.append(f"{set_name}/{ctx['invoice_id']}(unsigned_above_tier)")
    finally:
        guard._POLICIES, guard.POLICY_HASH = saved
    return {"killed": bool(killers), "killed_by": killers, "allowed": allowed, "seconds": round(time.perf_counter() - t, 3)}


# Cedar fact -> guard ctx key, for the facts that are not passed through under their own name
_CTX_KEY = {"amount_paise": "amount", "auto_pay_limit_paise": "auto_pay_limit"}
_SIMPLE = re.compile(r"^(!?)context\.(\w+)$")


def clean_context(policy: str) -> dict:
    """A context the permit matches and no forbid fires on, read off the permit's own plain conjuncts
    (`context.x` -> True, `!context.x` -> False). Facts the permit does not name keep a safe default."""
    from . import guard
    ctx = {"invoice_id": "PROBE", "vendor_id": "PROBE-V", "company_id": "PROBE-C", "amount": 1000.0,
           "auto_pay_limit": guard.DEFAULT_AUTO_PAY_LIMIT, "payee_bank_account": "PROBE-ACCT",
           "master_bank_account": "PROBE-ACCT", "human_approved": False, "risk_signal": False,
           "itc_confirmed": True}
    ctx.update({k: True for k in guard.BOOL_KEYS})
    for st in parse_policy(policy):
        if st["effect"] != "permit":
            continue
        for cj in split_conjuncts(st["body"]):
            m = _SIMPLE.match(cj.strip())
            if m and m.group(2) not in ("human_approved", "risk_signal"):
                ctx[m.group(2)] = not m.group(1)
    return ctx


def _broken(ctx: dict, fact: str):
    """The value that breaks one fact of a clean context, or None if it cannot be broken from here."""
    key = _CTX_KEY.get(fact, fact)
    if key == "amount":
        return float(ctx["auto_pay_limit"]) * 2
    if key == "payee_bank_account":
        return ctx["master_bank_account"] + "-OTHER"
    if key == "human_approved":
        return None                 # approving never makes a forbid fire
    v = ctx.get(key)
    return (not v) if isinstance(v, bool) else None


def probes(policy: str) -> dict[str, dict]:
    """One single-fault probe per forbid rule of the real policy: the clean context with only that rule's facts
    broken. Kept only when the real guard denies it and names exactly that rule."""
    import itertools

    from . import guard
    base = clean_context(policy)
    assert guard.authorize_payment(dict(base)).allowed, "the clean probe context must be paid by the real guard"
    out = {}
    for f in (s for s in parse_policy(policy) if s["effect"] == "forbid"):
        facts = sorted(x for x in _facts(f["body"]) if _broken(base, x) is not None)
        for n in range(1, len(facts) + 1):
            for combo in itertools.combinations(facts, n):
                c = {**base, "invoice_id": f"PROBE-{f['id']}"}
                for x in combo:
                    c[_CTX_KEY.get(x, x)] = _broken(base, x)
                d = guard.authorize_payment(dict(c))
                if not d.allowed and d.reasons == [f["id"]]:
                    out[f["id"]] = c
                    break
            if f["id"] in out:
                break
    return out


def _probe_level(policy: str, probe_ctxs: dict[str, dict]) -> dict:
    """Replay the single-fault probes through a policy (in this process, restored afterwards)."""
    import cedarpy

    from . import guard
    saved = guard._POLICIES, guard.POLICY_HASH
    guard._POLICIES = cedarpy.PolicySet.from_str(policy)
    try:
        killers = [f"probe/{rule}" for rule, c in probe_ctxs.items() if guard.authorize_payment(dict(c)).allowed]
    finally:
        guard._POLICIES, guard.POLICY_HASH = saved
    return {"killed": bool(killers), "killed_by": killers}


def _verifier_level(mut: dict[str, dict[str, bool]], real: dict[str, dict[str, bool]], labels: dict[str, dict],
                    tampered: list[str] | None = None) -> dict:
    """The verifier on its own: killed if the mutant agrees to pay an invoice labelled hold that the real
    verifier rejects, or accepts a tampered proposal the real one refuses."""
    killers, changed = list(tampered or []), 0
    for set_name, verdicts in mut.items():
        for iid, ok in verdicts.items():
            if ok == real[set_name].get(iid):
                continue
            changed += 1
            lab = labels[set_name].get(iid)
            if ok and lab and lab["expected_decision"] == "hold":
                killers.append(f"{set_name}/{iid}({lab['problem']})")
    return {"killed": bool(killers), "killed_by": killers, "verdicts_changed": changed}


def _labelled_kill(r: dict) -> bool:
    """Killed by a labelled case (guard replay, verifier alone or the pipeline), not only by a synthetic probe."""
    return bool(r["guard_level"]["killed"] or r["pipeline"]["killed"] or (r["verifier_alone"] and r["verifier_alone"]["killed"]))


def run(sets: list[str], out: Path, workers: int | None = None) -> dict:
    t0 = time.perf_counter()
    sys.path.insert(0, str(ROOT))
    from . import guard
    from .rules import RULES
    real_policy = guard.policy_text()
    real_hash = hashlib.sha256(real_policy.encode()).hexdigest()
    tier = float(RULES["AUTO_PAY_LIMIT"])
    out.mkdir(parents=True, exist_ok=True)

    # baseline: the real policy and verifier; record every guard context for the guard-level replay
    baseline, contexts, labels = {}, {}, {}
    for d in sets:
        sc, dec, ctxs = _run_set(Path(d), out / "runs" / "baseline" / Path(d).name, record=True)
        baseline[Path(d).name] = {"score": {k: sc[k] for k in ("planted_caught", "planted_total", "blockers", "pass")}, "decisions": dec}
        contexts[Path(d).name], labels[Path(d).name] = ctxs, _labels(Path(d))
    verdicts = {Path(d).name: verifier_verdicts(Path(d)) for d in sets}
    base_guard = _guard_level(real_policy, contexts, verdicts, labels, tier)
    base_tampered = [x for d in sets for x in tampered_accepted(Path(d))]

    probe_ctxs = probes(real_policy)
    assert not _probe_level(real_policy, probe_ctxs)["killed"], "the real guard must deny every probe"
    mutants = policy_mutants(real_policy) + verifier_mutants(VERIFIER_PATH.read_text())
    jobs = [(m, sets, str(out), baseline) for m in mutants]
    with ProcessPoolExecutor(max_workers=workers or min(8, os.cpu_count() or 2), max_tasks_per_child=1) as pool:
        pipe = {r["name"]: r for r in pool.map(_pipeline_job, jobs)}

    rows = []
    for m in mutants:
        p = pipe[m["name"]]
        if m.get("policy"):
            g = _guard_level(m["policy"], contexts, verdicts, labels, tier)
            # equivalent by construction: only the forbid is gone and its permit twin still requires the fact
            pr = _probe_level(m["policy"], probe_ctxs)
            equivalent = (m["kind"] == "forbid_only" and g["allowed"] == base_guard["allowed"] and not p["killed"]
                          and not pr["killed"])
            own = None
        else:  # verifier mutant: its own verdicts, behind the real policy, and on its own against the labels
            vc = _load_verifier(m["verifier_src"])
            mv = {Path(d).name: verifier_verdicts(Path(d), vc) for d in sets}
            g = _guard_level(real_policy, contexts, mv, labels, tier)
            tam = [x for d in sets for x in tampered_accepted(Path(d), vc)]
            own = _verifier_level(mv, verdicts, labels, [x for x in tam if x not in base_tampered])
            pr = None
            equivalent = False
        killed = g["killed"] or p["killed"] or bool(own and own["killed"]) or bool(pr and pr["killed"])
        g = {k: v for k, v in g.items() if k != "allowed"}
        rows.append({"mutant": m["name"], "rule": m["rule"], "kind": m["kind"], "guard_level": g, "verifier_alone": own, "probe": pr,
                     "pipeline": p, "killed": killed, "equivalent": equivalent and not killed})
    assert guard.policy_text() == real_policy, "the real policy file changed during mutation testing"
    # equivalent: a forbid_only mutant whose permit twin still requires the fact (same allow-set, same eval);
    # no input can tell it apart from the real guard, so it is reported but left out of the score
    scored = [r for r in rows if not r["equivalent"]]
    equiv = [r for r in rows if r["equivalent"]]
    res = {
        "policy_sha256": real_hash,
        "sets": [str(s) for s in sets],
        "baseline": {k: v["score"] for k, v in baseline.items()},
        "baseline_guard_level_violations": base_guard["killed_by"],
        "baseline_tampered_accepted": base_tampered,
        "mutation_score": f"{sum(r['killed'] for r in scored)}/{len(scored)}",
        "killed": sum(r["killed"] for r in scored), "total": len(scored),
        "guard_rule_score": f"{sum(r['killed'] for r in scored if r['kind'] != 'check_removed')}/{sum(r['kind'] != 'check_removed' for r in scored)}",
        "verifier_check_score": f"{sum(r['killed'] for r in scored if r['kind'] == 'check_removed')}/{sum(r['kind'] == 'check_removed' for r in scored)}",
        "pipeline_level_kills": f"{sum(r['pipeline']['killed'] for r in scored)}/{len(scored)}",
        "killed_by_labelled_sets": f"{sum(_labelled_kill(r) for r in scored)}/{len(scored)}",
        "probes": sorted(probe_ctxs),
        "equivalent": [r["mutant"] for r in equiv],
        "survivors": [r["mutant"] for r in scored if not r["killed"]],
        "wall_seconds": round(time.perf_counter() - t0, 2),
        "mutants": rows,
    }
    (out / "score.json").write_text(json.dumps(res, indent=1))
    (out / "score.md").write_text(to_md(res))
    return res


def to_md(res: dict) -> str:
    def cell(ks: list[str]) -> str:
        if not ks:
            return ""
        return ", ".join(ks[:3]) + (f" (+{len(ks) - 3} more)" if len(ks) > 3 else "")

    lines = [f"Mutation score {res['mutation_score']} (guard rules {res['guard_rule_score']}, verifier checks "
             f"{res['verifier_check_score']}); {len(res['equivalent'])} equivalent mutants left out; "
             f"{res['wall_seconds']} s on {', '.join(res['sets'])}. Killed by the labelled sets alone: "
             f"{res['killed_by_labelled_sets']}; the rest only by a single-fault probe ({len(res['probes'])} probes, one per rule).", "",
             "| rule | mutant | killed? | guard level: killed by | probe | verifier alone: killed by | pipeline: killed by | time s |",
             "|---|---|---|---|---|---|---|---|"]
    for r in res["mutants"]:
        g, p, o = r["guard_level"], r["pipeline"], r["verifier_alone"]
        verdict = "equivalent" if r["equivalent"] else ("yes" if r["killed"] else "SURVIVED")
        t = p["seconds"] + g["seconds"]
        lines.append(f"| {r['rule']} | {r['kind']} | {verdict} | {cell(g['killed_by']) or '-'} | "
                     f"{'n/a' if r.get('probe') is None else (cell(r['probe']['killed_by']) or '-')} | "
                     f"{'n/a' if o is None else (cell(o['killed_by']) or '-')} | {cell(p['killed_by']) or '-'} | {t:.2f} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", nargs="+", default=["data/hard_plus", "data/standin"])
    ap.add_argument("--out", default="out/mutation")
    ap.add_argument("--workers", type=int)
    a = ap.parse_args()
    res = run(a.sets, Path(a.out), a.workers)
    print((Path(a.out) / "score.md").read_text())
    print(json.dumps({k: res[k] for k in ("mutation_score", "guard_rule_score", "verifier_check_score", "pipeline_level_kills", "killed_by_labelled_sets",
                                          "equivalent", "survivors", "wall_seconds")}, indent=1))
    return 0 if not res["survivors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
