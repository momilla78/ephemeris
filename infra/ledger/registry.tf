# Project accounts are read straight out of ../../registry/*.yaml, which is
# also what the Ephemeris collectors use.
#
# This replaces a map maintained by hand, whose failure mode was built in:
# "update it whenever the organization adds or removes a project account".
# A list you have to remember to update is
# a list that eventually disagrees with reality. Now a project is registered
# in exactly one place.

locals {
  registry_files = fileset("${path.module}/../../registry", "*.yaml")

  registry = {
    for f in local.registry_files :
    trimsuffix(f, ".yaml") => yamldecode(file("${path.module}/../../registry/${f}"))
  }

  # Only accounts carrying a spoke read-only role can be inventoried. The
  # management and automation accounts are marked `inventory: false` in the
  # registry because they have none - asking anyway would fail daily.
  #
  # Archived projects are deliberately kept in: an archived project is
  # supposed to be empty, and the inventory is exactly how you find out that
  # something came back.
  project_accounts = {
    for name, p in local.registry :
    p.name => {
      account_id = tostring(one(p.cloud.aws_accounts).id)
      region     = one(p.cloud.aws_accounts).region
    }
    if try(length(p.cloud.aws_accounts), 0) > 0
    && try(one(p.cloud.aws_accounts).inventory, true)
  }
}

output "project_accounts_from_registry" {
  description = "Sanity check: what the registry resolved to"
  value       = local.project_accounts
}
