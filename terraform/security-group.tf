resource "aws_security_group" "jmeter" {
  name_prefix = "${var.project_name}-"
  description = "Security group for the dedicated JMeter load generator"
  vpc_id      = var.vpc_id

  dynamic "egress" {
    for_each = var.allowed_egress_cidrs
    content {
      description = "JMeter/API/AWS egress"
      from_port   = 0
      to_port     = 0
      protocol    = "-1"
      cidr_blocks = [egress.value]
    }
  }

  lifecycle {
    create_before_destroy = true
  }
}
