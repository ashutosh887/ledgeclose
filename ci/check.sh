#!/usr/bin/env bash
# The CI check, the same everywhere: every unit test, then the stand-in eval, which fails on any wrong payment.
# Offline: no model calls, no AWS. `make ship` runs it after every push via ci/report.sh, which posts the result to GitLab.
set -euo pipefail
export LEDGECLOSE_OFFLINE=1
uv sync --frozen --quiet
uv run pytest -q -p no:cacheprovider | tail -n 3
uv run python scripts/make_practice.py --out data/standin >/dev/null
uv run python eval/run_all.py data/standin
