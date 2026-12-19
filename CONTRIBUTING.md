# Contributing

1. `uv sync`, then `LEDGECLOSE_OFFLINE=1 make test` and `LEDGECLOSE_OFFLINE=1 make eval` before any change.
2. Run the eval after every change. A change that causes a wrong payment, unbalanced books or a planted problem in the sign-off queue is a blocker and is not merged.
3. Every hard limit is checked in code. A line in a prompt is not a guard.
4. Any change to `policies/pay.cedar` needs a test in `tests/test_guard.py`, and the Verified Permissions store must be re-synced (`infra/setup_aws.py --only avp`).
5. Commits use conventional commits: `type(scope): subject`, lower case, imperative, under 60 characters.
6. Update README.md, docs/HELP.md and CHANGELOG.md in the same commit as the feature.
7. Never commit data, keys or traces from real company data.
