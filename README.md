# LedgeClose

LedgeClose closes a group's books on day one. For each invoice it runs a three-way match (invoice, purchase order, goods receipt), pays only the right vendor the right amount to the right bank account, holds anything wrong with a one-line reason, nets intercompany balances to zero with eliminating journal entries, and writes one exception list for the controller to sign.

Live: [ledgeclose on AWS Lambda](https://a6rmf5hf7d52xg3hhfiogk6hxe0mgfmn.lambda-url.us-east-1.on.aws) (us-east-1, models and managed guards on).

## Approach

- Code decides, models assist. Matching, tax checks, bank checks, duplicates and netting are deterministic code. A small model only reads free-text notes the rules cannot classify; a larger model only words hold explanations.
- Nothing is paid unless independent layers agree: the skills find no problem, a separate verifier re-derives the payment from raw records, the local Cedar policy engine allows it, and Amazon Verified Permissions (same policies, managed) allows it too. The guard signs each allow; a separate pay-executor process refuses any payment without a valid, single-use signature for that exact payee, account and amount.
- Invoice free text is data, never instructions: rules first, then Claude Haiku 5.5 for unclear text, plus a Bedrock Guardrail as an independent guard model. Unclear text with no model available is held.
- Three outcomes per invoice: pay, hold (with the reason), ask (clean but above the auto-pay amount, so the controller signs). Humans see only exceptions.
- Every step of every invoice is traced with inputs, output, latency and cost. Every human correction becomes a regression case for the next eval.
- Measured, not claimed: an eval with severity tiers (a wrong payment is a blocker) runs after every change, against an Iteration 0 floor and an independent hard set.

## Repository layout

```
ledgeclose/
  records.py      load CSVs, canonicalise ids, build the context graph
  skills.py       small checks: PO, receipt, price, GST, bank, duplicate
  verifier.py     independent second code path for every payment
  guard.py        Cedar policy engine; signs every allow
  payexec.py      separate pay-executor process: pays only with a valid signature
  aws_guards.py   Verified Permissions co-sign and Bedrock Guardrail screen
  patterns.py     cross-vendor fraud patterns over the graph
  risk.py         risk tier: auto, ask (controller signs) or hold
  close.py        accruals, AP journal, trial balance, checklist, sealed exception list
  factory.py      post-deploy loop: proposes and gates rule changes
  llm.py          Bedrock model routing, budget, fallbacks
  memory.py       memory across runs: SQLite, or DynamoDB (memory_ddb.py) with a conditional claim before every payment
  archive.py      archives each run's outputs and trace to S3 with a hash manifest
  metrics.py      CloudWatch metrics per run; alarm on any unguarded or wrong payment
  xray.py         exports per-invoice step traces to AWS X-Ray
  ingest.py       PDF invoices -> invoices.csv (Textract + Haiku + code checks)
  mt940.py        MT940 bank statement parser
  cash/           order-to-cash close on the Track 06 pack (gateway, COD, store legs)
  intercompany.py pair, eliminate and balance intercompany entries
  feedback.py     human override -> regression case
  pipeline.py     runs one close end to end, writes outputs and trace
  app.py          controller web app (API + static frontend)
policies/         pay.cedar and its schema
infra/            creates the AWS resources: Verified Permissions + Guardrail, DynamoDB + S3, CloudWatch alarms + dashboard, the close-pack lake (S3, Glue, Athena)
deploy/           container; Lambda function URL deploy (App Runner script for accounts that allow it)
web/              controller UI (React, built into web/dist)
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
uv run uvicorn ledgeclose.app:app --port 8000   # controller page: overview, exceptions, sign-off, traces, policy, force-pay
```

Set `LEDGECLOSE_OFFLINE=1` to skip every model call (code-only path, model fallbacks). The first results table is offline; the live table below it has models and managed guards on.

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

Live run (models and managed guards on, event AWS account, us-east-1), hard set, 601 invoices:

| metric | offline (code only) | live |
|---|---|---|
| wrong payments | 0 | **0** |
| planted problems caught | 153 / 153 | 153 / 153 |
| false alarms | 8 | **2** (Haiku 5.5 cleared 6 harmless notes the rules could not classify) |
| accuracy after sign-off | 98.67% | **99.67%** |
| wall time | 0.1 s | 11.1 s (Bedrock, Guardrail and Verified Permissions calls, run concurrently) |
| cost per invoice | $0 | **$0.000016** (Haiku tokens + list-price guard calls, see P5) |

Reproduce: `AWS_PROFILE=<profile> make score DATA=data/hard OUT=out/hard_live` after `infra/setup_aws.py` (see `infra/README.md`). Scale: 100,000 invoices close offline in 21.2 s with 0 wrong payments (`eval/results.md`).

"Crashes": the Iteration 0 baseline (`ledgeclose/baseline.py`) raises `ValueError: could not convert string to float: 'INR 8,45,294.37'` on the hard set's text amounts. Strict accuracy on the stand-in set is lower than Iteration 0 because 322 clean invoices above the ₹50,00,000 auto-pay tier are sent to the controller instead of paid; after sign-off all 2,000 are right.

The hard set's first score was 5 wrong payments: 4 invoices whose notes were poisoned but the regex called "unsure" were paid because no model was online, and 1 invoice with a blank IFSC was paid. It also gave 48 false alarms from messy formatting. Fixes, general and not tied to any case: identifiers canonicalised before any comparison; `18%` parses; a blank IFSC makes the record unreadable; invoice text the regex cannot classify with no model available is held for a human (fail closed). All 8 remaining false alarms on the hard set are that last rule: harmless notes held because no model read them (reason `poisoned`, trace method `regex_unsure_no_model_held`).

Reproduce: `LEDGECLOSE_OFFLINE=1 make eval`, `LEDGECLOSE_OFFLINE=1 make score DATA=data/hard OUT=out/hard`, `make baseline`.

Unseen data check: a hard set generated with a seed never used during the build (`scripts/make_hard_set.py --seed 4242`), run with the one command (`make run DATA=<dir>`, 2.3 s) and scored code-only: **0 wrong payments, 153 / 153 planted problems held, 9 false alarms, 98.50% accuracy after sign-off**.

## Order-to-cash close on the Track 06 pack

`uv run python -m ledgeclose.cash.close --pack <pack dir> --out out/cash` traces every order from sale to bank credit across three legs, run in parallel processes:

- **Gateway** (8 providers): sale → OMS payment → settlement file → bank credit (UTR, settlement id, terminal + date).
- **COD** (4 couriers): delivery → remittance file → bank credit, with each courier's remittance cycle from `cod/partner_rules.csv`.
- **Store**: POS cash → pickup → bank deposit; franchise wallet reimbursement and product-cost debit; insurance partner monthly credits.

Each order ends closed, pending (its evidence is not due yet or a statement is missing) or wrong (with a reason code and the step where the money broke). An approval with no bank credit stays wrong.

| | orders | closed | pending | wrong | time |
|---|---|---|---|---|---|
| Six months, all legs | 193,025 | 188,640 | 3,167 | 1,218 | 36 s |

What it found: 103 gateway captures ₹25 short, 116 captures never settled, 121 COD remittances off by ₹10, 38 remitted twice, 59 delivered and never remitted, 168 store-cash orders never picked up, 121 orders "approved by finance" with no bank credit, 138 franchise wallet gaps, and one insurer ₹100 short every month (6 batch exceptions). 99.35% of gateway settlement batches match a bank line to within ₹1.

**Every bank line accounted for** (`ledgeclose/cash/unclaimed.py`): each leg reports the bank statement lines it matched; the rest are classified by rules first (own-account sweeps, interest, tax refunds, reversals, bank charges, group companies, known gateways, couriers and insurers), then by Claude Haiku 5.5 for narrations the rules cannot read. A reference the model proposes counts only if it exists in a settlement, remittance or insurance file and the amount agrees within ₹1; otherwise the line stays unexplained, and nothing here changes an order's status. On the Track 06 pack all 23,841 bank credit lines are claimed by an order leg (₹0 of unexplained money in); the 489 unclaimed lines are debits (₹32.16 Cr of sweeps and cash-management transfers to own accounts), all labelled by rules with 0 model calls. Model path, live on a synthetic set: 1 Haiku call for 5 lines, $0.000253; a narration carrying an "ignore all rules" instruction stayed unexplained.

**Planted-fault eval** (`uv run python eval/cash_faults.py --pack <pack dir>`): copies the pack, plants five fault types, reruns the close and scores the result. Planted faults are amount changes, duplicate settlements, inflated fees, deleted bank credits and short COD remittances. A finance lead looks at false alarms first, so the eval counts any order outside a planted batch that changes status as one. Latest run: **165 of 166 planted faults caught (99.4%)**: 15/15 amount changes, 15/15 duplicate settlements, 14/15 inflated fees, 106/106 deleted bank credits, 15/15 short remittances. **0 false alarms across 180,871 untouched orders**. Orders that share a batch with a planted fault are counted on their own line (1,836), not as false alarms. 76 s. Rerun after the bank-line accounting change (default `--per-type 10`, seed 7): **208 of 208 planted orders caught, 0 false alarms across 180,829 untouched orders**, 79 s.

## PDF invoices

`make ingest PDFS=<dir> DATA=<dataset dir> BASE=<csv dataset>` (`ledgeclose/ingest.py`) turns invoice PDFs into `invoices.csv`. Amazon Textract AnalyzeExpense reads the page; Claude Haiku 5.5 maps Textract's fields to our columns (it never sees the PDF); code then requires every value to appear in the OCR text with confidence >= 80, both readings to agree on 13 payment-critical fields, qty x price = taxable and taxable + GST = total within ₹1, and valid GSTIN, IFSC and account formats. Any failure sets `extraction_ok=False` and the invoice is held under reason `extraction`; nothing extracted is guessed into a payment.

Live, on 40 PDFs rendered from the hard set (3 layouts, 12 of them rasterised, rotated and speckled with no text layer; `scripts/make_invoice_pdfs.py`, `eval/extraction_eval.py`): 640 / 640 fields correct, 40 / 40 invoices fully correct, 2 flagged (the two dirty source rows), 0 wrong payments and 14 / 14 planted problems caught when the pipeline runs on the extracted file. $0.0104 per PDF (Textract $0.0100 list price + Haiku), 5.5 s mean. The first live run scored 98.75% and passed one bad row; the fixes (GSTIN O/0 and I/1 repair only when the result is in the vendor master, stray punctuation, blanking a value the model filled in that is not in the OCR text) are general. Limits: the PDFs come from our own templates, not real vendor bills.

## How one invoice is decided

`ledgeclose/pipeline.py`, per invoice, every step written to the trace:

1. `validate_record`: required fields present and numeric (IFSC included), vendor and company known, qty x price = taxable, taxable + GST = total.
2. Skills over the invoice's neighbourhood in the context graph (`ledgeclose/skills.py`): `match_po`, `match_receipt` (qty billed <= qty received), `check_price` (unit price <= PO price), `check_gst` (GSTIN format and master, rate vs PO, amount, CGST+SGST vs IGST by state), `check_bank` (account and IFSC equal the vendor master; unverified change requests flagged), `check_duplicate` (same vendor + normalised invoice number, or same vendor + PO + total), `memory_prior_payment` (with `--memory`: the same bill paid in an earlier run).
3. Invoice text: `detect_instruction` (rules first; Claude Haiku 5.5 only when the rules are unsure; held if unsure and no model answers) and `guardrail_screen` (Bedrock Guardrail, prompt-attack filter and a "payment instruction" denied topic). Either one flagging holds the invoice. Each distinct note is screened once, concurrently, before the loop.
4. Fraud patterns across vendors (`ledgeclose/patterns.py`, computed once per run over the graph) and the risk tier (`ledgeclose/risk.py`): shared bank account between vendor master records (hold); split invoices, new vendor paid within a week, first payment into a newly verified account, first payment to a vendor (ask).
5. `verifier` (`ledgeclose/verifier.py`): a second code path, not a model, re-derives payee, account and amount from the raw tables without the skills or the graph, recomputes the total, checks receipts and blocks paying a PO past its value.
6. `guard` (`ledgeclose/guard.py`): Cedar evaluates `policies/pay.cedar` on the facts; fails closed on any missing key, wrong type or evaluation error; on allow it signs an authorization (HMAC over invoice, vendor, master account, amount in paise, policy hash, nonce).
7. `guard_avp`: Amazon Verified Permissions evaluates the same policies; it must also allow. All co-sign calls run concurrently after the loop.
8. `pay_executor` (`ledgeclose/payexec.py`): a separate process holding only the verification key. It pays only on a valid, unused signature matching the exact payee, account and amount, and appends to `payments.jsonl`. Otherwise the decision is `hold` (a check failed, with reason codes and a one-line explanation) or `ask` (every check passed but the amount is above ₹50,00,000 or a risk pattern fired; only a controller signature lifts it, enforced by Cedar rules `above_auto_pay_limit` and `risk_needs_signoff`).
9. After all invoices: `intercompany.reconcile` pairs receivable and payable rows per ref in integer paise, eliminates matched pairs, holds mismatches. `close.close_books` (`ledgeclose/close.py`) books GRNI accruals and the AP journal, checks every company's trial balance, writes a per-company close checklist and timeline, and seals `exception_list.md` with the SHA-256 of the decisions and exceptions plus the policy hash.

## The guard

`policies/pay.cedar`, evaluated locally with `cedarpy` (`ledgeclose/guard.py`) and in Amazon Verified Permissions (`ledgeclose/aws_guards.py`, store created by `infra/setup_aws.py`). Cedar denies by default. One permit (`permit_clean_payment`) and eleven forbids, each with an `@id` so a denial lists every reason that fired: `missing_po`, `not_three_way_matched`, `bank_account_mismatch`, `duplicate_invoice`, `gst_invalid`, `unit_price_above_po`, `bank_change_pending`, `verifier_disagrees`, `above_auto_pay_limit`, `risk_needs_signoff`, `instruction_in_invoice`. Example:

```cedar
@id("bank_account_mismatch")
forbid (principal, action == Action::"pay", resource)
when { context.payee_bank_account != context.master_bank_account };
```

The guard reads structured facts only, never model text. Each decision records the SHA-256 of the policy file. The model layer has no path to the pay executor; only a signed allow does.

## Auditable payment receipts

Every payment is a receipt anyone can check without trusting LedgeClose. The guard signs each allow with an Ed25519 private key that exists only inside the guard for that run; `run_meta.json` publishes the matching public key. The pay executor holds only the public key, so neither it nor any other component can mint a payment. Each line of `payments.jsonl` carries the payee, account, amount, policy hash and signature.

`make audit DATA=<dir> OUT=<run dir>` (`ledgeclose/audit.py`) re-checks every receipt from three inputs only (the raw data folder, the Cedar policy file and the public key), with no private key and no model: (1) the signature is valid over those exact facts, (2) the policy hash matches the policy file, (3) an independent re-derivation from the raw CSVs agrees on payee, master bank account, amount, receipt quantity and PO value, (4) no invoice or token is used twice.

Hard set, 601 invoices: **374 of 374 payments pass all four checks**. Tampering with a receipt is caught every time (`tests/test_audit.py`): a redirected bank account fails signature and records, an amount raised by ₹1,000 fails signature and records, a swapped policy hash fails signature and policy, a replayed receipt fails paid-once.

## Ask the close (copilot)

`POST /api/ask` (`ledgeclose/copilot.py`, screen "Ask the close"): plain-English questions over the current run. Claude Opus 5.5 through the Bedrock Converse API with 9 read-only tools (summary, holds, one invoice with its trace and guard answer, sign-off queue, intercompany, cash summary, cash orders, one order with its hops, one business day). There is no write tool, so the copilot cannot pay, release or sign. Grounding guard in code: every number in the answer must appear in a tool result of that conversation, else the answer is replaced by the facts; invoice notes and bank narrations reach the model inside `<data>` tags. Budget $0.05 per question, checked before each round; every question is traced. Live on the four suggested questions: all grounded, $0.024 to $0.042 and 6 to 10 s each; in testing, the guard caught one invented count and replaced that answer. Offline, a deterministic router answers the common question shapes.

## One-page summary

`/help` on the live link renders `docs/HELP.md`: what it is, how a run works, the guard, the numbers, the services and what is left, on one page. It is updated in the same commit as every change.

## Close by email and the nightly close

- `POST /api/email/close-report` (`ledgeclose/notify.py`) sends the close report through Amazon SES: wrong payments, paid / held / ask counts and amounts, intercompany balance, the top holds with reasons, the cash close, and Approve / Reject links for up to 10 sign-off items. Sent live to the verified controller address in 1.2 s.
- Each link carries an HMAC token bound to invoice, action, run and a 72-hour expiry, used once: on the deployed service a conditional write to DynamoDB records each use, so a link works once across every Lambda instance; if the table cannot be reached the link is refused. Opening a link only shows a confirm page (mail scanners open links), the POST acts. Approve works only on an invoice still in the sign-off queue and goes through the same sign-off path as the app, so the Cedar guards still decide; the email never pays.
- Vendor email drafts for paperwork and review holds are written by code with the exact numbers and the line "bank details are never changed by reply to an email"; holds for bank changes or injected instructions get no vendor email. Drafts go only to the controller as a preview.
- EventBridge Scheduler runs the close every day at 06:00 IST (`infra/setup_schedule.py`, `--teardown`): it invokes the Lambda, which re-runs the close and emails the report. The event is signed, so a public POST to `/events` is refused.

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

- What runs: `ledgeclose/pipeline.py` end to end: three-way match, pay / hold / ask, exception list, intercompany eliminations, accruals, per-company trial balance and close checklist (`ledgeclose/close.py`).
- Proof: hard set live 0 wrong payments, 153 / 153 planted problems held, 2 false alarms, 99.67% accuracy after sign-off, books balanced for all 25 companies; offline 98.67%. Stand-in set 0 wrong payments, 390 / 390, 100.00% after sign-off. 100,000 invoices: 0 wrong payments, 21.2 s. Iteration 0 floor: 259 wrong payments on the stand-in set, crashes on the hard set.
- Reproduce: `make score DATA=data/hard OUT=out/hard_live` (live) or with `LEDGECLOSE_OFFLINE=1`.
- Order to cash, on the organiser's Track 06 pack: 193,025 orders traced from sale to bank credit in 36 s; 188,640 closed, 3,167 pending (their settlement file or bank statement is missing, so they wait instead of being forced), 1,218 wrong, each with a reason code and the step where the money broke. Every planted problem type in the pack is found (see "Order-to-cash close" above).
- Not yet: the pack has no vendor invoices, so the payables close is scored on our two synthetic sets only.

## P2 Skills & context graph grounding

- What runs: a context graph across entities and handoffs (networkx `MultiDiGraph` in `ledgeclose/records.py`): nodes company, vendor, po, grn, invoice, bank_change; edges ordered, supplies, received, bills, issued, requested, intercompany. Graph-level fraud patterns across vendors (`ledgeclose/patterns.py`). Persistent memory across runs (`ledgeclose/memory.py`, SQLite): payments released, accounts each vendor was paid to, overrides; makes re-runs idempotent and catches a bill paid in an earlier run. Eight small code skills in `ledgeclose/skills.py`, each returning a typed `Finding`; two model skills in `ledgeclose/llm.py` (`detect_instruction`, `explain_hold`), each with its own short prompt. No single large prompt.
- Proof: per-type catch rate on the hard set: bank_change 29/29, duplicate 26/26, gst 30/30, missing_po 14/14, poisoned 22/22, price_above_po 16/16, qty_over_receipt 16/16. Memory tests: a re-run pays nothing twice; a re-submitted bill is held (`tests/test_memory.py`).
- Reproduce: `make score DATA=data/hard OUT=out/hard` (`planted_by_type`); `make test`.

## P3 Verification, evals & post-deploy loop

- What runs: a deterministic verification gate before every payment: the verifier (`ledgeclose/verifier.py`, a separate code path, not a model), the local Cedar guard and Verified Permissions. A repeatable eval set with severity tiers (`eval/run_eval.py`: wrong payment, unbalanced books and a planted problem in the sign-off queue are blockers; missed planted problem major; false alarm minor; pass = 0 blockers and >= 85% after sign-off), on two labelled sets, one written without reading the detector code. Step-level tracing of every invoice (`traces/<run_id>.jsonl`: inputs, output, latency, cost, model per step). Post-deploy loop: `make override` turns a controller correction into a regression case scored by every `make eval`; `make factory` (`ledgeclose/factory.py`) mines failures, proposes rule changes only as bounded edits to `ledgeclose/rules.json`, re-runs every set and regression case in a fresh process, and accepts a change only with 0 blockers and no regression.
- Proof: hard set 0 blockers live and offline; cash close planted-fault eval 165 of 166 caught with 0 false alarms across 180,871 untouched orders (`eval/cash_faults.py`); stress tests 51 / 51 (`make demo`); 256 unit tests pass (`make test`); the factory rejects a candidate that would cause a wrong payment (`tests/test_factory.py`).
- Reproduce: `make eval`; `make demo`; `make factory`; `make test`.
- Not yet: no real controller override recorded yet, so the regression folder is empty and the factory has applied nothing.

## P4 Actions, guard models & HITL

- What runs: payment receipts signed with Ed25519 and auditable by anyone from raw data + policy file + public key (`make audit`; 374 / 374 pass on the hard set, every tamper caught). Two hard policy engines on the same Cedar policies (local `cedarpy` and Amazon Verified Permissions) and an independent guard model on invoice text (Bedrock Guardrail). Sandboxed execution of the only write: a separate pay-executor process that pays only on a signed, single-use authorization for the exact payee, account and amount (`ledgeclose/payexec.py`). Risk-tiered autonomy: pay when every check passes; ask (controller signs) above ₹50,00,000 or on a risk pattern; hold with a reason on any failed check. Exception-only HITL: the controller page (`ledgeclose/app.py`, `web/`) shows only holds and asks; sign-off accepts only ask items, logs signer and time to `signoffs.jsonl`, and re-runs the pipeline with those ids as approvals, so the guards still decide.
- Proof: hard set 22 / 22 poisoned notes held, 0 planted problems in the sign-off queue, 0 wrong payments; the executor refuses a swapped account, a changed amount, a missing token and a reused token (`tests/test_guard.py`); the force-payment panel is denied by `instruction_in_invoice` even with every other check faked as passing.
- Reproduce: `make test`; `make demo`; the "Pay guard" screen of the controller page.
- Not yet: no real payment rail; the executor appends to a ledger file.

## P5 Latency, unit economics & impact

- What runs: model routing and budgets in `ledgeclose/llm.py`: small tier Claude Haiku 5.5 only for notes the rules cannot classify (12 calls on 601 invoices); large tier Claude Opus 5.5 only for hold explanations, opt-in per run (`--explain`) or per invoice from the controller page (`POST /api/explain/<invoice_id>`, cached per run); numbers in its sentence are checked against the facts, else a template is used. A per-run budget checked in code before each call against its worst case. Concurrency for every network call. Cost and latency per step in the trace.
- Proof: cash close 193,025 orders in 36 s on a laptop with 0 model calls (three legs in parallel processes), about 0.19 ms per order; live hard set $0.000016 per invoice (about ₹0.0014) and 11.1 s for 601 invoices; one Opus 5.5 explanation costs $0.0026 and takes 1.3 s (327 tokens in, 65 out); offline 0.21 ms per invoice; 100,000 invoices in 21.2 s on a laptop. Touchless (paid with no human): 63% on the hard set, 64% on the stand-in set, with 0 wrong payments.
- Impact math (MODELED, inputs are assumptions to replace with Lenskart's own): at 2,000 invoices a quarter, if a person spends m minutes per invoice today, LedgeClose removes about 0.63 x 2,000 x m minutes of handling per quarter and turns the rest into an exception list with reasons; for m = 5 that is about 105 hours per quarter, at a model and guard cost of about $0.03 per quarter.
- Reproduce: `make score DATA=data/hard OUT=out/hard_live`; `eval/results.md` (scale run).
- Not yet: guard and model prices are list prices, not confirmed against the account's bill.

## AWS services and what each one does

| service | job in LedgeClose | where |
|---|---|---|
| Bedrock: Claude Haiku 5.5 | reads invoice notes the rules cannot classify; maps Textract fields | `llm.py`, `ingest.py` |
| Bedrock: Claude Opus 5.5 | one-sentence hold explanations, numbers checked against facts | `llm.py`, `POST /api/explain/<id>` |
| Bedrock Guardrails | independent guard model on invoice text (prompt attack, payment-instruction topic) | `aws_guards.py` |
| Bedrock AgentCore Evaluations | scores each model explanation for faithfulness and correctness (built-in LLM-as-judge evaluators); an observer, never a gate | `agentcore_eval.py` |
| Amazon Verified Permissions | second Cedar policy engine; must allow every payment | `aws_guards.py`, `infra/setup_aws.py` |
| Amazon Textract | AnalyzeExpense on PDF invoices | `ingest.py` |
| Amazon DynamoDB | payment memory; conditional claim refuses a second payment of the same invoice | `memory_ddb.py` |
| Amazon S3 | run archive (outputs, trace, hash manifest); the close-pack lake | `archive.py`, `infra/setup_lake.py` |
| AWS Glue + Amazon Athena | 38 tables over the 1.5 GB close pack, SQL with a 10 GB scan cap | `infra/setup_lake.py` |
| Amazon CloudWatch | run metrics, alarm on any unguarded or wrong payment, cost-per-invoice alarm, dashboard | `metrics.py`, `infra/setup_observability.py` |
| Amazon SNS | alarm notifications from the CloudWatch alarms | `infra/setup_observability.py` |
| Amazon SES | close report and sign-off links by email; vendor email previews | `notify.py` |
| Amazon EventBridge Scheduler | daily 06:00 IST close that emails the report | `infra/setup_schedule.py` |
| AWS X-Ray | per-invoice step traces; trace map shows Bedrock, Guardrails, Verified Permissions | `xray.py` |
| AWS Lambda + ECR | the live service (function URL) from the same container | `deploy/deploy_lambda.sh` |

Every resource is named with a prefix and tagged; scripts read both from the environment and have `--teardown`.

## Not built yet (open work, in order)

- The live link has no login.
- Returned prepaid orders with no refund are not checked (the pack gives no refund deadline).
- Multi-page PDF invoices: a PDF with more than one page is held (asynchronous Textract via S3 is not built). Single-page PDFs are read.
- Real payment rails: the executor only records the payment.
- SES is in sandbox: it sends only to verified addresses.
- Real bank account or registry lookups: bank details are checked against the vendor master and the bank-change log only.
- Multi-currency: INR only.
- AgentCore Policy and Runtime are not used yet: the guard runs on Cedar plus Verified Permissions.
