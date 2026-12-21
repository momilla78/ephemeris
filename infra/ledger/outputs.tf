output "dashboard_url" {
  description = "Append ?key=<the key> to view: it is in EPHEMERIS_LEDGER_SOURCE in .env (scripts/rotate_ledger_credential.sh)"
  value       = "https://${aws_cloudfront_distribution.site.domain_name}/"
}

output "lambda_function_name" {
  value = aws_lambda_function.cost_ledger.function_name
}

output "key_value_store_arn" {
  description = "The store holding the dashboard key (scripts/rotate_ledger_credential.sh)"
  value       = aws_cloudfront_key_value_store.auth.arn
}
