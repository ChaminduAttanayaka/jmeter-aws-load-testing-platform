# Terraform Deployment

This Terraform layer provisions the AWS infrastructure for the public JMeter
EC2 load-testing framework.

## What it creates

By default it creates:

- one dedicated EC2 JMeter load generator;
- one security group;
- one EC2 IAM role and instance profile;
- AWS Systems Manager permissions;
- one S3 bucket for temporary test inputs;
- one S3 bucket for load-test results;
- one ECR repository;
- optional CloudWatch Logs group;
- encrypted gp3 root storage;
- IMDSv2-only metadata with hop limit 2.

It intentionally expects an **existing VPC and subnet**. This keeps the public
module reusable across existing AWS environments instead of forcing a new
network topology.

## Architecture

```text
Jenkins Agent
    |
    +---- S3 PutObject ----> Input Bucket
    |
    +---- SSM SendCommand ----------------------+
                                               |
                                               v
                                      EC2 Load Generator
                                               |
                                       Docker / JMeter
                                               |
                                         Target APIs
                                               |
                                      Reports / JTL
                                               |
                                               v
                                        Result Bucket
```

## Quick Start

```bash
cd terraform

cp terraform.tfvars.example terraform.tfvars
```

Edit:

```hcl
vpc_id    = "vpc-..."
subnet_id = "subnet-..."
```

Then:

```bash
terraform init
terraform fmt -recursive
terraform validate
terraform plan
terraform apply
```

## Build and push the JMeter image

After Terraform finishes:

```bash
terraform output -raw ecr_repository_url
```

From the repository root:

```bash
export AWS_REGION=us-east-1
export JMETER_IMAGE="$(cd terraform && terraform output -raw ecr_repository_url):latest"

./build-push.sh
```

## Install the EC2 runner

The EC2 user data installs Docker/AWS CLI and prepares `/opt/jmeter`, but the
public Terraform configuration intentionally does not embed the full
`run-test.sh` content in user data.

Install it through your preferred deployment mechanism, for example SSM:

```bash
aws ssm send-command \
  --instance-ids "$(terraform output -raw jmeter_instance_id)" \
  --document-name AWS-RunShellScript \
  --parameters 'commands=["mkdir -p /opt/jmeter"]'
```

For a real environment, deliver `run-test.sh` through CI/CD, S3, a baked AMI,
or your configuration-management system.

## Jenkins values

Terraform exposes:

```bash
terraform output jenkins_environment
```

Example output:

```text
AWS_REGION
S3_INPUT_BUCKET
S3_RESULT_BUCKET
EC2_NAME_TAG
EC2_RUNNER
JMETER_CONTAINER_NAME
JMETER_IMAGE
```

Use those as Jenkins environment variables.

## Existing S3/ECR resources

To reuse existing S3 buckets:

```hcl
create_s3_buckets = false

existing_s3_input_bucket_name  = "existing-input-bucket"
existing_s3_result_bucket_name = "existing-result-bucket"
```

To reuse an existing ECR repository:

```hcl
create_ecr_repository       = false
existing_ecr_repository_url = "123456789012.dkr.ecr.us-east-1.amazonaws.com/jmeter-loadtest"
```

## Security

The security group intentionally has no inbound rules. Jenkins communicates
with the host through AWS Systems Manager rather than SSH.

The default egress setting permits all IPv4 traffic because a generic load
generator often needs to reach arbitrary API endpoints. For production,
restrict `allowed_egress_cidrs` to approved destinations whenever practical.

S3 public access is blocked and server-side encryption is enabled.

## Sizing

The default public Terraform values are conservative. A larger example:

```hcl
instance_type              = "m7i.4xlarge"
jmeter_docker_cpus         = 16
jmeter_docker_memory       = "60g"
jmeter_docker_memory_swap  = "60g"
jmeter_nofile              = 131072
```

Keep JVM `Xmx` lower than the container memory limit so the JVM has headroom
for thread stacks, TLS/native buffers, metaspace, and report generation.

## Destroy

```bash
terraform destroy
```

Destroying Terraform-created S3 buckets will fail while they still contain
objects. This is intentional for safety. Empty the buckets first or manage
retention separately.
