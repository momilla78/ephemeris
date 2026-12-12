output "dashboard_url" {
  description = "Append ?key=<dashboard_access_key> to view (see infra/terraform.tfvars, not committed)"
  value       = "https://${aws_cloudfront_distribution.site.domain_name}/"
}

output "lambda_function_name" {
  value = aws_lambda_function.cost_ledger.function_name
}
