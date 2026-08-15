data "aws_iam_policy_document" "ec2_assume_role" {
  statement {
    effect = "Allow"

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }

    actions = ["sts:AssumeRole"]
  }
}

resource "aws_iam_role" "jmeter" {
  name               = var.iam_role_name
  assume_role_policy = data.aws_iam_policy_document.ec2_assume_role.json
}

resource "aws_iam_role_policy_attachment" "ssm_core" {
  role       = aws_iam_role.jmeter.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "jmeter_runtime" {
  statement {
    sid    = "ECRAuthorization"
    effect = "Allow"
    actions = [
      "ecr:GetAuthorizationToken"
    ]
    resources = ["*"]
  }

  statement {
    sid    = "ECRPull"
    effect = "Allow"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:GetDownloadUrlForLayer",
      "ecr:BatchGetImage",
      "ecr:DescribeImages"
    ]
    resources = var.create_ecr_repository ? [aws_ecr_repository.jmeter[0].arn] : ["*"]
  }

  statement {
    sid    = "ListInputBucket"
    effect = "Allow"
    actions = [
      "s3:ListBucket",
      "s3:GetBucketLocation"
    ]
    resources = [
      "arn:${data.aws_partition.current.partition}:s3:::${local.input_bucket_name}"
    ]
  }

  statement {
    sid    = "ReadInputObjects"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:GetObjectVersion"
    ]
    resources = [
      "arn:${data.aws_partition.current.partition}:s3:::${local.input_bucket_name}/jmeter-input/*"
    ]
  }

  statement {
    sid    = "ListResultBucket"
    effect = "Allow"
    actions = [
      "s3:ListBucket",
      "s3:GetBucketLocation"
    ]
    resources = [
      "arn:${data.aws_partition.current.partition}:s3:::${local.result_bucket_name}"
    ]
  }

  statement {
    sid    = "WriteResultObjects"
    effect = "Allow"
    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:AbortMultipartUpload"
    ]
    resources = [
      "arn:${data.aws_partition.current.partition}:s3:::${local.result_bucket_name}/jmeter-results/*"
    ]
  }
}

resource "aws_iam_role_policy" "jmeter_runtime" {
  name   = "${var.project_name}-runtime"
  role   = aws_iam_role.jmeter.id
  policy = data.aws_iam_policy_document.jmeter_runtime.json
}

resource "aws_iam_instance_profile" "jmeter" {
  name = "${var.project_name}-instance-profile"
  role = aws_iam_role.jmeter.name
}
