"""Score the main set plus every regression case built from human overrides (the post-deploy loop)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from eval.run_eval import score  # noqa: E402
from ledgeclose.pipeline import run  # noqa: E402

REG = Path("data/regressions")


def main() -> int:
    sets = [Path(p) for p in sys.argv[1:]] or [Path(os.environ.get("DATA", "data/standin"))]
    sets += sorted(p for p in REG.glob("*") if (p / "labels.csv").exists()) if REG.exists() else []
    fails, rows = 0, []
    for d in sets:
        out = Path("out/eval") / d.name
        run(d, out, Path("traces/eval"))
        r = score(d, out)
        ok = r["blockers"] == 0 and (r["decision_accuracy_after_signoff"] >= 0.85 if r["invoices"] > 20 else r["decision_accuracy_after_signoff"] == 1.0)
        fails += not ok
        rows.append({"set": str(d), "pass": ok, "invoices": r["invoices"], "acc": r["decision_accuracy"], "acc_signoff": r["decision_accuracy_after_signoff"],
                     "wrong_payments": r["wrong_payments"], "planted": f"{r['planted_caught']}/{r['planted_total']}", "false_alarms": r["false_alarms"],
                     "ic": r["intercompany"], "ms_per_invoice": r["ms_per_invoice"], "usd_per_invoice": r["cost_usd_per_invoice"]})
    for row in rows:
        print(json.dumps(row))
    print(f"{len(rows) - fails}/{len(rows)} sets pass")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
