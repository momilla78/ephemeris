# 0005 — One Cost Ledger reads the cloud bills for everyone

**Status:** accepted

## Context
Calling Cost Explorer from a laptop needs credentials for every account on that laptop, and
each call is billed. Several readers (the daily run, the dashboard, a person) asking the same
question multiply both.

## Decision
One scheduled Lambda in a dedicated automation account assumes a read-only role in each
registered account once a day and publishes a single `data.json` with costs and inventory.
The collector only downloads that file, and flags it when it is stale.

## Consequences
- No cloud credentials on the machine that runs Ephemeris; one IAM path to audit.
- Four Cost Explorer requests a day, from one place, instead of a set per reader per run.
- Data is up to a day old, which is fine for monthly spend and lifecycle decisions.
