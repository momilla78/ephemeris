# Rolling out Ephemeris to a team

A plan for adopting Ephemeris for a team's sandbox and experiment accounts: the place where
proofs of concept are cheap to start and rarely shut down.

## Goal
Every sandbox project is either **sustainable** (owned, declared, within its budget) or
**removable** (nothing left running after it is archived).

## Phases

| Phase | Weeks | What happens | Exit criterion |
|---|---|---|---|
| 0. Baseline | 1 | Deploy the Cost Ledger read-only, run Ephemeris with an empty registry. Everything is an orphan: that number is the baseline. | Baseline orphan count and spend recorded |
| 1. Declare | 2–3 | Each owner adds a registry file for their projects (status, account, region). | ≥ 80 % of sandbox spend attributed to a declared project |
| 2. Triage | 4–5 | Weekly 15-minute review of new signals. Orphans are claimed, archived or removed; dormant spend is explained or stopped. | No orphan older than 14 days |
| 3. Steady state | 6+ | Daily run, Slack alert on new critical and high signals only, monthly review of the KPIs below. | KPIs stable for two months |

## KPIs

| KPI | Source | Target |
|---|---|---|
| Orphaned resources | `orphaned_resource` signals | Trending to zero; none older than 14 days |
| Spend of dormant and archived projects | Cost per project, by status | Explained (`cost.explanation`) or zero |
| Share of spend attributed to a project | Cost Ledger vs registry | ≥ 95 % |
| Unexplained data gaps | `cost_source_missing`, `collector_error` | Zero open for more than 2 days |
| Open critical security signals | Security levels 1–3 | Zero older than 7 days |

## Roles
- **Program owner** (TPM): runs the weekly triage, reports the KPIs, owns the registry rules.
- **Project owners**: keep their registry files current and act on their signals.
- **Platform team**: owns the Cost Ledger account, the read-only roles and the CI.

## Risks

| Risk | Mitigation |
|---|---|
| Alert fatigue | Notify only new critical and high signals; everything else waits for the weekly review |
| Registry goes stale | A missing or outdated entry shows up as an orphan, so staleness is visible by design |
| Perceived as policing | Start with visibility only; nothing is deleted automatically (ADR 0003) |
