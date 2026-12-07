output "lambda_function_name" {
  value = aws_lambda_function.monitor.function_name
}

output "ops_alerts_topic_arn" {
  value = aws_sns_topic.ops_alerts.arn
}

output "escalations_topic_arn" {
  value = aws_sns_topic.manager_escalations.arn
}
