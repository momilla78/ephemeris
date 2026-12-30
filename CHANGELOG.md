# Changelog

## Unreleased

- Hygiene: `public_copy_behind`, a low signal when the original of a public copy has
  commits after `synced_from` on the paths the copy follows (`sync_paths`).
- Tests for the public-copy guard: `check-public.sh` against throwaway repositories,
  and the denylist built from a registry.
- Scheduled run: `scripts/publish_snapshot.sh` commits only `data/snapshots`, only on
  `main` and only with an empty index, never with `--autostash`; a skipped push shows
  in the heartbeat. The push happens only if GitHub confirms that `origin` is
  private; a public repository or any error skips it.
- Cost Ledger page: every AWS string HTML-escaped, chart data as escaped JSON,
  Chart.js loaded with Subresource Integrity.
- Cost Ledger CloudFront: security response headers (CSP, HSTS, no-referrer,
  nosniff, DENY).
- Public-copy guard: GitHub and Slack tokens, CloudFront hosts, Linux home paths and
  author names in the denylist are blocked too.
- Collector errors have URLs redacted before they reach the snapshot.
- `boto3` dropped from `requirements.txt` (only the Lambda uses it).
- Public-copy guard: 12 digits inside a hex digest (a pip `--hash`, a git SHA) are not
  an account id; Dependabot's sign-off line passes; `install.sh` stores the denylist as
  a Dependabot secret too.
- Registry: a project can own more than one AWS account, each additional one with a
  `label`.
- `helpers` collector: versions and advisories of the programs an app carries
  (`bundled_programs`).
- Cost Ledger Terraform: AWS provider 6.
- Cost Ledger: the dashboard key moves to a CloudFront KeyValueStore read by a
  `cloudfront-js-2.0` function with a constant-time compare. Terraform never knows the
  key (the `dashboard_access_key` variable is gone); `scripts/rotate_ledger_credential.sh`
  writes and rotates it without a redeploy.
- GitHub collector: a network error, a timeout, a 5xx or an expired session is reported
  as an error instead of looking like a repository without alerts.
- `ci_failing`: the last finished run of a workflow on the default branch failed
  (`ci_dormant_failing`, low, on a dormant project).
- `cost_spike` also when spend starts from zero (`cost.new_spend_min_amount`).
- Signal titles no longer carry amounts, ages or counts: the title is part of the id, so
  the same problem was sent again every day.
- A partial run (`--only`, `--skip`) no longer overwrites the day's snapshot.
- Dashboard: no `<` from the data reaches the page.
- Security: an alert fixed on GitHub no longer hides the same finding of `osv-scanner`.
- Hygiene: more reserved names (`.env.production`, `*.tfstate`, `id_rsa`, `*.p12`, ...).
- Public-copy guard: terms next to an underscore and in binary files are found; the
  pre-push hook refuses annotated tags.
- Public-copy guard: compiled files are read too; in a UTF-8 locale grep skipped their lines.
- `scripts/check-not-ignored.sh` also fails on a file `.gitignore` excludes but git tracks.
- Dependabot: monthly update proposals for the actions and the Terraform providers.
- Cost Ledger Terraform: provider versions locked in `.terraform.lock.hcl`.
- Cost Ledger Terraform: 1.11 or later (was 1.5.7). The state is locked with a file in S3
  instead of a DynamoDB table: in an existing `backend.hcl` put `use_lockfile = true` in place of
  `dynamodb_table`, then `init -reconfigure`.
- Dashboard: a "Map" section (where each project runs, its public address, cost and links to the
  others, with the new optional registry field `uses`) and a "To do" section, read from `TODO.md`.
- Hygiene: `pre_commit_missing`, a low signal for a checkout whose `check-not-ignored.sh` does not
  run before a commit; `scripts/install_pre_commit.sh` installs the hook.
- Dashboard: in "To do", a row without its first `|` is kept and a missing separator row is reported,
  instead of losing an item without a word.
- Public-copy guard: a term with accents is found whatever its case.

## 1.0.0 — initial public release

First public version of Ephemeris: registry, collectors (GitHub, Cost Ledger for
AWS, GCP, discovery, repository hygiene, three security levels, uptime, deprecation
inbox, local scheduler), rule engine, git-backed snapshots, static dashboard, Slack
alerts, the Cost Ledger Lambda and its Terraform, the public-copy guard, and an
offline demo with an invented portfolio.
