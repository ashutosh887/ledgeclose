DATA ?= data/standin
OUT  ?= out/run

.PHONY: practice eval score override baseline run demo test mutate india ci ci-report

practice:            ## regenerate the stand-in practice set (ours, synthetic)
	uv run python scripts/make_practice.py --out data/standin

baseline:            ## Iteration 0: rules only, the floor
	uv run python -m ledgeclose.baseline $(DATA) out/baseline
	uv run python eval/run_eval.py --data $(DATA) --run out/baseline --label baseline

eval:                ## score the pipeline on the practice set plus every regression case from overrides
	uv run python eval/run_all.py $(DATA)

score:               ## detailed score of one run with the per-type table
	uv run python -m ledgeclose.pipeline --data $(DATA) --out $(OUT)
	uv run python eval/run_eval.py --data $(DATA) --run $(OUT)

india:               ## India checks: generate the GSTR-2B + MSME labelled set (seed 11) and score it
	uv run python scripts/make_india_set.py --out data/india
	uv run python -m ledgeclose.pipeline --data data/india --out out/india
	uv run python eval/run_eval.py --data data/india --run out/india

override:            ## make override INV=<id> LABEL=pay|hold PROBLEM=<type>: a human correction becomes a regression case
	uv run python -m ledgeclose.feedback --data $(DATA) --invoice $(INV) --label $(LABEL) --problem $(PROBLEM)

MEMORY ?= out/memory.sqlite

ingest:              ## PDF invoices to invoices.csv: make ingest PDFS=<dir> DATA=<dataset dir> BASE=<csv dataset with the other files>
	uv run python -m ledgeclose.ingest --pdfs $(PDFS) --out $(DATA)/invoices.csv --base $(BASE)

audit:               ## audit a pay run from raw data + policy + the run's public key: make audit DATA=<dir> [OUT=out/run]
	uv run python -m ledgeclose.audit --run $(OUT) --data $(DATA)

run:                 ## run on new data: make run DATA=<dir> (remembers payments across runs in $(MEMORY))
	uv run python -m ledgeclose.pipeline --data $(DATA) --out $(OUT) --memory $(MEMORY)

test:
	uv run pytest -q

ci:                  ## the CI check: tests, then the stand-in eval (fails on any wrong payment)
	bash ci/check.sh

ci-report:           ## run the CI check on a clean copy of HEAD and post the result to GitLab as the commit status
	bash ci/report.sh

mutate:              ## guard mutation testing: weaken each guard rule / verifier check in a temp copy, check the evals notice
	test -f data/hard_plus/labels.csv || uv run python scripts/make_hard_set.py --out data/hard_plus --mutation-cases
	test -f data/india/labels.csv || uv run python scripts/make_india_set.py --out data/india
	LEDGECLOSE_OFFLINE=1 uv run python -m ledgeclose.mutate --sets data/hard_plus data/standin data/india --out out/mutation

demo:                ## the three stress tests: dirty input, poisoned action, trace autopsy
	uv run python scripts/stress_tests.py

factory:             ## post-deploy loop: propose rule changes from failures, evaluate on every set, report
	uv run python -m ledgeclose.factory cycle --holdout data/hard

ship:                ## push to every remote, then redeploy the live service from a clean copy of HEAD (background; log in out/deploy.log)
	bash deploy/ship.sh
