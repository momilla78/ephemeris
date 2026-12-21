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

## 1.0.0 — initial public release

First public version of Ephemeris: registry, collectors (GitHub, Cost Ledger for
AWS, GCP, discovery, repository hygiene, three security levels, uptime, deprecation
inbox, local scheduler), rule engine, git-backed snapshots, static dashboard, Slack
alerts, the Cost Ledger Lambda and its Terraform, the public-copy guard, and an
offline demo with an invented portfolio.
