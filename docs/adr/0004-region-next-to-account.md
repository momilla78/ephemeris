# 0004 — Every cloud account is declared with its region

**Status:** accepted

## Context
Inventory APIs are regional. A scan of the "usual" region reports an empty account while a
forgotten stack keeps billing in another one, and an empty answer looks exactly like a clean
one.

## Decision
The registry declares each AWS account together with its region. The Cost Ledger Terraform
passes that region to the Lambda, which inventories each account there; an account that is
registered but missing from the ledger's data raises `account_not_inventoried`, and an account
in the organization that no registry file lists raises `aws_account_unregistered`.

## Consequences
- "Nothing found" means "nothing found where we looked, and we looked where you said".
- One region per account: the inventory of an account covers that region only. A project can
  list several accounts (the additional ones with a `label`), but a single account spread
  over several regions needs a wider inventory in the Lambda.
- One more field to keep current. This is the same idea as "a zero is not an answer" applied
  to geography.
