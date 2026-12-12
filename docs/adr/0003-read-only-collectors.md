# 0003 — Collectors only read

**Status:** accepted

## Context
A monitor that can also change what it monitors becomes a remote control: a bug or a leaked
credential turns into deleted resources. Clean-up is exactly the kind of action a human should
own.

## Decision
Every collector uses read-only access: `gh` with read scopes, cross-account roles limited to
cost and inventory reads, GCP viewer roles, passive site scanning. Ephemeris produces signals
with a suggested action; it never applies the action.

## Consequences
- The blast radius of a compromised run is disclosure, not destruction.
- Removing an orphan stays a manual step. The signal tells you what and where; a person does it.
