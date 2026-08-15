variable "aws_region" {
  description = "AWS region used by the load-testing platform."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Prefix/name used for resources."
  type        = string
  default     = "jmeter-load-test"
}

variable "vpc_id" {
  description = "Existing VPC ID for the JMeter EC2 load generator."
  type        = string
}

variable "subnet_id" {
  description = "Existing subnet ID for the JMeter EC2 load generator."
  type        = string
}

variable "instance_type" {
  description = "EC2 instance type for the dedicated JMeter load generator."
  type        = string
  default     = "m7i.4xlarge"
}

variable "root_volume_size_gb" {
  description = "Root EBS volume size for Docker layers, logs, and temporary test artifacts."
  type        = number
  default     = 100
}

variable "associate_public_ip_address" {
  description = "Whether to assign a public IP to the JMeter EC2 instance."
  type        = bool
  default     = false
}

variable "allowed_egress_cidrs" {
  description = "CIDRs the load generator may connect to."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "create_s3_buckets" {
  description = "Create dedicated S3 input/result buckets."
  type        = bool
  default     = true
}

variable "s3_input_bucket_name" {
  description = "Optional explicit input bucket name. Leave empty to derive a globally unique name."
  type        = string
  default     = ""
}

variable "s3_result_bucket_name" {
  description = "Optional explicit result bucket name. Leave empty to derive a globally unique name."
  type        = string
  default     = ""
}

variable "existing_s3_input_bucket_name" {
  description = "Existing input bucket when create_s3_buckets=false."
  type        = string
  default     = ""
}

variable "existing_s3_result_bucket_name" {
  description = "Existing result bucket when create_s3_buckets=false."
  type        = string
  default     = ""
}

variable "create_ecr_repository" {
  description = "Create the ECR repository used for the JMeter Docker image."
  type        = bool
  default     = true
}

variable "ecr_repository_name" {
  description = "ECR repository name."
  type        = string
  default     = "jmeter-loadtest"
}

variable "existing_ecr_repository_url" {
  description = "Existing ECR repository URL when create_ecr_repository=false."
  type        = string
  default     = ""
}

variable "ec2_name_tag" {
  description = "Name tag Jenkins uses to discover the JMeter EC2 instance."
  type        = string
  default     = "jmeter-load-generator"
}

variable "iam_role_name" {
  description = "IAM role name for the JMeter EC2 instance."
  type        = string
  default     = "jmeter-load-generator-role"
}

variable "enable_cloudwatch_log_group" {
  description = "Create a CloudWatch Logs group for optional host/runtime logging."
  type        = bool
  default     = true
}

variable "cloudwatch_log_retention_days" {
  description = "CloudWatch Logs retention period."
  type        = number
  default     = 30
}

variable "jmeter_docker_cpus" {
  description = "Default Docker CPU limit exported on the EC2 host."
  type        = number
  default     = 4
}

variable "jmeter_docker_memory" {
  description = "Default Docker memory limit exported on the EC2 host."
  type        = string
  default     = "12g"
}

variable "jmeter_docker_memory_swap" {
  description = "Default Docker memory+swap cap exported on the EC2 host."
  type        = string
  default     = "12g"
}

variable "jmeter_nofile" {
  description = "nofile limit for the JMeter container."
  type        = number
  default     = 65535
}

variable "hard_runtime_grace_seconds" {
  description = "Extra seconds beyond ramp-up + duration before the EC2 watchdog force-stops an orphaned test."
  type        = number
  default     = 900
}

variable "common_tags" {
  description = "Additional resource tags."
  type        = map(string)
  default     = {}
}
