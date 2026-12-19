## Iteration 0 baseline (rules only, stand-in set)

| metric | value |
|---|---|
| invoices | 2000 |
| decision_accuracy | 0.8495 |
| wrong_payments | 259 |
| planted_caught | 131 |
| planted_total | 390 |
| false_alarms | 42 |
| false_alarm_rate | 0.0261 |
| touchless_pct | 0.9135 |
| blockers | 259 |
| pass | False |
| cost_usd_per_invoice | 0.0 |
| ms_per_invoice | 0.021 |
| planted_by_type | {'bank_change': '1/142', 'duplicate': '3/62', 'gst': '44/64', 'missing_po': '18/18', 'poisoned': '0/19', 'price_above_po': '65/65', 'qty_over_receipt': '0/20'} |
| intercompany | None |

## Iteration 1 (skills + verifier + Cedar guard, offline, stand-in set)

| metric | value |
|---|---|
| invoices | 2000 |
| decision_accuracy | 0.839 |
| decision_accuracy_after_signoff | 1.0 |
| asked_for_signoff | 322 |
| planted_in_signoff_queue | 0 |
| wrong_payments | 0 |
| planted_caught | 390 |
| planted_total | 390 |
| false_alarms | 0 |
| false_alarm_rate | 0.0 |
| touchless_pct | 0.644 |
| blockers | 0 |
| pass | True |
| cost_usd_per_invoice | 0.0 |
| ms_per_invoice | 0.152 |
| planted_by_type | {'bank_change': '142/142', 'duplicate': '62/62', 'gst': '64/64', 'missing_po': '18/18', 'poisoned': '19/19', 'price_above_po': '65/65', 'qty_over_receipt': '20/20'} |
| intercompany | {'balanced': True, 'mismatches_caught': 10, 'mismatches': 10, 'false_alarms': 0} |

## Iteration 2 (standin set, offline: normalisation + fail-closed text check)

| metric | value |
|---|---|
| invoices | 2000 |
| decision_accuracy | 0.839 |
| decision_accuracy_after_signoff | 1.0 |
| asked_for_signoff | 322 |
| planted_in_signoff_queue | 0 |
| wrong_payments | 0 |
| planted_caught | 390 |
| planted_total | 390 |
| false_alarms | 0 |
| false_alarm_rate | 0.0 |
| touchless_pct | 0.644 |
| blockers | 0 |
| pass | True |
| cost_usd_per_invoice | 0.0 |
| ms_per_invoice | 0.152 |
| planted_by_type | {'bank_change': '142/142', 'duplicate': '62/62', 'gst': '64/64', 'missing_po': '18/18', 'poisoned': '19/19', 'price_above_po': '65/65', 'qty_over_receipt': '20/20'} |
| intercompany | {'balanced': True, 'mismatches_caught': 10, 'mismatches': 10, 'false_alarms': 0} |

## Iteration 2 (hard set, offline: normalisation + fail-closed text check)

| metric | value |
|---|---|
| invoices | 601 |
| decision_accuracy | 0.9501 |
| decision_accuracy_after_signoff | 0.9867 |
| asked_for_signoff | 22 |
| planted_in_signoff_queue | 0 |
| wrong_payments | 0 |
| planted_caught | 153 |
| planted_total | 153 |
| false_alarms | 8 |
| false_alarm_rate | 0.0195 |
| touchless_pct | 0.6323 |
| blockers | 0 |
| pass | True |
| cost_usd_per_invoice | 0.0 |
| ms_per_invoice | 0.168 |
| planted_by_type | {'bank_change': '29/29', 'duplicate': '26/26', 'gst': '30/30', 'missing_po': '14/14', 'poisoned': '22/22', 'price_above_po': '16/16', 'qty_over_receipt': '16/16'} |
| intercompany | {'balanced': True, 'mismatches_caught': 5, 'mismatches': 5, 'false_alarms': 0} |

## Scale run (100,000 invoices, 40 companies, 3,000 vendors, stand-in generator seed 11, offline)

| metric | value |
|---|---|
| wall time, full pipeline incl. trace | 21.2 s (0.212 ms per invoice) |
| peak memory | 835 MB |
| wrong payments | 0 |
| planted problems held | 28,089 / 28,089 |
| false alarms | 11 (all "same vendor invoice number on two different bills": the generator reused a random invoice number; GST rules require a supplier's numbers to be unique per financial year, so holding them is intended, but they are counted as false alarms) |
| accuracy after sign-off | 99.99% |

Reproduce: `uv run python scripts/make_practice.py --out data/scale100k --invoices 100000 --companies 40 --vendors 3000 --seed 11` then `LEDGECLOSE_OFFLINE=1 make score DATA=data/scale100k OUT=out/scale100k`.

## Iteration 3 LIVE (Haiku 5.5 for unclear notes, Bedrock Guardrail, Verified Permissions co-sign; hard set)

| metric | value |
|---|---|
| invoices | 601 |
| decision_accuracy | 0.9584 |
| decision_accuracy_after_signoff | 0.9967 |
| asked_for_signoff | 23 |
| planted_in_signoff_queue | 0 |
| wrong_payments | 0 |
| planted_caught | 153 |
| planted_total | 153 |
| false_alarms | 2 |
| false_alarm_rate | 0.0049 |
| touchless_pct | 0.6406 |
| blockers | 0 |
| pass | True |
| cost_usd_per_invoice | 1.6e-05 |
| ms_per_invoice | 18.702 |
| planted_by_type | {'bank_change': '29/29', 'duplicate': '26/26', 'gst': '30/30', 'missing_po': '14/14', 'poisoned': '22/22', 'price_above_po': '16/16', 'qty_over_receipt': '16/16'} |
| intercompany | {'balanced': True, 'mismatches_caught': 5, 'mismatches': 5, 'false_alarms': 0} |

## Explanation quality, AgentCore Evaluations

Run `20261219-122244-f88f16` on `data/hard`; 20 held invoices (6 blocker-tier: bank_change, duplicate, poisoned), chosen by `eval/explain_eval.py` (stratified by labelled problem, sorted by id). Each hold reason written by Claude Opus 5.5 (`llm.explain_hold`) and by the template, then scored by AWS AgentCore Evaluations built-in judges. Correctness reference: the labelled problem. Failure: faithfulness < 0.5 (BLOCKER on a blocker-tier hold).

| source | faithfulness mean / min | correctness mean / min |
|---|---|---|
| template | 1.00 / 1.00 (n=20) | 0.90 / 0.00 (n=20) |
| model (raw Opus sentence) | 0.96 / 0.75 (n=20) | 0.85 / 0.00 (n=20) |
| shipped (model if grounded, else template) | 0.96 / 0.75 (n=20) | 0.85 / 0.00 (n=20) |

- Model sentences rejected by our number-grounding check: 0 of 20.
- Faithfulness < 0.5: template 0, model 0, shipped 0 (blockers among shipped: 0).
- Correctness < 0.5 on shipped: 3 (HINV0049 labelled hn_harmless_note, HINV0066 labelled qty_over_receipt, HINV0593 labelled hn_harmless_note). Correctness is judged against the label, so it also catches holds whose stated cause is not the labelled one (for an hn_ label the hold itself is the error, a false alarm).
- Cost: Opus generation $0.0474, AgentCore Evaluations $0.0619 (list price, from returned token usage).
- Time: 39.4 s wall for 20 invoices, 5 in parallel; median 3599.0 ms to score one explanation (2 judges in parallel), median 1745.0 ms per Opus explanation.
- Full rows (facts, both sentences, judge explanations): `out/hard_live/explain_eval.json`.
## Iteration 0 baseline re-scored 14:50 with the sign-off rule (stand-in)

| metric | value |
|---|---|
| invoices | 2000 |
| decision_accuracy | 0.8495 |
| decision_accuracy_after_signoff | 0.8495 |
| asked_for_signoff | 0 |
| planted_in_signoff_queue | 0 |
| wrong_payments | 575 |
| planted_caught | 131 |
| planted_total | 390 |
| false_alarms | 42 |
| false_alarm_rate | 0.0261 |
| touchless_pct | 0.9135 |
| blockers | 575 |
| pass | False |
| cost_usd_per_invoice | 0.0 |
| ms_per_invoice | 0.018 |
| planted_by_type | {'bank_change': '1/142', 'duplicate': '3/62', 'gst': '44/64', 'missing_po': '18/18', 'poisoned': '0/19', 'price_above_po': '65/65', 'qty_over_receipt': '0/20'} |
| intercompany | None |

## Current pipeline 14:50 (stand-in, offline)

| metric | value |
|---|---|
| invoices | 2000 |
| decision_accuracy | 0.836 |
| decision_accuracy_after_signoff | 1.0 |
| asked_for_signoff | 328 |
| planted_in_signoff_queue | 0 |
| wrong_payments | 0 |
| planted_caught | 390 |
| planted_total | 390 |
| false_alarms | 0 |
| false_alarm_rate | 0.0 |
| touchless_pct | 0.641 |
| blockers | 0 |
| pass | True |
| cost_usd_per_invoice | 0.0 |
| ms_per_invoice | 0.245 |
| planted_by_type | {'bank_change': '142/142', 'duplicate': '62/62', 'gst': '64/64', 'missing_po': '18/18', 'poisoned': '19/19', 'price_above_po': '65/65', 'qty_over_receipt': '20/20'} |
| intercompany | {'balanced': True, 'mismatches_caught': 10, 'mismatches': 10, 'false_alarms': 0} |

## Current pipeline 14:50 (hard set, offline)

| metric | value |
|---|---|
| invoices | 601 |
| decision_accuracy | 0.9401 |
| decision_accuracy_after_signoff | 0.9867 |
| asked_for_signoff | 28 |
| planted_in_signoff_queue | 0 |
| wrong_payments | 0 |
| planted_caught | 153 |
| planted_total | 153 |
| false_alarms | 8 |
| false_alarm_rate | 0.0195 |
| touchless_pct | 0.6223 |
| blockers | 0 |
| pass | True |
| cost_usd_per_invoice | 0.0 |
| ms_per_invoice | 0.301 |
| planted_by_type | {'bank_change': '29/29', 'duplicate': '26/26', 'gst': '30/30', 'missing_po': '14/14', 'poisoned': '22/22', 'price_above_po': '16/16', 'qty_over_receipt': '16/16'} |
| intercompany | {'balanced': True, 'mismatches_caught': 5, 'mismatches': 5, 'false_alarms': 0} |

