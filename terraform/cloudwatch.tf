resource "aws_cloudwatch_log_group" "jmeter" {
  count             = var.enable_cloudwatch_log_group ? 1 : 0
  name              = "/jmeter/${var.project_name}"
  retention_in_days = var.cloudwatch_log_retention_days
}
