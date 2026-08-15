locals {
  normalized_project_name = lower(replace(var.project_name, "_", "-"))

  generated_input_bucket_name  = "${local.normalized_project_name}-${data.aws_caller_identity.current.account_id}-${var.aws_region}-input"
  generated_result_bucket_name = "${local.normalized_project_name}-${data.aws_caller_identity.current.account_id}-${var.aws_region}-results"

  input_bucket_name = var.create_s3_buckets ? (
    var.s3_input_bucket_name != "" ? var.s3_input_bucket_name : local.generated_input_bucket_name
  ) : var.existing_s3_input_bucket_name

  result_bucket_name = var.create_s3_buckets ? (
    var.s3_result_bucket_name != "" ? var.s3_result_bucket_name : local.generated_result_bucket_name
  ) : var.existing_s3_result_bucket_name

  ecr_repository_url = var.create_ecr_repository ? aws_ecr_repository.jmeter[0].repository_url : var.existing_ecr_repository_url
}
