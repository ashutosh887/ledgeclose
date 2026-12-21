# Changelog

Notable changes, newest first. Times are IST on 2026-12-19.

## [Unreleased]
- Drift breaker: a run that drifts from earlier runs (hold rate, new bank accounts, amount scale), or the `LEDGECLOSE_SAFE_MODE` kill switch, stops all auto-pay and sends every payment to sign-off. Rubric L1 to L5 screen, live load test (`eval/load_test.py`), final test table in the README. Decorative dots and sparkle icons removed.
- Close pack: one ZIP of the whole close with a SHA-256 manifest (`/api/close-pack`, button on Checklist and Home). Exports are spreadsheet-safe, `make run` takes a .zip, and a test proves the same input gives the same close. `.gitlab-ci.yml` is back, running `ci/check.sh`, switched on by `LEDGECLOSE_CI=1` once runners are enabled.
- Hindi payment instructions in Devanagari are caught, and any note in an Indian or Arabic script no rule reads is unsure (the model decides; offline it is held). A repeated invoice id in one input is held as duplicate, not listed as paid.
- CI on GitLab: `make ship` runs `ci/check.sh` (unit tests, then the stand-in eval, failing on any wrong payment) on a clean copy of each pushed commit and posts the result as the GitLab commit status (`ci/report.sh`). GitHub Actions and the unused `.gitlab-ci.yml` are removed.
- `make run` stops with a clear error when the folder or invoices.csv is missing or empty, and warns on missing required columns or core files (those invoices are held).
- Animated charts on the home, close detail, exceptions, cash, reconciliation and landing screens. The command palette no longer crashes, and an error boundary keeps one failed screen from blanking the app.
- Re-measured after the scorer change: the Iteration 0 floor now scores 575 wrong payments on the stand-in set (259 planted problems plus 316 large invoices paid without a signature). Stress tests 53 / 53, 356 unit tests.
- Guard mutation testing adds a single-fault probe per Cedar rule and scores the India set: 20 of 20 mutants killed (18 by labelled cases, 2 only by probes), 20 s.
- The scorer counts a payment that needed a controller's signature (above the auto-pay tier, or a GSTR-2B gap) as wrong when no signature is recorded.
- India checks, each active only when its optional input exists. GSTR-2B gate: an invoice missing from 2B, with tax off by over ₹1 or with itc_avl N goes to sign-off with itc_at_risk (Cedar forbid itc_unconfirmed); a cancelled supplier GSTIN holds. MSME clock: due date = acceptance + min(credit_days, 45), sign-off queue ranked by days left, msme_exposure (unpaid past-due dues, section 16 interest in paise) in run_meta. `make india`: 298 invoices, 43 / 43 planted caught, 0 wrong payments, 0 false alarms.
- Prepaid returns with no refund are flagged pending with evidence; over-refunds and refunds without a return are wrong. 1,626 orders, ₹3,53,191 owed on the order-to-cash test pack. Cash fault eval 238 of 238, 0 false alarms.
- Multi-page PDF invoices read with asynchronous Textract through S3.
- Help page with a Try button per feature, every AWS service and screenshots. Data flow page with the pipeline and Sankey charts.
- CloudFront in front of the live service.
- Pages load faster. Responses are gzipped, read endpoints are cached and keyed on the run files, and hashed assets are cached as immutable. The entry bundle went from 557 KB to 90 KB. Screens prefetch on hover, and a schedule warms the live service every 5 minutes.
- New visual design with navy ink, condensed figures, ruled figure grids, count-up on key numbers and loading skeletons.
- Reconciliations lists every source orders are matched against, with expected, received and share matched (new GET /api/cash/recon-sources).

## [0.4.0] 13:45 to 13:55: close by email, copilot, audit
- Amazon SES emails the close report with Approve / Reject links. Each link is single-use across all Lambda instances (DynamoDB conditional write) and still goes through the Cedar guard.
- Nightly close at 06:00 IST on EventBridge Scheduler.
- "Ask the close" uses Claude Opus 5.5 with 9 read-only tools and no write tool. Code checks every number in an answer against the data.
- Ed25519 payment receipts and `make audit`. 374 of 374 payments verified, and every tampered receipt fails.
- An order leg claims each of the 23,841 bank credit lines in the order-to-cash test pack. Haiku reads only the narrations the rules cannot place.
- `make ship` pushes to every remote and redeploys the live link from a clean copy of the commit.

## [0.3.0] 12:38 to 13:39: order-to-cash close and UI
- Cash close on the order-to-cash test pack across gateway, COD and store legs. 193,025 orders traced in 36 s, each closed, pending or wrong, with evidence.
- Planted-fault cash eval. 208 of 208 caught, 0 false alarms.
- S3, Glue and Athena lake over the close pack. DynamoDB payment memory, S3 run archive.
- PDF invoices go through Textract AnalyzeExpense, then Haiku, then code cross-checks. 40 of 40 PDFs read exactly.
- AgentCore Evaluations scores the hold explanations.
- Controller UI with a landing page, day-one home, cash and reconciliation screens, sidebar and command palette.

## [0.2.0] 11:52 to 12:30: managed guards and live deploy
- Amazon Verified Permissions co-signs every payment. A Bedrock Guardrail screens invoice text.
- Fraud patterns across vendors and a risk tier with a Cedar sign-off rule.
- Accruals, AP journal, trial balance per company, sealed exception list.
- Live on AWS Lambda through a function URL. CloudWatch metrics, alarms and X-Ray traces.

## [0.1.0] 11:24 to 11:43: Iteration 0 to first close
- Labelled practice set, eval with severity tiers and the Iteration 0 rules baseline.
- Skills over a context graph, an independent verifier, the Cedar pay guard and intercompany netting.
- Signed allows and a separate pay-executor process.
- Memory across runs, stress tests, overrides turned into regression cases.
