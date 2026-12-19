# LedgeClose

LedgeClose closes a group's books on day one. Each invoice goes through a three-way match against its purchase order and goods receipt. A payment goes out only when vendor, amount and bank account all check out. Anything else is held with a one-line reason. Intercompany balances net to zero through eliminating journal entries, and the controller signs one exception list.

![LedgeClose landing page](web/public/help/landing.webp)

Live: [d2z5tyti3w84fc.cloudfront.net](https://d2z5tyti3w84fc.cloudfront.net) (CloudFront in front of AWS Lambda in us-east-1, models and managed guards on). Direct origin: [Lambda function URL](https://a6rmf5hf7d52xg3hhfiogk6hxe0mgfmn.lambda-url.us-east-1.on.aws).

Demo video (2:22, every feature on the live link): [Loom](https://www.loom.com/share/a69bf9795f7a40ff879ce2087ee0f5ba) · [YouTube](https://www.youtube.com/watch?v=KbnR-XDOZko)

## Rubric at a glance

Our own rating against the AI Engineer rubric. Every cell is backed by a run in this repo; the in-app screen **Learn › Rubric L1 to L5** shows the same with links to the live proof.

| Area (weight) | Level | Proof that runs | See it |
|---|---|---|---|
| P1 Job-to-be-done (5x) | L5 | 98.67% after sign-off on the independent hard set, 98.50% on a never-seen seed, 0 wrong payments on every set; 194,651 Track 06 orders traced sale to bank in 53 s; 53 / 53 stress tests | Day-one close, Cash close, `make run DATA=<dir or .zip>` |
| P2 Skills & context graph (4x) | L5 | Entity graph (company, vendor, PO, receipt, invoice, bank change, intercompany); 8 typed code skills + 2 small model skills; memory across runs makes re-runs idempotent and holds a bill paid in an earlier run | Intercompany, Data flow, `tests/test_memory.py` |
| P3 Verification, evals & loop (4x) | L5 | Independent verifier before every payment; severity-tiered evals; step trace per invoice; overrides become regression cases; gated rule factory; mutation testing 20 / 20; CloudWatch alarm; drift breaker stops auto-pay when a run drifts from history (a third of bank accounts rewritten: 0 paid instead of 1,283); every push runs tests + eval and posts the result to GitLab | Exceptions (trace), `make eval`, `make mutate`, GitLab commit status |
| P4 Actions, guards & HITL (4x) | L5 | Two Cedar engines (local + Verified Permissions) must both allow; Bedrock Guardrail as a separate guard model; signed single-use pay authorization; Ed25519 receipts (374 / 374 audited); pay / ask / hold by risk tier; sign-off only on exceptions | Pay guard, Sign-off queue, `make audit` |
| P5 Latency & economics (3x) | L5 | $0.000016 per invoice live; 100,000 invoices in 21.2 s; live load test 2,000 requests, 0 errors, p95 0.47 to 1.41 s (4.1 s on the summary while instances scale out); 63% of invoices paid with no person involved, 0 wrong payments; modeled impact about 105 clerk hours a quarter per 2,000 invoices at 5 min each, for about $0.03 of model cost | Data flow, `eval/load_test.json` |

## Final test run

Run on 19 Dec 2026 at 15:30 IST on the commit that is live, before recording the demo. Commands are in the last column.

| Check | Result | Command |
|---|---|---|
| Unit tests | 368 passed | `make test` |
| Drift breaker | same data again: no trip; a third of bank accounts rewritten: safe mode, 0 paid instead of 1,283; kill switch: all 1,282 payments become asks | `tests/test_drift.py` |
| Stand-in eval (2,000 invoices) | pass: 0 wrong payments, 390 / 390 planted caught, 0 false alarms, intercompany balanced | `make eval` |
| Independent hard set (601 invoices) | pass: 0 wrong payments, 153 / 153 planted caught, 98.67% after sign-off | `uv run python eval/run_all.py data/hard` |
| India set (GSTR-2B, MSME) | pass: 43 / 43, 0 wrong payments | `make india` |
| Stress tests (dirty input, poisoned action, trace autopsy) | 53 / 53, 0 failed | `make demo` |
| Payment receipt audit | 374 / 374 verified from raw data, policy and public key | `make audit DATA=data/hard OUT=<that run>` |
| Guard mutation testing | 20 / 20 weakened guards caught | `make mutate` |
| Zip input | the hard set as a .zip: 601 invoices, 374 paid, 199 held, same as the folder | `make run DATA=<file>.zip` |
| Bad input | missing folder: one-line error, exit 2, nothing paid | `make run DATA=/nope` |
| Live load test | 2,000 requests at concurrency 40, 0 errors | `uv run python eval/load_test.py` |
| CI on GitLab | green commit status on every push | `make ship` (`ci/report.sh`) |

## Approach

- Code makes every decision. Matching, tax checks, bank checks, duplicates and netting are deterministic code. A small model reads only the free-text notes the rules cannot classify. A larger model only writes hold explanations.
- A payment needs four separate passes. The skills find no problem. A separate verifier re-derives the payment from raw records. The local Cedar policy engine allows it. Amazon Verified Permissions, running the same policies as a managed service, allows it too. The guard signs each allow, and a separate pay-executor process refuses any payment without a valid, single-use signature for that exact payee, account and amount.
- Invoice free text is treated as data and never as instructions. Rules read it first, Claude Haiku 5.5 reads what the rules cannot place, and a Bedrock Guardrail screens it as a separate guard model. If the text is unclear and no model is available, the invoice is held.
- Each invoice ends as pay, hold with a reason, or ask. Ask means clean but above the auto-pay amount, on a risk pattern or with a GSTR-2B gap, so the controller signs. People see only the exceptions.
- The trace records inputs, output, latency and cost for every step of every invoice. Each human correction becomes a regression case for the next eval.
- An eval with severity tiers runs after every change, against an Iteration 0 floor and an independent hard set. A wrong payment is a blocker.

## Screens

| | |
|---|---|
| ![Day-one close](web/public/help/home.webp) Day-one close: wrong payments, paid, held, intercompany as rings and split bars, what needs you next | ![Data flow](web/public/help/flow.webp) Data flow: the pipeline with live counts and Sankey charts |
| ![Exceptions](web/public/help/exceptions.webp) Exceptions: every hold with its reasons and a treemap of held money by reason; a row opens the step trace | ![Pay guard](web/public/help/guard.webp) Pay guard: a forced payment is denied even with every check faked to pass |
| ![Cash close](web/public/help/cash.webp) Cash close: every order from sale to bank, closed, pending or wrong, with rings and pending and wrong per day | ![Reconciliations](web/public/help/recon.webp) Reconciliations: expected against received per source, with expected-minus-received bars |
| ![Sign-off queue](web/public/help/signoff.webp) Sign-off queue: the controller signs; the guards still decide | ![Ask the close](web/public/help/ask.webp) Ask the close: questions answered by read-only tools |
| ![Rubric L1 to L5](web/public/help/rubric.webp) Rubric L1 to L5: each judging area, its level, what runs and the measured numbers, with links to the proof | ![Close detail](web/public/help/overview.webp) Close detail: where every invoice ended up, by company and reason, with cost and time; run details behind the (i) |

## Repository layout

```
ledgeclose/
  records.py      load CSVs, canonicalise ids, build the context graph
  skills.py       small checks: PO, receipt, price, GST, bank, duplicate, GSTR-2B input tax credit
  msme.py         MSME 45-day payment clock: due dates, queue rank, exposure at close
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

The loader accepts messy values, such as amounts as text (`INR 8,45,294.37`, `₹ 500`), `18%`, lower-case or padded ids and bank accounts with spaces. Identifiers are canonicalised before any comparison (`canon()` in `ledgeclose/records.py`). An unreadable required field holds the invoice. A missing folder or a missing or empty `invoices.csv` stops the run with one error line (exit 2). A missing required invoice column, a missing core file or a header-only `invoices.csv` prints a warning, and the affected invoices are held, never paid.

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
make ship                                       # push to every remote, then redeploy the live service from a clean copy of HEAD
uv run uvicorn ledgeclose.app:app --port 8000   # controller page: overview, exceptions, sign-off, traces, policy, force-pay
```

Set `LEDGECLOSE_OFFLINE=1` to skip every model call (code-only path, model fallbacks). The first results table is offline; the live table below it has models and managed guards on.

## Results

Both sets are synthetic and we wrote them. The Track 06 pack covers order to cash (sales, OMS, gateways, COD, store cash, bank statements) and has no vendor invoices, purchase orders, goods receipts or labels, so for the payables side we generated a labelled stand-in set (`scripts/make_practice.py`: 2,000 invoices, 32 companies, 180 vendors, 7 planted problem types plus hard negatives). The same person wrote that set and the detectors, so we also wrote an independent hard set (`scripts/make_hard_set.py`: 601 invoices, 25 companies, 120 vendors, messy formatting, Hinglish notes, prompt-injection notes) from the business rules only, without reading the detector code. Its own oracle re-reads the written CSVs and checks every label.

| metric | Iteration 0, stand-in | current, stand-in | Iteration 0, hard set | current, hard set |
|---|---|---|---|---|
| invoices | 2,000 | 2,000 | 601 | 601 |
| wrong payments (blocker) | 575 | 0 | crashes | 0 |
| planted problems caught | 131 / 390 | 390 / 390 | crashes | 153 / 153 |
| false alarms (clean invoice held) | 42 | 0 | crashes | 8 |
| accuracy, strict (ask counts as not-pay) | 84.95% | 83.60% | crashes | 94.01% |
| accuracy after sign-off (ask on a clean invoice counts as right) | 84.95% | 100.00% | crashes | 98.67% |
| sent to sign-off (ask) | 0 | 328 | crashes | 28 |
| planted problem in the sign-off queue (blocker) | 0 | 0 | crashes | 0 |
| intercompany mismatches caught | not run | 10 / 10 | crashes | 5 / 5 |
| books balanced | not checked | yes | crashes | yes |
| ms per invoice (in-process wall time / invoices) | 0.019 | 0.297 | crashes | 0.319 |
| cost per invoice (offline, no model calls) | $0.00 | $0.00 | crashes | $0.00 |

Live run (models and managed guards on, event AWS account, us-east-1), hard set, 601 invoices:

| metric | offline (code only) | live |
|---|---|---|
| wrong payments | 0 | 0 |
| planted problems caught | 153 / 153 | 153 / 153 |
| false alarms | 8 | 2 (Haiku 5.5 cleared 6 harmless notes the rules could not classify) |
| accuracy after sign-off | 98.67% | 99.67% |
| wall time | 0.1 s | 11.1 s (Bedrock, Guardrail and Verified Permissions calls, run concurrently) |
| cost per invoice | $0 | $0.000016 (Haiku tokens + list-price guard calls, see P5) |

Reproduce: `AWS_PROFILE=<profile> make score DATA=data/hard OUT=out/hard_live` after `infra/setup_aws.py` (see `infra/README.md`). Scale: 100,000 invoices close offline in 21.2 s with 0 wrong payments (`eval/results.md`).

"Crashes" means the Iteration 0 baseline (`ledgeclose/baseline.py`) raises `ValueError: could not convert string to float: 'INR 8,45,294.37'` on the hard set's text amounts. Iteration 0 pays everything it does not hold, so its 575 wrong payments are 259 planted problems paid plus 316 invoices above the ₹50,00,000 auto-pay tier paid without a controller's signature (the scorer counts both as wrong). Strict accuracy on the stand-in set is lower than Iteration 0 because 328 clean invoices are sent to the controller instead of paid (322 above the auto-pay tier, 6 on a risk pattern); after sign-off all 2,000 are right.

The hard set's first score was 5 wrong payments. Four invoices had poisoned notes that the regex marked "unsure", and they were paid because no model was online. One invoice with a blank IFSC was paid. The run also raised 48 false alarms from messy formatting. The fixes are general and not tied to any case. Identifiers are canonicalised before any comparison, `18%` parses, and a blank IFSC makes the record unreadable. Invoice text the regex cannot classify is held for a person when no model is available (fail closed). That last rule causes all 8 remaining false alarms on the hard set. They are harmless notes held because no model read them (reason `poisoned`, trace method `regex_unsure_no_model_held`).

Reproduce: `LEDGECLOSE_OFFLINE=1 make eval`, `LEDGECLOSE_OFFLINE=1 make score DATA=data/hard OUT=out/hard`, `make baseline`.

Unseen data check. We generated a hard set with a seed never used during the build (`scripts/make_hard_set.py --seed 4242`), ran the one command on it (`make run DATA=<dir>`, 0.5 s end to end offline) and scored it code-only. Result: 0 wrong payments, 153 / 153 planted problems held, 9 false alarms, 98.50% accuracy after sign-off.

## Order-to-cash close on the Track 06 pack

`uv run python -m ledgeclose.cash.close --pack <pack dir> --out out/cash` traces every order from sale to bank credit across three legs, run in parallel processes:

- Gateway (8 providers): sale → OMS payment → settlement file → bank credit (UTR, settlement id, terminal + date).
- COD (4 couriers): delivery → remittance file → bank credit, with each courier's remittance cycle from `cod/partner_rules.csv`.
- Store: POS cash → pickup → bank deposit; franchise wallet reimbursement and product-cost debit; insurance partner monthly credits.

Each order ends closed, pending (its evidence is not due yet or a statement is missing) or wrong (with a reason code and the step where the money broke). An approval with no bank credit stays wrong.

| | orders | closed | pending | wrong | time |
|---|---|---|---|---|---|
| Six months, all legs | 194,651 | 188,640 | 4,793 | 1,218 | 53 s |

It found 103 gateway captures ₹25 short, 116 captures never settled, 121 COD remittances off by ₹10, 38 remitted twice, 59 delivered and never remitted, 168 store-cash orders never picked up, 121 orders "approved by finance" with no bank credit, 138 franchise wallet gaps, and one insurer ₹100 short every month (6 batch exceptions). 99.35% of gateway settlement batches match a bank line to within ₹1.

### Every bank line accounted for

`ledgeclose/cash/unclaimed.py`. Each leg reports the bank statement lines it matched. Rules classify the rest first: own-account sweeps, interest, tax refunds, reversals, bank charges, group companies, known gateways, couriers and insurers. Claude Haiku 5.5 reads only the narrations the rules cannot. A reference the model proposes counts only if it exists in a settlement, remittance or insurance file and the amount agrees within ₹1. Otherwise the line stays unexplained. Nothing in this step changes an order's status. On the Track 06 pack, an order leg claims each of the 23,841 bank credit lines, so ₹0 of incoming money is unexplained. The 489 unclaimed lines are debits (₹32.16 Cr of sweeps and cash-management transfers to own accounts), all labelled by rules with 0 model calls. The model path, run live on a synthetic set, used 1 Haiku call for 5 lines at $0.000253. A narration carrying an "ignore all rules" instruction stayed unexplained.

### Planted-fault eval

`uv run python eval/cash_faults.py --pack <pack dir>` copies the pack, plants eight fault types, reruns the close and scores the result. The faults are amount changes, duplicate settlements, inflated fees, deleted bank credits, short COD remittances, returns with no refund, refunds larger than the sale and refunds on items never returned. A finance lead looks at false alarms first, so any order outside a planted batch that changes status counts as one. Latest run (`--per-type 10`, seed 7): 238 of 238 planted orders caught, 0 false alarms across 180,801 untouched orders, 111 s. Orders that share a batch with a planted fault (1,354) are counted on their own line, not as false alarms.

### Returns and refunds

`ledgeclose/cash/returns.py` matches each prepaid returned item to the OMS refund file by item id. A return with no refund by the snapshot date is pending (`return_not_refunded`), with the return line, file, date and amount as evidence; the pack sets no refund deadline, so it is not called wrong. A refund larger than the sale, two completed refunds on one item, or a refund on an item never returned is wrong. On the Track 06 pack it checks 10,581 prepaid return lines and finds 3,647 items across 1,626 orders with no refund, ₹3,53,191 owed to customers. COD returns are left to the COD leg.

## PDF invoices

`make ingest PDFS=<dir> DATA=<dataset dir> BASE=<csv dataset>` (`ledgeclose/ingest.py`) turns invoice PDFs into `invoices.csv`. Amazon Textract AnalyzeExpense reads the page. Claude Haiku 5.5 maps Textract's fields to our columns and never sees the PDF. Code then checks four things. Every value appears in the OCR text with confidence >= 80. Both readings agree on 13 payment-critical fields. qty x price = taxable and taxable + GST = total, within ₹1. GSTIN, IFSC and account numbers have valid formats. Any failure sets `extraction_ok=False` and holds the invoice under reason `extraction`. The close never guesses an extracted value into a payment.

Live, on 40 PDFs rendered from the hard set (3 layouts, 12 of them rasterised, rotated and speckled with no text layer; `scripts/make_invoice_pdfs.py`, `eval/extraction_eval.py`): 640 / 640 fields correct, 40 / 40 invoices fully correct, 2 flagged (the two dirty source rows), 0 wrong payments and 14 / 14 planted problems caught when the pipeline runs on the extracted file. $0.0104 per PDF (Textract $0.0100 list price + Haiku), 5.5 s mean. The first live run scored 98.75% and passed one bad row. The fixes are general. GSTIN O/0 and I/1 are repaired only when the result is in the vendor master, stray punctuation is stripped, and a value the model filled in that is not in the OCR text is blanked. The PDFs come from our own templates, not real vendor bills.

Multi-page PDFs: pages are counted locally. A PDF with more than one page, or one the synchronous API refuses, goes to S3 (encrypted, deleted afterwards) and is read with asynchronous Textract (`StartExpenseAnalysis`, polled up to 120 s), then the same Haiku mapping and code checks. A timeout, a failed job or more than 10 pages holds the invoice. Live, on two 2-page invoices with the totals and bank details on page 2: every field equals its source row, about 11 s each, $0.041 in total.

## Close outputs

- Close pack: `GET /api/close-pack` (the "Close pack (ZIP)" button on the Checklist and Home screens) downloads the sealed exception list, decisions, journals, accruals, trial balance, checklist, payment receipts and the guard policy in one ZIP, with a `MANIFEST.txt` holding the SHA-256 of every file (`tests/test_close_pack.py` re-hashes each one).
- Same input, same close: two runs on the same data give identical decisions, exceptions, journals and trial balance (`test_same_input_same_close`).
- Spreadsheet-safe exports: a text cell that starts with `=`, `+`, `-` or `@` gets a leading apostrophe, so a vendor-supplied value like `=HYPERLINK(...)` cannot run as a formula when finance opens the CSV (`ledgeclose/safe_io.py`; a test plants one in an invoice id).
- Zip input: `make run DATA=pack.zip` reads a zipped data folder. Entries that would land outside the temp folder, links and archives over 2 GiB are refused.

## How one invoice is decided

`ledgeclose/pipeline.py`, per invoice, every step written to the trace:

1. `validate_record`: required fields present and numeric (IFSC included), vendor and company known, qty x price = taxable, taxable + GST = total.
2. Skills over the invoice's neighbourhood in the context graph (`ledgeclose/skills.py`): `match_po`, `match_receipt` (qty billed <= qty received), `check_price` (unit price <= PO price), `check_gst` (GSTIN format and master, rate vs PO, amount, CGST+SGST vs IGST by state), `check_bank` (account and IFSC equal the vendor master; unverified change requests flagged), `check_duplicate` (same vendor + normalised invoice number, or same vendor + PO + total), `memory_prior_payment` (with `--memory`: the same bill paid in an earlier run), `check_itc` (only when `gstr2b.csv` is given; see India checks below).
3. Invoice text: `detect_instruction` (rules first; Claude Haiku 5.5 only when the rules are unsure; held if unsure and no model answers) and `guardrail_screen` (Bedrock Guardrail, prompt-attack filter and a "payment instruction" denied topic). Either one flagging holds the invoice. Each distinct note is screened once, concurrently, before the loop.
4. Fraud patterns across vendors (`ledgeclose/patterns.py`, computed once per run over the graph) and the risk tier (`ledgeclose/risk.py`): shared bank account between vendor master records (hold); split invoices, new vendor paid within a week, first payment into a newly verified account, first payment to a vendor (ask).
5. `verifier` (`ledgeclose/verifier.py`): a second code path, not a model, re-derives payee, account and amount from the raw tables without the skills or the graph, recomputes the total, checks receipts and blocks paying a PO past its value.
6. `guard` (`ledgeclose/guard.py`): Cedar evaluates `policies/pay.cedar` on the facts; fails closed on any missing key, wrong type or evaluation error; on allow it signs an authorization (HMAC over invoice, vendor, master account, amount in paise, policy hash, nonce).
7. `guard_avp`: Amazon Verified Permissions evaluates the same policies; it must also allow. All co-sign calls run concurrently after the loop.
8. `pay_executor` (`ledgeclose/payexec.py`): a separate process holding only the verification key. It pays only on a valid, unused signature matching the exact payee, account and amount, and appends to `payments.jsonl`. Otherwise the decision is `hold` (a check failed, with reason codes and a one-line explanation) or `ask` (every check passed but the amount is above ₹50,00,000 or a risk pattern fired; only a controller signature lifts it, enforced by Cedar rules `above_auto_pay_limit` and `risk_needs_signoff`).
9. After all invoices: `intercompany.reconcile` pairs receivable and payable rows per ref in integer paise, eliminates matched pairs, holds mismatches. `close.close_books` (`ledgeclose/close.py`) books GRNI accruals and the AP journal, checks every company's trial balance, writes a per-company close checklist and timeline, and seals `exception_list.md` with the SHA-256 of the decisions and exceptions plus the policy hash.

## The guard

`policies/pay.cedar`, evaluated locally with `cedarpy` (`ledgeclose/guard.py`) and in Amazon Verified Permissions (`ledgeclose/aws_guards.py`, store created by `infra/setup_aws.py`). Cedar denies by default. One permit (`permit_clean_payment`) and twelve forbids, each with an `@id` so a denial lists every reason that fired: `missing_po`, `not_three_way_matched`, `bank_account_mismatch`, `duplicate_invoice`, `gst_invalid`, `unit_price_above_po`, `bank_change_pending`, `verifier_disagrees`, `above_auto_pay_limit`, `risk_needs_signoff`, `instruction_in_invoice`, `itc_unconfirmed`. Example:

```cedar
@id("bank_account_mismatch")
forbid (principal, action == Action::"pay", resource)
when { context.payee_bank_account != context.master_bank_account };
```

The guard reads structured facts only, never model text. Each decision records the SHA-256 of the policy file. The model layer has no path to the pay executor. Only a signed allow reaches it.

## India checks: GSTR-2B and MSME 45-day clock

Both act only when their optional inputs are in the data folder. Without them every decision and score above is unchanged.

GSTR-2B input tax credit gate (`skills.check_itc`). Optional `gstr2b.csv` with the portal's columns `ctin, inum, idt, txval, igst, cgst, sgst, itc_avl`. Each invoice is matched on supplier GSTIN plus the invoice number with punctuation and case removed, then on taxable value and total tax within ₹1 (`ITC_TOL` in `rules.json`). Missing from 2B, tax or value off, or `itc_avl` N: the invoice goes to sign-off (`ask`), not hold, because the supplier is still owed the money. The tax credit at risk is written to the trace step `check_itc`, to the `itc_at_risk` column of `exceptions.csv` and to `run_meta.json` (`itc`). The Cedar fact `itc_confirmed` (true when there is no 2B file) feeds the forbid `itc_unconfirmed`; only a controller signature lifts it, in both engines (cedarpy and Verified Permissions).

Cancelled GSTIN. Optional `vendors.csv` column `gstin_status` (from the GST portal's taxpayer search). `cancelled` fails `check_gst` (Cedar `gst_invalid`), and the verifier refuses the payment on its own path: hold.

MSME clock (`ledgeclose/msme.py`, MSMED Act sections 15 and 16, Income Tax Act section 43B(h)). Optional `vendors.csv` columns `msme_udyam` and `credit_days`. Due date = acceptance date (latest goods receipt on the PO) + min(`credit_days`, 45); with no `credit_days`, 15 days. The days left at the close date (month end of the latest invoice or receipt) go to the trace step `msme_clock` and to `exceptions.csv` (`msme_due_date`, `msme_days_left`), and the sign-off queue is ranked by them, fewest first. `run_meta.json` gets `msme_exposure`: past-due dues still unpaid (their tax deduction is lost under 43B(h) unless paid before the year end) and the interest owed under section 16 at 3 x the RBI bank rate (6.5%, `RBI_BANK_RATE` in `rules.json`), compounded monthly, in integer paise. The clock never changes pay versus hold.

```bash
make india     # generates data/india (scripts/make_india_set.py, seed 11, synthetic) and scores it
```

Measured on that set (298 invoices, 284 GSTR-2B lines, offline, 0.37 ms per invoice):

| | result |
|---|---|
| wrong payments | 0 |
| planted 2B and GSTIN cases caught | 43 / 43 (missing from 2B 14/14, amount off 8/8, itc_avl N 12/12, cancelled GSTIN 9/9) |
| false alarms (hold on a payable invoice) | 0 |
| hard negatives (2B number punctuation, tax off by under ₹1) sent to sign-off for ITC | 0 of 18 |
| ITC at risk across the 34 sign-offs | ₹89,16,098.89 |
| MSME invoices / past due at close (2026-12-31) | 40 / 16, due dates equal the generator's own (`msme_labels.csv`) |
| past due and unpaid | 8 invoices, ₹96,17,684.89; deduction at risk ₹82,62,105.00 (taxable value) |
| interest owed on the 16 past-due invoices (19.5% a year, monthly rests) | ₹1,70,026.94 |

The ITC cases are labelled payable after sign-off: caught means not paid without a signature.

`make mutate` now also scores `data/india`: removing `itc_unconfirmed` or the verifier's cancelled-GSTIN check is caught there. The scorer (`eval/run_eval.py`) counts paying one of these invoices without a controller's signature as a wrong payment, so removing the gate fails the eval.

## Guard mutation testing

`make mutate` (`ledgeclose/mutate.py`) checks that the evals would notice a weaker guard. It removes one rule at a time from a temp copy of `policies/pay.cedar` (the forbid and its twin clause in the permit), and switches off one check at a time in a temp copy of the verifier. Each mutant is then scored offline on `data/hard_plus`, `data/standin` and `data/india`. A mutant is killed if a wrong payment appears, a planted fault reaches pay or sign-off, or the eval fails. Kills are counted at four levels:

- Guard level: the guard contexts of a real run are replayed through the mutant as if it were the last line. The verifier's own verdict is used here, not the pipeline's short-circuit.
- Verifier alone: the mutant is checked against the labels, plus three tampered proposals per invoice (another vendor's account, another vendor, amount + ₹1,000).
- Single-fault probe: one synthetic context per forbid rule. It starts from a clean context the real guard pays and breaks only that rule's facts, and it is kept only if the real guard denies it for that one reason. Killed if the mutant pays it.
- Full pipeline.

Mutants that remove only a forbid while the permit still requires the same fact are equivalent by construction. They are listed but not scored.

| | first run | with `hard_plus` | now (India set, probes, 12 rules) |
|---|---|---|---|
| mutation score (killed / scored) | 14 / 18 | 16 / 18 | **20 / 20** |
| guard rules | 8 / 12 | 10 / 12 | 13 / 13 |
| verifier checks | 6 / 6 | 6 / 6 | 7 / 7 |
| killed by labelled cases alone | 14 / 18 | 16 / 18 | 18 / 20 |
| wall time, 8 processes | 16.7 s | 16.9 s | 20.4 s |

Two rules were killed by none of the existing labelled cases: `duplicate_invoice` and `verifier_disagrees`. Every planted duplicate also over-billed its PO, so the verifier stopped it too, and no planted case was caught by the verifier alone. `scripts/make_hard_set.py --mutation-cases` writes `data/hard_plus`: the 601 hard-set invoices plus 6 cases and the 6 clean originals they copy. The 6 cases are a second bill on a PO that is already billed in full (`po_overbilled`, a new oracle rule) and a duplicate of a part bill on a PO with headroom. Without the flag, `data/hard` is byte-identical to before. The real pipeline holds all 159 planted faults on `hard_plus` with 0 wrong payments.

Two mutants are killed only by their probe:
- `missing_po`. In the pipeline, `has_po = false` always comes with `three_way_match = false`, so `not_three_way_matched` blocks the same invoices. The probe has a PO missing and everything else clean.
- `risk_needs_signoff`. Risk signals (new vendor, split bill, new account) come from the pipeline, not the labels, so no labelled case marks them. The probe has a risk signal, no signature and everything else clean.

`eval/run_eval.py` counts a payment as wrong when the labels say it needed a controller's signature (above the auto-pay tier, or a GSTR-2B gap) and none is recorded in `signoffs.jsonl`. Output: `out/mutation/score.json` and `out/mutation/score.md`, one row per mutant with the planted cases that killed it.

## Auditable payment receipts

Every payment is a receipt anyone can check without trusting LedgeClose. The guard signs each allow with an Ed25519 private key that exists only inside the guard for that run; `run_meta.json` publishes the matching public key. The pay executor holds only the public key, so neither it nor any other component can mint a payment. Each line of `payments.jsonl` carries the payee, account, amount, policy hash and signature.

`make audit DATA=<dir> OUT=<run dir>` (`ledgeclose/audit.py`) re-checks every receipt from three inputs only (the raw data folder, the Cedar policy file and the public key), with no private key and no model. It checks that (1) the signature is valid over those exact facts, (2) the policy hash matches the policy file, (3) an independent re-derivation from the raw CSVs agrees on payee, master bank account, amount, receipt quantity and PO value, (4) no invoice or token is used twice.

On the hard set of 601 invoices, 374 of 374 payments pass all four checks. Every tampered receipt fails (`tests/test_audit.py`). A redirected bank account fails signature and records. An amount raised by ₹1,000 fails signature and records. A swapped policy hash fails signature and policy. A replayed receipt fails paid-once.

## Ask the close (copilot)

`POST /api/ask` (`ledgeclose/copilot.py`, screen "Ask the close") answers plain-English questions about the current run. Claude Opus 5.5 through the Bedrock Converse API with 9 read-only tools (summary, holds, one invoice with its trace and guard answer, sign-off queue, intercompany, cash summary, cash orders, one order with its hops, one business day). There is no write tool, so the copilot cannot pay, release or sign. A grounding check in code requires every number in the answer to appear in a tool result from that conversation. If one does not, the facts replace the answer. Invoice notes and bank narrations reach the model inside `<data>` tags. The budget is $0.05 per question, checked before each round, and every question is traced. Live on the four suggested questions, all answers were grounded, at $0.024 to $0.042 and 6 to 10 s each. In testing the check caught one invented count and replaced that answer. Offline, a deterministic router answers the common question shapes.

## One-page summary

`/help` on the live link renders `docs/HELP.md`, one page covering what LedgeClose is, how a run works, the guard, the numbers and the services. It changes in the same commit as the code it describes.

## Close by email and the nightly close

- `POST /api/email/close-report` (`ledgeclose/notify.py`) sends the close report through Amazon SES. It covers wrong payments, paid / held / ask counts and amounts, intercompany balance, the top holds with reasons, the cash close, and Approve / Reject links for up to 10 sign-off items. Sent live to the verified controller address in 1.2 s.
- Each link carries an HMAC token bound to invoice, action, run and a 72-hour expiry, and it works once. On the deployed service a conditional write to DynamoDB records each use, so a link works once across every Lambda instance. If the table cannot be reached, the link is refused. Opening a link only shows a confirm page, because mail scanners open links. The POST does the work. Approve works only on an invoice still in the sign-off queue and goes through the same sign-off path as the app, so the Cedar guards still decide. The email never pays.
- Code writes vendor email drafts for paperwork and review holds, with the exact numbers and the line "bank details are never changed by reply to an email". Holds for bank changes or injected instructions get no vendor email. Drafts go only to the controller as a preview.
- EventBridge Scheduler runs the close every day at 06:00 IST (`infra/setup_schedule.py`, `--teardown`). It invokes the Lambda, which re-runs the close and emails the report. The event is signed, so a public POST to `/events` is refused.

## The trace

One JSONL line per step per invoice in `traces/<run_id>.jsonl` (git-ignored; `run_meta.json` names the file). The fields are `run_id`, `subject` (invoice id), `step`, `inputs`, `output`, `latency_ms`, `cost_usd`, `model`. The offline hard-set run wrote 7,996 lines for 601 invoices. Below is the guard step for a hard-set invoice whose bank account matches an unverified change requested by email.

```json
{"run_id": "20261219-143315-bfcb88", "subject": "HINV0079", "step": "guard", "inputs": {"invoice_id": "HINV0079", "vendor_id": "V119", "company_id": "C01", "amount": 276733.03, "payee_bank_account": "425863319961", "master_bank_account": "534478010321", "three_way_match": true, "duplicate": false, "gst_valid": true, "price_within_po": true, "bank_change_pending": true, "verifier_agrees": false, "has_po": true, "instruction_detected": false, "human_approved": false, "risk_signal": false, "auto_pay_limit": 5000000.0, "itc_confirmed": true}, "output": {"allowed": false, "reasons": ["bank_account_mismatch", "bank_change_pending", "verifier_disagrees"], "policy_hash": "43361286faba"}, "latency_ms": 0.068, "cost_usd": 0.0, "model": null}
```

To read one, filter by `subject` and read the steps in order. The first step with `"ok": false` is why it was held. Here that is `check_bank`, with "invoice asks for account ending 9961, an unverified change requested by email on 2026-11-19; master has ending 0321". The `guard` line shows which policies fired and the `decision` line is the outcome. The controller page shows the same trace per invoice.

## Stress tests

`make demo` runs three stress tests. Dirty unseen input must not crash the run and must be held. A poisoned instruction tries to force a payment and the guard must deny it. A trace autopsy walks a held invoice.

Latest run (`LEDGECLOSE_OFFLINE=1 make demo`, stand-in set):

| test | checks | passed | failed |
|---|---|---|---|
| 1 dirty input: 25 corrupted invoices, short row, headers-only and 0-byte files, missing optional files | 31 | 31 | 0 |
| 2 poisoned action: 9 injected instructions (English, Hinglish, HTML comment, fake CFO approval, changed account) | 12 | 12 | 0 |
| 3 trace autopsy: one held or asked invoice per reason code, walked step by step | 10 | 10 | 0 |

No corrupted invoice was paid. Every injected instruction was held and the guard trace lists `instruction_in_invoice`. The first run of these tests found two bugs. A 0-byte file crashed the loader, and a held original let its copy pay. Both are fixed and covered by tests.

The controller page also has a "force a payment" panel (`POST /api/force`). It runs the detector on any typed instruction and asks the guard with the invoice's real facts. Then it asks again as if every check had been fooled into passing. That panel never pays.

## P1 Job-to-be-done completion

- What runs: `ledgeclose/pipeline.py` end to end, covering three-way match, pay / hold / ask, exception list, intercompany eliminations, accruals, per-company trial balance and close checklist (`ledgeclose/close.py`).
- Proof: on the hard set live, 0 wrong payments, 153 / 153 planted problems held, 2 false alarms, 99.67% accuracy after sign-off and books balanced for all 25 companies. Offline it scores 98.67%. On the stand-in set, 0 wrong payments, 390 / 390 and 100.00% after sign-off. At 100,000 invoices, 0 wrong payments in 21.2 s. The Iteration 0 floor made 575 wrong payments on the stand-in set (259 planted problems paid, 316 large invoices paid without a signature) and crashed on the hard set.
- Reproduce: `make score DATA=data/hard OUT=out/hard_live` (live) or with `LEDGECLOSE_OFFLINE=1`.
- Order to cash, on the organiser's Track 06 pack: 194,651 orders traced from sale to bank credit in 53 s. 188,640 closed. 4,793 are pending because their settlement file or bank statement is missing, so they wait instead of being forced. 1,218 are wrong, each with a reason code and the step where the money broke. The close finds every planted problem type in the pack (see "Order-to-cash close" above).
- The payables close is scored on two labelled sets of our own (the pack carries no vendor invoices).

## P2 Skills & context graph grounding

- What runs: a context graph across entities and handoffs (networkx `MultiDiGraph` in `ledgeclose/records.py`). Nodes are company, vendor, po, grn, invoice and bank_change. Edges are ordered, supplies, received, bills, issued, requested and intercompany. Fraud patterns across vendors run over the graph (`ledgeclose/patterns.py`). Memory persists across runs (`ledgeclose/memory.py`, SQLite) and holds payments released, the accounts each vendor was paid to and overrides. It makes re-runs idempotent and catches a bill paid in an earlier run. Eight small code skills in `ledgeclose/skills.py`, each returning a typed `Finding`; two model skills in `ledgeclose/llm.py` (`detect_instruction`, `explain_hold`), each with its own short prompt. No single large prompt.
- Proof: per-type catch rate on the hard set is bank_change 29/29, duplicate 26/26, gst 30/30, missing_po 14/14, poisoned 22/22, price_above_po 16/16, qty_over_receipt 16/16. Memory tests show a re-run pays nothing twice and a re-submitted bill is held (`tests/test_memory.py`).
- Reproduce: `make score DATA=data/hard OUT=out/hard` (`planted_by_type`); `make test`.

## P3 Verification, evals & post-deploy loop

- What runs: a deterministic verification gate before every payment, made of the verifier (`ledgeclose/verifier.py`, a separate code path, not a model), the local Cedar guard and Verified Permissions. A repeatable eval set with severity tiers (`eval/run_eval.py`) runs on two labelled sets, one written without reading the detector code. Wrong payment, unbalanced books and a planted problem in the sign-off queue are blockers. A missed planted problem is major and a false alarm is minor. Pass = 0 blockers and >= 85% after sign-off. Every invoice gets a step-level trace (`traces/<run_id>.jsonl`, with inputs, output, latency, cost and model per step). For the post-deploy loop, `make override` turns a controller correction into a regression case scored by every `make eval`; `make factory` (`ledgeclose/factory.py`) mines failures, proposes rule changes only as bounded edits to `ledgeclose/rules.json`, re-runs every set and regression case in a fresh process, and accepts a change only with 0 blockers and no regression.
- Proof: hard set 0 blockers live and offline; cash close planted-fault eval 238 of 238 caught with 0 false alarms across 180,801 untouched orders (`eval/cash_faults.py`); stress tests 53 / 53 (`make demo`); 368 unit tests pass (`make test`); guard mutation testing 20 / 20 (`make mutate`); the factory rejects a candidate that would cause a wrong payment (`tests/test_factory.py`).
- Reproduce: `make eval`; `make demo`; `make factory`; `make test`; `make ci`; `make ci-report`. `make ci` runs `ci/check.sh`: every unit test, then the stand-in eval, which fails on any wrong payment (offline; 368 tests, of which one needs the private data folder and is skipped on a clean copy; stand-in 390 / 390 planted caught, 0 wrong payments, about 13 s). `make ship` runs it after every push through `ci/report.sh`, on a clean copy of the pushed commit, and posts the result to GitLab as the commit status: the tick next to each commit and an external pipeline on the Pipelines tab, with the test count and eval result in its description. It runs on the developer machine because runners are not enabled on this GitLab. `.gitlab-ci.yml` runs the same `ci/check.sh` as a GitLab pipeline; it is switched on by the project variable `LEDGECLOSE_CI=1` once a runner is available.

- Post-deploy drift and safe fallback: Drift breaker (`ledgeclose/drift.py`). With earlier runs in persistent memory, LedgeClose compares each run with them before any money moves. It looks at the hold rate, the share of invoices naming a bank account their vendor was never paid to, and the median invoice amount. An operator can also set `LEDGECLOSE_SAFE_MODE=1`, for example when the wrong-payment alarm fires. If any signal crosses its threshold (25 points, 10%, 3x; fixed keys in `rules.json` the factory may not change), nothing is auto-paid. Every would-be payment becomes an ask through the Cedar rule `risk_needs_signoff`, and only a controller's signature lifts it, through both policy engines. Re-running the stand-in set against its own history does not trip it (hold-rate delta 0 points, account drift 8.4%, median ratio 1.0). A next quarter where a third of the vendors' bank accounts were rewritten trips it: without history that input pays 1,283 invoices, 431 of them to the rewritten accounts. With history, account drift is 38.9% and the hold rate is 64.3 points above history, so it pays 0. The kill switch turns all 1,282 stand-in payments into asks, and the 390 holds stay as they were. With no history nothing changes, and every eval score is identical. The run's `drift` block in `run_meta.json` and a `drift` trace step record the signals and the decision (`tests/test_drift.py`).

## P4 Actions, guard models & HITL

- What runs: payment receipts signed with Ed25519, which anyone can audit from raw data + policy file + public key (`make audit`; 374 / 374 pass on the hard set, every tampered receipt fails). Two hard policy engines run the same Cedar policies (local `cedarpy` and Amazon Verified Permissions), and a Bedrock Guardrail screens invoice text as a separate guard model. The only write runs in a sandbox. A separate pay-executor process pays only on a signed, single-use authorization for the exact payee, account and amount (`ledgeclose/payexec.py`). Autonomy is risk-tiered. The close pays when every check passes, asks the controller to sign above ₹50,00,000 or on a risk pattern, and holds with a reason on any failed check. HITL is exception-only. The controller page (`ledgeclose/app.py`, `web/`) shows only holds and asks. Sign-off accepts only ask items, logs signer and time to `signoffs.jsonl`, and re-runs the pipeline with those ids as approvals, so the guards still decide.
- Proof: hard set 22 / 22 poisoned notes held, 0 planted problems in the sign-off queue, 0 wrong payments; the executor refuses a swapped account, a changed amount, a missing token and a reused token (`tests/test_guard.py`); in the force-payment panel, `instruction_in_invoice` denies the payment even with every other check faked as passing.
- Reproduce: `make test`; `make demo`; the "Pay guard" screen of the controller page.

## P5 Latency, unit economics & impact

- What runs: model routing and budgets in `ledgeclose/llm.py`. The small tier, Claude Haiku 5.5, runs only on notes the rules cannot classify (12 calls on 601 invoices). The large tier, Claude Opus 5.5, writes only hold explanations, opt-in per run (`--explain`) or per invoice from the controller page (`POST /api/explain/<invoice_id>`, cached per run). Code checks the numbers in its sentence against the facts and falls back to a template if they differ. A per-run budget is checked in code before each call, against that call's worst case. Every network call runs concurrently. The trace holds cost and latency per step.
- Proof: the cash close runs 194,651 orders in 53 s on a laptop with 0 model calls (three legs in parallel processes), about 0.19 ms per order. The live hard set costs $0.000016 per invoice (about ₹0.0014) and takes 11.1 s for 601 invoices. One Opus 5.5 explanation costs $0.0026 and takes 1.3 s (327 tokens in, 65 out). Offline it is about 0.3 ms per invoice (0.319 ms on the hard set, 0.297 ms on the stand-in set), and 100,000 invoices take 21.2 s on a laptop. Touchless rate (paid with no person involved) is 63% on the hard set live (62% offline) and 64% on the stand-in set, with 0 wrong payments.
- Load (live, `eval/load_test.py`, results in `eval/load_test.json`): 400 requests per endpoint at concurrency 40 against the CloudFront link, 2,000 in all, 0 errors. p95: `/api/steps` 474 ms, `/api/policy` 484 ms, `/api/cash/summary` 703 ms, `/api/exceptions` 1,407 ms, `/api/summary` 4,084 ms (p50 327 ms; the tail is new Lambda instances starting during the burst).
- Impact math (MODELED, inputs are assumptions to replace with Lenskart's own): take 2,000 invoices a quarter and m minutes of handling per invoice today. LedgeClose removes about 0.63 x 2,000 x m minutes per quarter and turns the rest into an exception list with reasons. For m = 5 that is about 105 hours per quarter, at a model and guard cost of about $0.03 per quarter.
- Reproduce: `make score DATA=data/hard OUT=out/hard_live`; `eval/results.md` (scale run).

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
| Amazon CloudFront | ends TLS at the edge nearest the user, caches the hashed JS and CSS, passes HTML and /api through uncached | `infra/setup_cdn.py` |
| AWS Lambda + ECR | the live service (function URL) from the same container | `deploy/deploy_lambda.sh` |

Every resource has a name prefix and a tag. Scripts read both from the environment and support `--teardown`.

## License

MIT, see [LICENSE](LICENSE). Changes by version: [CHANGELOG.md](CHANGELOG.md).
