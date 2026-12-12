# 0001 — Git is the history; there is no database

**Status:** accepted

## Context
Ephemeris needs to answer "what changed, and when?": a project that started billing, a
component that appeared, a signal that was dismissed. A database would answer that, but it
adds a server to run, back up, secure and pay for, in a tool whose whole purpose is to keep
that kind of forgotten infrastructure from piling up.

## Decision
Each run writes one JSON snapshot per day to `data/snapshots/`, and the snapshots are committed
to git. The dashboard reads the last snapshots to draw trends; `git log` and `git diff` answer
the audit questions.

## Consequences
- Zero infrastructure, free backups wherever the repository is pushed, history reviewable in a
  pull request.
- History queries are limited to what fits in a few weeks of files: fine for one person or one
  team, not for an organization with thousands of accounts.
- The snapshots hold real account ids and costs, so the repository holding them must stay
  private. The public demo uses invented snapshots in `examples/snapshots/`.
