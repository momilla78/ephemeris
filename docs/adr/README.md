# Architecture decision records

Short records of the choices that shape Ephemeris: the context, the decision, and what it costs.

| # | Decision |
|---|---|
| [0001](0001-git-as-history.md) | Git is the history; there is no database |
| [0002](0002-registry-single-source-of-truth.md) | The registry is the single source of truth, shared with Terraform |
| [0003](0003-read-only-collectors.md) | Collectors only read |
| [0004](0004-region-next-to-account.md) | Every cloud account is declared with its region |
| [0005](0005-cost-ledger-single-writer.md) | One Cost Ledger reads the cloud bills for everyone |
