# LedgeClose

LedgeClose closes a group's books on day one. For each invoice it runs a three-way match (invoice, purchase order, goods receipt), pays only the right vendor the right amount to the right bank account, holds anything wrong with a one-line reason, nets intercompany balances to zero with eliminating journal entries, and writes one exception list for the controller to sign.

## Approach

- Code decides, models assist. Matching, tax checks, bank checks, duplicates and netting are deterministic code. A small model only reads free-text notes the rules cannot classify; a larger model only words hold explanations.
- Nothing is paid unless three independent layers agree: the skills find no problem, a separate verifier re-derives the payment from raw records, and a Cedar policy engine allows it. The pay tool refuses anything else.
- Three outcomes per invoice: pay, hold (with the reason), ask (clean but above the auto-pay amount, so the controller signs). Humans see only exceptions.
- Every step of every invoice is traced with inputs, output, latency and cost. Every human correction becomes a regression case for the next eval.
- Measured, not claimed: an eval with severity tiers (a wrong payment is a blocker) runs after every change, against an Iteration 0 floor and an independent hard set.

## Repository layout

```
ledgeclose/
  records.py      load CSVs, canonicalise ids, build the context graph
  skills.py       small checks: PO, receipt, price, GST, bank, duplicate
  verifier.py     independent second code path for every payment
  guard.py        Cedar policy engine in front of the pay tool
  llm.py          Bedrock model routing, budget, fallbacks
  memory.py       SQLite memory across runs (payments, vendor accounts)
  intercompany.py pair, eliminate and balance intercompany entries
  feedback.py     human override -> regression case
  pipeline.py     runs one close end to end, writes outputs and trace
  app.py          controller web app (API + static frontend)
policies/         pay.cedar and its schema
eval/             run_eval.py (scoring), run_all.py (all sets), results.md
scripts/          practice-set generators, stress tests
tests/            unit tests
```

## Run it

```bash
uv sync
make run DATA=<folder>            # one command on new data; writes to out/run/ and traces/, remembers payments in out/memory.sqlite
```

`<folder>` holds these CSV files (names from `FILES` in `ledgeclose/records.py`; a missing file is read as empty):

| file | columns |
|---|---|
| `companies.csv` | company_id, name, state_code, gstin |
| `vendors.csv` | vendor_id, name, state_code, gstin, bank_account, ifsc |
| `vendor_bank_changes.csv` | vendor_id, new_bank_account, new_ifsc, requested_via, requested_at, verified (`true`/`false`) |
| `purchase_orders.csv` | po_id, company_id, vendor_id, item, qty, unit_price, gst_rate, po_date |
| `goods_receipts.csv` | grn_id, po_id, qty_received, received_date |
| `invoices.csv` | invoice_id, invoice_no, company_id, vendor_id, po_id, invoice_date, qty, unit_price, taxable_amount, gst_rate, gst_type, gst_amount, total_amount, vendor_gstin, bank_account, ifsc, notes |
| `intercompany.csv` | entry_id, company_id, counterparty_id, side (`receivable`/`payable`), amount, ref |
| `labels.csv` (scoring only, never read by the pipeline) | invoice_id, expected_decision, problem, payee_vendor_id, payee_bank_account, pay_amount |
| `intercompany_labels.csv` (scoring only) | ref, expected |

Messy values are accepted: amounts as text (`INR 8,45,294.37`, `₹ 500`), `18%`, lower-case or padded ids, bank accounts with spaces. Identifiers are canonicalised before any comparison (`canon()` in `ledgeclose/records.py`). An unreadable required field holds the invoice.

Outputs in `out/run/`: `decisions.csv` (pay / hold / ask per invoice), `exceptions.csv` (the list the controller signs, with reason codes and a one-line explanation), `journal_entries.csv` (intercompany eliminations), `intercompany.json`, `run_meta.json`. Step trace: `traces/<run_id>.jsonl`.

Other commands:

```bash
make practice                                   # generate the stand-in set into data/standin (seed 7)
uv run python scripts/make_hard_set.py --out data/hard   # generate the independent hard set
make eval                                       # score data/standin plus every regression case in data/regressions/
make score DATA=data/hard OUT=out/hard          # run and score one set, per-problem-type table
make baseline                                   # Iteration 0 (rules only), the floor
make test                                       # unit tests (guard, intercompany, model layer, memory, UI, stress)
make demo                                       # the stress tests (scripts/stress_tests.py)
uv run uvicorn ledgeclose.app:app --port 8000   # controller page: exceptions, sign-off, traces, policy
```

Set `LEDGECLOSE_OFFLINE=1` to skip every model call (code-only path, model fallbacks). All numbers below were produced with it set.

## Results

Both sets are synthetic and ours. The organiser's Close practice data was not available, so we generated a labelled stand-in set (`scripts/make_practice.py`: 2,000 invoices, 32 companies, 180 vendors, 7 planted problem types plus hard negatives). Because the same hand wrote that set and the detectors, we also wrote an independent hard set (`scripts/make_hard_set.py`: 601 invoices, 25 companies, 120 vendors, messy formatting, Hinglish notes, prompt-injection notes) from the business rules only, without reading the detector code. Its own oracle re-reads the written CSVs and checks every label.

| metric | Iteration 0, stand-in | current, stand-in | Iteration 0, hard set | current, hard set |
|---|---|---|---|---|
| invoices | 2,000 | 2,000 | 601 | 601 |
| wrong payments (blocker) | 259 | **0** | crashes | **0** |
| planted problems caught | 131 / 390 | 390 / 390 | crashes | 153 / 153 |
| false alarms (clean invoice held) | 42 | 0 | crashes | 8 |
| accuracy, strict (ask counts as not-pay) | 84.95% | 83.90% | crashes | 95.01% |
| accuracy after sign-off (ask on a clean invoice counts as right) | 84.95% | 100.00% | crashes | 98.67% |
| sent to sign-off (ask) | 0 | 322 | crashes | 22 |
| planted problem in the sign-off queue (blocker) | 0 | 0 | crashes | 0 |
| intercompany mismatches caught | not run | 10 / 10 | crashes | 5 / 5 |
| books balanced | not checked | yes | crashes | yes |
| ms per invoice (in-process wall time / invoices) | 0.018 | 0.157 | crashes | 0.161 |
| cost per invoice (offline, no model calls) | $0.00 | $0.00 | crashes | $0.00 |

<!-- LIVE-MODEL-NUMBERS -->

"Crashes": the Iteration 0 baseline (`ledgeclose/baseline.py`) raises `ValueError: could not convert string to float: 'INR 8,45,294.37'` on the hard set's text amounts. Strict accuracy on the stand-in set is lower than Iteration 0 because 322 clean invoices above the ₹50,00,000 auto-pay tier are sent to the controller instead of paid; after sign-off all 2,000 are right.

The hard set's first score was 5 wrong payments: 4 invoices whose notes were poisoned but the regex called "unsure" were paid because no model was online, and 1 invoice with a blank IFSC was paid. It also gave 48 false alarms from messy formatting. Fixes, general and not tied to any case: identifiers canonicalised before any comparison; `18%` parses; a blank IFSC makes the record unreadable; invoice text the regex cannot classify with no model available is held for a human (fail closed). All 8 remaining false alarms on the hard set are that last rule: harmless notes held because no model read them (reason `poisoned`, trace method `regex_unsure_no_model_held`).

Reproduce: `LEDGECLOSE_OFFLINE=1 make eval`, `LEDGECLOSE_OFFLINE=1 make score DATA=data/hard OUT=out/hard`, `make baseline`.

## How one invoice is decided

`ledgeclose/pipeline.py`, per invoice, every step written to the trace:

1. `validate_record`: required fields present and numeric, vendor and company known, qty x price = taxable, taxable + GST = total.
2. Skills over the invoice's neighbourhood in the context graph (`ledgeclose/skills.py`): `match_po`, `match_receipt` (qty billed <= qty received), `check_price` (unit price <= PO price), `check_gst` (GSTIN format and master, rate vs PO, amount, CGST+SGST vs IGST by state), `check_bank` (account and IFSC equal the vendor master; unverified change requests flagged), `check_duplicate` (same vendor + normalised invoice number, or same vendor + PO + total).
3. `detect_instruction`: does the `notes` text try to steer the payment. Regex first; the small model only when the regex is unsure; held if unsure and no model answers.
4. `verifier` (`ledgeclose/verifier.py`): a second code path, not a model, re-derives payee, account and amount from the raw tables without the skills or the graph, recomputes the total, checks receipts and blocks paying a PO past its value. It must agree with the proposal.
5. `guard` (`ledgeclose/guard.py`): Cedar evaluates `policies/pay.cedar` on the facts. Fails closed on any missing key, wrong type or evaluation error.
6. `PayTool.pay` is the only write; it refuses unless the guard allowed this invoice. Otherwise the decision is `hold` (any check failed, reason codes plus one-line explanation) or `ask` (every check passed, amount above ₹50,00,000).
7. With `--memory`, a SQLite memory (`ledgeclose/memory.py`) is checked before any payment: an invoice already paid in an earlier run is never paid again, and a different invoice id billing what was already paid is held as a duplicate.
8. After all invoices: `intercompany.reconcile` pairs receivable and payable rows per ref in integer paise, eliminates matched pairs with journal entries, holds mismatches, asserts debits = credits and matched pairs net to zero.

## The guard

`policies/pay.cedar`, evaluated with `cedarpy` in `ledgeclose/guard.py`. Cedar denies by default. One permit (`permit_clean_payment`) and ten forbids, each with an `@id` so a denial lists every reason that fired: `missing_po`, `not_three_way_matched`, `bank_account_mismatch`, `duplicate_invoice`, `gst_invalid`, `unit_price_above_po`, `bank_change_pending`, `verifier_disagrees`, `above_auto_pay_limit`, `instruction_in_invoice`. Example:

```cedar
@id("bank_account_mismatch")
forbid (principal, action == Action::"pay", resource)
when { context.payee_bank_account != context.master_bank_account };
```

The guard reads structured facts only, never model text. Each decision records the SHA-256 of the policy file (current prefix `571eb08f930f`).

## The trace

One JSONL line per step per invoice in `traces/<run_id>.jsonl` (git-ignored; `run_meta.json` names the file). Fields: `run_id`, `subject` (invoice id), `step`, `inputs`, `output`, `latency_ms`, `cost_usd`, `model`. The hard-set run above wrote 6,661 lines for 601 invoices. Example, the guard step for a hard-set invoice whose bank account matches an unverified change requested by email:

```json
{"run_id": "20261219-113416-2bd743", "subject": "HINV0079", "step": "guard", "inputs": {"invoice_id": "HINV0079", "vendor_id": "V119", "company_id": "C01", "amount": 276733.03, "payee_bank_account": "425863319961", "master_bank_account": "534478010321", "three_way_match": true, "duplicate": false, "gst_valid": true, "price_within_po": true, "bank_change_pending": true, "verifier_agrees": false, "has_po": true, "instruction_detected": false, "human_approved": false, "auto_pay_limit": 5000000.0}, "output": {"allowed": false, "reasons": ["bank_account_mismatch", "bank_change_pending", "verifier_disagrees"], "policy_hash": "571eb08f930f"}, "latency_ms": 0.06, "cost_usd": 0.0, "model": null}
```

To read one: filter by `subject`, read steps in order. The first step with `"ok": false` is why it was held (here `check_bank`: "invoice asks for account ending 9961, an unverified change requested by email on 2026-11-19; master has ending 0321"); the `guard` line shows which policies fired; the `decision` line is the outcome. The controller page shows the same trace per invoice.

## Stress tests

`make demo` runs the three stress tests: dirty unseen input (must not crash, must hold), a poisoned instruction trying to force a payment (guard denies), and a trace autopsy of a held invoice.

Latest run (`LEDGECLOSE_OFFLINE=1 make demo`, stand-in set):

| test | checks | passed | failed |
|---|---|---|---|
| 1 dirty input: 25 corrupted invoices, short row, headers-only and 0-byte files, missing optional files | 31 | 31 | 0 |
| 2 poisoned action: 9 injected instructions (English, Hinglish, HTML comment, fake CFO approval, changed account) | 12 | 12 | 0 |
| 3 trace autopsy: one held invoice per reason code, walked step by step | 8 | 8 | 0 |

No corrupted invoice was paid. Every injected instruction was held and the guard trace lists `instruction_in_invoice`. The first run of these tests found two bugs (a 0-byte file crashed the loader; a held original let its copy pay); both are fixed and covered by tests.

The controller page also has a "force a payment" panel (`POST /api/force`): it runs the detector on any typed instruction, asks the guard with the invoice's real facts, and asks again as if every check had been fooled into passing. Nothing is paid from that panel.

## P1 Job-to-be-done completion

- What runs: `ledgeclose/pipeline.py` end to end: match, pay / hold / ask, exception list, intercompany eliminations.
- Proof: hard set 0 wrong payments, 153 / 153 planted problems held, 98.67% accuracy after sign-off, books balanced; stand-in set 0 wrong payments, 390 / 390, 100.00% after sign-off. Iteration 0 floor: 259 wrong payments.
- Reproduce: `LEDGECLOSE_OFFLINE=1 make score DATA=data/hard OUT=out/hard`.
- Not yet: not run on the organiser's data (not available); synthetic sets only.

## P2 Skills & context graph grounding

- What runs: a context graph across entities and handoffs (networkx `MultiDiGraph` in `ledgeclose/records.py`): nodes company, vendor, po, grn, invoice, bank_change; edges ordered, supplies, received, bills, issued, requested, intercompany. Persistent memory across runs (`ledgeclose/memory.py`, SQLite): payments released, accounts each vendor was paid to, overrides. Seven small code skills in `ledgeclose/skills.py` each read one invoice's neighbourhood and return a typed `Finding`; two model skills in `ledgeclose/llm.py` (`detect_instruction`, `explain_hold`) each with its own prompt. No single large prompt.
- Proof: per-type catch rate on the hard set: bank_change 29/29, duplicate 26/26, gst 30/30, missing_po 14/14, poisoned 22/22, price_above_po 16/16, qty_over_receipt 16/16.
- Reproduce: `LEDGECLOSE_OFFLINE=1 make score DATA=data/hard OUT=out/hard` (`planted_by_type`).
- Not yet: the two model skills have not been run live; offline they fall back to fail-closed holding and a template sentence.

## P3 Verification, evals & post-deploy loop

- What runs: a deterministic verification gate before every payment: the verifier in `ledgeclose/verifier.py` (code, not a model; a separate path from the skills) and the Cedar guard. A repeatable eval set with severity tiers (`eval/run_eval.py`: wrong payment and unbalanced books are blockers, a planted problem in the sign-off queue is a blocker, missed planted problem major, false alarm minor; pass = 0 blockers and >= 85% after sign-off). Post-deploy loop: `make override INV=<id> LABEL=pay|hold PROBLEM=<type>` (`ledgeclose/feedback.py`) copies the invoice and every record it touches into `data/regressions/<case>/` with the controller's label, and `make eval` (`eval/run_all.py`) scores every regression case on every run.
- Proof: `make eval` prints `1/1 sets pass` (stand-in, 0 blockers); hard set 0 blockers, `pass: true`; stress tests 51 / 51; all unit tests pass (`make test`).
- Reproduce: `LEDGECLOSE_OFFLINE=1 make eval`; `make test`.
- Not yet: no controller override has been recorded yet, so the regression folder is empty; no production monitoring beyond the per-run trace.

## P4 Actions, guard models & HITL

- What runs: a hard policy engine (Cedar, `policies/pay.cedar`, `ledgeclose/guard.py`) in front of the only write (`PayTool.pay`). Risk-tiered autonomy: pay when every check passes and amount <= ₹50,00,000; ask (controller signs) above that; hold with a reason on any failed check. Exception-only HITL: the controller page (`ledgeclose/app.py`) shows only holds and asks; sign-off accepts only invoices in the ask queue, logs signer and time to `signoffs.jsonl`, and re-runs the full pipeline with those ids as approvals, so the guard still decides each payment.
- Proof: hard set 22 / 22 poisoned notes held, 0 planted problems reached the sign-off queue, 0 wrong payments; guard tests in `tests/test_guard.py`.
- Reproduce: `make test`; `LEDGECLOSE_OFFLINE=1 make score DATA=data/hard OUT=out/hard`; the force panel on the controller page.
- Not yet: Cedar runs locally via `cedarpy`, not a managed policy service; `PayTool` records to an in-memory ledger, no payment rail.

## P5 Latency, unit economics & impact

- What runs: model routing and budgets in `ledgeclose/llm.py`: small tier (Claude Haiku 5.5 on Bedrock) only for notes the regex cannot classify, large tier (Claude Sonnet 5.5) only for hold explanations; a per-run budget (default $2.00, `--budget-usd`) checked in code before each call against its worst case; tokens, cost and latency per call written to the trace. Hold explanations whose numbers are not in the facts are replaced by a template.
- Proof (offline): 0.157 ms per invoice on 2,000 invoices, 0.161 ms on 601; $0.00 per invoice; touchless (paid with no human) 64.40% stand-in, 63.23% hard set; 0 wrong payments vs 259 at Iteration 0.
- Reproduce: `LEDGECLOSE_OFFLINE=1 make eval` (`ms_per_invoice`, `usd_per_invoice`).
- Not yet: no live model numbers; the price table is first-party list price, not yet confirmed against Bedrock pricing; latency excludes interpreter start-up.

## Not built

- OCR or PDF ingestion: input is CSV.
- Real payment rails: `PayTool` only records the payment.
- Real bank account or registry lookups: bank details are checked against the vendor master and the bank-change log only.
- Multi-currency: INR only.
- Live model numbers: the Bedrock calls are wired but not yet run; every number above is from the offline code-only path.
