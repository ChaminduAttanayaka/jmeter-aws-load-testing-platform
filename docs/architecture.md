# Architecture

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
