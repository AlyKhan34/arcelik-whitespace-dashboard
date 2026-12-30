# Phase 3 backend: Lambda + Function URL + read of one SSM parameter + logs + a $5 budget alert.
# Free tier only. The Anthropic key is never in Terraform: the owner puts it in SSM by hand and
# Terraform only knows the parameter's NAME (no data source reads its value, so it is not in state).
# The Anthropic spend cap is the Console limit (design section 5), not AWS.

terraform {
  required_version = ">= 1.9"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.7" }
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { project = "arcelik-whitespace-agent", course = "ECON449" } }
}

data "aws_caller_identity" "me" {}

locals {
  name      = "arcelik-agent"
  param_arn = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.me.account_id}:parameter${var.ssm_param_name}"
  src       = "${path.module}/../../agent"
}

# ---------------------------------------------------------------- code package (stdlib only)
data "archive_file" "agent" {
  type        = "zip"
  output_path = "${path.module}/build/agent.zip"
  source {
    content  = file("${local.src}/handler.py")
    filename = "handler.py"
  }
  source {
    content  = file("${local.src}/agent.py")
    filename = "agent.py"
  }
  source {
    content  = file("${local.src}/tools.py")
    filename = "tools.py"
  }
  source {
    content  = file("${local.src}/prompt.md")
    filename = "prompt.md"
  }
  source {
    content  = file("${local.src}/data/agent_data.json")
    filename = "data/agent_data.json"
  }
  source {
    content  = file("${local.src}/data/model.json")
    filename = "data/model.json"
  }
}

# ---------------------------------------------------------------- IAM: logs + read one parameter
resource "aws_iam_role" "agent" {
  name = "${local.name}-role"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "agent" {
  name = "${local.name}-policy"
  role = aws_iam_role.agent.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.agent.arn}:*" },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = local.param_arn },
      { Effect = "Allow", Action = "kms:Decrypt", Resource = "*",
      Condition = { StringEquals = { "kms:ViaService" = "ssm.${var.region}.amazonaws.com" } } },
    ]
  })
}

resource "aws_cloudwatch_log_group" "agent" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = 14
}

# ---------------------------------------------------------------- Lambda + public URL (auth in code)
resource "aws_lambda_function" "agent" {
  function_name                  = local.name
  role                           = aws_iam_role.agent.arn
  runtime                        = "python3.12"
  handler                        = "handler.lambda_handler"
  filename                       = data.archive_file.agent.output_path
  source_code_hash               = data.archive_file.agent.output_base64sha256
  timeout                        = 60
  memory_size                    = 512
  reserved_concurrent_executions = var.reserved_concurrency
  environment {
    variables = {
      MODEL      = var.model
      EFFORT     = "low"
      MAX_TOKENS = "4096"
      SSM_PARAM  = var.ssm_param_name
      AUTH_USER  = var.auth_user
      AUTH_HASH  = var.auth_hash
    }
  }
  depends_on = [aws_cloudwatch_log_group.agent, aws_iam_role_policy.agent]
}

resource "aws_lambda_function_url" "agent" {
  function_name      = aws_lambda_function.agent.function_name
  authorization_type = "NONE" # the handler checks Basic auth; CORS limits browsers to the dashboard
  cors {
    allow_origins = [var.allowed_origin]
    allow_methods = ["POST"]
    allow_headers = ["content-type", "authorization"]
    max_age       = 3600
  }
}

resource "aws_lambda_permission" "url" {
  statement_id           = "public-function-url"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.agent.function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

resource "aws_lambda_permission" "invoke_via_url" {
  statement_id             = "public-invoke-via-function-url"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.agent.function_name
  principal                = "*"
  invoked_via_function_url = true
}

# ---------------------------------------------------------------- $5 monthly budget alert (AWS Budgets: first budgets free)
resource "aws_budgets_budget" "agent" {
  name         = "${local.name}-monthly-5usd"
  budget_type  = "COST"
  limit_amount = "5"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}
