# Cost Ledger

The AWS side of Ephemeris: a daily Lambda that pulls organization-wide cost and
forecast data plus a per-project resource inventory, and publishes two files every
morning: a small static dashboard and a `data.json` with the same figures.

The Lambda code is in [`lambda/`](../../lambda); this folder is its Terraform.
Ephemeris reads `data.json` (see
[`collectors/cost_ledger.py`](../../collectors/cost_ledger.py)), which is why the
machine running Ephemeris needs no AWS credentials at all: the ledger is the only
component that talks to AWS, and it only reads.

## What it publishes

- `index.html`: org-wide cost and current-month forecast, cost per project (one AWS
  account = one project) broken down by service, and per project the list of every
  tagged resource, free ones included
- `data.json`: the same figures unrendered, plus the two closed months per account
  and service (`cost.closed_months`), the NS records of each account's public zones
  and the list of the organization's accounts. Amounts are USD. It is written after
  the HTML, so a rendering failure never leaves stale HTML paired with fresh data

Per-resource cost is not available: without a Cost and Usage Report, Cost Explorer
breaks cost down to service level only, so the resource list is unpriced.

Only the project's own region is read. CloudFront, WAF, IAM and certificates in
us-east-1 are not in the inventory; their cost still is.

## Architecture

- **Compute**: Lambda `cost-ledger` (Python 3.12, 256 MB, 60 s timeout), packaged
  from `lambda/` as a zip. Logs kept 30 days
- **Schedule**: EventBridge Scheduler, `cron(0 6 * * ? *)` UTC
- **Publishing**: private S3 bucket `cost-ledger-dashboard-<automation account id>`
  (public access blocked, encrypted), reachable only through CloudFront with Origin
  Access Control. A CloudFront Function (`cost-ledger-auth`, `cloudfront-js-2.0`) answers
  403 unless the URL carries `?key=` with the value of `dashboard_key` in the CloudFront
  KeyValueStore `cost-ledger-auth`, compared in constant time. Caching is disabled. Every response carries security
  headers (CSP, HSTS, `no-referrer`, `nosniff`, `X-Frame-Options: DENY`); access logs
  are off on purpose, because the key travels in the query string
- **Data sources**: Cost Explorer (`ce:GetCostAndUsage`, `ce:GetCostForecast`) and
  Organizations (`ListAccounts`) through the management account's read-only role;
  the Resource Groups Tagging API and Route 53 in each project account
- **Accounts**: the list of project accounts, with the region of each, is read from
  [`registry/*.yaml`](../../registry) by [`registry.tf`](registry.tf): the same
  registry the collectors use, so a project is registered in exactly one place.
  Accounts marked `inventory: false` are skipped

### Access chain

```
Lambda role (automation account)
  → CostLedgerExecutionRole (automation account)
     → OrgCostReadOnly (management account)         — cost, forecast, account list
     → OrgAutomationReadOnly (each project account) — resource inventory, DNS
```

No static credentials anywhere: the chain is role to role. The roles other than the
Lambda's and the scheduler's belong to your organization's own infrastructure; this
folder only consumes them, by ARN.

| File | Contents |
|---|---|
| `lambda.tf`, `iam.tf` | The function, its log group and its execution role |
| `scheduler.tf` | The daily schedule and the role it invokes the Lambda with |
| `s3.tf`, `cloudfront.tf`, `files/` | The private bucket, the distribution and the access-key function |
| `registry.tf` | Project accounts, read from the registry |
| `variables.tf` | Region, owner tag, account id, role ARNs, account display names |
| `versions.tf` | Providers and the S3 state backend (partial configuration) |

## Setup

Requirements: Terraform ≥ 1.11, an AWS Organization with a dedicated automation
account, and the three roles of the access chain.

```bash
cd infra/ledger
cp backend.hcl.example backend.hcl            # gitignored: your state bucket
cp terraform.tfvars.example terraform.tfvars  # gitignored: your ids and ARNs
terraform init -backend-config=backend.hcl
terraform plan
```

Use an SSO session with an admin permission set on the automation account.

The state is locked with a file next to it in S3 (`use_lockfile`) and still with the DynamoDB
table, which Terraform reports as deprecated: it goes in a later version. An existing
`backend.hcl` needs the line `use_lockfile = true`, then `terraform init -reconfigure
-backend-config=backend.hcl`: the plan must show no changes.

## Configuration

All inputs are in [`variables.tf`](variables.tf); none has a real default.
One secret: the dashboard key, the value the dashboard URL must carry as `?key=`. It
lives only in the KeyValueStore `cost-ledger-auth` (entry `dashboard_key`) and in
`EPHEMERIS_LEDGER_SOURCE` in `.env`. Terraform creates the store empty and never knows
the key, so it is in neither `terraform.tfvars` nor the state: until a key is written,
the dashboard answers 403 to everyone. Never in a commit, in a command that stays in the
shell history, or in chat. Anyone who knows it can read the cost dashboard.

Point Ephemeris at the result with `EPHEMERIS_LEDGER_SOURCE` in `.env`:
`https://<distribution>/data.json?key=<dashboard key>`, then write the first key and
every later one with [`scripts/rotate_ledger_credential.sh`](../../scripts/rotate_ledger_credential.sh).
It makes a new random key (never printed, never on a command line), writes it to the
store with its ETag, updates `.env`, and checks that the new key answers 200 and the old
one 403. No redeploy. It needs credentials for the automation account and
`EPHEMERIS_AUTOMATION_ACCOUNT_ID`, which it compares with the active credentials.

## Deployment

`terraform apply`, after reading the plan. Two things to know:

- **The account list is read when Terraform runs, not at every Lambda run.** A newly
  registered account stays invisible until the next `terraform apply`; Ephemeris
  reports it as `account_not_inventoried` meanwhile.
- The Lambda zip is rebuilt from `lambda/` at every plan; a code change shows up as
  an in-place update of the function.

Resources are tagged `Project=cost-ledger`, `Environment=shared`, `Owner=<owner>`,
`ManagedBy=terraform`.

**Cost, as an order of magnitude**: Cost Explorer API requests are billed about
0.01 USD each and are the only line that grows; four requests a day come to roughly
1 USD a month. Lambda, EventBridge Scheduler, S3 and CloudFront are effectively free
at this volume.

**How to switch it off**: `terraform destroy` in this folder. Ephemeris then reports
the data as stale after 48 hours.

## Known limitations

- The inventory sees only tagged resources: a resource created by hand without tags
  does not appear
- No per-resource cost and no usage detail
- Data is as fresh as the last Lambda run: Ephemeris measures its age and complains
  beyond 48 hours
