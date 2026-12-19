# Decision log

- 11:13 Track 06 Day-Zero Close, role AI Engineer. Idea: LedgeClose, with a vendor bank-change hold as one of its detectors, checked against the vendor master, not MCA (MCA filings do not carry bank accounts).
- 11:13 Guard is a policy engine in front of `pay` (Cedar / Verified Permissions), not an SDK input guardrail inside the agent framework, because the rubric needs an independent guard model or hard policy engine for P4 L4+.
- 11:13 Not building: OCR/PDF ingestion unless the data is PDFs; real payment rails; real registry lookups.
- 11:25 Close practice data not available yet: built a labelled stand-in set (scripts/make_practice.py, seed 7, 2,000 invoices, 32 companies, 7 planted problem types plus hard negatives) so the eval runs now; swap to the organiser's set when it lands.
- 11:30 Iteration 0 baseline (rules only, pay to the account on the invoice): accuracy 84.95%, 259 wrong payments, planted caught 131/390. This is the floor.
- 11:27 Added a third decision, "ask" (all checks pass, amount above ₹50,00,000 auto-pay tier): the brief names pay, hold or ask, and a large clean payment is where a controller should sign. Eval reports strict accuracy and accuracy after sign-off separately; a planted problem reaching the ask queue counts as a blocker.
- 11:28 Iteration 1 on the stand-in set: 0 wrong payments, 390/390 planted, 0 false alarms, books balanced. Not trusted alone (same hand wrote set and detectors): an independent hard set is being written blind to the detector code.
- 11:28 Post-deploy loop: each controller override is copied with its records into data/regressions/ (git-ignored) and scored by `make eval` every run.
