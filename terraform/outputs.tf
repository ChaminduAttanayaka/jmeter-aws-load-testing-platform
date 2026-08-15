output "jmeter_instance_id" {
  description = "EC2 instance ID of the JMeter load generator."
  value       = aws_instance.jmeter.id
}

output "jmeter_private_ip" {
  description = "Private IP address of the JMeter load generator."
  value       = aws_instance.jmeter.private_ip
}

output "jmeter_security_group_id" {
  description = "Security group attached to the load generator."
  value       = aws_security_group.jmeter.id
}

output "jmeter_iam_role_name" {
  description = "IAM role attached to the load generator."
  value       = aws_iam_role.jmeter.name
}

output "s3_input_bucket" {
  description = "S3 bucket used for temporary JMeter inputs."
  value       = local.input_bucket_name
}

output "s3_result_bucket" {
  description = "S3 bucket used for JMeter results."
  value       = local.result_bucket_name
}

output "ecr_repository_url" {
  description = "Container repository URL."
  value       = local.ecr_repository_url
}

output "jenkins_environment" {
  description = "Environment values to configure on the Jenkins agent."
  value = {
    AWS_REGION            = var.aws_region
    S3_INPUT_BUCKET       = local.input_bucket_name
    S3_RESULT_BUCKET      = local.result_bucket_name
    EC2_NAME_TAG          = var.ec2_name_tag
    EC2_RUNNER            = "/opt/jmeter/run-test.sh"
    JMETER_CONTAINER_NAME = "jmeter-loadtest"
    JMETER_IMAGE          = local.ecr_repository_url != "" ? "${local.ecr_repository_url}:latest" : ""
  }
}
