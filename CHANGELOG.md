# Changelog

## Unreleased

- Hygiene: `public_copy_behind`, a low signal when the original of a public copy has
  commits after `synced_from` on the paths the copy follows (`sync_paths`).
- Tests for the public-copy guard: `check-public.sh` against throwaway repositories,
  and the denylist built from a registry.

## 1.0.0 — initial public release

First public version of Ephemeris: registry, collectors (GitHub, Cost Ledger for
AWS, GCP, discovery, repository hygiene, three security levels, uptime, deprecation
inbox, local scheduler), rule engine, git-backed snapshots, static dashboard, Slack
alerts, the Cost Ledger Lambda and its Terraform, the public-copy guard, and an
offline demo with an invented portfolio.
