# Changelog

All notable changes, newest first. Times are IST on 2026-12-19, the day the project was built.

## [Unreleased]
- Faster pages: gzip, cached read endpoints keyed on the run files, immutable caching for hashed assets, entry bundle 557 KB to 90 KB, screens prefetched on hover, a 5-minute warm-up schedule for the live service.
- New visual design: navy ink, condensed figures, ruled figure grids, count-up on key numbers, skeletons while loading.
- Reconciliations lists every source orders are matched against, with expected, received and share matched (new GET /api/cash/recon-sources).

## [0.4.0] 13:45 to 13:55: close by email, copilot, audit
- Email close through Amazon SES: the close report with Approve / Reject links. Each link is single-use across all Lambda instances (DynamoDB conditional write) and still goes through the Cedar guard.
- Nightly close at 06:00 IST on EventBridge Scheduler.
- "Ask the close": Claude Opus 5.5 with 9 read-only tools and no write tool. Every number in an answer is checked against the data.
- Ed25519 payment receipts and `make audit`: 374 of 374 payments verified, every tamper caught.
- Every one of 23,841 bank credit lines in the Track 06 pack is claimed by an order leg. Haiku reads only the narrations rules cannot.
- `make ship`: push to every remote and redeploy the live link from a clean copy of the commit.

## [0.3.0] 12:38 to 13:39: order-to-cash close and UI
- Cash close on the Track 06 pack: gateway, COD and store legs; 193,025 orders traced in 36 s; closed, pending or wrong, with evidence.
- Planted-fault cash eval: 208 of 208 caught, 0 false alarms.
- S3, Glue and Athena lake over the close pack. DynamoDB payment memory, S3 run archive.
- PDF invoices: Textract AnalyzeExpense plus Haiku plus code cross-checks. 40 of 40 PDFs read exactly.
- AgentCore Evaluations scores the hold explanations.
- Controller UI: landing page, day-one home, cash and reconciliation screens, sidebar, command palette.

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
