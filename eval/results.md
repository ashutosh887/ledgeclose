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

