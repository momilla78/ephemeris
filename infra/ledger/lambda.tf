locals {
  account_names = merge(
    { for name, info in local.project_accounts : info.account_id => name },
    var.other_account_names,
  )
}

data "archive_file" "lambda" {
  type = "zip"
  # Two levels up: this module lives at infra/ledger/, the handler at lambda/.
  source_dir  = "${path.module}/../../lambda"
  output_path = "${path.module}/build/lambda.zip"
}

resource "aws_lambda_function" "cost_ledger" {
  function_name    = "cost-ledger"
  role             = aws_iam_role.lambda_execution.arn
  handler          = "handler.lambda_handler"
  runtime          = "python3.12"
  timeout          = 60
  memory_size      = 256
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256

  environment {
    variables = {
      COST_LEDGER_EXECUTION_ROLE_ARN = var.cost_ledger_execution_role_arn
      ORG_COST_READONLY_ROLE_ARN     = var.org_cost_readonly_role_arn
      PROJECT_ACCOUNTS               = jsonencode(local.project_accounts)
      ACCOUNT_NAMES                  = jsonencode(local.account_names)
      SITE_BUCKET                    = aws_s3_bucket.site.bucket
    }
  }
}

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${aws_lambda_function.cost_ledger.function_name}"
  retention_in_days = 30
}
