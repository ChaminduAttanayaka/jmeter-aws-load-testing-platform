# JMeter AWS Load Testing Platform

[![ci](https://github.com/ChaminduAttanayaka/jmeter-aws-load-testing-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/ChaminduAttanayaka/jmeter-aws-load-testing-platform/actions/workflows/ci.yml)

Automated API performance testing on AWS: Jenkins drives Apache JMeter in Docker on a dedicated EC2 load generator over SSM, with inputs and reports in S3 and infrastructure provisioned by Terraform.

## Architecture

```mermaid
flowchart LR
    TF[Terraform] -.->|provisions| EC2 & ECR & S3 & IAM[IAM role and instance profile] & CW[CloudWatch]
    J[Jenkins pipeline] -->|1. upload collection, environment, runtime.env| S3[(Amazon S3)]
    J -->|2. SSM Run Command: run-test.sh| EC2[EC2 load generator]
    EC2 -->|3. docker pull| ECR[(Amazon ECR: JMeter image)]
    EC2 -->|4. load test traffic| API[Target APIs]
    EC2 -->|5. JTL, HTML dashboard, smart report| S3
    J -->|6. verify results, clean temporary inputs| S3
    EC2 -.->|logs and metrics| CW
```

## Load generator profile

- EC2: `m7i.4xlarge`
- Architecture: `x86_64` / `linux/amd64`
- vCPU: 16
- RAM: 64 GiB
- Docker CPU cap: 16
- Docker memory cap: 60 GiB
- Docker swap cap: 60 GiB
- nofile: 131072
- JMeter: non-GUI
- JVM: Xms8g / Xmx48g / MaxMetaspaceSize=1g / G1GC

## Architecture

Jenkins agent -> S3 input -> SSM Run Command -> dedicated m7i EC2 ->
Docker/JMeter -> target APIs -> S3 results -> Jenkins verification.

The Jenkins agent and JMeter EC2 are separate machines. The JMeter host
does not need to be a Jenkins agent.

## Removed from the JMeter runtime

- JVM heap/memory inspector
- monitor-jvm.sh
- jcmd diagnostic dependency
- Native Memory Tracking
- ECS/Fargate memory inspection
- DNS/network pre-checks
- bind-tools
- netcat
- iproute2
- procps
- curl
- jq
- pip
- unzip

TLS, Auth0, S3, JMeter HTTP networking, mTLS and report generation remain.

## Build image

```bash
./build-push.sh
```

Default target:

```text
linux/amd64
${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/jmeter-loadtest:latest
```

## Prepare EC2

Copy `prepare-jmeter-ec2-m7i.sh` to an m7i.4xlarge (or any x86_64 host with 16 vCPU and 64 GiB RAM, which `run-test.sh` expects) and run:

```bash
chmod +x prepare-jmeter-ec2-m7i.sh
sudo ./prepare-jmeter-ec2-m7i.sh
```

Then install the runner:

```bash
sudo cp run-test.sh /opt/jmeter/run-test.sh
sudo chmod 755 /opt/jmeter/run-test.sh
```

## Jenkins EC2 discovery

The pipeline expects the load generator to have:

```text
Name=jmeter-load-generator
```

## Runtime limits

`run-test.sh` uses:

```text
--network host
--cpus 16
--memory 60g
--memory-swap 60g
--ulimit nofile=131072:131072
```

## JVM

The Dockerfile uses:

```text
-Xms8g
-Xmx48g
-XX:MaxMetaspaceSize=1g
-XX:+UseG1GC
-XX:MaxGCPauseMillis=200
-XX:+UseStringDeduplication
```

API/JMeter sample failures remain report-only. Runtime/infrastructure
failures still fail the EC2 command/Jenkins execution.

## Throughput unit

This version uses requests per minute end-to-end.

- Jenkins input: `THROUGHPUT_RPM`
- JMeter Constant Throughput Timer: receives RPM directly
- Smart report target: RPM
- Smart report observed throughput: RPM
- JSON/CSV summary fields: RPM

Examples:

- 600 RPM = 10 requests/second average
- 50,000 RPM = about 833.33 requests/second average

No RPS-to-RPM conversion is performed before configuring the JMeter
Constant Throughput Timer because JMeter natively expects samples/minute.

## 429 display policy

HTTP `429 Too Many Requests` samples are retained in the JTL and overall
test/error calculations, but rows with response code 429 are excluded from
the **Sampler Performance Metrics** table in the smart detailed report.

## Grouped response messages and bodies

The smart report now groups both **PASSED and FAILED** sampler response
messages and response bodies. Each grouped row includes a PASSED/FAILED
status. HTTP `429` responses remain excluded from this grouped body section
and from the Sampler Performance Metrics table. Raw JMeter result/error
analytics remain available separately.

Response-body capture remains bounded to 5,000 records to protect the load
generator during high-volume tests.

## HTTP 429 display policy

HTTP `429 Too Many Requests` is hidden **only** from the
**Sampler Performance Metrics** table.

HTTP 429 is still retained in:

- raw `result.jtl`
- Total Samples / Failed Samples
- overall error rate
- Response Code Breakdown
- Pass / Fail response-code summary
- response-code distribution and other error analytics

The existing policy that omits the repeated 429 response body remains unchanged.

## Long-run timeout and cleanup fixes

- Removed the fixed Jenkins 3-hour timeout.
- Removed the short-lived Jenkins `assume-role` session because both EC2 instances use the same IAM role; Jenkins now uses the rotating EC2 instance-profile credentials directly.
- Added pre-run cleanup of stale `jmeter-loadtest` containers.
- Added `post { always { ... } }` remote cleanup so manual abort/failure stops the EC2 load container.
- Added a cleanup trap inside `run-test.sh`.
- Added an EC2-side hard runtime watchdog: `DURATION + RAMP_UP + 900 seconds` by default.
- S3 results are not deleted by cleanup. Only temporary EC2/Jenkins runtime files and stale containers are removed.

## S3 input cleanup

The Jenkins `post { always { ... } }` cleanup now deletes the temporary
input prefix for the current build after the remote JMeter container has
been stopped/removed.

Example:

```text
s3://your-jmeter-input-bucket/jmeter-input/<job>/<build>/
```

The cleanup is scoped to `S3_INPUT_URI` for the current build only.

It removes temporary input objects such as:

- `collection.json`
- `environment.json`
- `runtime.env`
- `client.crt`
- `client.key`

It does **not** delete anything under `S3_RESULT_URI`.

The cleanup runs on success, failure, or Jenkins abort, after the remote
EC2/container cleanup attempt.

## Dynamic SSM execution timeout

The Jenkins pipeline calculates the AWS Systems Manager execution timeout
automatically from the requested test duration:

```text
SSM execution timeout =
DURATION + RAMP_UP + 7200 seconds
```

This avoids the default 1-hour `AWS-RunShellScript` execution timeout while
keeping the pipeline generic for short and long tests. No timeout value needs
to be changed manually when `DURATION` changes.

## Public repository configuration

This repository contains placeholders and example values only. Before deployment, configure your own AWS account, Region, ECR repository, S3 buckets, EC2 instance, Jenkins credentials, API endpoints, and authentication settings.

### Long-running tests

The Jenkins pipeline calculates the SSM execution timeout dynamically:

`DURATION + RAMP_UP + 7200 seconds`

The EC2 runner also uses a hard watchdog. The watchdog timer and monitor are explicitly terminated and reaped after JMeter completes so an orphaned timer cannot keep the SSM command in `InProgress`.

> AWS Systems Manager `AWS-RunShellScript` has a finite execution-time limit. Keep requested tests plus grace within the supported SSM limit.

### Security

Do not commit access keys, secret keys, bearer tokens, private certificates, PKCS#12 files, Jenkins credentials, production hostnames, account IDs, or private test data.
