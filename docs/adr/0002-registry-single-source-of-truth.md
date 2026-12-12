# 0002 — The registry is the single source of truth, shared with Terraform

**Status:** accepted

## Context
Without a declared inventory nothing can be called an orphan: a resource is only "left behind"
relative to a list of what should exist. Keeping that list in two places (a spreadsheet for
people, a variables file for infrastructure) means they drift.

## Decision
One YAML file per project in `registry/` declares status, repository, cloud accounts with
region, GCP projects and any accepted cost. The rule engine reads it; the Cost Ledger
Terraform (`infra/ledger/registry.tf`) reads the same files to know which accounts to query.

## Consequences
- Adding a project or an account is one commit, and it is monitored from the next run.
- Anything found in the cloud and absent from the registry becomes an `orphaned_resource`
  signal: undeclared means unaccounted for.
- The registry is a hard dependency: a malformed file stops the run, on purpose.
