output "function_url" {
  description = "POST endpoint for the chat panel (site/config.js)"
  value       = aws_lambda_function_url.agent.function_url
}

output "log_group" {
  value = aws_cloudwatch_log_group.agent.name
}
