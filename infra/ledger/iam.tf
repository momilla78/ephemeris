data "aws_iam_policy_document" "lambda_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda_execution" {
  name               = "cost-ledger-lambda"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

resource "aws_iam_role_policy_attachment" "lambda_basic_logs" {
  role       = aws_iam_role.lambda_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

# CostLedgerExecutionRole trusts "the automation account" at large (it is
# defined with the organization's own infrastructure) — this policy is what actually
# grants this specific role permission to use it.
data "aws_iam_policy_document" "lambda_permissions" {
  statement {
    sid       = "AssumeCostLedgerExecutionRole"
    effect    = "Allow"
    actions   = ["sts:AssumeRole"]
    resources = [var.cost_ledger_execution_role_arn]
  }

  statement {
    sid       = "PublishDashboard"
    effect    = "Allow"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.site.arn}/*"]
  }
}

resource "aws_iam_role_policy" "lambda_permissions" {
  name   = "cost-ledger-lambda-permissions"
  role   = aws_iam_role.lambda_execution.id
  policy = data.aws_iam_policy_document.lambda_permissions.json
}
