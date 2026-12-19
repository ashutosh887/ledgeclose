DATA ?= data/standin
OUT  ?= out/run

.PHONY: practice eval baseline run demo test

practice:            ## regenerate the stand-in practice set (ours, synthetic)
	uv run python scripts/make_practice.py --out data/standin

baseline:            ## Iteration 0: rules only, the floor
	uv run python -m ledgeclose.baseline $(DATA) out/baseline
	uv run python eval/run_eval.py --data $(DATA) --run out/baseline --label baseline

eval:                ## score the current pipeline on the labelled practice set
	uv run python -m ledgeclose.pipeline --data $(DATA) --out $(OUT)
	uv run python eval/run_eval.py --data $(DATA) --run $(OUT)

run:                 ## run on new data: make run DATA=<dir>
	uv run python -m ledgeclose.pipeline --data $(DATA) --out $(OUT)

test:
	uv run pytest -q
