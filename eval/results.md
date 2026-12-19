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

