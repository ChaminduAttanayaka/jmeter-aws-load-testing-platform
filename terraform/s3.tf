resource "aws_s3_bucket" "input" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = local.input_bucket_name
}

resource "aws_s3_bucket" "results" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = local.result_bucket_name
}

resource "aws_s3_bucket_versioning" "input" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = aws_s3_bucket.input[0].id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_versioning" "results" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = aws_s3_bucket.results[0].id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "input" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = aws_s3_bucket.input[0].id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "results" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = aws_s3_bucket.results[0].id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "input" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = aws_s3_bucket.input[0].id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_public_access_block" "results" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = aws_s3_bucket.results[0].id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "input" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = aws_s3_bucket.input[0].id

  rule {
    id     = "expire-temporary-inputs"
    status = "Enabled"

    expiration {
      days = 7
    }

    noncurrent_version_expiration {
      noncurrent_days = 7
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "results" {
  count  = var.create_s3_buckets ? 1 : 0
  bucket = aws_s3_bucket.results[0].id

  rule {
    id     = "retain-results"
    status = "Enabled"

    noncurrent_version_expiration {
      noncurrent_days = 30
    }
  }
}
