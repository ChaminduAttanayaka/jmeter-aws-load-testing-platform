# JMeter EC2 Load Testing Framework

A reusable Apache JMeter load-testing framework using **Jenkins, Amazon S3,
AWS Systems Manager, EC2, Docker, and JMeter** to run API performance tests on
a dedicated load generator.

## Highlights

- Jenkins orchestration without SSH
- Dedicated EC2 load generator
- Dockerized Apache JMeter 5.6.3
- Requests-per-minute (RPM) throughput control
- Postman collection/environment conversion
- Optional mTLS support
- Auth-token acquisition and refresh
- JTL + standard JMeter HTML dashboard
- Custom smart detailed report
- Remote cleanup on success/failure/abort
- Temporary S3 input cleanup
- EC2-side watchdog for orphaned tests

## Architecture

```text
Jenkins Agent
      |
      | upload temporary inputs
      v
Amazon S3
      |
      | SSM Run Command
      v
Dedicated EC2 Load Generator
      |
      v
Docker + Apache JMeter
      |
      +----> Target APIs
      |
      +----> JTL / HTML / Smart Report
                    |
                    v
                   S3
```

See [`docs/architecture.md`](docs/architecture.md).

## Repository Layout

```text
.
├── Dockerfile
├── pipeline.groovy
├── entrypoint.sh
├── run-test.sh
├── prepare-jmeter-ec2.sh
├── build-push.sh
├── scripts/
│   ├── prepare-test.py
│   ├── generate-report.py
│   └── auth0-token.py
├── config/
│   └── runtime.env.example
├── examples/
│   ├── collection.example.json
│   └── environment.example.json
├── docs/
│   └── architecture.md
├── SECURITY.md
├── .gitignore
└── LICENSE
```


## Infrastructure as Code

A complete Terraform layer is included under [`terraform/`](terraform/).

It provisions the dedicated EC2 load generator, IAM/SSM access, S3 input and
result storage, ECR, security group, encrypted storage, and optional CloudWatch
log group while reusing an existing VPC/subnet.

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform plan
terraform apply
```

See [`terraform/README.md`](terraform/README.md) for the full deployment guide.

## Prerequisites

- AWS account
- Jenkins agent with AWS CLI
- Dedicated Linux EC2 load generator
- AWS Systems Manager Agent online
- Docker
- Amazon ECR repository
- S3 input and result buckets
- IAM permissions for EC2 Describe, SSM Run Command, S3, and ECR

## Jenkins Environment

```text
AWS_REGION=us-east-1
S3_INPUT_BUCKET=my-jmeter-input
S3_RESULT_BUCKET=my-jmeter-results
EC2_NAME_TAG=jmeter-load-generator
EC2_RUNNER=/opt/jmeter/run-test.sh
JMETER_CONTAINER_NAME=jmeter-loadtest
```

## Build and Push

```bash
export AWS_REGION=us-east-1
export JMETER_IMAGE=123456789012.dkr.ecr.us-east-1.amazonaws.com/jmeter-loadtest:latest
./build-push.sh
```

## Prepare EC2

```bash
chmod +x prepare-jmeter-ec2.sh
sudo ./prepare-jmeter-ec2.sh

sudo cp run-test.sh /opt/jmeter/run-test.sh
sudo chmod 755 /opt/jmeter/run-test.sh
```

## Jenkins Parameters

```text
THREADS
RAMP_UP
DURATION
THROUGHPUT_RPM
USE_CLIENT_CERT
HOST_EXT
HOST_INT
```

Example:

```text
THREADS=500
RAMP_UP=30
DURATION=600
THROUGHPUT_RPM=12000
```

## Load Generator Resource Controls

```text
JMETER_DOCKER_CPUS=4
JMETER_DOCKER_MEMORY=12g
JMETER_DOCKER_MEMORY_SWAP=12g
JMETER_NOFILE=65535
HARD_RUNTIME_GRACE_SECONDS=900
```

Adjust these values to match your EC2 instance and test plan.

## Cleanup

The framework cleans stale load-test containers before a new run and performs
remote cleanup after success, failure, or Jenkins abort. It also removes the
current build's temporary S3 input prefix while retaining the S3 result prefix.

## Security

Never commit real credentials, tokens, private keys, client certificates,
production Postman environments, internal endpoints, customer payloads, JTL
files, or production logs.

See [`SECURITY.md`](SECURITY.md).

## Publishing

This public edition contains only generic/example infrastructure values. Review
any changes you add for employer/client confidentiality and licensing before
publishing them.

## License

MIT License. See [LICENSE](LICENSE).
