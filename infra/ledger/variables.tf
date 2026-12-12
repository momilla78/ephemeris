# Every account id, role and name is an input: nothing here describes a real
# organization. Set them in terraform.tfvars (gitignored) or TF_VAR_* variables;
# terraform.tfvars.example lists them.

variable "region" {
  description = "Region where the Lambda, the bucket and the schedule live."
  type        = string
  default     = "eu-central-1"
}

variable "owner" {
  description = "Value of the Owner tag on every resource."
  type        = string
  default     = "platform-team"
}

variable "automation_account_id" {
  description = "Account that runs the ledger (12 digits). Also part of the bucket name."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.automation_account_id))
    error_message = "automation_account_id must be a 12-digit AWS account id."
  }
}

variable "cost_ledger_execution_role_arn" {
  description = "Role in the automation account that the Lambda assumes first (hub of the role chain)."
  type        = string
}

variable "org_cost_readonly_role_arn" {
  description = "Read-only role in the management account: Cost Explorer and Organizations ListAccounts."
  type        = string
}

# Accounts with cost activity but no resource inventory (not project
# accounts with an OrgAutomationReadOnly role) — only used to give them a
# readable name instead of a bare account ID on the dashboard.
variable "other_account_names" {
  description = "account_id => display name, e.g. { \"123456789012\" = \"management\" }."
  type        = map(string)
  default     = {}
}

# Shared secret required as ?key=... to view the dashboard, checked by a
# CloudFront Function (S3 origin stays fully private behind OAC). Set via
# TF_VAR_dashboard_access_key or terraform.tfvars (gitignored) — never commit
# it, never print it.
variable "dashboard_access_key" {
  type      = string
  sensitive = true
}
